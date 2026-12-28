"""Windows desktop host. Embedded WebView2, owned local service, no browser fallback."""
import ctypes
import base64
import json
import logging
import os
from pathlib import Path
import socket
import sys
import tempfile
import threading
import time
from urllib.parse import urlsplit
from runtime_paths import DATA, RESOURCE, EDITION
from desktop_lifecycle import needs_confirmation, close_sessions, close_block_reason
from teleoperation_terminal import Terminal

class LocalServiceError(RuntimeError):
    """The desktop could not reserve a loopback listener."""


class Instance:
    def __init__(self,name,title):
        from ctypes import wintypes
        self.kernel=ctypes.WinDLL('kernel32',use_last_error=True)
        self.kernel.CreateMutexW.argtypes=[ctypes.c_void_p,wintypes.BOOL,wintypes.LPCWSTR]
        self.kernel.CreateMutexW.restype=wintypes.HANDLE
        self.kernel.CloseHandle.argtypes=[wintypes.HANDLE]
        self.handle=self.kernel.CreateMutexW(None,False,'Local\\'+name)
        if not self.handle:raise ctypes.WinError(ctypes.get_last_error())
        self.acquired=ctypes.get_last_error()!=183
        if not self.acquired:
            user=ctypes.WinDLL('user32',use_last_error=True)
            user.FindWindowW.argtypes=[wintypes.LPCWSTR,wintypes.LPCWSTR];user.FindWindowW.restype=wintypes.HWND
            user.ShowWindow.argtypes=[wintypes.HWND,ctypes.c_int];user.SetForegroundWindow.argtypes=[wintypes.HWND]
            hwnd=user.FindWindowW(None,title)
            if not hwnd:hwnd=user.FindWindowW(None,'Hand Workbench')
            if hwnd:user.ShowWindow(hwnd,9);user.SetForegroundWindow(hwnd)
    def close(self):
        if self.handle:self.kernel.CloseHandle(self.handle);self.handle=None

def same_origin(url,origin):
    p=urlsplit(url);expected=urlsplit(origin)
    return (p.scheme,p.hostname,p.port)==(expected.scheme,expected.hostname,expected.port)

_MAIN_WINDOW_READY = """(() => {
    const styles = [...document.querySelectorAll('link[rel~="stylesheet"]')];
    return document.readyState === 'complete' && !!document.body.dataset.page &&
        typeof window.WujiWorkspace?.showPage === 'function' &&
        typeof window.WujiConnection?.state === 'function' &&
        typeof window.WujiDesktop?.setMenu === 'function' &&
        typeof window.WujiSettings?.setCheck === 'function' &&
        typeof window.WujiWorkbenchUpdate?.refresh === 'function' &&
        typeof window.WujiOfficialTools?.refresh === 'function' &&
        typeof window.WujiSDKMaintenance?.refresh === 'function' &&
        !!document.getElementById('global-motion-stop') &&
        !!document.getElementById('check-all-updates') &&
        styles.length > 0 && styles.every(link => link.sheet && link.sheet.cssRules.length > 0);
})()"""


class NativeDesktop:
    def __init__(self):
        self.server=None;self.window=None;self.viewer=None;self.allow_close=False;self.closing=False
        self.language='zh';self.session_lock=threading.Lock();self.origin='';self.bounds={}
        self.bounds_lock=threading.Lock()
        self._ui_lock=threading.Lock()
        self._navigation=0
        self._ui_verified=None
        self.title='灵巧手工作台 · Hand Workbench'
        self.data_dir=DATA;self.edition=EDITION;self.inspect_lock=threading.Lock()
        self.material=dict(mode='opaque',external_backdrop=False,refraction=False,desktop_capture=False)
        self.material_lifecycle=None
        self.task_windows=None
        self.teleoperation_terminal=Terminal()

    def start_service(self):
        from console_server import ConsoleHTTPServer,Handler,Controller
        from pose_view import PoseView
        # Keep the socket selected by Windows. Probing then reopening would
        # race other processes, especially when Hyper-V excludes a whole range.
        ports=[*range(8781,8801),0]
        explicit=os.environ.get('WUJI_STUDIO_PORT')
        try:
            saved=json.loads((DATA/'native-window.json').read_text(encoding='utf-8'))
            if not isinstance(saved,dict):raise ValueError('Window preferences must be an object')
            self.bounds=saved
            port=saved.get('port')
            if type(port) is int and 1024<=port<=65535:
                ports=[port]+[p for p in ports if p!=port]
        except (OSError,ValueError,TypeError):pass
        if explicit:ports=[int(explicit)]
        for port in ports:
            try:
                self.server=ConsoleHTTPServer(('127.0.0.1',port),Handler)
                break
            except OSError as error:
                if explicit or port==0:raise LocalServiceError('Cannot bind loopback port '+str(port)) from error
        port=self.server.server_port
        self.origin=f'http://127.0.0.1:{port}'
        # Handler origin validation uses the actual listening port.
        import console_server
        console_server.PORT=port
        console_server.ORIGIN=self.origin
        # Publish the successful bind even when no resize event occurs.
        from cli_coordination import atomic
        dimensions={k:v for k,v in self.bounds.items() if k in ('width','height') and type(v) is int}
        try:atomic(DATA/'native-window.json',dict(dimensions,port=port,pid=os.getpid()))
        except OSError:logging.exception('Could not persist the active service port')
        self.server.controller=Controller();self.server.pose=PoseView(self.server.controller)
        self.server.configure_official_cli()
        self.server.desktop=self
        self.server.updates.startup()
        self.service_thread=threading.Thread(target=self.server.serve_forever,name='Wuji local service',daemon=True)
        self.service_thread.start()

    def watch_main_window(self):
        """Validate the actual main document once per load, off the HTTP request path."""
        window=self.window
        def reset():
            with self._ui_lock:
                if window is self.window:
                    self._navigation+=1
                    self._ui_verified=None

        def loaded():
            with self._ui_lock:
                generation=self._navigation
            try:
                self.secure_window(window)
                verified=window.evaluate_js(_MAIN_WINDOW_READY) is True
                if not verified:logging.error('Main window loaded without required controls or styles')
            except Exception:
                logging.exception('Cannot verify the main window')
                verified=False
            with self._ui_lock:
                if window is self.window and generation==self._navigation:
                    self._ui_verified=verified
        window.events.before_load+=reset
        window.events.loaded+=loaded

    def info(self):
        from desktop_tools import OPERATIONS
        with self._ui_lock:
            loaded=bool(self.window and self.window.events.loaded.is_set())
            verified=self._ui_verified
        return dict(native=True,platform='windows',engine='WebView2',edition=EDITION['name'],version=EDITION['version'],
                    api_version=1,operations=OPERATIONS,data_dir=str(DATA),pid=os.getpid(),
                    material=self.material,ready=loaded and verified is True,ui_failed=loaded and verified is False)

    def install_runtime_components(self):
        from desktop_tools import idle
        if not idle(self.server.controller.snapshot(),self.server.controller.doctor.snapshot()):raise ValueError('Disconnect the hand before system setup')
        # Invoked only by the user's installation button. Windows owns the UAC
        # prompt. Do not reboot or touch existing distributions/default settings.
        shell=ctypes.WinDLL('shell32',use_last_error=True)
        shell.ShellExecuteW.argtypes=[ctypes.c_void_p,ctypes.c_wchar_p,ctypes.c_wchar_p,ctypes.c_wchar_p,ctypes.c_wchar_p,ctypes.c_int]
        shell.ShellExecuteW.restype=ctypes.c_void_p
        code=shell.ShellExecuteW(None,'runas',str(Path(os.environ['SystemRoot'])/'System32/wsl.exe'),'--install --no-distribution --web-download',None,0)
        if not code or int(code)<=32:raise RuntimeError('System component setup was cancelled or unavailable')
        return dict(requested=True,restart_may_be_required=True,no_automatic_restart=True)

    def network_status(self,address='',target='hand'):
        from device_network import snapshot,GLOVE_ENDPOINTS
        selected=self.server.controller.snapshot()['device_profile']
        if target=='hand' and selected['generation']!='hand2':
            result=dict(code='usb_device',can_configure=False)
        else:
            result=snapshot(address,selected['side'],target=target)
        return {**result,'network_targets':['hand',*GLOVE_ENDPOINTS]}

    def configure_device_network(self,adapter_id,address='',target='hand',expected_index=None,
                                 expected_setup_kind=None,expected_target=None):
        from device_network import configure,target_address
        from device_termination import unconfirmed
        from connection_switch import unsettled
        state=self.server.controller.snapshot()
        if (state['connection'] not in ('disconnected','error') or state['hardware'].get('active') is not False
                or (state.get('maintenance') or {}).get('busy')
                or state.get('hardware_control_id') or unconfirmed(state) or unsettled(state) or self.server.controller.glove.busy
                or any(state.get('official_viz',{}).get(k) for k in ('active','busy','reserved','session_id'))
                or any(state.get('official_studio',{}).get(k) for k in ('active','busy','reserved'))
                or state.get('calibration',{}).get('running') or state.get('calibration',{}).get('cleanup_required')):
            raise ValueError('Disconnect the device before network setup / 先断开设备再配置网络')
        if target=='hand' and state['device_profile']['generation']!='hand2':raise ValueError('Hand 1 uses USB')
        side=state['device_profile']['side']
        options={} if target=='hand' else dict(target=target)
        if any(value is not None for value in (expected_index,expected_setup_kind,expected_target)):
            if (expected_index is None or expected_setup_kind is None
                    or expected_target!=target_address(address,side,target=target)):
                raise ValueError('设备网络目标已变化，请重新检查 / Network target changed. Check the adapter again.')
            options.update(expected_index=expected_index,expected_setup_kind=expected_setup_kind)
        def check_idle():
            controller=self.server.controller
            controller.official_cli.idle_check()
            latest=controller.snapshot()
            if ((latest.get('maintenance') or {}).get('busy') or latest['device_profile']!=state['device_profile']
                    or any(latest.get('official_studio',{}).get(k) for k in ('active','busy','reserved'))):
                raise ValueError('Device ownership changed; check the network again')
        return configure(adapter_id,address,side,check_idle=check_idle,**options)

    def set_window_material(self,enabled):
        if type(enabled) is not bool:raise ValueError('Expected boolean material preference')
        from System import Action
        from native_material import apply
        from native_material_lifecycle import MaterialLifecycle
        def publish(result):
            self.material=result
            # ExecuteScriptAsync is non-blocking on the UI thread. Only our
            # local document receives this fixed event; no desktop is read.
            core=self.window.native.webview.CoreWebView2
            if core is not None:
                try:core.ExecuteScriptAsync('window.dispatchEvent(new CustomEvent("native-material-change",{detail:'+json.dumps(result)+'}))')
                except Exception:logging.exception('Could not publish backdrop recovery to the local window')
        def update():
            if self.material_lifecycle is None:
                self.material_lifecycle=MaterialLifecycle(self.window.native,apply,publish)
            self.material=self.material_lifecycle.request(enabled)
        self.window.native.Invoke(Action(update))
        return dict(ok=True,**self.material)

    def inspect(self):
        if not self.window or not self.window.events.loaded.is_set():raise ValueError('Desktop window is still starting')
        return dict(ok=True,desktop=self.info(),ui=self.window.evaluate_js((RESOURCE/'web/desktop_inspect.js').read_text(encoding='utf-8')))

    def navigate(self,page):
        if page=='control-tools':self.window.evaluate_js('window.WujiOfficialTools.open()')
        elif page=='official-viz':self.window.evaluate_js('window.WujiConnectionHub.show("official")')
        elif page=='official-viz-device':self.window.evaluate_js('window.WujiConnectionHub.show("official");window.WujiOfficialViz.showDeviceMode()')
        else:self.window.evaluate_js('location.hash='+json.dumps('#'+page)+';window.WujiWorkspace.showPage()')
        return dict(ok=True,page=page)

    def appearance(self,key,value):
        self.window.evaluate_js('window.WujiDesktop.setAppearance('+json.dumps(key)+','+json.dumps(value)+')')
        return dict(ok=True)

    def menu(self,opened):
        self.window.evaluate_js('window.WujiDesktop.setMenu('+json.dumps(opened)+')')
        return dict(ok=True)

    def picker(self,kind):
        return self.window.evaluate_js('window.WujiWorkbench.picker('+json.dumps(kind)+')')

    def connection_panel(self,state):
        self.window.evaluate_js('window.WujiConnectionToolbar.'+('open' if state=='open' else 'close')+'()')
        return dict(ok=True)

    def reload_ui(self):
        self.window.evaluate_js('location.reload()')
        return dict(ok=True)

    def preview(self,action,speed):
        return self.window.evaluate_js('window.WujiWorkbench.preview('+json.dumps(action)+','+json.dumps(speed)+')')

    def capture(self):
        """Capture only this application's WebView, never the desktop."""
        if not self.info()['ready']:raise ValueError('Desktop window is still starting')
        from System import Action
        from System.IO import MemoryStream
        from Microsoft.Web.WebView2.Core import CoreWebView2CapturePreviewImageFormat
        with self.inspect_lock:
            stream=MemoryStream();tasks=[]
            try:
                def begin():
                    tasks.append(self.window.native.webview.CoreWebView2.CapturePreviewAsync(CoreWebView2CapturePreviewImageFormat.Png,stream))
                self.window.native.Invoke(Action(begin))
                if not tasks[0].Wait(10000):
                    # Keep the stream alive until WebView finishes its asynchronous write.
                    pending=stream
                    def finish():
                        try:tasks[0].Wait()
                        finally:pending.Dispose()
                    threading.Thread(target=finish,daemon=True).start()
                    stream=None
                    raise TimeoutError('Application capture timed out')
                return dict(ok=True,mime='image/png',scope='application_webview',image=base64.b64encode(bytes(stream.ToArray())).decode('ascii'))
            finally:
                if stream is not None:stream.Dispose()

    def open_viewer(self):
        import webview
        if self.viewer is not None:
            try:self.viewer.restore();self.viewer.show();return dict(ok=True)
            except Exception:self.viewer=None
        self.viewer=webview.create_window('MuJoCo · Hand Workbench',self.origin+'/viewer?desktop=1',
                  width=780,height=650,min_size=(480,360),background_color='#f5f5f7')
        viewer=self.viewer
        def cleared():self.viewer=None
        viewer.events.closed+=cleared
        viewer.events.loaded+=lambda:self.secure_window(viewer)
        return dict(ok=True)

    def open_task_window(self,task_id):
        if self.task_windows is None:raise ValueError('Desktop is still starting')
        return self.task_windows.open(task_id)

    def close_task_window(self,task_id):
        if self.task_windows is None:raise ValueError('Desktop is still starting')
        return self.task_windows.close(task_id)

    def task_window_state(self):
        return self.task_windows.snapshot() if self.task_windows else dict(ok=True,task_ids=[])

    def open_data_folder(self):
        os.startfile(str(DATA));return dict(ok=True)

    def open_teleoperation_terminal(self):
        if not self.server or self.closing or self.allow_close:
            return dict(ok=False)
        try:
            return self.teleoperation_terminal.open(self.origin)
        except OSError:
            logging.exception('Could not open the system teleoperation terminal')
            return dict(ok=False)

    def teleoperation_terminal_snapshot(self,key):
        return self.teleoperation_terminal.read(key,self.server.controller.glove.snapshot,self.language)

    def select_key_file(self):
        import webview
        paths=self.window.create_file_dialog(webview.FileDialog.OPEN,allow_multiple=False,file_types=('SSH key (*.*)',))
        return str(paths[0]) if paths else None

    def set_language(self,lang):
        if lang not in ('zh','en'):raise ValueError('Unsupported language')
        self.language=lang
        self.window.set_title('Hand Workbench' if lang=='en' else '灵巧手工作台 · Hand Workbench')
        return dict(ok=True)

    def import_model_dialog(self):
        import webview
        from model_pack import install
        paths=self.window.create_file_dialog(webview.FileDialog.OPEN,allow_multiple=False,file_types=('Model pack (*.zip)',))
        return install(paths[0]) if paths else dict(ok=False,cancelled=True)

    def request_close(self):
        self.window.destroy();return dict(ok=True)

    def stop_and_close(self,require_idle=False,*,deadline=None,clock=time.monotonic):
        if require_idle:
            from cli_coordination import gate
            from desktop_tools import update_discovery_priority,update_remaining
            if deadline is None:deadline=clock()+10.
            with update_discovery_priority(self.server.controller,deadline=deadline,clock=clock):
                update_remaining(deadline,clock)
                with gate():
                    update_remaining(deadline,clock)
                    return self._stop_and_close(require_idle=True,deadline=deadline,clock=clock)
        return self._stop_and_close()

    def _stop_and_close(self,require_idle=False,*,deadline=None,clock=time.monotonic):
        from desktop_tools import update_remaining
        if require_idle and deadline is None:deadline=clock()+10.
        def budget():return update_remaining(deadline,clock) if deadline is not None else None
        if not self.session_lock.acquire(blocking=False):return dict(ok=False,error='正在结束会话 / Closing session')
        owns_close=False
        try:
            from desktop_tools import idle
            budget()
            if require_idle:self.server.controller.official_cli.idle_check()
            budget()
            with self.server.controller.lock:
                if getattr(self.server.controller,'desktop_closing',False):
                    return dict(ok=False,error='会话正在结束 / Session is already closing')
                # Publish our intent before observing tasks. New catalog/device
                # work must not start between this preflight and child cleanup.
                self.server.controller.desktop_closing=True
                owns_close=True
                state=self.server.controller.snapshot()
                doctor=self.server.controller.doctor.snapshot()
                blocked=close_block_reason(state,doctor)
                if blocked:return dict(ok=False,error=blocked)
                if require_idle and not idle(state,doctor):
                    return dict(ok=False,error='Disconnect devices and finish active work first')
            remaining=budget()
            if hasattr(self.server,'_workbench_updates') and not self.server.updates.cancel_and_wait(**(
                    dict(timeout=remaining) if remaining is not None else {})):
                return dict(ok=False,error='软件更新下载正在结束，请稍后重试 / Application update download is closing; retry shortly')
            budget()
            if hasattr(self.server,'_fleet'):
                if require_idle and any(x.get('connection')!='disconnected' or x.get('hardware') is not False for x in self.server.fleet.snapshot()):
                    return dict(ok=False,error='先断开其他设备工作区 / Disconnect other device workspaces first')
                budget()
                fleet_result=self.server.fleet.close(**(dict(deadline=deadline,clock=clock) if deadline is not None else {}))
                if not fleet_result['ok']:return fleet_result
            budget()
            with self.server.controller.lock:
                if require_idle and not idle(self.server.controller.snapshot(),self.server.controller.doctor.snapshot()):
                    return dict(ok=False,error='Disconnect devices and finish active work first')
            budget()
            result=close_sessions(self.server.controller,**(dict(deadline=deadline,clock=clock) if deadline is not None else {}))
            if result['ok']:
                if deadline is not None and budget() <= .2:raise ValueError('Update close request timed out')
                self.allow_close=True
                def destroy():
                    try:budget()
                    except ValueError:
                        self.allow_close=False
                        with self.server.controller.lock:self.server.controller.desktop_closing=False
                        return
                    self.window.destroy()
                threading.Timer(.15,destroy).start()
            return result
        except ValueError as error:
            return dict(ok=False,error=str(error))
        except Exception:
            logging.exception('Desktop exit failed')
            return dict(ok=False,error='连接尚未结束，请检查工作台。 / Session has not closed; check the workbench.')
        finally:
            if owns_close and not self.allow_close:
                with self.server.controller.lock:self.server.controller.desktop_closing=False
            self.session_lock.release()

    def on_closing(self):
        if self.allow_close:return True
        if self.closing:return False
        self.closing=True
        def decide():
            try:
                state=self.server.controller.snapshot()
                busy=(state.get('parameter_sync',{}).get('busy') or self.server.controller.doctor.snapshot().get('running')
                      or state.get('calibrated_teleoperation',{}).get('busy'))
                if needs_confirmation(state) or busy or (hasattr(self.server,'_fleet') and self.server.fleet.children):
                    self.window.evaluate_js('window.WujiDesktop?.confirmClose()')
                else:self.stop_and_close()
            finally:self.closing=False
        threading.Thread(target=decide,daemon=True).start()
        return False

    def secure_window(self,window):
        """Keep the native bridge on the owned local origin; docs open externally."""
        from System import Action
        def bind():
            core=window.native.webview.CoreWebView2
            if getattr(window,'_wuji_navigation_guard',False):return
            def guard(sender,args):
                if not same_origin(str(args.Uri),self.origin):args.Cancel=True
            core.NavigationStarting+=guard
            window._wuji_navigation_guard=guard
            core.Settings.AreDefaultContextMenusEnabled=False
            core.Settings.AreDevToolsEnabled=False
            core.Settings.IsStatusBarEnabled=False
        window.native.Invoke(Action(bind))

    def save_bounds(self):
        # Resize callbacks run on separate threads. Read the current pair while
        # holding the write lock so a delayed callback cannot save an old pair.
        with self.bounds_lock:
            pending=None
            try:
                width,height=self.window.gui.get_size(self.window.uid)
                state=dict(width=max(960,min(2560,width)),height=max(680,min(1600,height)),port=self.server.server_port,pid=os.getpid())
                path=DATA/'native-window.json'
                with tempfile.NamedTemporaryFile(mode='w',encoding='utf-8',dir=path.parent,prefix=path.name+'.',suffix='.tmp',delete=False) as stream:
                    pending=Path(stream.name)
                    json.dump(state,stream)
                    stream.flush();os.fsync(stream.fileno())
                os.replace(pending,path)
            except Exception:logging.exception('Could not persist window size')
            finally:
                if pending is not None:
                    try:pending.unlink(missing_ok=True)
                    except OSError:logging.exception('Could not remove temporary window size')

    def run(self):
        import webview
        from native_task_windows import TaskWindows
        self.start_service()
        self.task_windows=TaskWindows(self,webview.create_window)
        width=self.bounds.get('width',1320);height=self.bounds.get('height',900)
        if type(width) is not int or type(height) is not int:width,height=1320,900
        width=max(960,min(width,2560));height=max(680,min(height,1600))
        # Native caption and resizing preserve Windows snapping and keyboard controls.
        self.window=webview.create_window(self.title,self.origin+'/?desktop=1',js_api=DesktopAPI(self),
            width=width,height=height,min_size=(960,680),background_color='#f5f5f7',text_select=True,zoomable=False)
        self.window.events.closing+=self.on_closing
        self.watch_main_window()
        self.window.events.resized+=self.save_bounds
        def closed():
            self.teleoperation_terminal.close()
            self.task_windows.shutdown()
            if self.viewer is not None:self.viewer.destroy()
            self.server.shutdown()
        self.window.events.closed+=closed
        webview.settings['ALLOW_DOWNLOADS']=True
        webview.settings['ALLOW_FILE_URLS']=False
        webview.settings['OPEN_EXTERNAL_LINKS_IN_BROWSER']=True
        try:
            webview.start(gui='edgechromium',private_mode=False,storage_path=str(DATA/'webview'),
                          icon=str(RESOURCE/'web/favicon.ico'))
        finally:
            self.teleoperation_terminal.close()
            self.server.shutdown();self.server.server_close()

class DesktopAPI:
    """Small explicit UI bridge. No arbitrary files, shell commands or motor API."""
    def __init__(self,host):self._host=host
    def info(self):return self._host.info()
    def open_viewer(self):return self._host.open_viewer()
    def open_teleoperation_terminal(self):
        return self._host.open_teleoperation_terminal() if sys.platform in ('win32','darwin') else dict(ok=False)
    def open_task_window(self,task_id):return self._host.open_task_window(task_id)
    def close_task_window(self,task_id):return self._host.close_task_window(task_id)
    def task_window_state(self):return self._host.task_window_state()
    def open_data_folder(self):return self._host.open_data_folder()
    def select_key_file(self):return self._host.select_key_file()
    def set_language(self,lang):return self._host.set_language(lang)
    def set_window_material(self,enabled):return self._host.set_window_material(enabled)
    def install_runtime_components(self):return self._host.install_runtime_components()
    def network_status(self,address='',target='hand'):
        if target=='hand':return self._host.network_status(address)
        return self._host.network_status(address,target)
    def configure_device_network(self,adapter_id,address='',target='hand',expected_index=None,
                                 expected_setup_kind=None,expected_target=None):
        if target=='hand' and expected_index is None and expected_setup_kind is None and expected_target is None:
            return self._host.configure_device_network(adapter_id,address)
        return self._host.configure_device_network(adapter_id,address,target,expected_index,expected_setup_kind,expected_target)
    def import_model_dialog(self):return self._host.import_model_dialog()
    def request_close(self):return self._host.request_close()
    def stop_and_close(self):return self._host.stop_and_close()

def main():
    app=NativeDesktop();name='HandWorkbench'
    instance=Instance(name,app.title)
    try:
        if not instance.acquired:return 0
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID('Fairank.'+name)
        logging.basicConfig(filename=str(DATA/'desktop.log'),encoding='utf-8',level=logging.INFO)
        app.run();return 0
    except Exception as error:
        logging.exception('Native desktop startup failed')
        reason=('无法启动本机服务，请检查端口占用或保留范围。 / Cannot bind a local service port.'
                if isinstance(error,LocalServiceError) else '桌面窗口启动失败。 / Desktop startup failed.')
        ctypes.windll.user32.MessageBoxW(None,reason+'\n'+str(DATA/'desktop.log'),app.title,0x10)
        return 1
    finally:instance.close()
