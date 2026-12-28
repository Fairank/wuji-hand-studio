"""Build a verified Apple Silicon payload without reading a user's VM or SDK data."""
import hashlib
import json
from pathlib import Path
import platform
import shutil
import subprocess
import tarfile
import tempfile
import urllib.request
import zipfile

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'runtime_payload/macos'
VERSION = '2026.12.21'
PAYLOAD_ID = 'mac-linux-' + VERSION
WHEEL = f'wuji_sdk-{VERSION}-cp312-cp312-manylinux_2_17_aarch64.manylinux2014_aarch64.whl'
VIEWER = 'rerun-web-viewer-0.36.0.zip'
CLI_BASE = f'https://github.com/wuji-technology/wuji-cli/releases/download/v{VERSION}/wuji_{VERSION}_'
# Lima's GitHub Darwin binary requires macOS 26. Homebrew built the same
# release with VZ for Sonoma. The Mac running this app does not need Homebrew.
LIMA_SHA = '77c93945bf5f3eb6d0397c1753adf14d2915181a188b79527cf2f60009fe7377'
LIMA_URL = 'https://ghcr.io/v2/homebrew/core/lima/blobs/sha256:' + LIMA_SHA
SOURCES = {
    'lima.tar.gz': (LIMA_URL, LIMA_SHA),
    'ubuntu.qcow2': (
        'https://cloud-images.ubuntu.com/releases/noble/release-20261213/ubuntu-24.04-server-cloudimg-arm64.img',
        'ea34206e23c020547e9545654f3ac9369bfd6e02b5d29e0686b143a14cbe73a7'),
    'wuji-cli.tar.gz': (CLI_BASE + 'aarch64-unknown-linux-gnu.tar.gz',
        '708c057fd8908bafc1f3d550272f9322468d747d21344d76632d22b9cab06e11'),
    'mac-cli.tar.gz': (CLI_BASE + 'aarch64-apple-darwin.tar.gz',
        '81b23a425f318731a36efea8cba6463bf92e65ccb70a5cd88aa8397da96c5ad5'),
    VIEWER: (CLI_BASE + VIEWER,
        '723674ed562efc7459409af0d3142b47a92db0af278f4b5f512a90e26a7afedf'),
    WHEEL: ('https://files.pythonhosted.org/packages/16/fc/17352b723c2418f2af1a069f65ce9380fac582892ef1b90020afdfd265f1/' + WHEEL,
        'df96a623aaec5b3ff335b90040a162cef5064c38d75b309acde0c4976cdee8fa'),
}
MAC_CLI_SHA = 'c994f2e41e8af5bbf6a950068daf7714ff90763d1466b21588b74c1a47903d66'
LINUX_CLI_SHA = '1134133acd788cb58022c251fa8687f5597d106ac693f0b861a0d15ccfd23dab'
MACH_ARM64 = bytes.fromhex('cffaedfe0c000001')


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def download(url, dest, sha):
    if dest.is_symlink():
        raise ValueError('Refusing redirected download path')
    if dest.is_file() and digest(dest) == sha:
        return
    with tempfile.TemporaryDirectory(dir=dest.parent) as folder:
        pending = Path(folder) / dest.name
        request = urllib.request.Request(url, headers={'User-Agent': 'HandWorkbench-macOS-builder'})
        if url == LIMA_URL:
            # Anonymous read-only OCI pull. Keep the token off the CDN redirect.
            auth = 'https://ghcr.io/token?service=ghcr.io&scope=repository:homebrew/core/lima:pull'
            with urllib.request.urlopen(auth, timeout=30) as response:
                token = json.load(response)['token']
            request.add_unredirected_header('Authorization', 'Bearer ' + token)
        with urllib.request.urlopen(request, timeout=120) as src, pending.open('xb') as target:
            shutil.copyfileobj(src, target, 1024 * 1024)
        if digest(pending) != sha:
            raise ValueError('Public dependency checksum mismatch: ' + dest.name)
        pending.replace(dest)


def cli_binary(archive, *, mac):
    with tarfile.open(archive, 'r:gz') as package:
        entries = package.getmembers()
        if (len(entries) != 1 or entries[0].name != 'wuji' or not entries[0].isreg()
                or not 0 < entries[0].size <= 128 * 1024 * 1024):
            raise ValueError('Expected exactly one CLI executable')
        data = package.extractfile(entries[0]).read()
    correct_arch = data.startswith(MACH_ARM64) if mac else (
        data.startswith(b'\x7fELF\x02\x01') and data[18:20] == b'\xb7\x00')
    if not correct_arch or hashlib.sha256(data).hexdigest() != (MAC_CLI_SHA if mac else LINUX_CLI_SHA):
        raise ValueError('Unexpected CLI binary or architecture')
    return data


def stage_official(cache, target):
    native = target / 'native'
    native.mkdir()
    for name, dest in [('wuji-cli.tar.gz', target), (WHEEL, target), (VIEWER, native)]:
        shutil.copyfile(cache / name, dest / name)
        if digest(dest / name) != SOURCES[name][1]:
            raise ValueError('Unexpected payload: ' + name)
    cli_binary(target / 'wuji-cli.tar.gz', mac=False)
    with zipfile.ZipFile(target / WHEEL) as wheel:
        if ('wuji_sdk/wuji_sdk.cpython-312-aarch64-linux-gnu.so' not in wheel.namelist()
                or wheel.testzip() is not None):
            raise ValueError('Invalid Linux ARM64 SDK wheel')
    binary = native / 'wuji'
    binary.write_bytes(cli_binary(cache / 'mac-cli.tar.gz', mac=True))
    binary.chmod(0o755)
    return binary


def inventory(folder):
    result = {}
    for p in sorted(folder.rglob('*')):
        if p.is_symlink():
            raise ValueError('Unexpected link in Mac runtime: ' + str(p))
        if p.is_file() and p != folder / 'manifest.json':
            result[p.relative_to(folder).as_posix()] = digest(p)
    return result


def validate_payload(folder):
    if folder.is_symlink() or (folder / 'manifest.json').is_symlink():
        raise ValueError('Redirected Mac runtime')
    m = json.loads((folder / 'manifest.json').read_text(encoding='utf-8'))
    required = {'lima/bin/limactl', 'lima/share/lima/lima-guestagent.Linux-aarch64.gz',
                'lima/share/lima/templates/default.yaml', 'lima/LICENSE', 'lima/NOTICE',
                'native/wuji', 'native/' + VIEWER, 'wuji-cli.tar.gz', WHEEL, 'ubuntu.raw'}
    if (m.get('payload_id') != PAYLOAD_ID or m.get('arch') != 'aarch64'
            or m.get('lima_min_macos') != '14.0' or m.get('lima_version') != '2.2.0'
            or m.get('image') != 'ubuntu.raw' or m.get('sdk_wheel') != WHEEL
            or any(m.get(key) != VERSION for key in ('cli_version', 'sdk_version', 'native_cli_version'))
            or not isinstance(m.get('files'), dict) or not required <= m['files'].keys()
            or m['files'] != inventory(folder)):
        raise ValueError('Incomplete or changed Mac runtime')
    for name in ('wuji-cli.tar.gz', WHEEL, 'native/' + VIEWER):
        if m['files'][name] != SOURCES[Path(name).name][1]:
            raise ValueError('Unrecognized Wuji release asset')
    return m


def stage_lima(cache, target):
    lima = target / 'lima'
    (lima / 'bin').mkdir(parents=True)
    with tempfile.TemporaryDirectory(dir=target) as tmp, tarfile.open(cache / 'lima.tar.gz') as archive:
        archive.extractall(tmp, members=[m for m in archive if m.isdir() or m.isreg()], filter='data')
        prefix = Path(tmp) / 'lima/2.2.0'
        for name in ('LICENSE', 'NOTICE', 'README.md', 'bin/limactl'):
            shutil.copy2(prefix / name, lima / name)
        # VZ is built in. Optional drivers, shell extensions and the Homebrew
        # template with a relocatable Cellar path are unused by our guest.
        shutil.copytree(prefix / 'share/lima', lima / 'share/lima',
                        ignore=shutil.ignore_patterns('homebrew-macos.yaml'))
    limactl = lima / 'bin/limactl'
    with limactl.open('rb') as stream:
        if stream.read(8) != MACH_ARM64:
            raise ValueError('Missing native Apple Silicon limactl')
    return limactl


def prepare(cache, target):
    for name, (url, sha) in SOURCES.items():
        download(url, cache / name, sha)
    binary = stage_official(cache, target)
    limactl = stage_lima(cache, target)
    subprocess.run(['codesign', '--force', '--sign', '-', '--entitlements',
                    str(ROOT / 'scripts/macos-vz.entitlements'), str(limactl)], check=True)
    subprocess.run(['codesign', '--force', '--sign', '-', str(binary)], check=True)
    # A raw image avoids requiring Homebrew or qemu-img on the end user's Mac.
    subprocess.run(['qemu-img', 'convert', '-f', 'qcow2', '-O', 'raw',
                    str(cache / 'ubuntu.qcow2'), str(target / 'ubuntu.raw')], check=True)
    m = dict(schema=1, payload_id=PAYLOAD_ID, arch='aarch64', sdk_version=VERSION, sdk_wheel=WHEEL,
             cli_version=VERSION, native_cli_version=VERSION, lima_version='2.2.0', lima_min_macos='14.0',
             image='ubuntu.raw', files=inventory(target), first_setup_requires_internet=True,
             sources=[dict(url=url, sha256=sha) for url, sha in SOURCES.values()])
    (target / 'manifest.json').write_text(json.dumps(m, indent=2), encoding='utf-8')


def main():
    if platform.system() != 'Darwin' or platform.machine() != 'arm64':
        raise RuntimeError('Build the native Mac runtime on an Apple Silicon Mac')
    if not shutil.which('qemu-img'):
        raise RuntimeError('The build host needs qemu-img to prepare Ubuntu')
    OUT.parent.mkdir(exist_ok=True)
    cache = OUT.parent / 'macos-downloads'
    cache.mkdir(exist_ok=True)
    if OUT.is_symlink() or cache.is_symlink():
        raise ValueError('Unexpected link in the build directory')
    with tempfile.TemporaryDirectory(dir=OUT.parent, prefix='macos-stage-') as stage:
        target = Path(stage) / 'payload'
        target.mkdir()
        prepare(cache, target)
        m = validate_payload(target)
        old = Path(stage) / 'previous'
        if OUT.exists():
            if not (OUT / 'manifest.json').is_file():
                raise ValueError('Existing runtime has no manifest. Preserve it outside the build folder.')
            OUT.rename(old)
        try:
            target.rename(OUT)
        except OSError:
            if old.exists():
                old.rename(OUT)
            raise
    print(json.dumps(dict(payload=m['payload_id'], files=len(m['files']), image_bytes=(OUT / 'ubuntu.raw').stat().st_size)))


if __name__ == '__main__':
    main()
