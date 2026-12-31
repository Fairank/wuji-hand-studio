"""Isolated Windows SDK readers. Never load vendor code into the server."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import time

VERSION='2026.12.21'
EXTENSION='wuji_sdk/wuji_sdk.cp312-win_amd64.pyd'
UNWIND='wuji_sdk.libs/libunwind-f170c420d203cfb6640b3f90ca46373f.dll'
# Official CPython 3.12 x64 wheel, SHA-256 7782536a0353f761538156707e867e755946ff7957e39aa3ec30eb7002f4184c.
DIGESTS={EXTENSION:'95f7119c791f711d397886072da89161856998b84be79977cb53daeca8bcb7f2',
         UNWIND:'f170c420d203cfb6640b3f90ca46373fd886670adad08ce5f2fdde054db27976'}


class WindowsSDKUnavailable(Exception):
    """Only safe to retry after the worker and all its children have exited."""


def _root():
    return Path(os.environ['LOCALAPPDATA'])/'Programs'/'Wuji'/'sdk'/VERSION/'Lib'/'site-packages'


def available():
    if sys.platform!='win32' or not getattr(sys,'frozen',False) or sys.version_info[:2]!=(3,12):
        return False
    try:
        root=_root()
        return root.is_absolute() and all((root/name).is_file() for name in DIGESTS)
    except (KeyError,OSError):
        return False


def _verify_files(root):
    for name,digest in DIGESTS.items():
        path=root/name
        if path.resolve(strict=True)!=path or any(sibling!=path for sibling in path.parent.glob('*.dll')):
            raise WindowsSDKUnavailable('Unexpected Windows SDK path')
        with path.open('rb') as handle:
            if hashlib.file_digest(handle,'sha256').hexdigest()!=digest:
                raise WindowsSDKUnavailable('Unexpected Windows SDK build')


def _load(root):
    # Load only the verified extension and its bundled dependency. No venv
    # interpreter, .pth files, package startup code or user site on sys.path.
    _verify_files(root)
    spec=importlib.util.spec_from_file_location('wuji_sdk',root/EXTENSION)
    sdk=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(sdk)
    if sdk.__version__!=VERSION:
        raise WindowsSDKUnavailable('Unexpected Windows SDK version')
    for index in range(20):
        nid=index+1+index//4
        if sdk.WujiHand2.joint_index_to_nid(index)!=nid or sdk.WujiHand2.nid_to_joint_index(nid)!=index:
            raise WindowsSDKUnavailable('Unexpected Hand 2 joint mapping')
    sys.modules['wuji_sdk']=sdk
    return sdk


def _read(sdk,check_only):
    if check_only:return dict(version=VERSION,joints=20)
    from device_discovery import scan_only
    rows=scan_only(sdk.SdkManager.instance(),include_gloves=True)
    return dict(version=VERSION,devices=rows,observed_at=time.time())


def _glove_identity(sdk,address,serial,side,guard):
    """One exclusive, read-only handle. Never substitute cached serial metadata."""
    options=sdk.ConnectOptions(enable_bridge=False,auto_time_sync_interval_ms=None)
    manager=sdk.SdkManager.instance()
    guard()
    device=manager.connect(address=address,device_name='workbench_calibration_identity',options=options)
    try:
        if not isinstance(device,sdk.WujiGlove) or device.serial_number!=serial:
            raise ValueError('Unexpected glove identity')
        guard()
        if device.sn().get()!=serial:raise ValueError('Unexpected glove serial')
        guard()
        if device.handedness().get()!=side:raise ValueError('Unexpected glove side')
        guard()
        if device.sn().get()!=serial:raise ValueError('Glove changed during verification')
        guard()
    finally:
        if device.disconnect() is False:
            raise ValueError('Glove disconnect was not confirmed')


def glove_check_main(token,scratch):
    """Called only by the guided worker, in the same private Windows job."""
    from cli_coordination import reservation,identity,root_folder
    from windows_process_job import current_in_named_job
    from native_calibration import _attach_pipes
    from official_visualization import _viewer_selector
    from windows_ethernet import TOPOLOGY
    _attach_pipes(output_only=True)
    folder=root_folder()
    if not re.fullmatch('[0-9a-f]{32}',token):return 1
    name='Local\\HandWorkbench-OfficialCalibration-'+token
    if not current_in_named_job(name):return 1
    marker=reservation(folder)
    serial=marker.get('serial')
    side=marker.get('side')
    route=marker.get('calibration_route')
    if (marker.get('kind')!='calibration' or marker.get('interface')!='guided'
            or marker.get('backend')!='windows_native' or marker.get('job_name')!=name
            or marker.get('cli_version')!=VERSION or marker.get('token')!=token
            or not marker.get('start') or not isinstance(serial,str) or not serial.startswith('WG1')
            or not isinstance(route,dict) or side not in ('left','right') or route.get('side')!=side):
        return 1
    selector=_viewer_selector(serial,VERSION,route)
    if selector[0]!='--address':return 1
    revision=TOPOLOGY.read(refresh=True)
    links=TOPOLOGY.links()
    def guard():
        if (not links or reservation(folder)!=marker or identity(marker['pid'])!=marker['start']
                or TOPOLOGY.read(refresh=True)!=revision or TOPOLOGY.links()!=links
                or _viewer_selector(serial,VERSION,route)!=selector):
            raise ValueError('Glove verification owner or Ethernet link changed')
    guard()
    root=_root()
    _isolate(scratch)
    # Only a failure *before* touching the device permits the CLI fallback.
    try:
        with os.add_dll_directory(str((root/UNWIND).parent)):sdk=_load(root)
    except (OSError,ImportError,WindowsSDKUnavailable):
        print(json.dumps(dict(unavailable=token)),flush=True)
        return 0
    guard()
    _glove_identity(sdk,selector[1],serial,side,guard)
    print(json.dumps(dict(token=token,serial=serial,side=side,address=selector[1])),flush=True)
    return 0


def _isolate(scratch):
    for key in ('HOME','APPDATA','USERPROFILE','LOCALAPPDATA','WUJI_STUDIO_DATA','WUJI_OFFICIAL_CLI_DATA'):
        os.environ[key]=scratch
    for key in ('WUJI_MANAGED_RUNTIME','WSL_DISTRO_NAME'):
        os.environ.pop(key,None)
    os.environ.update(WUJI_TELEMETRY_DISABLE='1',WUJI_NO_UPDATE_CHECK='1')


def _owns(folder,token):
    from cli_coordination import reservation,identity
    if not re.fullmatch('[0-9a-f]{32}',token):return False
    marker=reservation(folder)
    parent=os.getppid()
    return bool(marker.get('kind')=='scan' and marker.get('token')==token and
                marker.get('pid')==parent and marker.get('start') and identity(parent)==marker['start'])


def worker_main(token=None,scratch=None):
    from cli_coordination import root_folder
    from native_calibration import _attach_pipes
    from contextlib import nullcontext
    folder=root_folder()
    if token is not None and not _owns(folder,token):return 2
    _attach_pipes(output_only=True)
    root=_root()
    # The parent owns scan scratch so killing a cancelled worker cannot leak it.
    with (nullcontext(scratch) if token else tempfile.TemporaryDirectory(prefix='wb-sdk-')) as scratch:
        _isolate(scratch)
        with os.add_dll_directory(str((root/UNWIND).parent)):
            sdk=_load(root)
            if token is not None and not _owns(folder,token):return 2
            result=_read(sdk,token is None)
    print(json.dumps(result,allow_nan=False),flush=True)
    return 0


def scan(cancelled,token):
    from official_device_discovery import _cancellable_read,DiscoveryDeferred
    if cancelled():raise DiscoveryDeferred('Discovery was cancelled')
    if not available():raise WindowsSDKUnavailable('Optional Windows SDK missing')
    try:
        with tempfile.TemporaryDirectory(prefix='wb-sdk-',ignore_cleanup_errors=True) as scratch:
            reply=_cancellable_read([sys.executable,'--windows-sdk-scan',token,scratch],cancelled)
    except OSError as error:
        raise WindowsSDKUnavailable('Windows SDK worker unavailable') from error
    if cancelled():raise DiscoveryDeferred('Discovery was cancelled')
    if reply.returncode==2:raise DiscoveryDeferred('Windows discovery owner changed')
    if reply.returncode:
        raise WindowsSDKUnavailable('Windows SDK worker failed')
    if not reply.stdout or len(reply.stdout)>262144:raise ValueError('Invalid Windows SDK response size')
    result=json.loads(reply.stdout)
    if not isinstance(result,dict) or result.get('version')!=VERSION:
        raise ValueError('Unexpected Windows SDK response')
    return result
