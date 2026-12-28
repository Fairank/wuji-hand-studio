#!/bin/sh
# Only inside the app-owned Ubuntu arm64 guest. No scan, device or user command.
set -eu
export DEBIAN_FRONTEND=noninteractive WUJI_NO_UPDATE_CHECK=1 WUJI_TELEMETRY_DISABLE=1
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
cd /
[ "$(id -u)" = 0 ] && [ "$(uname -m)" = aarch64 ] || exit 1
exec /usr/bin/python3 -I -B - <<'PY'
from datetime import date
import fcntl
import hashlib
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import zipfile

version = '2026.12.21'
wheel = 'wuji_sdk-2026.12.21-cp312-cp312-manylinux_2_17_aarch64.manylinux2014_aarch64.whl'
wheel_hash = 'df96a623aaec5b3ff335b90040a162cef5064c38d75b309acde0c4976cdee8fa'
archive_hash = '708c057fd8908bafc1f3d550272f9322468d747d21344d76632d22b9cab06e11'
binary_hash = '1134133acd788cb58022c251fa8687f5597d106ac693f0b861a0d15ccfd23dab'
shared = Path('/opt/hand-workbench')
env = Path('/opt/hand-workbench-venv')
cli = Path('/usr/local/bin/wuji')
lock = Path('/opt/hand-workbench-sdk-update.lock')
if sys.version_info[:2] != (3, 12) or any(p.is_symlink() for p in (env, cli, lock)):
    raise SystemExit('Expected the managed Ubuntu 24.04 runtime and ordinary component paths')
guard = lock.open('a+b')
fcntl.flock(guard, fcntl.LOCK_EX | fcntl.LOCK_NB)


def sha(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def version_check(value):
    if not re.fullmatch(r'20[0-9]{2}\.[0-9]{1,2}\.[0-9]{1,2}', value):
        raise SystemExit('Unrecognized component retained. Check the controller version.')
    release_date(value)
    return value


def release_date(value):
    return date(*map(int, value.split('.')))


def cli_version(path):
    report = subprocess.check_output([str(path), '--version'], text=True, timeout=20)
    versions = re.findall(r'\b20[0-9]{2}\.[0-9]{1,2}\.[0-9]{1,2}\b', report)
    return version_check(versions[0] if len(versions) == 1 else '')


def sdk_version(path):
    return version_check(subprocess.check_output([str(path / 'bin/python'), '-I', '-B', '-c',
        "import importlib.metadata as m; print(m.version('wuji-sdk'))"], text=True, timeout=20).strip())


def verify_env(path, package, expected):
    if sdk_version(path) != expected:
        raise RuntimeError('SDK version mismatch')
    if expected == version:
        site = path / 'lib/python3.12/site-packages'
        with zipfile.ZipFile(package) as archive:
            for name in archive.namelist():
                if name.startswith('wuji_sdk/') and name.endswith(('.so', '.py')):
                    if sha(site / name) != hashlib.sha256(archive.read(name)).hexdigest():
                        raise RuntimeError('Installed SDK differs from the bundled wheel')
    subprocess.run([str(path / 'bin/python'), '-I', '-B', '-c',
        'from wuji_sdk import SdkManager, RetargetSession; import zenoh,mujoco,numpy,scipy,PIL'], check=True, timeout=60)


def activate(changes, backup, verify):
    swapped = []
    try:
        for source, live in changes:
            prior = backup / live.name if live.exists() else None
            if prior:
                live.rename(prior)
            swapped.append((source, live, prior))
            source.rename(live)
        verify()
    except BaseException:
        for source, live, prior in reversed(swapped):
            if live.exists():
                live.rename(source)
            if prior:
                prior.rename(live)
        raise
    if not any(backup.iterdir()):
        backup.rmdir()


def retain_sdk(current):
    return bool(current and release_date(current) >= release_date(version))


with tempfile.TemporaryDirectory(dir='/opt', prefix='hand-workbench-stage-') as tmp:
    stage = Path(tmp)
    package = stage / wheel
    archive = stage / 'cli.tar.gz'
    for name, path, expected in [(wheel, package, wheel_hash), ('wuji-cli.tar.gz', archive, archive_hash)]:
        if (shared / name).is_symlink():
            raise RuntimeError('Redirected installation asset')
        shutil.copyfile(shared / name, path)
        if sha(path) != expected:
            raise RuntimeError('Bundled component checksum mismatch: ' + name)

    # The old environment stays live until the replacement has passed import checks.
    current = sdk_version(env) if env.exists() else None
    cli_current = cli_version(cli) if cli.exists() else None
    keep_sdk = retain_sdk(current)
    selected = current if keep_sdk else version
    if keep_sdk:
        verify_env(env, package, selected)
    if cli_current and release_date(cli_current) > release_date(version):
        raise SystemExit('Newer CLI retained. Check the controller version.')
    if cli_current == version and sha(cli) != binary_hash:
        raise RuntimeError('Existing CLI identity differs from its official release')
    changes = []
    if cli_current != version:
        binary = stage / 'wuji'
        with tarfile.open(archive) as source:
            with source.extractfile('wuji') as stream, binary.open('xb') as out:
                shutil.copyfileobj(stream, out)
        binary.chmod(0o755)
        if sha(binary) != binary_hash or cli_version(binary) != version:
            raise RuntimeError('Bundled CLI verification failed')
        changes.append((binary, cli))
    if not keep_sdk:
        subprocess.run(['apt-get', 'update'], check=True)
        subprocess.run(['apt-get', 'install', '-y', '--no-install-recommends', 'python3-venv',
                        'libusb-1.0-0', 'libgl1', 'libegl1', 'libglib2.0-0', 'libgomp1'], check=True)
        fresh = stage / 'venv'
        subprocess.run([sys.executable, '-I', '-m', 'venv', str(fresh)], check=True)
        pip = [str(fresh / 'bin/python'), '-I', '-m', 'pip', '--disable-pip-version-check', 'install']
        subprocess.run([*pip, '--no-index', '--no-deps', str(package)], check=True)
        subprocess.run([*pip, '--only-binary=:all:', 'eclipse-zenoh==1.9.0', 'mujoco==3.3.7',
                        'numpy>=2.2,<3', 'Pillow>=11.3,<13', 'scipy>=1.14,<2'], check=True)
        verify_env(fresh, package, selected)
        for script in (fresh / 'bin').iterdir():
            if script.is_file() and not script.is_symlink():
                data = script.read_bytes()
                if b'\0' not in data and bytes(fresh) in data:
                    script.write_bytes(data.replace(bytes(fresh), bytes(env)))
        changes.append((fresh, env))

    if changes:
        def verify_active():
            if cli_version(cli) != version or sha(cli) != binary_hash:
                raise RuntimeError('CLI activation failed')
            verify_env(env, package, selected)
        backup = Path(tempfile.mkdtemp(dir='/opt', prefix='hand-workbench-before-2026.12.21-'))
        activate(changes, backup, verify_active)
print('Verified Wuji CLI', version, 'SDK', selected)
PY
