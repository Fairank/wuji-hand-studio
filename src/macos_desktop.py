"""Native Cocoa/WKWebView host for the same Hand Workbench, without browser fallback."""
import base64
import json
import logging
import os
import subprocess
import threading
from urllib.parse import urlsplit
from runtime_paths import DATA, RESOURCE
from native_desktop import NativeDesktop, DesktopAPI, same_origin


def allows_navigation(server, origin, url, child_frame):
    """The desktop bridge stays on the workbench. Viewers are subframes only."""
    if url == 'about:blank':
        return True
    try:
        p=urlsplit(url)
        if p.username is not None or p.password is not None or p.scheme!='http':
            return False
        if same_origin(url,origin):
            return True
        if not child_frame or p.hostname not in ('127.0.0.1','localhost') or not p.port:
            return False
        if p.hostname=='127.0.0.1':
            from official_viewer import registered_port
            if p.path=='/index.html' and p.port==registered_port(server.server_port):
                return True
            fleet=getattr(server,'_fleet',None)
            if fleet and any(row['port']==p.port and row['process'].poll() is None
                             for row in tuple(fleet.children.values())):
                return True
        if p.path not in ('','/'):
            return False
        from official_visualization import viewer_url
        viz=server.controller.official_viz
        # Reading the full snapshot here could start a network identity probe
        # on Cocoa's event loop. Only inspect the URL registered by the CLI.
        with viz.lock:
            row=viz.state
            if row.get('active') is not True or row.get('phase')!='running':
                return False
            return viewer_url(url,'light')==viewer_url(row.get('viewer_url'),'light')
    except (ValueError,TypeError,KeyError,RuntimeError,AttributeError):
        return False


class FeedbackAPI:
    """No bridge to device commands or user files in the monitor window."""
    def __init__(self,host):
        self._host=host

    def read(self):
        from teleoperation_terminal import sample
        host=self._host
        if host.closing or host.allow_close or host.monitor_api is not self:return None
        row=sample(host.server.controller.glove.snapshot(),host.language)
        return row if host.monitor_api is self and not host.closing and not host.allow_close else None


class MacDesktop(NativeDesktop):
    def __init__(self):
        super().__init__()
        self.mac_material = None
        self.monitor=self.monitor_api=None
        self.monitor_lock=threading.RLock()

    def open_teleoperation_terminal(self):
        import webview
        with self.monitor_lock:
            if not self.server or self.closing or self.allow_close:return dict(ok=False)
            if self.monitor:
                self.monitor.restore()
                self.monitor.show()
                return dict(ok=True)
            api=FeedbackAPI(self)
            window=webview.create_window('遥操作反馈 · Teleoperation',self.origin+'/mac-feedback',
                js_api=api,width=760,height=420,min_size=(400,220),background_color='#162031',text_select=True)
            self.monitor,self.monitor_api=window,api
            def cleared():
                with self.monitor_lock:
                    if self.monitor is window:self.monitor=self.monitor_api=None
            window.events.closed+=cleared
            return dict(ok=True)

    def info(self):
        result = super().info()
        result.update(platform='macos', engine='WKWebView', external_capture_supported=False)
        return result

    def set_window_material(self, enabled):
        if type(enabled) is not bool:
            raise ValueError('Expected boolean material preference')
        from macos_material import WindowMaterial
        if self.mac_material is None:
            self.mac_material = WindowMaterial(self.window.native)
        self.material = self.mac_material.apply('vibrancy' if enabled else 'solid')
        return self.material

    def install_runtime_components(self):
        from managed_runtime import start_install
        from desktop_tools import idle
        if not idle(self.server.controller.snapshot(), self.server.controller.doctor.snapshot()):
            raise ValueError('Disconnect devices before installing the controller')
        return start_install()

    def network_status(self, address='', target='hand'):
        from macos_network import snapshot
        selected = self.server.controller.snapshot()['device_profile']
        if target=='hand' and selected['generation'] != 'hand2':
            return dict(code='usb_device', can_configure=False)
        return snapshot(address, selected['side'],target=target)

    def configure_device_network(self, adapter_id, address='',target='hand',expected_index=None,
                                 expected_setup_kind=None,expected_target=None):
        from macos_network import configure
        from device_termination import unconfirmed
        from connection_switch import unsettled
        state = self.server.controller.snapshot()
        if (state['connection'] not in ('disconnected', 'error') or state['hardware'].get('active') is not False
                or state.get('hardware_control_id') or unconfirmed(state) or unsettled(state) or self.server.controller.glove.busy
                or any(state.get('official_viz',{}).get(k) for k in ('active','busy','reserved','session_id'))
                or any(state.get('official_studio',{}).get(k) for k in ('active','busy','reserved'))
                or state.get('calibration',{}).get('running') or state.get('calibration',{}).get('cleanup_required')):
            raise ValueError('Disconnect devices before changing the network')
        if target=='hand' and state['device_profile']['generation'] != 'hand2':
            raise ValueError('Hand 1 uses USB')
        def check_idle():
            self.server.controller.official_cli.idle_check()
            latest=self.server.controller.snapshot()
            if latest['device_profile']!=state['device_profile'] or (latest.get('maintenance') or {}).get('busy'):
                raise ValueError('Device ownership changed; check the adapter again')
        return configure(adapter_id,address,state['device_profile']['side'],target=target,
                         expected_index=expected_index,expected_setup_kind=expected_setup_kind,
                         expected_target=expected_target,check_idle=check_idle)

    def open_data_folder(self):
        result=subprocess.run(['/usr/bin/open',str(DATA)],stdin=subprocess.DEVNULL,capture_output=True,
            text=True,encoding='utf-8',errors='replace',timeout=10)
        if result.returncode:
            detail=(result.stderr or result.stdout or '').strip()[-500:]
            raise ValueError('资料文件夹未能打开 / Data folder could not be opened (exit '+str(result.returncode)+')'+(': '+detail if detail else ''))
        return dict(ok=True)

    def secure_window(self, window):
        # The Cocoa delegate is installed BEFORE the first navigation in run().
        return None

    def capture(self):
        """WKWebView snapshot only, not WindowServer or other applications."""
        if not self.info()['ready']:
            raise ValueError('Desktop is still starting')
        from PyObjCTools import AppHelper
        from webview.platforms.cocoa import BrowserView
        import AppKit
        import WebKit
        done, result = threading.Event(), {}
        def captured(image, error):
            try:
                if error or image is None:
                    raise RuntimeError(str(error or 'Empty WKWebView snapshot'))
                rep = AppKit.NSBitmapImageRep.imageRepWithData_(image.TIFFRepresentation())
                data = rep.representationUsingType_properties_(AppKit.NSBitmapImageFileTypePNG, {})
                result.update(ok=True, mime='image/png', scope='application_webview',
                              image=base64.b64encode(bytes(data)).decode('ascii'))
            except Exception as e:
                result.update(ok=False, error=str(e))
            finally:
                done.set()
        def begin():
            try:
                view = BrowserView.instances[self.window.uid].webview
                view.takeSnapshotWithConfiguration_completionHandler_(WebKit.WKSnapshotConfiguration.new(), captured)
            except Exception as e:
                result.update(ok=False, error=str(e)); done.set()
        with self.inspect_lock:
            AppHelper.callAfter(begin)
            if not done.wait(10):
                raise TimeoutError('Own-window capture timed out')
            return result

    def run(self):
        import webview
        from webview.platforms import cocoa
        import webbrowser
        from native_task_windows import TaskWindows
        self.start_service()
        self.task_windows=TaskWindows(self,webview.create_window)
        origin = self.origin
        host=self
        class WorkbenchBrowserDelegate(cocoa.BrowserView.BrowserDelegate):
            def webView_decidePolicyForNavigationAction_decisionHandler_(self, view, action, handler):
                url = str(action.request().URL().absoluteString())
                frame=action.targetFrame()
                embedded=frame is not None and not frame.isMainFrame()
                if (action.shouldPerformDownload() and
                        (url.startswith('blob:'+origin+'/') or url.startswith('blob:null/'))):
                    # Let WebKit download a locally generated report, never navigate to it.
                    handler(2)
                elif allows_navigation(host.server, origin, url, embedded):
                    cocoa.super(WorkbenchBrowserDelegate,self).webView_decidePolicyForNavigationAction_decisionHandler_(view,action,handler)
                elif frame is None and action.navigationType()==0 and urlsplit(url).scheme=='https':
                    handler(0)
                    webbrowser.open(url)
                else:
                    handler(0)
            def webView_createWebViewWithConfiguration_forNavigationAction_windowFeatures_(self, view, config, action, features):
                url = str(action.request().URL().absoluteString())
                if urlsplit(url).scheme == 'https':
                    webbrowser.open(url)
                return None
        cocoa.BrowserView.BrowserDelegate = WorkbenchBrowserDelegate
        width = self.bounds.get('width', 1320)
        height = self.bounds.get('height', 900)
        if type(width) is not int or type(height) is not int:
            width, height = 1320, 900
        self.window = webview.create_window(self.title, origin + '/?desktop=1',
            js_api=DesktopAPI(self), width=max(960, min(width, 2560)), height=max(680, min(height, 1600)),
            min_size=(960, 680), background_color='#f5f5f7', transparent=True, text_select=True,
            zoomable=False)
        self.window.events.closing += self.on_closing
        self.watch_main_window()
        self.window.events.resized += self.save_bounds
        def closed():
            self.task_windows.shutdown()
            self.teleoperation_terminal.close()
            with self.monitor_lock:
                monitor=self.monitor
                self.monitor=self.monitor_api=None
            if monitor:monitor.destroy()
            if self.viewer is not None:
                self.viewer.destroy()
        self.window.events.closed += closed
        webview.settings['ALLOW_DOWNLOADS'] = True
        webview.settings['ALLOW_FILE_URLS'] = False
        webview.settings['OPEN_EXTERNAL_LINKS_IN_BROWSER'] = True
        try:
            webview.start(gui='cocoa', private_mode=False, storage_path=str(DATA / 'webview-macos'))
        finally:
            self.teleoperation_terminal.close()
            if hasattr(self.server,'_fleet'):
                result=self.server.fleet.close()
                if not result['ok']:logging.error('Device workspace close unconfirmed: %s',result['error'])
            self.server.shutdown()
            self.server.server_close()


def main():
    import fcntl
    DATA.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(filename=str(DATA / 'desktop.log'), encoding='utf-8', level=logging.INFO)
    # The OS app bundle opens one instance; this also covers a source launch.
    with (DATA / 'desktop-macos.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return 0
        try:
            MacDesktop().run()
            return 0
        except Exception:
            logging.exception('Mac desktop startup failed')
            raise
