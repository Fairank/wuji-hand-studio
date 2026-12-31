"""The Windows route observer runs only for fresh, passive inventory results."""
from contextlib import ExitStack
from unittest import TestCase
from unittest.mock import Mock, patch
import subprocess
import time

import cli_coordination
import device_network
from device_inventory import build_inventory
import official_device_discovery as discovery
import test_unified_device_discovery_0279 as shared
from windows_ethernet import TopologyRevision


GLOVE = dict(sn='WG1KA00000000001', device_type='wuji_glove', handedness='right',
             address='udp://192.168.2.101:50001', transport='udp', status='unroutable')


class ObservedScanTests(TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        stub = stack.enter_context
        self.config = shared.CONFIG.copy()
        self.rows = (('dock', 18, 1, ('192.168.1.51/24',)),)
        self.topology = TopologyRevision(lambda: self.rows)
        stub(patch('windows_ethernet.TOPOLOGY', self.topology))
        stub(patch('bridge_config.load_config', side_effect=lambda: self.config.copy()))
        stub(patch('managed_runtime.status', return_value=dict(ready=True, busy=False)))
        stub(patch.object(discovery, 'use_native', return_value=True))
        self.native = stub(patch('official_visualization.native_network', return_value=True))
        self.cli = stub(patch('calibration_cli.cli_json', return_value=dict(devices=[GLOVE.copy()])))
        self.lease = stub(patch('studio_component.lease_state', return_value=dict(reserved=False)))
        self.before = stub(patch('device_network.recover_dock_routes', return_value=None))
        self.after = stub(patch('device_network.recover_observed_routes', create=True, return_value=None))
        self.c, _ = shared.UnifiedDiscoveryTests.root(self)
        self.view = self.c.official_viz
        self.view.host_supplement_scan = None
        self.sdk = self.view.supplement_scan = Mock(return_value=None)

    def scan(self, manual=False):
        token = self.view._begin_scan()
        self.view._collect_scan(token, True, True, manual)
        self.c.factory.assert_not_called()
        return self.view.snapshot()

    def test_cli_only_observations_precede_publication_and_sdk(self):
        self.before.return_value = '旧提示 / Earlier notice'
        seen = []
        def observed(folder, token, revision, cancelled, check, rows, *, retry, link_scope):
            check()
            seen.append((rows.copy(), self.view.snapshot()['devices'], retry, link_scope,
                         self.sdk.call_count, self.view.scan_token == token, cancelled()))
            rows.clear()
            return '新提示 / New notice'
        self.after.side_effect = observed
        state = self.scan(manual=True)
        self.assertEqual(seen, [([GLOVE], [], True, (('dock', 18, 1),), 0, True, False)])
        self.assertEqual(state['devices'], [GLOVE])
        self.assertIn('Earlier notice', state['network_notice'])
        self.assertIn('New notice', state['network_notice'])
        self.sdk.assert_called_once()
        self.assertFalse(cli_coordination.reservation(self.view.folder))

    def test_own_address_change_retires_all_results_and_next_scan_recovers(self):
        def change(folder, token, revision, cancelled, check, rows, **options):
            check()
            self.rows = (('dock', 18, 1, ('192.168.1.51/24', '192.168.2.51/24')),)
            self.topology.read(refresh=True)
            self.assertFalse(cancelled())
        self.after.side_effect = change
        state = self.scan()
        self.assertIsNone(state['scan_completed_at'])
        self.assertEqual(state['devices'], [])
        self.assertFalse(state['busy'])
        self.sdk.assert_not_called()
        self.after.side_effect = None
        self.assertEqual(self.scan()['devices'], [GLOVE])
        self.assertFalse(self.after.call_args.kwargs['retry'])

    def test_only_windows_inventory_successes_are_eligible(self):
        self.view.discover_inline()
        token = self.view._begin_scan()
        self.view._collect_scan(token, True)
        self.native.return_value = False
        self.scan()
        self.native.return_value = True
        self.cli.side_effect = ValueError('failed scan')
        self.assertIn('failed scan', self.scan()['error'])
        self.cli.side_effect = None
        for rows in ([], [GLOVE.copy(), None]):
            self.cli.return_value = dict(devices=rows)
            self.scan()
        self.after.assert_not_called()

    def test_route_only_change_retires_cached_glove_and_forces_an_immediate_refresh(self):
        first = self.scan()
        self.sdk.reset_mock()
        previous = dict(devices=[GLOVE.copy()], devices_at=time.time()-1)
        self.assertTrue(build_inventory(first, glove=previous)['devices'])
        def switched(*args, **kwargs):
            # A host route changes without any interface or local IP change.
            raise discovery.DiscoveryNetworkChanged('Route changed')
        self.after.side_effect = switched
        changed = self.scan()
        self.assertIsNone(changed['scan_completed_at'])
        self.assertEqual(changed['network_revision'], first['network_revision'])
        self.assertGreater(changed['network_changed_at'], previous['devices_at'])
        self.assertIsNone(changed['error'])
        self.assertEqual(build_inventory(changed, glove=previous)['devices'], [])
        self.assertFalse(cli_coordination.reservation(self.view.folder))
        self.sdk.assert_not_called()
        self.after.side_effect = None
        self.assertEqual(self.scan()['devices'], [GLOVE])

    def test_late_cli_answer_cannot_trigger_repair(self):
        def replaced(*args, **kwargs):
            self.rows = (('new', 18, 1, ('192.168.1.51/24',)),)
            return dict(devices=[GLOVE])
        self.cli.side_effect = replaced
        self.assertEqual(self.scan()['devices'], [])
        self.after.assert_not_called()
        self.sdk.assert_not_called()

    def test_link_or_config_change_and_explicit_cancel_before_commit(self):
        for reason in ('guid', 'config', 'stop'):
            def interrupt(folder, token, revision, cancelled, check, rows, **kwargs):
                if reason == 'guid':
                    self.rows = (('new', 18, 1, ('192.168.1.51/24',)),)
                    self.topology.read(refresh=True)
                elif reason == 'config':
                    self.config['cli'] = 'replacement'
                else:
                    self.view.scan_cancel.set()
                check()
                raise AssertionError('stale setup proceeded')
            self.after.side_effect = interrupt
            state = self.scan()
            self.assertEqual(state['devices'], [], reason)
            if reason == 'guid':
                self.assertIsNone(state['scan_completed_at'])
            self.assertIsNone(state['error'], reason)
            self.assertFalse(state['busy'])
            self.config.update(shared.CONFIG)
        self.assertEqual(self.after.call_count, 3)
        self.sdk.assert_not_called()

    def test_failed_refresh_cannot_repeat_an_earlier_network_notice(self):
        self.after.return_value = '断开 / Lost link'
        self.assertTrue(self.scan()['network_notice'])
        self.cli.side_effect = ValueError('failed read')
        failed = self.scan()
        self.assertEqual(failed['devices'], [])
        self.assertIsNone(failed['network_notice'])
        self.assertIn('failed read', failed['error'])

    def test_adapter_timeout_before_or_after_discovery_keeps_fresh_cli_rows(self):
        def timeout(command, **kwargs):
            raise subprocess.TimeoutExpired(command, kwargs['timeout'])
        def read(*args, **kwargs):
            with patch.object(subprocess, 'run', side_effect=timeout):
                device_network.read_windows()
        for hook in (self.before, self.after):
            with self.subTest(hook=hook):
                hook.side_effect = read
                state = self.scan()
                hook.side_effect = None
                self.assertIsNone(state['error'])
                self.assertEqual(state['devices'], [GLOVE])
                self.assertIn('Could not verify the dedicated device routes', state['network_notice'])
                self.assertNotIn('Get-NetIPAddress', state['network_notice'])
                self.assertFalse(cli_coordination.reservation(self.view.folder))
                self.assertIsNone(self.scan(manual=True)['network_notice'])

    def test_replaced_viewer_cannot_finish_the_prior_discovery(self):
        def replace(folder, token, revision, cancelled, check, rows, **kwargs):
            self.c.official_viz = Mock()
            self.assertTrue(cancelled())
        self.after.side_effect = replace
        try:
            state = self.scan()
        finally:
            self.c.official_viz = self.view
        self.assertEqual(state['devices'], [])
        self.sdk.assert_not_called()

    def test_busy_owner_skips_writes_and_keeps_passive_result(self):
        def owned(folder, token, revision, cancelled, check, rows, **kwargs):
            self.lease.return_value = dict(reserved=True)
            check()
            raise AssertionError('wrote during active Studio session')
        self.after.side_effect = owned
        state = self.scan()
        self.assertTrue(state['network_notice'])
        self.assertEqual(state['devices'], [GLOVE])
        self.assertFalse(state['busy'])

    def test_unknown_worker_exit_retains_the_same_scan(self):
        owner = Mock()
        self.after.side_effect = discovery.DiscoveryCleanupUnconfirmed('unconfirmed', owned=owner)
        state = self.scan()
        self.assertTrue(state['scan_cleanup_required'])
        self.assertIs(self.view.scan_job, owner)
        self.sdk.assert_not_called()
        owner.close.return_value = True
        self.view._stop_scan(expected_scan=self.view.scan_token)
        self.assertFalse(self.view.snapshot()['busy'])
