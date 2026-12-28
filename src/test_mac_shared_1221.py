"""Desktop event wiring and read-only glove diagnostics. No physical devices."""
import json
import sys
import unittest
from types import SimpleNamespace as Row
from unittest.mock import Mock, patch
import macos_desktop
from glove_bridge import GloveBridge


class MacDesktopTests(unittest.TestCase):
    def test_mac_live_monitor_is_read_only_reused_and_rejects_late_callbacks(self):
        from test_teleoperation_terminal_0298 import glove_state
        class Closed:
            def __iadd__(self, callback):self.notify=callback;return self
        host=macos_desktop.MacDesktop()
        host.origin='http://127.0.0.1:8181'
        host.server=Row(controller=Row(glove=Row(snapshot=Mock(return_value=glove_state()))))
        create=Mock(side_effect=lambda *args,**kw:Row(api=kw['js_api'],show=Mock(),restore=Mock(),events=Row(closed=Closed())))
        with patch.dict(sys.modules,{'webview':Row(create_window=create)}):
            self.assertTrue(host.open_teleoperation_terminal()['ok'])
            original=host.monitor
            self.assertIn('WG-SYNTHETIC',original.api.read()['line'])
            host.open_teleoperation_terminal()
            self.assertEqual(create.call_count,1)
            original.events.closed.notify()
            host.open_teleoperation_terminal()
            original.events.closed.notify()
            self.assertIsNot(host.monitor,original)
            self.assertIsNone(original.api.read())
            self.assertTrue(host.monitor.api.read()['line'])
            host.closing=True
            self.assertIsNone(host.monitor.api.read())
            self.assertFalse(host.open_teleoperation_terminal()['ok'])

    def test_registered_viewer_is_frame_only_and_loses_permission_when_stopped(self):
        from macos_desktop import allows_navigation
        origin='http://127.0.0.1:8751'
        url='http://127.0.0.1:8900/?url=rerun%2Bhttp%3A%2F%2F127.0.0.1%3A8901%2Fproxy'
        live=dict(active=True,phase='running',viewer_url=url)
        viz=Row(lock=__import__('threading').Lock(),state=live)
        server=Row(controller=Row(official_viz=viz),server_port=8751)
        self.assertTrue(allows_navigation(server,origin,origin+'/#home',False))
        self.assertTrue(allows_navigation(server,origin,url,True))
        self.assertFalse(allows_navigation(server,origin,url,False))
        self.assertFalse(allows_navigation(server,origin,url.replace('8900','8000'),True))
        self.assertFalse(allows_navigation(server,origin,url.replace('8901','8001'),True))
        self.assertFalse(allows_navigation(server,origin,'https://example.com/',True))
        self.assertFalse(allows_navigation(server,origin,'http://127.0.0.1:99999/',True))
        live['active']=False
        self.assertFalse(allows_navigation(server,origin,url,True))

    def test_mac_adapter_reading_is_exact_and_rechecked_before_setup(self):
        import macos_network as network
        def read(cmd):
            if 'networksetup' in cmd[0]:return 'Hardware Port: USB Ethernet\nDevice: en7\nEthernet Address: 01:02:03:04:05:06\n'
            if 'route' in cmd[0]:return 'interface: en0'
            return 'status: active'
        with patch.object(network.sys,'platform','darwin'),patch.object(network,'read',side_effect=read),\
                patch('socket.if_nametoindex',return_value=7),patch.object(network.subprocess,'run') as start:
            row=network.snapshot(target='glove_right')
            self.assertEqual(row['target'],'192.168.1.101:50001')
            self.assertTrue(row['can_configure'])
            self.assertIn('glove_left',row['network_targets'])
            for index,expected in [(6,row['target']),(7,'192.168.1.110:7447')]:
                with self.assertRaises(ValueError):
                    network.configure('en7',target='glove_right',expected_index=index,
                                      expected_setup_kind='address',expected_target=expected)
            start.assert_not_called()

    def test_app_uses_shared_start_page_load_checks_and_owned_windows(self):
        class Event:
            def __init__(self):self.calls=[]
            def __iadd__(self, fn):self.calls.append(fn);return self
            def is_set(self):return True
        events=Row(**{key:Event() for key in ('before_load','loaded','closing','closed','resized')})
        window=Row(events=events,evaluate_js=Mock(return_value=True))
        cocoa=Row(BrowserView=Row(BrowserDelegate=object))
        web=Row(platforms=Row(cocoa=cocoa),create_window=Mock(return_value=window),settings={})
        host=macos_desktop.MacDesktop()
        host.start_service=Mock()
        host.origin='http://127.0.0.1:8782'
        host.server=Row(shutdown=Mock(),server_close=Mock())
        def launch(**opts):
            self.assertEqual(opts['gui'],'cocoa')
            self.assertEqual(web.create_window.call_args.args[1],host.origin+'/?desktop=1')
            self.assertIsNotNone(host.task_windows)
            self.assertFalse(host.info()['ready'])
            for event in (events.before_load,events.loaded):
                self.assertEqual(len(event.calls),1)
                event.calls[0]()
            self.assertTrue(host.info()['ready'])
            self.assertEqual(host.info()['platform'],'macos')
            events.before_load.calls[0]()
            self.assertFalse(host.info()['ready'])
            window.evaluate_js.return_value=False
            with self.assertLogs(level='ERROR'):events.loaded.calls[0]()
            self.assertTrue(host.info()['ui_failed'])
            events.closed.calls[0]()
        web.start=launch
        with patch.dict(sys.modules,{'webview':web,'webview.platforms':web.platforms}):
            host.run()
        self.assertTrue(host.task_windows.closed)
        host.server.server_close.assert_called_once()


def reading(seq=1,sn='WG-DEMO'):
    def component(i,kind,temp,warning):
        value=Row(name='temperature' if i else 'mcu_temperature', valid=True, statistic='now',unit='degC',value=temp)
        return Row(id=i,kind=kind,state='online',values=[value],codes=[Row(active=warning,code=6 if i else 7)])
    return Row(serial_number=sn,header=Row(seq=seq),components=[
        component(0,'device',41.2,False),component(31,'imu',61.,True),component(33,'imu',30.,False)])


class GloveHealthTests(unittest.TestCase):
    def setUp(self):
        from glove_health import GloveHealth
        self.device=Mock()
        self.sub=self.device.diagnostics.return_value.subscribe.return_value
        self.health=GloveHealth(self.device,'WG-DEMO')

    def feed(self,*frames):
        self.sub.recv.side_effect=[*frames,None]

    def test_alerts_use_active_codes_and_valid_fresh_measurements(self):
        f=reading()
        self.feed(f)
        row=self.health.snapshot(10.)
        self.assertEqual(row['mcu_c'],41.2)
        self.assertEqual(row['imu_c'],{'31':61.,'33':30.})
        self.assertEqual(row['alerts'],[31])
        self.feed(reading(1),reading(3,'OTHER'))
        self.assertIsNone(self.health.snapshot(13.5))
        f=reading(2)
        f.components[1].codes[0].active=False
        f.components[2].values[0].value=float('nan')
        f.components[0].values[0].unit='V'
        self.feed(f)
        row=self.health.snapshot(15.)
        self.assertEqual(row['imu_c'],{'31':61.})
        self.assertIsNone(row['mcu_c'])
        self.assertEqual(row['alerts'],[])
        json.dumps(row,allow_nan=False)

    def test_subscription_optional_bounded_and_released_on_explicit_retry(self):
        from glove_health import GloveHealth
        self.assertIsNone(GloveHealth(object(),'WG-DEMO').snapshot(0))
        self.sub.recv.side_effect=OSError()
        self.assertIsNone(self.health.snapshot(0))
        self.sub.close.side_effect=[False,None]
        self.assertFalse(self.health.close())
        self.assertTrue(self.health.close())
        self.assertTrue(self.health.close())
        self.assertEqual(self.sub.close.call_count,2)

    def test_bridge_adds_transport_age_and_drops_replaced_identity(self):
        self.feed(reading())
        health=self.health.snapshot(10)
        bridge=GloveBridge(None)
        bridge.state.update(connection='receiving',glove_serial='WG-DEMO',health=health)
        bridge.last_update=20.
        with patch.object(GloveBridge,'busy',new=property(lambda _:True)),patch('glove_bridge.time.monotonic',return_value=21.) as now:
            self.assertEqual(bridge.snapshot()['health']['age_ms'],1000)
            now.return_value=24.
            self.assertIsNone(bridge.snapshot()['health'])
            now.return_value=21.
            bridge.state['glove_serial']='NEW'
            self.assertIsNone(bridge.snapshot()['health'])

    def test_worker_retains_ownership_if_diagnostics_cannot_close(self):
        import test_glove_cleanup_confirmation as fixture
        failed=fixture.WorkerCleanupTests()
        with patch('glove_health.GloveHealth.close',side_effect=[False,True]) as close:
            receipt,calls,_=failed.run_worker()
        self.assertFalse(receipt['subscription_closed'])
        self.assertTrue(receipt['retryable'])
        self.assertNotIn('ownership',calls)
        self.assertEqual(close.call_count,2)
        self.assertTrue(failed.last_recovery['subscription_closed'])
