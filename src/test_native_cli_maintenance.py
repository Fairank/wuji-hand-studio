"""Native update lifecycle using fake releases, exact leases and temp pointers."""
import copy
import json
import threading
from pathlib import Path
import tempfile
from unittest.mock import Mock,patch
import unittest

from cli_coordination import atomic,reservation
from cli_release_store import ReleaseStoreError
from native_cli_update import pointer,selection
from official_cli import OfficialCLI
from native_cli_maintenance import preference

OLD='2026.10.12';NEW='2026.10.26'

def component(version,char):
    return dict(version=version,binary_sha256=char*64,archive_sha256=char*64,archive_size=123,
        binary='/synthetic/'+version+'/wuji.exe',validated=True)

class MaintenanceTests(unittest.TestCase):
    def setUp(self):
        temporary=tempfile.TemporaryDirectory();self.addCleanup(temporary.cleanup)
        self.root=Path(temporary.name);self.folder=self.root/'cli';self.native=self.root/'native';self.native.mkdir()
        self.old=component(OLD,'a');self.new=component(NEW,'b');self.config=dict(mode='wsl',cli='wuji')
        self.store=Mock(folder=self.native);self.store.fetch_release.return_value={'tag_name':'v'+NEW}
        self.store.prepare.return_value=self.new;self.idle=Mock()
        self.owner=OfficialCLI(self.folder,self.idle,native_store=self.store)
        def current(**kwargs):
            value=(selection(self.native).get('current') or {}).get('version',OLD)
            return copy.deepcopy(self.old if value==OLD else self.new)
        for item in (patch('bridge_config.load_config',side_effect=lambda:copy.deepcopy(self.config)),
                     patch('official_device_discovery.use_native',return_value=True),
                     patch('native_cli.current_info',side_effect=current),patch('native_cli.prepare',side_effect=current),
                     patch('native_cli_maintenance.version_info',side_effect=lambda value,**kwargs:copy.deepcopy(self.old if value==OLD else self.new)),
                     patch('managed_runtime.image_manifest',return_value={}),patch('official_cli.logging.getLogger')):
            item.start();self.addCleanup(item.stop)
        self.addCleanup(self.owner.cancel_and_wait)

    def enable(self):atomic(self.folder/'update-preferences.json',{'native_auto_update':True})
    def saved(self):return selection(self.native)

    def test_manual_update_activates_exact_prepared_identity_and_retains_rollback(self):
        self.owner._work(False)
        self.assertEqual(self.saved()['current'],pointer(self.new));self.assertEqual(self.saved()['previous'],pointer(self.old))
        self.assertEqual(self.idle.call_count,2);self.assertEqual(reservation(self.folder),{})
        value=self.owner.snapshot();self.assertEqual(value['current']['version'],NEW)
        self.assertEqual(value['update']['update_method'],'managed_native');self.assertFalse(value['update']['auto_update'])
        self.assertEqual(value['update']['phase'],'ready')

    def test_final_idle_recheck_cannot_commit_after_cancellation_or_owner_change(self):
        for boundary in ('disable','cancel','config','hold','replace'):
            with self.subTest(boundary=boundary):
                self.enable()
                self.owner.closed.clear()
                self.config['cli']='wuji'
                atomic(self.native/'selection.json',dict(current=pointer(self.old)))
                self.idle.reset_mock()
                def change():
                    if self.idle.call_count!=2:return
                    if boundary=='disable':self.owner.set_auto_update(False)
                    if boundary=='cancel':self.owner.closed.set()
                    if boundary=='config':self.config['cli']='/other'
                    if boundary=='hold':atomic(self.native/'selection.json',dict(current=pointer(self.old),hold_version=NEW))
                    if boundary=='replace':
                        atomic(self.folder/'session.json',dict(reservation(self.folder),created=-1))
                self.idle.side_effect=change
                self.owner._work(True,True)
                self.assertEqual(self.saved()['current'],pointer(self.old))
                if boundary=='replace':
                    self.assertEqual(reservation(self.folder)['created'],-1)
                    self.assertTrue(self.owner.state['recovery_required'])
                else:self.assertEqual(reservation(self.folder),{})

    def test_disable_cancels_only_automatic_transfer_and_waits_for_original_lease(self):
        self.enable()
        entered=threading.Event();finished=threading.Event()
        def transfer(*a,**kw):
            entered.set()
            finished.wait(3)
            if self.store.cancel_event.is_set():raise ReleaseStoreError('Official CLI preparation cancelled')
            return self.new
        self.store.cancel_event=self.owner.closed
        self.store.prepare.side_effect=transfer
        self.owner.start(automatic=True)
        try:
            self.assertTrue(entered.wait(2))
            self.owner.set_auto_update(False)
            self.assertTrue(self.store.cancel_event.is_set())
            self.assertFalse(self.owner.closed.is_set())
            self.assertEqual(reservation(self.folder)['kind'],'switch')
        finally:
            finished.set()
            self.owner.thread.join(3)
        self.assertFalse(self.owner.thread.is_alive())
        self.assertEqual(self.owner.state['phase'],'checked')
        self.assertIsNone(self.owner.state['progress'])
        self.assertIsNone(self.owner.state['error'])
        self.assertEqual(reservation(self.folder),{})
        self.assertEqual(self.saved(),{})
        self.assertIs(self.store.cancel_event,self.owner.closed)
        self.owner._work(False)
        self.assertEqual(self.saved()['current']['version'],NEW)

    def test_late_release_after_another_activation_does_not_create_duplicate_rollback(self):
        other=dict(current=pointer(self.new),previous=pointer(self.old))
        def changed():
            atomic(self.native/'selection.json',other)
            return dict(tag_name='v'+NEW)
        self.store.fetch_release.side_effect=changed
        self.owner._work(False)
        self.assertEqual(self.saved(),other)
        self.store.prepare.assert_not_called()

    def test_rollback_binds_requested_pair_and_keeps_offline_restore(self):
        self.owner._work(False)
        self.owner._set(phase='requires_workbench',latest_version='2026.12.7',upstream_version='2026.12.7')
        args=dict(expected_current=NEW,expected_previous=OLD)
        result=self.owner.rollback(**args)
        self.assertIsNone(result['update']['latest_version'])
        self.assertEqual(result['previous']['version'],NEW)
        with self.assertRaises(ValueError):self.owner.rollback(**args)
        self.assertEqual(self.saved()['current']['version'],OLD)
        self.owner.rollback(expected_current=OLD,expected_previous=NEW)
        self.assertEqual(self.saved()['current']['version'],NEW)

    def test_rollback_does_not_overwrite_intervening_selection(self):
        self.owner._work(False)
        replacement=dict(self.saved(),updated_at=100)
        self.idle.side_effect=lambda:atomic(self.native/'selection.json',replacement)
        with self.assertRaises(ValueError):self.owner.rollback()
        self.assertEqual(self.saved(),replacement)
        self.assertEqual(reservation(self.folder),{})

    def test_downgraded_workbench_keeps_unsupported_previous_only_on_disk(self):
        self.new['version']='2026.11.24'
        for native in (True,False):
            with self.subTest(native=native),patch('official_device_discovery.use_native',return_value=native):
                path=(self.native if native else self.folder)/'selection.json'
                atomic(path,dict(current=pointer(self.old),previous=pointer(self.new)))
                before=path.read_bytes()
                with patch('official_cli.LATEST_COMPATIBLE_CLI','2026.11.23'):
                    status=self.owner.snapshot()
                    with self.subTest(action='status'):
                        self.assertIsNone(status['previous'])
                        self.assertEqual(status['versions'],[status['current']])
                        self.assertEqual(status['current']['version'],OLD)
                    for args in (dict(expected_current=OLD,expected_previous=self.new['version']),{}):
                        with self.subTest(args=args),self.assertRaises(ValueError):self.owner.rollback(**args)
                    self.assertEqual(path.read_bytes(),before)
                    self.assertEqual(reservation(self.folder),{})
                with patch('official_cli.LATEST_COMPATIBLE_CLI',self.new['version']):
                    self.assertEqual(self.owner.snapshot()['previous'],pointer(self.new))
                    self.assertEqual(self.owner.rollback()['current']['version'],self.new['version'])
                with patch('official_cli.LATEST_COMPATIBLE_CLI','2026.11.23'):
                    self.assertEqual(self.owner.snapshot()['current']['version'],self.new['version'])
                    restored=self.owner.rollback()
                    self.assertEqual(restored['current']['version'],OLD)
                    self.assertIsNone(restored['previous'])
        self.store.fetch_release.assert_not_called()

    def test_wsl_bundled_previous_with_single_digit_month_remains_available(self):
        bundled=dict(version='2026.9.30',source='bundled',mode='wsl',binary='/usr/local/bin/wuji',validated=False)
        with patch('official_device_discovery.use_native',return_value=False):
            atomic(self.folder/'selection.json',dict(current=self.old,previous=bundled))
            self.assertEqual(self.owner.snapshot()['previous'],bundled)
            self.assertEqual(self.owner.rollback()['current'],bundled)

    def test_check_and_default_automatic_check_never_install(self):
        for args in ((True,False),(True,True),(False,True)):
            with self.subTest(args=args):
                self.owner._work(*args);self.store.prepare.assert_not_called()
                self.assertEqual(self.saved(),{});self.assertTrue(self.owner.state['available'])

    def test_enabled_startup_check_can_update_when_idle(self):
        self.enable();self.owner._work(True,automatic=True)
        self.assertEqual(self.saved()['current']['version'],NEW)

    def test_newer_upstream_offers_only_verified_compatible_native_release(self):
        future='2026.12.7'
        self.store.fetch_release.side_effect=lambda version=None:dict(tag_name='v'+(version or future))
        with patch('official_cli.LATEST_COMPATIBLE_CLI',NEW):
            self.owner._work(True,True)
            update=self.owner.snapshot()['update']
            self.assertEqual(update['latest_version'],NEW)
            self.assertEqual(update['upstream_version'],future)
            self.assertTrue(update['available'])
            self.store.prepare.assert_not_called()
            self.enable()
            self.owner._work(True,True)
            self.store.prepare.assert_called_once_with(NEW,release=dict(tag_name='v'+NEW),strict=True)
            self.assertEqual(self.saved()['current']['version'],NEW)
            self.owner._work(True,False)
            self.assertFalse(self.owner.state['newer_cli_available'])
            self.assertEqual(self.owner.state['phase'],'requires_workbench')

    def test_unverified_newer_release_waits_without_changing_cli(self):
        future='2026.11.24'
        self.store.fetch_release.return_value={'tag_name':'v'+future}
        self.enable()
        for check_only,automatic in ((True,False),(False,True),(False,False)):
            with self.subTest(check_only=check_only,automatic=automatic):
                self.owner._work(check_only,automatic)
                update=self.owner.snapshot()['update']
                self.assertEqual(update['latest_version'],future)
                self.assertEqual(update['phase'],'requires_workbench')
                self.assertFalse(update['newer_cli_available'])
                self.assertFalse(update['available'])
                self.assertEqual(self.saved(),{})
                self.assertEqual(reservation(self.folder),{})
        self.store.prepare.assert_not_called()
        self.idle.assert_not_called()

    def test_busy_workspace_waits_without_download_or_pointer_change(self):
        def busy():self.owner.closed.set();raise ValueError('One workspace is still in use')
        self.idle.side_effect=busy;self.owner._work(False)
        self.store.prepare.assert_not_called();self.assertEqual(self.saved(),{});self.assertEqual(reservation(self.folder),{})

    def test_idle_recheck_failure_cannot_activate_a_prepared_candidate(self):
        self.idle.side_effect=[None,ValueError('Another workspace opened')];self.owner._work(False)
        self.store.prepare.assert_called_once();self.assertEqual(self.saved(),{})
        self.assertEqual(self.owner.state['phase'],'error');self.assertEqual(reservation(self.folder),{})

    def test_turn_off_during_automatic_download_leaves_old_current_and_manual_can_use_cache(self):
        self.enable()
        def downloaded(*args,**kwargs):
            atomic(self.folder/'update-preferences.json',{'native_auto_update':False});return self.new
        self.store.prepare.side_effect=downloaded;self.owner._work(False,automatic=True)
        self.assertEqual(self.saved(),{});self.assertEqual(self.owner.state['phase'],'checked')
        self.assertEqual(reservation(self.folder),{});self.owner._work(True)
        self.assertEqual(self.saved(),{});self.assertTrue(self.owner.state['available'])
        self.owner._work(False)
        self.assertEqual(self.saved()['current']['version'],NEW)

    def test_manual_download_is_not_cancelled_by_turning_off_automatic_updates(self):
        self.enable()
        def downloaded(*args,**kwargs):
            atomic(self.folder/'update-preferences.json',{'native_auto_update':False});return self.new
        self.store.prepare.side_effect=downloaded;self.owner._work(False)
        self.assertEqual(self.saved()['current']['version'],NEW)

    def test_controller_change_during_download_never_activates(self):
        def downloaded(*args,**kwargs):self.config['cli']='/custom/wuji';return self.new
        self.store.prepare.side_effect=downloaded;self.owner._work(False)
        self.assertEqual(self.saved(),{});self.assertEqual(self.owner.state['phase'],'error')
        self.assertEqual(reservation(self.folder),{})

    def test_failed_download_preserves_prior_then_retry_succeeds(self):
        atomic(self.native/'selection.json',{'current':pointer(self.old)})
        before=(self.native/'selection.json').read_bytes();self.store.prepare.side_effect=OSError('interrupted')
        self.owner._work(False);self.assertEqual((self.native/'selection.json').read_bytes(),before)
        self.assertEqual(reservation(self.folder),{});self.assertEqual(self.owner.state['phase'],'error')
        self.store.prepare.side_effect=None;self.owner._work(False)
        self.assertEqual(self.saved()['current']['version'],NEW)

    def test_cancelled_download_never_activates(self):
        def downloaded(*args,**kwargs):self.owner.closed.set();return self.new
        self.store.prepare.side_effect=downloaded;self.owner._work(False)
        self.assertEqual(self.saved(),{});self.assertEqual(reservation(self.folder),{})
        self.assertEqual(self.owner.state['phase'],'cancelled')

    def test_rollback_hold_blocks_auto_but_allows_explicit_update(self):
        self.owner._work(False);self.owner.rollback()
        self.assertEqual(self.saved()['current']['version'],OLD);self.assertEqual(self.saved()['previous']['version'],NEW)
        self.enable();self.store.prepare.reset_mock();self.owner._work(False,automatic=True)
        self.store.prepare.assert_not_called();self.assertEqual(self.saved()['current']['version'],OLD)
        self.owner._work(False);self.assertEqual(self.saved()['current']['version'],NEW)

    def test_opt_in_is_exact_boolean_persistent_and_queues_while_check_busy(self):
        self.assertFalse(preference(self.owner));self.owner.thread=Mock();self.owner.thread.is_alive.return_value=True
        with patch.object(self.owner,'start') as start:
            for bad in (1,'true',None):
                with self.assertRaises(ValueError):self.owner.set_auto_update(bad)
            self.owner.set_auto_update(True);start.assert_not_called()
            self.assertTrue(preference(self.owner));self.assertTrue(self.owner.state['auto_update_pending'])
            self.owner.set_auto_update(False);self.assertFalse(preference(self.owner));self.assertFalse(self.owner.state['auto_update_pending'])
        self.owner.thread=None

    def test_auto_enable_when_idle_starts_immediately(self):
        with patch.object(self.owner,'start') as start:
            self.owner.set_auto_update(True);start.assert_called_once_with(check_only=False,automatic=True)

    def test_private_task_frame_cannot_change_component_or_auto_preference(self):
        from task_view import execute
        for name in ('official_cli_auto_update','official_cli_update','official_cli_rollback'):
            with self.subTest(name=name),self.assertRaisesRegex(ValueError,'main window'):
                execute(Mock(),'x','y',{'name':name,'enabled':True})

    def test_console_auto_update_contract_rejects_unexpected_fields_and_non_boolean(self):
        from console_server import Controller
        controller=Controller.__new__(Controller);controller.official_cli=Mock()
        controller.official_cli.set_auto_update.return_value={'okay':True}
        for command in ({'name':'official_cli_auto_update'}, {'name':'official_cli_auto_update','enabled':1},
                        {'name':'official_cli_auto_update','enabled':True,'silent':True}):
            with self.assertRaises(ValueError):controller._workflow_action(command)
        controller.official_cli.set_auto_update.assert_not_called()
        controller._workflow_action({'name':'official_cli_auto_update','enabled':True})
        controller.official_cli.set_auto_update.assert_called_once_with(True)

if __name__=='__main__':unittest.main()
