"""No network, vendor package, user data or physical device in these checks."""
import json
import sys
import time
import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock,patch
from contextlib import ExitStack
import official_device_discovery as discovery
import windows_sdk_discovery as host
import test_unified_device_discovery_0279 as shared


def report(*devices):
    return dict(devices=list(devices),observed_at=time.time())


class WindowsDiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.ctx=ExitStack()
        self.addCleanup(self.ctx.close)
        stub=self.ctx.enter_context
        self.config=shared.CONFIG.copy()
        self.runtime=dict(ready=True,busy=False)
        stub(patch('bridge_config.load_config',side_effect=lambda:self.config.copy()))
        stub(patch('managed_runtime.status',return_value=self.runtime))
        stub(patch.object(discovery,'use_native',return_value=True))
        self.cli=stub(patch('calibration_cli.cli_json',return_value=dict(devices=[])))
        self.available=stub(patch.object(host,'available',return_value=True))
        self.host=stub(patch.object(host,'scan',side_effect=lambda cancelled,token:report(shared.HAND2)))
        self.controller=stub(patch.object(discovery,'sdk_devices',side_effect=lambda *a,**kw:report()))
        self.c,_=shared.UnifiedDiscoveryTests.root(self)
        self.v=self.c.official_viz
        self.v.before_discovery=None

    def refresh(self,manual=False):
        token=self.v._begin_scan()
        self.v._collect_scan(token,True,True,manual)
        return self.v.snapshot()

    def test_automatic_refresh_manual_rescan_and_controller_only_devices(self):
        for _ in range(3):
            state=self.refresh()
            self.assertEqual(state.get('sdk_backend'),'windows',state.get('sdk_error'))
            self.assertEqual(state['sdk_devices'],[shared.HAND2])
        self.controller.assert_not_called()
        self.assertEqual(self.cli.call_count,3)
        self.controller.side_effect=lambda *a,**kw:report(shared.GLOVE)
        self.assertEqual(self.refresh(True)['sdk_backend'],'controller')
        combined=self.refresh()
        self.assertEqual(combined['sdk_devices'],[shared.GLOVE])
        self.assertEqual(combined['host_devices'],[shared.HAND2])
        self.assertEqual({row['sn'] for row in self.c.device_inventory()['devices']},
                         {shared.GLOVE['serial'],shared.HAND2['serial']})
        self.assertEqual(self.host.call_count,5)
        self.controller.side_effect=lambda *a,**kw:report()
        self.assertEqual(self.refresh()['sdk_devices'],[])
        self.assertEqual(self.refresh()['sdk_backend'],'windows')
        self.v._controller_due=time.monotonic()-1
        self.assertEqual(self.refresh()['sdk_backend'],'controller')
        self.assertEqual(self.refresh()['sdk_backend'],'windows')
        self.c.factory.assert_not_called()

    def test_missing_or_failed_worker_reuses_controller_without_duplicate_reads(self):
        self.available.return_value=False
        self.assertEqual(self.refresh()['sdk_backend'],'controller')
        self.host.assert_not_called()
        self.available.return_value=True
        self.host.side_effect=host.WindowsSDKUnavailable('synthetic')
        self.assertEqual(self.refresh()['sdk_backend'],'controller')
        self.assertEqual(self.controller.call_count,2)
        self.host.side_effect=lambda cancelled,token:report()
        self.assertEqual(self.refresh()['sdk_backend'],'windows')

    def test_failed_worker_cannot_fall_back_into_changed_scope(self):
        def fail(cancelled,token):
            self.config['mode']='ssh'
            raise host.WindowsSDKUnavailable('failed')
        self.host.side_effect=fail
        self.assertEqual(self.refresh()['sdk_devices'],[])
        self.controller.assert_not_called()

    def test_late_worker_cannot_refresh_after_cancel(self):
        def late(cancelled,token):
            self.v.scan_cancel.set()
            return report(shared.HAND2)
        self.host.side_effect=late
        self.assertEqual(self.refresh()['sdk_devices'],[])
        self.controller.assert_not_called()

    def test_unconfirmed_worker_retains_exact_owner(self):
        owner=Mock()
        self.host.side_effect=discovery.DiscoveryCleanupUnconfirmed('busy',owned=owner)
        result=self.refresh()
        self.assertTrue(result['scan_cleanup_required'])
        self.assertIs(self.v.scan_job,owner)
        self.controller.assert_not_called()
        owner.close.return_value=True
        self.v._stop_scan(expected_scan=self.v.scan_token)
        self.assertFalse(self.v.snapshot()['busy'])

    def test_invalid_identity_and_old_read_are_not_retried_or_published(self):
        for response in (report(shared.HAND2,shared.HAND2),dict(devices=[shared.HAND2],observed_at=time.time()-31)):
            self.v._controller_due=None
            self.host.side_effect=None
            self.host.return_value=response
            state=self.refresh()
            self.assertTrue(state['sdk_error'])
            self.assertEqual(state['sdk_devices'],[])
            self.controller.assert_not_called()

    def test_busy_environment_never_opens_worker(self):
        self.runtime['busy']=True
        with self.assertRaises(ValueError):self.refresh()
        self.host.assert_not_called()
        self.controller.assert_not_called()


class WorkerTests(unittest.TestCase):
    def test_only_current_parent_and_exact_marker_can_enter(self):
        token='f'*32
        row=dict(kind='scan',pid=42,token=token,start='100')
        with patch('cli_coordination.reservation',return_value=row),patch('cli_coordination.identity',return_value='100'), \
                patch.object(host.os,'getppid',return_value=42):
            self.assertTrue(host._owns(None,token))
            self.assertFalse(host._owns(None,'e'*32))
            for key,value in (('kind','viz'),('pid',43),('start','101')):
                with patch.dict(row,{key:value}):self.assertFalse(host._owns(None,token))

    def test_offline_check_does_not_start_manager_and_scan_is_advertisement_only(self):
        sdk=Mock()
        self.assertEqual(host._read(sdk,True)['joints'],20)
        sdk.SdkManager.instance.assert_not_called()
        with patch('device_discovery.scan_only',return_value=[]) as scan:
            self.assertEqual(host._read(sdk,False)['devices'],[])
            scan.assert_called_once_with(sdk.SdkManager.instance.return_value,include_gloves=True)
            sdk.SdkManager.instance.return_value.connect.assert_not_called()

    def test_worker_protocol_close_error_cancellation_and_success(self):
        with patch.object(host,'available',return_value=True),patch.object(discovery,'_cancellable_read') as call:
            token='a'*32
            with self.assertRaises(discovery.DiscoveryDeferred):host.scan(lambda:True,token)
            call.assert_not_called()
            call.return_value=NS(returncode=3)
            with self.assertRaises(host.WindowsSDKUnavailable):host.scan(lambda:False,token)
            call.return_value=NS(returncode=2)
            with self.assertRaises(discovery.DiscoveryDeferred):host.scan(lambda:False,token)
            call.return_value=NS(returncode=0,stdout='{}')
            with self.assertRaises(ValueError):host.scan(lambda:False,token)
            reply=dict(report(shared.HAND2),version=host.VERSION)
            call.return_value.stdout=json.dumps(reply)
            self.assertEqual(host.scan(lambda:False,token),reply)
            self.assertEqual(call.call_args.args[0][:3],[sys.executable,'--windows-sdk-scan',token])
            self.assertFalse(host.Path(call.call_args.args[0][3]).exists())
            with self.assertRaises(discovery.DiscoveryDeferred):host.scan(Mock(side_effect=[False,True]),token)
            call.side_effect=discovery.DiscoveryCleanupUnconfirmed('busy')
            with self.assertRaises(discovery.DiscoveryCleanupUnconfirmed):host.scan(lambda:False,token)

    def test_companion_marker_prevents_server_startup(self):
        import desktop
        with patch.object(sys,'argv',['workbench','--serve']),patch.object(desktop,'initialize') as init, \
                patch.object(desktop,'official_session_active',return_value=True):
            self.assertEqual(desktop.main(),2)
            init.assert_not_called()
