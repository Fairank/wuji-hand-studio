"""One app-owned Lima/VZ Linux guest; no user SSH configuration or motor startup."""
import hashlib
import json
import os
import platform
from pathlib import Path, PurePosixPath
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
from runtime_paths import DATA, RESOURCE

NAME = 'hand-workbench'
# macOS Unix-domain socket paths are limited to 104 bytes; Application Support
# can already exhaust that budget before Lima appends its socket names.
ROOT = Path.home() / '.hand-workbench-runtime'
AGENT = '/opt/hand-workbench'
PYTHON = '/opt/hand-workbench-venv/bin/python'
CLI = '/usr/local/bin/wuji'
_lock = threading.Lock()
_boot_lock = threading.Lock()
_state = dict(busy=False, stage='idle', error=None)


def payload():
    roots = [RESOURCE / 'mac-runtime', RESOURCE.parent / 'runtime_payload/macos']
    if getattr(sys, 'frozen', False):
        roots.insert(0, Path(sys.executable).parent.parent / 'Resources/mac-runtime')
    for root in roots:
        if (root / 'manifest.json').is_file():
            return root
    raise ValueError('请使用包含 Linux 的 Mac 安装包 / Use the Mac package with bundled Linux')


def manifest():
    return json.loads((payload() / 'manifest.json').read_text(encoding='utf-8'))


def supported():
    return sys.platform == 'darwin' and platform.machine().lower() in ('arm64', 'aarch64')


def env():
    # Lima uses a private internal key; never imports ~/.ssh keys or an SSH agent.
    return {**os.environ, 'LIMA_HOME': str(ROOT / 'lima'), 'LIMA_SHELL': '/bin/bash',
            'LIMA_WORKDIR': AGENT, 'SSH_AUTH_SOCK': ''}


def command(*parts):
    if not supported():
        raise RuntimeError('此内置 Linux 版本需要 Apple Silicon Mac / Apple Silicon Mac required')
    return [str(payload() / 'lima/bin/limactl'), *parts]


def run(*parts, timeout=30):
    argv = command(*parts)
    # Recheck the executable before even listing a previously verified VM.
    _verify_file(payload(), 'lima/bin/limactl', manifest()['files'].get('lima/bin/limactl'))
    p = subprocess.run(argv, env=env(), capture_output=True,
                       text=True, encoding='utf-8', errors='replace', timeout=timeout)
    if p.returncode:
        raise RuntimeError((p.stderr or p.stdout)[-900:])
    return p.stdout


def status():
    result = dict(_state, supported=supported(), installed=False, ready=False,
                  distribution=NAME, engine='Apple Virtualization · Lima', mode='macvm',
                  uses_ssh=False, internal_transport='Lima-managed SSH over vsock',
                  starts_motors=False, usb_passthrough=False)
    try:
        m = manifest()
        result['bundled'] = True
        marker = ROOT / 'runtime-info.json'
        result['installed'] = (ROOT / 'lima' / NAME / 'lima.yaml').is_file()
        if marker.is_file() and result['installed']:
            saved = json.loads(marker.read_text(encoding='utf-8'))
            owner = json.loads((ROOT / 'owner.json').read_text(encoding='utf-8'))
            ready = (result['supported'] and owner.get('product') == NAME
                     and saved.get('payload_id') == m['payload_id'] and saved.get('verified') is True
                     and saved.get('cli_version') == m['cli_version']
                     and _version(saved.get('sdk_version')) >= _version(m['sdk_version']))
            result.update(ready=ready, runtime_version=saved.get('payload_id'),
                          sdk_version=saved.get('sdk_version'), cli_version=saved.get('cli_version'))
    except (OSError, ValueError, KeyError, AttributeError) as e:
        result.update(bundled=False, error=str(e))
    return result


def _version(value):
    from sdk_release import stable_version
    return tuple(map(int, stable_version(value).split('.')))


def _verify_file(root, name, digest):
    path = root / name
    if path.is_symlink() or not path.resolve().is_relative_to(root.resolve()) or not path.is_file():
        raise ValueError('Invalid runtime payload path')
    with path.open('rb') as stream:
        if hashlib.file_digest(stream, 'sha256').hexdigest() != digest:
            raise ValueError('Runtime integrity check failed: ' + name)


def verify_payload():
    root, m = payload(), manifest()
    if m['arch'] != 'aarch64':
        raise ValueError('Wrong Linux image architecture')
    _version(m['sdk_version'])
    wheel = 'wuji_sdk-' + m['sdk_version'] + '-cp312-cp312-manylinux_2_17_aarch64.manylinux2014_aarch64.whl'
    if (m.get('sdk_wheel') != wheel
            or not {wheel, 'wuji-cli.tar.gz', m['image'], 'lima/bin/limactl'} <= m['files'].keys()):
        raise ValueError('Missing verified Mac SDK, CLI, Linux image or Lima executable')
    for name, digest in m['files'].items():
        _verify_file(root, name, digest)
    return m


def configuration(root, m):
    """JSON is also valid YAML. No home mount, agent forwarding or Docker daemon."""
    # Provision explicitly after an install request. A persistent system
    # provision step could replay an obsolete SDK installer on every boot.
    return dict(vmType='vz', arch='aarch64', cpus=2, memory='2GiB', disk='12GiB',
                images=[dict(location=str(root / m['image']), arch='aarch64',
                             digest='sha256:' + m['files'][m['image']])],
                mounts=[dict(location=str(ROOT / 'controller'), mountPoint=AGENT, writable=True)],
                mountType='virtiofs', networks=[dict(vzNAT=True)],
                containerd=dict(system=False, user=False),
                ssh=dict(loadDotSSHPubKeys=False, forwardAgent=False, forwardX11=False))


def _deploy_controller():
    from controller_bundle import ensure_version
    source = RESOURCE / 'controller-source'
    if not source.is_dir() and not getattr(sys, 'frozen', False):
        source = RESOURCE
    for name in ('agent_bootstrap.py', 'console_agent.py', 'sdk_runtime.py'):
        if not (source / name).is_file():
            raise ValueError('Controller source missing: ' + name)
    with Files() as remote:
        return ensure_version(source, remote, asset_root=RESOURCE)


def _stage_controller(m):
    controller = _deploy_controller()
    with Files() as remote:
        for name in ('wuji-cli.tar.gz', m['sdk_wheel'], 'macos_provision.sh'):
            source = (RESOURCE if name == 'macos_provision.sh' else payload()) / name
            digest = hashlib.sha256(source.read_bytes()).hexdigest() if name == 'macos_provision.sh' else m['files'][name]
            target = remote.path(AGENT + '/' + name)
            pending = target.with_name(name + '.' + secrets.token_hex(8) + '.partial')
            try:
                with source.open('rb') as incoming, pending.open('xb') as outgoing:
                    shutil.copyfileobj(incoming, outgoing)
                with pending.open('rb') as stream:
                    if hashlib.file_digest(stream, 'sha256').hexdigest() != digest:
                        raise ValueError('Transferred runtime component does not match: ' + name)
                pending.replace(target)
            finally:
                pending.unlink(missing_ok=True)
    return controller


def _guest(argv, timeout):
    p = subprocess.run(args(argv), env=env(), capture_output=True, text=True,
                       encoding='utf-8', errors='replace', timeout=timeout)
    if p.returncode:
        raise RuntimeError('Linux controller setup failed: ' + (p.stderr or p.stdout)[-700:])
    return p.stdout


def _sdk_version(proof):
    from sdk_runtime import verify_import
    verify_import(proof)
    if (proof.get('machine') != 'aarch64' or proof.get('python_tag') != 'cp312'
            or proof['executable'] != PYTHON
            or not PurePosixPath(proof['import_path']).is_relative_to('/opt/hand-workbench-venv/lib')):
        raise ValueError('Unexpected SDK architecture or interpreter on Mac controller')
    return proof['version']


def _verify_guest(m, controller):
    code = ('import sys,json;sys.path.insert(0,' + repr(controller) + ');'
            'import console_agent;from sdk_runtime import probe_runtime;print(json.dumps(probe_runtime()))')
    output = _guest([PYTHON, '-I', '-B', '-c', code], 60)
    actual = _sdk_version(json.loads(output))
    if _version(actual) < _version(m['sdk_version']):
        raise ValueError('Official SDK is older than the bundled version: ' + actual)
    cli = _guest(['/usr/bin/env', 'WUJI_NO_UPDATE_CHECK=1', CLI, '--version'], 25)
    match = re.search(r'\b(20\d{2}\.\d{1,2}\.\d{1,2}(?:[.+-][\w.-]+)?)\b', cli)
    if not match or match[1] != m['cli_version']:
        raise ValueError('Official CLI version check failed')
    return dict(payload_id=m['payload_id'], installed=time.time(), verified=True,
                sdk_version=actual, cli_version=match[1])


def record_sdk(proof):
    """Refresh only the last verified version after a managed change or recovery."""
    marker = ROOT / 'runtime-info.json'
    pending = ROOT / 'runtime-info.pending'
    with _lock:
        try:
            version = _sdk_version(proof)
            if _version(version) < _version(manifest()['sdk_version']):
                return
            saved = json.loads(marker.read_text(encoding='utf-8'))
            if saved.get('verified') is True and saved.get('sdk_version') != version:
                pending.write_text(json.dumps(dict(saved, sdk_version=version)), encoding='utf-8')
                pending.replace(marker)
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            # A display cache failure must not undo or obscure guest recovery.
            return


def check_ready():
    if not status()['ready']:
        raise ValueError('请先安装内置控制环境 / Set up the built-in controller first')


def ensure_running(*, deploy=False):
    check_ready()
    with _boot_lock:
        records = [json.loads(line) for line in run('list', '--json', NAME).splitlines() if line.strip()]
        if not any(row.get('name') == NAME and row.get('status') == 'Running' for row in records):
            run('start', '--tty=false', NAME, timeout=240)
        if deploy:
            return _deploy_controller()


def args(command_args, user='workbench'):
    if not isinstance(command_args, list) or not command_args or not all(isinstance(v, str) and '\0' not in v for v in command_args):
        raise ValueError('Invalid controller command')
    # limactl shell accepts an argv and performs shell quoting itself.
    return command('shell', '--workdir=' + AGENT, NAME, '--', '/usr/bin/env', 'WUJI_TELEMETRY_DISABLE=1', *command_args)


def select():
    check_ready()
    from bridge_config import DEFAULT, save_config
    from parameter_file import parse_parameters
    parameters = DATA / 'motion_parameters.py'
    if parameters.is_file():
        # Each worker receives a checked parameter snapshot in its environment.
        parse_parameters(parameters.read_text(encoding='utf-8-sig'))
    save_config(dict(DEFAULT, mode='macvm', agent_directory=AGENT, python=PYTHON, cli=CLI))


def start_install():
    if not supported():
        raise ValueError('Apple Silicon Mac required for this runtime')
    if not _lock.acquire(blocking=False):
        raise ValueError('Controller setup is already running')
    _state.update(busy=True, stage='checking', error=None)
    def work():
        try:
            m = verify_payload()
            ROOT.mkdir(parents=True, exist_ok=True)
            ROOT.chmod(0o700)
            owner = ROOT / 'owner.json'
            existing = ROOT / 'lima' / NAME / 'lima.yaml'
            if existing.is_file() and (not owner.is_file() or json.loads(owner.read_text()).get('product') != 'hand-workbench'):
                raise ValueError('An unowned VM occupies the controller directory; it was not changed')
            owner.write_text(json.dumps(dict(product='hand-workbench')), encoding='utf-8')
            controller = _stage_controller(m)
            config = ROOT / 'controller.yaml'
            config.write_text(json.dumps(configuration(payload(), m), indent=2), encoding='utf-8')
            # An interrupted repair must not leave a previous "ready" marker.
            marker = ROOT / 'runtime-info.json'
            pending = ROOT / 'runtime-info.pending'
            if marker.is_file():
                marker.replace(ROOT / 'runtime-info.previous')
            _state['stage'] = 'importing'
            if existing.is_file():
                records = [json.loads(line) for line in run('list', '--json', NAME).splitlines() if line.strip()]
                if not any(row.get('name') == NAME and row.get('status') == 'Running' for row in records):
                    run('start', '--tty=false', NAME, timeout=900)
                _state['stage'] = 'upgrading'
            else:
                run('start', '--tty=false', '--name=' + NAME, str(config), timeout=900)
            _guest(['sudo', '-n', '--', '/bin/sh', AGENT + '/macos_provision.sh'], 900)
            _state['stage'] = 'verifying'
            verified = _verify_guest(m, controller)
            pending.write_text(json.dumps(verified), encoding='utf-8')
            pending.replace(marker)
            select()
            _state['stage'] = 'ready'
        except Exception as error:
            _state.update(stage='failed', error=str(error))
        finally:
            _state['busy'] = False
            _lock.release()
    try:threading.Thread(target=work, name='Mac controller setup', daemon=True).start()
    except Exception as error:
        _state.update(busy=False,stage='failed',error=str(error));_lock.release()
        raise
    return status()


class Files:
    def __init__(self):
        self.root = ROOT / 'controller'
        if self.root.is_symlink():
            raise ValueError('Controller directory is redirected')
    def path(self, value):
        p = PurePosixPath(value)
        if not p.is_absolute() or '..' in p.parts or '\\' in str(p) or not p.is_relative_to(AGENT):
            raise ValueError('Path escapes the owned controller')
        result = self.root.joinpath(*p.relative_to(AGENT).parts)
        if not result.resolve().is_relative_to(self.root.resolve()):
            raise ValueError('Controller symlink escapes its directory')
        return result
    def open(self, path, mode): return self.path(path).open(mode)
    def posix_rename(self, a, b): self.path(a).replace(self.path(b))
    def listdir(self, path): return [p.name for p in self.path(path).iterdir()]
    def remove(self, path): self.path(path).unlink()
    def __enter__(self): return self
    def __exit__(self, *_): pass


class MacController:
    def __init__(self, config, profile_id):
        from device_profiles import profile
        profile(profile_id)
        self.agent_directory, self.process = ensure_running(deploy=True), None
        from controller_launch import parameter_environment
        self.parameters_in_launch = True
        self.recording_session = os.environ.get('WUJI_FLEET_ID','')
        self.agent_command = args(['/usr/bin/env', parameter_environment(), 'WUJI_HAND_PROFILE=' + profile_id,
                                   'WUJI_SESSION_ID='+self.recording_session,
                                   'WUJI_MANAGED_RUNTIME=macvm', PYTHON, '-u', self.agent_directory + '/agent_bootstrap.py'])
    def open_sftp(self): return Files()
    def exec_command(self, command_args, timeout=None):
        from local_controller import ReadStream
        if command_args != self.agent_command or self.process is not None:
            raise ValueError('Only the owned controller may be started')
        self.process = subprocess.Popen(command_args, env=env(), stdin=subprocess.PIPE,
                                        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                        text=True, encoding='utf-8', errors='replace', bufsize=1)
        return self.process.stdin, ReadStream(self.process.stdout, self.process), ReadStream(self.process.stderr, self.process)
    def close(self):
        from local_controller import LocalController
        LocalController.close(self)
