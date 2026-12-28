"""Read the signed macOS app's own Apple Silicon CLI without starting Lima."""
import ctypes
from functools import lru_cache
import hashlib
import os
from pathlib import Path
import re
import shutil
import signal
import struct
import subprocess
import tempfile
import time

from cli_release_store import cli_software_probes, verify_cli_help
import macos_runtime
from native_environment import official_cli_environment

VERSION = '2026.12.21'
VIEWER = 'rerun-web-viewer-0.36.0.zip'
VIEWER_SHA = '723674ed562efc7459409af0d3142b47a92db0af278f4b5f512a90e26a7afedf'
BUNDLED = '此版本随 Mac 应用更新 / This CLI is updated with the Mac application'


def _digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


@lru_cache(maxsize=4)
def _display_digest(path, stat_key):
    # Only for repeated read-only UI snapshots. Launches always hash the file.
    return _digest(path)


def prepare(*, strict=True):
    if not macos_runtime.supported():
        raise ValueError('Apple Silicon Mac required')
    try:
        root = macos_runtime.payload()
        if root.is_symlink() or (root / 'manifest.json').is_symlink():
            raise ValueError('Redirected Mac package')
        manifest = macos_runtime.manifest()
        binary = root / 'native' / 'wuji'
        expected = manifest['files']['native/wuji']
        if (manifest['native_cli_version'] != VERSION or not isinstance(expected, str)
                or not re.fullmatch('[0-9a-f]{64}', expected)
                or binary.parent.is_symlink() or binary.is_symlink() or not binary.is_file()
                or not os.access(binary, os.X_OK)):
            raise ValueError('Invalid macOS CLI package')
        st = binary.stat()
        digest = _digest(binary) if strict else _display_digest(
            binary, (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns))
        if digest != expected:
            raise ValueError('macOS CLI checksum mismatch')
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise ValueError('请重新安装完整 Mac 应用 / Reinstall the complete Mac app: ' + str(error)[:300]) from error
    return dict(version=VERSION, binary=str(binary), binary_sha256=digest, mode='macos_native',
                validated=True, source='bundled', validation='bundle-sha256')


def check_software():
    """An explicit compatibility check only runs version/help subcommands."""
    cli = prepare()
    evidence = {}
    for key, arguments in cli_software_probes(VERSION):
        result = subprocess.run([cli['binary'], *arguments], env=official_cli_environment(),
                                stdin=subprocess.DEVNULL, capture_output=True, text=True,
                                encoding='utf-8', errors='replace', timeout=10)
        if result.returncode:
            raise ValueError('Mac CLI software check failed: ' + key)
        evidence[key] = result.stdout
    if not re.search(r'(?<![0-9.])' + re.escape(VERSION) + r'(?![0-9.])', evidence['version']):
        raise ValueError('Mac CLI version mismatch')
    if '--jsonl' not in evidence['help'].split():
        raise ValueError('Missing Mac CLI JSONL interface')
    # Keep the same December release contract as the bundled Linux CLI.
    verify_cli_help(VERSION, evidence)
    return cli


def prepare_viewer():
    """Structured viz needs a local ZIP. Never replace an existing cache."""
    home = Path.home()
    folder = home
    for part in ('.wuji', 'cli', 'viz'):
        folder /= part
        if folder.is_symlink():
            raise ValueError('Refusing redirected Viewer cache: ' + str(folder))
        folder.mkdir(mode=0o700, exist_ok=True)
    target = folder / VIEWER
    if not target.is_symlink() and not target.exists():
        source = macos_runtime.payload() / 'native' / VIEWER
        if source.is_symlink() or not source.is_file():
            raise ValueError('Missing bundled Viewer ZIP')
        with tempfile.TemporaryDirectory(dir=folder) as staging:
            pending = Path(staging) / VIEWER
            shutil.copyfile(source, pending)
            if _digest(pending) != VIEWER_SHA:
                raise ValueError('Mac Viewer ZIP checksum mismatch')
            try:
                os.link(pending, target)
            except FileExistsError:
                pass
    if target.is_symlink() or not target.is_file() or _digest(target) != VIEWER_SHA:
        raise ValueError('请核对已有缓存 / Check the existing Viewer cache: ' + str(target))


def process_identity(pid):
    """Darwin proc_pidinfo(PROC_PIDTBSDINFO), including microsecond birth time."""
    if type(pid) is not int or not 0 < pid < 2**31:
        return None
    # xnu/bsd/sys/proc_info.h struct proc_bsdinfo. Refuse any different ABI.
    bsdinfo = struct.Struct('=12I48s6I2Q')
    try:
        query = ctypes.CDLL('/usr/lib/libproc.dylib').proc_pidinfo
        query.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_uint64, ctypes.c_void_p, ctypes.c_int]
        query.restype = ctypes.c_int
        data = ctypes.create_string_buffer(bsdinfo.size)
        if query(pid, 3, 0, data, len(data)) == len(data):
            info = bsdinfo.unpack(data.raw)
            if info[3] == pid and info[-2] > 0 and info[-1] < 1000000:
                return f'{info[-2]}.{info[-1]:06d}'
    except (OSError, AttributeError):
        pass
    return None


def process_exited(pid):
    if os.name != 'posix' or type(pid) is not int or not 1 < pid < 2**31:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    except OSError:
        pass
    return False


def group_exited(pid):
    """Check a private session without ever signalling an unowned process."""
    if type(pid) is not int or not 1 < pid < 2**31:
        return False
    try:
        os.killpg(pid, 0)
    except ProcessLookupError:
        return True
    except (OSError, AttributeError):
        pass
    return False


class OwnedProcess:
    """Own only a direct Popen child. Never send signals by a saved PID."""
    def __init__(self, command, **kwargs):
        self.process = subprocess.Popen(command, start_new_session=True, **kwargs)

    def interrupt(self):
        self.process.send_signal(signal.SIGINT)

    def active_processes(self):
        return int(self.process.poll() is None or not group_exited(self.process.pid))

    def terminate_and_wait(self, timeout):
        deadline = time.monotonic() + timeout
        if self.process.poll() is None:
            self.process.kill()
            try:
                self.process.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                return False
        while self.active_processes():
            if time.monotonic() >= deadline:
                return False
            time.sleep(.02)
        return True

    def close(self, timeout=2):
        if not self.terminate_and_wait(timeout):
            return False
        for stream in (self.process.stdin, self.process.stdout, self.process.stderr):
            if stream is not None:
                stream.close()
        return True
