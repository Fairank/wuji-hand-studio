"""Cross-platform local desktop/browser entry. Never auto-connects hardware."""
import argparse,json,os,shutil,socket,subprocess,sys,time,webbrowser
from pathlib import Path
from urllib.request import urlopen
from runtime_paths import DATA,RESOURCE,PORT,EDITION,initialize

URL=f'http://127.0.0.1:{PORT}/'

def ready(port=None):
    try:
        with urlopen(f'http://127.0.0.1:{port or PORT}/api/installation',timeout=1) as r:s=json.load(r)
        return s.get('edition',{}).get('name')==EDITION['name'] and s.get('version')==EDITION['version']
    except Exception:return False


def choose_port():
    """Keep explicit ports; a double-click coexists with an older workbench."""
    global PORT,URL
    if os.environ.get('WUJI_STUDIO_PORT'):return PORT
    saved=DATA/'desktop-port.json';candidates=list(range(8781,8801))
    try:
        last=json.loads(saved.read_text())['port']
        if type(last) is int and 8781<=last<=8800:candidates.remove(last);candidates.insert(0,last)
    except (OSError,ValueError,KeyError,TypeError):pass
    for candidate in candidates:
        if ready(candidate):break
        try:
            with socket.socket() as probe:
                if sys.platform=='win32':probe.setsockopt(socket.SOL_SOCKET,socket.SO_EXCLUSIVEADDRUSE,1)
                probe.bind(('127.0.0.1',candidate))
            break
        except OSError:continue
    else:raise RuntimeError('No free local port; set WUJI_STUDIO_PORT explicitly')
    PORT=candidate;URL=f'http://127.0.0.1:{PORT}/'
    import runtime_paths
    runtime_paths.PORT=PORT;os.environ['WUJI_STUDIO_PORT']=str(PORT)
    saved.write_text(json.dumps(dict(port=PORT)),encoding='utf-8')
    return PORT

def open_app(viewer=False):
    url=URL+('viewer' if viewer else '#library')
    candidates=[]
    if sys.platform=='win32':
        if viewer:return False
        cmd=[sys.executable] if getattr(sys,'frozen',False) else [sys.executable,str(RESOURCE/'desktop.py')]
        subprocess.Popen(cmd,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        return True
    elif sys.platform=='darwin':
        candidates=[Path('/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'),Path('/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge')]
    else:
        candidates=[Path(p) for n in ('chromium','chromium-browser','google-chrome','microsoft-edge') if (p:=shutil.which(n))]
    for browser in candidates:
        if browser.is_file():
            subprocess.Popen([str(browser),'--app='+url,'--new-window','--user-data-dir='+str(DATA/'browser'),'--window-size='+('760,640' if viewer else '1280,820'),'--no-first-run'],creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            return True
    return bool(webbrowser.open(url))

def self_check():
    from pose_view import load_left_model
    from gesture_library import catalog
    from bridge_config import validate,DEFAULT
    import numpy as np
    from device_profiles import PROFILES,load_native_model
    for profile_id in PROFILES:
        m=load_native_model(profile_id);assert m.nu==20
    validate(DEFAULT)
    assert len(catalog()['actions'])>=40
    data=dict(ok=True,edition=EDITION['name'],version=EDITION['version'],joints=m.nu,profiles=list(PROFILES),actions=len(catalog()['actions']),hardware_connected=False)
    # Always exercise TLS initialization in the packaged executable offline.
    # A missing runtime policy must fail the build before it reaches users.
    import ssl
    try:
        context=ssl.create_default_context()
        assert context.check_hostname is True and context.verify_mode==ssl.CERT_REQUIRED
        data['tls']=dict(ok=True,check_hostname=context.check_hostname,verify_mode=int(context.verify_mode))
    except Exception as error:
        data['tls']=dict(ok=False,type=type(error).__name__,error=str(error));data['ok']=False
    if '--release-check' in sys.argv:
        # Explicit packaging diagnostic: the same fixed public metadata readers
        # as the updater, without preparing, installing or opening a device.
        import traceback
        from cli_release_store import CLIReleaseStore
        from sdk_release import _read_official,parse_catalog
        readers={'cli':lambda:CLIReleaseStore(DATA/'official-cli/versions',socket_timeout=20).fetch_release()['tag_name'],
                 'sdk':lambda:parse_catalog(_read_official())['version']}
        results={}
        for name,read in readers.items():
            try:results[name]=dict(ok=True,version=read())
            except Exception as error:results[name]=dict(ok=False,type=type(error).__name__,error=str(error),traceback=traceback.format_exc())
        data['release_checks']=results;data['ok']=data['ok'] and all(row['ok'] for row in results.values())
    if '--render-check' in sys.argv:
        import mujoco as mj
        d=mj.MjData(m);mj.mj_forward(m,d)
        with mj.Renderer(m,height=160,width=160) as r:
            r.update_scene(d);pic=r.render();assert pic.shape==(160,160,3) and np.isfinite(pic).all()
        data['render']=True
    encoded=json.dumps(data)
    if '--self-check-output' in sys.argv:
        destination=Path(sys.argv[sys.argv.index('--self-check-output')+1])
        destination.write_text(encoded,encoding='utf-8')
    if sys.stdout is not None:print(encoded)
    return 0 if data['ok'] else 1

def official_session_active():
    """The companion acquires this marker *before* checking for HandWorkbench.exe."""
    if sys.platform!='win32':return False
    import ctypes
    from ctypes import wintypes as w
    kernel=ctypes.WinDLL('kernel32',use_last_error=True)
    kernel.OpenMutexW.argtypes=[w.DWORD,w.BOOL,w.LPCWSTR]
    kernel.OpenMutexW.restype=w.HANDLE
    kernel.CloseHandle.argtypes=[w.HANDLE]
    marker=kernel.OpenMutexW(0x00100000,False,r'Global\WujiOfficialViewer_HandWorkbench_v1')
    if not marker:return ctypes.get_last_error()!=2  # Only ERROR_FILE_NOT_FOUND is idle.
    kernel.CloseHandle(marker)
    return True


def main():
    if sys.argv[1:2]==['--windows-sdk-glove-check']:
        from windows_sdk_discovery import glove_check_main
        try:code=glove_check_main(*sys.argv[2:])
        except Exception:code=1
        os._exit(code)
    if sys.argv[1:2]==['--windows-sdk-scan'] or sys.argv[1:]==['--windows-sdk-check']:
        from windows_sdk_discovery import worker_main
        if sys.argv[1]=='--windows-sdk-scan' and (len(sys.argv)!=4 or official_session_active()):
            return 2
        try:code=worker_main(*sys.argv[2:])
        except Exception:code=1
        os._exit(code)
    if '--native-viz-worker' in sys.argv:
        from official_visualization import native_worker_main
        try:code=native_worker_main(sys.argv[sys.argv.index('--native-viz-worker')+1:])
        except Exception:code=1
        os._exit(code)
    if '--jsonl-software-check' in sys.argv:
        from native_calibration import terminal_software_check
        try:code=terminal_software_check(sys.argv[sys.argv.index('--jsonl-software-check')+1],guided=True)
        except Exception:code=1
        os._exit(code)
    if '--terminal-software-check' in sys.argv:
        from native_calibration import terminal_software_check
        try:code=terminal_software_check(sys.argv[sys.argv.index('--terminal-software-check')+1])
        except Exception:code=1
        os._exit(code)
    if '--native-calibration-worker' in sys.argv:
        from native_calibration import worker_main
        try:code=worker_main(sys.argv[sys.argv.index('--native-calibration-worker')+1:])
        except Exception:code=1
        # The PTY adapter has daemon readers blocked on inherited pipes. It is
        # an internal child, so avoid interpreter shutdown acquiring their locks.
        os._exit(code)
    if '--recognizer-input' in sys.argv:
        parser=argparse.ArgumentParser();parser.add_argument('--recognizer-input',required=True);parser.add_argument('--recognizer-output',required=True)
        args=parser.parse_args()
        from model_pack import run_file
        run_file(args.recognizer_input,args.recognizer_output);return
    if '--self-check' in sys.argv:raise SystemExit(self_check())
    if official_session_active():
        if '--serve' not in sys.argv:
            import ctypes
            ctypes.windll.user32.MessageBoxW(None,
                '请先在 WUJI 官方工具中结束查找或可视化，再打开工作台。\n'
                'Finish discovery or visualization in WUJI first, then reopen Workbench.',
                '灵巧手工作台 · Hand Workbench',0x30)
        return 2
    initialize()
    if '--serve' in sys.argv:
        from console_server import main as serve
        serve();return
    if sys.platform=='win32':
        from native_desktop import main as native_main
        return native_main()
    if sys.platform=='darwin':
        from macos_desktop import main as mac_main
        return mac_main()
    choose_port()
    if not ready():
        cmd=[sys.executable,'--serve'] if getattr(sys,'frozen',False) else [sys.executable,'-u',str(RESOURCE/'desktop.py'),'--serve']
        with (DATA/'console.log').open('ab') as log:
            child=subprocess.Popen(cmd,stdin=subprocess.DEVNULL,stdout=log,stderr=log,cwd=DATA,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0),start_new_session=sys.platform!='win32')
        for _ in range(150):
            if ready():break
            if child.poll() is not None:raise RuntimeError('Startup failed or port occupied; see '+str(DATA/'console.log'))
            time.sleep(.1)
        else:raise RuntimeError('Startup timeout; see '+str(DATA/'console.log'))
    open_app(viewer='--viewer' in sys.argv)

if __name__=='__main__':
    import multiprocessing
    multiprocessing.freeze_support()
    raise SystemExit(main())
