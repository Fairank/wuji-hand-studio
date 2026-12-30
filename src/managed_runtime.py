"""One owned WSL2 distribution. No SSH, passwords, global WSL settings or autostart motors."""
import hashlib,json,os,secrets,shutil,subprocess,sys,threading,time
from pathlib import Path,PurePosixPath,PureWindowsPath
import re
from user_dirs import user_data_dir
from runtime_paths import RESOURCE

NAME='HandWorkbenchControl'
AGENT='/opt/hand-workbench'
PYTHON='/opt/hand-workbench-venv/bin/python'
CLI='/usr/local/bin/wuji'
ROOT=user_data_dir('WujiStudio')/'runtime'
_lock=threading.Lock()
_warm_lock=threading.Lock()
_state=dict(busy=False,stage='idle',error=None)

def _decode(raw):
    if b'\0' in raw:return raw.decode('utf-16-le',errors='replace').lstrip('\ufeff').strip()
    for encoding in ('utf-8','mbcs'):
        try:return raw.decode(encoding).strip()
        except (UnicodeError,LookupError):pass
    return raw.decode('utf-8',errors='replace').strip()

def registered():
    if sys.platform!='win32':return None
    import winreg
    try:key=winreg.OpenKey(winreg.HKEY_CURRENT_USER,r'Software\Microsoft\Windows\CurrentVersion\Lxss')
    except FileNotFoundError:return None
    with key:
        for i in range(winreg.QueryInfoKey(key)[0]):
            with winreg.OpenKey(key,winreg.EnumKey(key,i)) as sub:
                if winreg.QueryValueEx(sub,'DistributionName')[0]==NAME:
                    path=Path(winreg.QueryValueEx(sub,'BasePath')[0].removeprefix('\\\\?\\')).resolve()
                    if path!=(ROOT/NAME).resolve():raise RuntimeError('A different distribution owns this name; it will not be changed')
                    return dict(name=NAME,path=str(path),version=winreg.QueryValueEx(sub,'Version')[0])
    return None

def image_manifest():
    path=RESOURCE/'runtime_manifest.json'
    return json.loads(path.read_text(encoding='utf-8')) if path.is_file() else None

def status():
    if sys.platform=='darwin':
        from macos_runtime import status as mac_status
        return mac_status()
    result=dict(_state,supported=sys.platform=='win32',installed=False,ready=False,distribution=NAME,uses_ssh=False,starts_motors=False)
    if sys.platform!='win32':return result
    try:
        entry=registered();result['installed']=entry is not None
        marker=ROOT/'runtime-info.json'
        if entry and marker.is_file():
            saved=json.loads(marker.read_text(encoding='utf-8'));manifest=image_manifest()
            result.update(ready=entry['version']==2 and bool(manifest) and saved.get('runtime_version')==manifest['runtime_version'],runtime_version=saved.get('runtime_version'),sdk_version=saved.get('sdk_version'))
    except (OSError,ValueError,RuntimeError) as error:result['error']=str(error)
    return result

def args(command,user='workbench'):
    if sys.platform=='darwin':
        from macos_runtime import args as mac_args
        return mac_args(command,user)
    if sys.platform!='win32':raise RuntimeError('Managed runtime requires Windows')
    if not isinstance(command,list) or not command or not all(isinstance(x,str) and '\0' not in x for x in command):raise ValueError('Invalid runtime command')
    return ['wsl.exe','--distribution',NAME,'--user',user,'--cd',AGENT,'--exec','/usr/bin/env','WUJI_TELEMETRY_DISABLE=1',*command]

def check_ready():
    state=status()
    if not state['ready']:raise ValueError('请在连接页安装内置控制环境 / Install the built-in controller on the Connection page')

def warm_for_teleoperation():
    """Overlap a cold WSL boot with native checks or Viewer exit, never open an SDK session."""
    if sys.platform!='win32' or not getattr(sys,'frozen',False) or not _warm_lock.acquire(blocking=False):
        return
    def wake():
        try:
            state=status()
            if state.get('ready') is True and not state.get('busy'):
                subprocess.run(args(['/usr/bin/true']),stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL,timeout=5,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        except (OSError,ValueError,RuntimeError,subprocess.SubprocessError):
            # The real controller still performs its own readiness and integrity checks.
            pass
        finally:
            _warm_lock.release()
    try:
        threading.Thread(target=wake,name='teleoperation-wsl-wake',daemon=True).start()
    except (RuntimeError,OSError):
        _warm_lock.release()

def _image():
    manifest=image_manifest()
    if not manifest:raise ValueError('Runtime image is not included in this build')
    name=manifest['file']
    if Path(name).name!=name:raise ValueError('Invalid runtime image name')
    roots=[Path(sys.executable).parent/'runtime',RESOURCE.parent/'runtime_payload']
    found=next((p/name for p in roots if (p/name).is_file()),None)
    if not found:raise ValueError('Use the Windows installer that includes the control runtime / 请使用包含控制组件的 Windows 安装包')
    h=hashlib.sha256()
    with found.open('rb') as stream:
        while chunk:=stream.read(1024*1024):h.update(chunk)
    if h.hexdigest()!=manifest['sha256']:raise ValueError('Control runtime image failed integrity verification')
    return found,manifest

def stage_image(image,manifest):
    """Transfer to the owned Linux tree; /mnt/c is not a runtime contract."""
    name=manifest['file']
    if Path(name).name!=name:raise ValueError('Invalid runtime image name')
    destination=AGENT+'/components/runtime/'+name
    with Files() as files:
        target=files.path(destination);target.parent.mkdir(parents=True,exist_ok=True)
        if target.is_file():
            with target.open('rb') as stream:
                if hashlib.file_digest(stream,'sha256').hexdigest()==manifest['sha256']:return destination
        stage=target.with_name(target.name+'.'+secrets.token_hex(8)+'.partial')
        try:
            with image.open('rb') as source,stage.open('xb') as output:shutil.copyfileobj(source,output)
            with stage.open('rb') as stream:
                if hashlib.file_digest(stream,'sha256').hexdigest()!=manifest['sha256']:raise ValueError('Transferred runtime image failed integrity verification')
            stage.replace(target)
        finally:stage.unlink(missing_ok=True)
    return destination


def start_install(repair=False):
    if sys.platform=='darwin':
        from macos_runtime import start_install as mac_install
        return mac_install()
    if not _lock.acquire(blocking=False):raise ValueError('Control environment setup is already running')
    _state.update(busy=True,stage='checking',error=None)
    def work():
        try:
            image,manifest=_image()
            probe=subprocess.run(['wsl.exe','--version'],capture_output=True,timeout=15,creationflags=subprocess.CREATE_NO_WINDOW)
            if probe.returncode:raise RuntimeError('请先安装 WSL 2 系统组件，可能需要重启 / Install WSL 2; a restart may be required')
            existing=registered();ROOT.mkdir(parents=True,exist_ok=True)
            pending=ROOT/'pending-install.json'
            if existing and (repair or not status()['ready']):
                previous=json.loads(pending.read_text(encoding='utf-8')) if pending.is_file() else {}
                marker=ROOT/'runtime-info.json'
                saved=json.loads(marker.read_text(encoding='utf-8')) if marker.is_file() else {}
                if saved.get('runtime_version') in ('1.0.0','1.0.1','1.1.0') and manifest['runtime_version']=='1.1.0':
                    _state['stage']='upgrading'
                    with Files() as files:
                        files.path(AGENT+'/runtime_refresh.py').write_bytes((RESOURCE/'runtime_refresh.py').read_bytes())
                    transferred=stage_image(image,manifest)
                    upgraded=subprocess.run(args(['/usr/bin/python3',AGENT+'/runtime_refresh.py',transferred,manifest['sha256']],user='root'),capture_output=True,timeout=180,creationflags=subprocess.CREATE_NO_WINDOW)
                    if upgraded.returncode:raise RuntimeError('SDK/CLI update failed; previous environment retained: '+_decode(upgraded.stderr)[-600:])
                elif saved.get('runtime_version')=='1.0.0' and manifest['runtime_version']=='1.0.1' and saved.get('sdk_version')==manifest['sdk_version']:
                    _state['stage']='upgrading'
                    with Files() as files:
                        files.path(AGENT+'/runtime_update.py').write_bytes((RESOURCE/'runtime_update.py').read_bytes())
                    transferred=stage_image(image,manifest)
                    upgraded=subprocess.run(args(['/usr/bin/python3',AGENT+'/runtime_update.py',transferred,manifest['sha256']],user='root'),capture_output=True,timeout=90,creationflags=subprocess.CREATE_NO_WINDOW)
                    if upgraded.returncode:raise RuntimeError('Controller update failed: '+_decode(upgraded.stderr)[-400:])
                elif previous.get('sha256')!=manifest['sha256']:raise RuntimeError('Existing runtime version is not supported for automatic upgrade')
            if not existing:
                _state['stage']='importing';target=ROOT/NAME;target.mkdir(exist_ok=True)
                pending.write_text(json.dumps(dict(sha256=manifest['sha256'])),encoding='utf-8')
                result=subprocess.run(['wsl.exe','--import',NAME,str(target),str(image),'--version','2'],capture_output=True,timeout=180,creationflags=subprocess.CREATE_NO_WINDOW)
                if result.returncode:raise RuntimeError('WSL import failed: '+_decode(result.stderr or result.stdout)[-600:])
            _state['stage']='verifying'
            expected=manifest['sdk_version']
            result=subprocess.run(args([PYTHON,'-c',"import importlib.metadata,wuji_sdk;assert importlib.metadata.version('wuji-sdk')=="+repr(expected)]),capture_output=True,timeout=30,creationflags=subprocess.CREATE_NO_WINDOW)
            if result.returncode:raise RuntimeError('Control runtime import check failed: '+_decode(result.stderr)[-500:])
            cli_result=subprocess.run(args(['/usr/bin/env','WUJI_NO_UPDATE_CHECK=1',CLI,'--version']),capture_output=True,timeout=20,creationflags=subprocess.CREATE_NO_WINDOW)
            if cli_result.returncode or manifest['cli_version'] not in _decode(cli_result.stdout):raise RuntimeError('Official CLI version verification failed')
            (ROOT/'runtime-info.json').write_text(json.dumps(dict(runtime_version=manifest['runtime_version'],sdk_version=manifest['sdk_version'],installed=time.time())),encoding='utf-8')
            pending.unlink(missing_ok=True)
            select();_state['stage']='ready'
        except Exception as error:_state.update(stage='failed',error=str(error))
        finally:_state['busy']=False;_lock.release()
    try:threading.Thread(target=work,name='Workbench runtime setup',daemon=True).start()
    except Exception as error:
        _state.update(busy=False,stage='failed',error=str(error));_lock.release()
        raise
    return status()

def select():
    if sys.platform=='darwin':
        from macos_runtime import select as mac_select
        return mac_select()
    check_ready()
    from bridge_config import DEFAULT,save_config
    from runtime_paths import DATA
    from parameter_file import parse_parameters
    parameters=DATA/'motion_parameters.py'
    if parameters.is_file():
        source=parameters.read_text(encoding='utf-8-sig');parse_parameters(source)
        with Files() as files:
            target=files.path(AGENT+'/motion_parameters.py');staged=target.with_suffix('.py.pending')
            staged.write_text(source,encoding='utf-8');staged.replace(target)
    save_config(dict(DEFAULT,mode='wsl',agent_directory=AGENT,python=PYTHON,cli=CLI))

class Files:
    def __init__(self):
        self.root=Path('\\\\wsl.localhost')/NAME/'opt/hand-workbench'
        self._resolved_root=None;self._root_lock=threading.Lock()
    def path(self,value):
        p=PurePosixPath(value)
        if not p.is_absolute() or '..' in p.parts or not p.is_relative_to(AGENT) or '\\' in str(p):raise ValueError('Path escapes the control environment')
        result=self.root.joinpath(*p.relative_to(AGENT).parts)
        # Pin the owned root once: UNC normalization is expensive, and a root
        # redirect must not move this Files instance's original scope. Resolve
        # each requested target afresh so a later symlink still fails closed.
        with self._root_lock:
            if self._resolved_root is None:self._resolved_root=self.root.resolve()
            resolved_root=self._resolved_root
        if not result.resolve().is_relative_to(resolved_root):raise ValueError('Controller path is a link outside its directory')
        return result
    def verify_existing_bundle(self,target,expected):
        """Hash an existing exact bundle inside Linux, not once per UNC file."""
        owned=Path('\\\\wsl.localhost')/NAME/'opt/hand-workbench'
        if self.root!=owned:return None  # Local fixtures/other file transports retain their original path checks.
        if (not isinstance(target,str) or not re.fullmatch(re.escape(AGENT)+r'/code/[a-f0-9]{16}',target)
                or not isinstance(expected,dict) or not expected):raise ValueError('Invalid controller bundle verification request')
        for name,digest in expected.items():
            if (not isinstance(name,str) or not name or PurePosixPath(name).is_absolute()
                    or '..' in PurePosixPath(name).parts or PurePosixPath(name).as_posix()!=name or '\\' in name or '\0' in name
                    or not isinstance(digest,str) or not re.fullmatch(r'[a-f0-9]{64}',digest)):
                raise ValueError('Invalid controller bundle verification member')
        # Retain the existing pinned-root/target guard across the process
        # boundary. A later redirect must match this original resolved scope.
        self.path(target+'/bundle.json')
        resolved=PureWindowsPath(str(self._resolved_root));drive=resolved.drive
        if drive.lower().startswith('\\\\?\\unc\\'):drive='\\\\'+drive[8:]
        if drive.casefold() not in {('\\\\wsl.localhost\\'+NAME).casefold(),('\\\\wsl$\\'+NAME).casefold()}:
            raise ValueError('Controller root is outside the owned distribution')
        scope='/'+('/'.join(resolved.parts[1:]))
        from controller_bundle import VERIFY_BUNDLE_SCRIPT
        request=dict(target=target,scope=scope,expected=expected)
        try:
            result=subprocess.run(args(['/usr/bin/python3','-I','-c',VERIFY_BUNDLE_SCRIPT]),input=json.dumps(request).encode('utf8'),
                capture_output=True,timeout=30,creationflags=subprocess.CREATE_NO_WINDOW)
        except subprocess.TimeoutExpired as error:raise RuntimeError('Controller bundle verification timed out') from error
        if result.returncode:raise ValueError('Controller bundle verification failed: '+_decode(result.stderr)[-500:])
        try:reply=json.loads(result.stdout)
        except (ValueError,UnicodeError) as error:raise ValueError('Invalid controller bundle verification response') from error
        if (not isinstance(reply,dict) or set(reply)!={'version','status','target'} or type(reply['version']) is not int
                or reply['version']!=1 or reply['target']!=target or reply['status'] not in ('verified','missing')):
            raise ValueError('Invalid controller bundle verification response')
        return reply['status']=='verified'
    def open(self,path,mode):return self.path(path).open(mode)
    def posix_rename(self,a,b):self.path(a).replace(self.path(b))
    def listdir(self,path):return [p.name for p in self.path(path).iterdir()]
    def remove(self,path):self.path(path).unlink()
    def __enter__(self):return self
    def __exit__(self,*_):pass

class WslController:
    def __init__(self,config,profile_id):
        from device_profiles import profile
        profile(profile_id);check_ready();self.process=None
        from controller_bundle import ensure_version
        source=Path(sys.executable).resolve().parent/'controller/source' if getattr(sys,'frozen',False) else RESOURCE
        if not (source/'agent_bootstrap.py').is_file():
            raise ValueError('Controller source is missing from this installation; reinstall the complete package')
        with Files() as remote:
            self.agent_directory=ensure_version(source,remote)
        from controller_launch import parameter_environment
        self.parameters_in_launch=True
        session=os.environ.get('WUJI_FLEET_ID','')
        self.recording_session=session
        self._glove_link=None
        self.agent_command=args(['/usr/bin/env',parameter_environment(),'WUJI_HAND_PROFILE='+profile_id,
                                 'WUJI_SESSION_ID='+session,'WUJI_GLOVE_LINK=',PYTHON,'-u',self.agent_directory+'/agent_bootstrap.py'])
    def prepare_glove_link(self,route):
        """Scope the Windows socket to a single requested guest glove session."""
        if self.process is not None or self._glove_link is not None:
            raise ValueError('Glove transport already started')
        from glove_windows_link import WindowsGloveLink
        self._glove_link=WindowsGloveLink(route,self.agent_directory)
        if self._glove_link.setting:
            self.agent_command[self.agent_command.index('WUJI_GLOVE_LINK=')]='WUJI_GLOVE_LINK='+self._glove_link.setting
    def open_sftp(self):return Files()
    def exec_command(self,command,timeout=None):
        from local_controller import ReadStream
        if command!=self.agent_command or self.process is not None:raise ValueError('Only the owned controller process may be started')
        self.process=subprocess.Popen(command,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,encoding='utf-8',errors='replace',bufsize=1,creationflags=subprocess.CREATE_NO_WINDOW)
        return self.process.stdin,ReadStream(self.process.stdout,self.process),ReadStream(self.process.stderr,self.process)
    def close(self):
        from local_controller import LocalController
        try:
            LocalController.close(self)
        finally:
            link=getattr(self,'_glove_link',None)
            if link is not None:
                if link.close() is not True:raise ValueError('Glove transport cleanup unconfirmed')
                self._glove_link=None
