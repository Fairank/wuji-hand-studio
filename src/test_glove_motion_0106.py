"""Synthetic retarget, mode readback and lease tests. No SDK or physical devices."""
import queue
import sys
import time
import unittest
from types import SimpleNamespace as Item
from unittest.mock import Mock, patch

import test_glove
import test_glove_transport_lifecycle as transport
import test_sdk_follow_gate as gate
from test_hardware_showcase import diagnostics, feedback
from test_sdk_lifecycle import release_fixture


def frame(now, mode='mit_v2', q=.01):
    row = feedback(now, q)
    row['control_mode'] = mode
    if mode in ('mit_v2', 'position'):
        for joint in row['joints']:
            joint.update(effort_A=None, effort_Nm=.001)
    return row


def command(**extra):
    return dict(lease='a'*32, workspace_clear=True, **extra)


class GloveMotionModes(unittest.TestCase):
    def driver(self, mode=5):
        hand, source, driver = test_glove.GloveTests().make_driver()
        hand.mode = mode
        hand.control_mode = lambda: Item(get=lambda: hand.mode)
        hand.online_joints_count = lambda: Item(get=lambda: 20)
        return hand, source, driver

    def start(self, driver, mode='mit_v2'):
        expected = {'mit_v2':'MitV2', 'mit':'Mit'}[mode]
        driver.start(command(expected_control_mode=expected), frame(1., mode), test_glove.ready(1.), 1.)

    def test_torque_follows_from_refreshed_measured_pose_and_reports_actual_control_settings(self):
        hand, source, driver = self.driver()
        driver.refresh_before_enable = lambda: (frame(1.02, q=.03), test_glove.ready(1.02), 1.02)
        self.start(driver)
        try:
            self.assertEqual([call[1] for call in hand.calls if call[0]=='send'], [[.03]*20])
            status = driver.status()
            self.assertEqual(status['control_mode'], 'MitV2')
            self.assertEqual(status['effort_unit'], 'N·m')
            policy = status['commissioning_policy']
            self.assertIsNone(policy.get('current_limit_A'))
            self.assertEqual((policy['kp'], policy['kd']), hand.params)
            self.assertEqual(policy['torque_limit_Nm'], hand.cap)
            self.assertIsNone(status.get('current_limit_A'))
            driver.tick(frame(1.03, q=.03), diagnostics(1.03), 1.03)
            self.assertTrue(driver.active, driver.reason)
            driver.tick(frame(1.04, q=.03), diagnostics(1.04), 1.04)
            self.assertTrue(driver.active, driver.reason)
        finally:
            driver.stop('test')

    def test_lost_retarget_during_hold_seed_is_checked_again_before_enable(self):
        hand, source, driver = self.driver()
        send = hand.send
        def lose_glove(commands):
            send(commands)
            source.invalidate('Retarget source closed during seed')
        hand.send = lose_glove
        with self.assertRaisesRegex(ValueError, 'Retarget source closed'):
            self.start(driver)
        self.assertFalse(any(call[0]=='enable' for call in hand.calls))
        self.assertIn(('disable',), hand.calls)

    def test_mode_changed_after_queue_selection_or_bad_lease_never_writes(self):
        for key, value in [('expected_control_mode', 'MitV2'), ('lease', 'g'*32), ('lease', [0]*32)]:
            with self.subTest(key=key):
                hand, _, driver = self.driver(1)
                request = command()
                request[key] = value
                with self.assertRaises(ValueError):
                    driver.start(request, frame(1., 'mit'), test_glove.ready(1.), 1.)
                self.assertEqual(hand.calls, [])

    def test_mode_or_effort_changed_during_refresh_never_seeds_or_enables(self):
        for fault in ('mode', 'effort', 'feedback', 'lease'):
            with self.subTest(fault=fault):
                hand, source, driver = self.driver(1)
                def refresh():
                    now = 1.9 if fault == 'lease' else 1.01
                    source.update([.2]*20, 2, 2, now)
                    row = frame(now, 'mit_v2' if fault=='mode' else 'mit')
                    if fault == 'effort':
                        row['joints'][3]['effort_A'] = None
                    if fault == 'feedback':
                        row['host_s'] -= .2
                    return row, test_glove.ready(now), now
                driver.refresh_before_enable = refresh
                with self.assertRaises(ValueError):
                    self.start(driver, 'mit')
                self.assertFalse(any(call[0] in ('send','enable') for call in hand.calls))
                self.assertTrue(driver.status()['stop_confirmed'])

    def test_drift_while_enabled_disables_without_resume_and_rejects_retired_lease(self):
        hand, _, driver = self.driver()
        self.start(driver)
        driver.tick(frame(1.01), diagnostics(1.01), 1.01)
        count = hand.calls.count(('disable',))
        sent = sum(c[0]=='send' for c in hand.calls)
        hand.mode = 1
        driver.tick(frame(1.02, 'mit'), diagnostics(1.02), 1.02)
        self.assertFalse(driver.active)
        self.assertEqual(hand.calls.count(('disable',)), count+1)
        hand.mode = 5
        driver.tick(frame(1.03), diagnostics(1.03), 1.03)
        self.assertEqual(sum(c[0]=='send' for c in hand.calls), sent)
        with self.assertRaises(ValueError):
            driver.start(command(), frame(1.04), test_glove.ready(1.04), 1.04)
        driver.start(dict(lease='b'*32, workspace_clear=True), frame(1.05), test_glove.ready(1.05), 1.05)
        driver.command(dict(name='hardware_keepalive',lease='a'*32), None, None, 1.1)
        self.assertEqual(driver.last_beat, 1.05)
        driver.stop('done')

    def test_failed_disable_remains_owned_after_stale_torque_feedback(self):
        hand, _, driver = self.driver()
        self.start(driver)
        hand.disable = Mock(return_value=False)
        driver.tick(frame(1.), diagnostics(1.15), 1.15)
        self.assertIsNone(driver.status()['active'])
        self.assertFalse(driver.status()['stop_confirmed'])
        hand.disable.assert_called_once()
        with self.assertRaises(ValueError):
            driver.start(dict(lease='b'*32, workspace_clear=True), frame(1.16), test_glove.ready(1.16), 1.16)
        hand.disable.return_value = None
        driver.stop('explicit retry')
        self.assertTrue(driver.status()['stop_confirmed'])

    def test_live_mode_drift_or_invalid_torque_stops_even_if_the_frame_mode_is_unchanged(self):
        for fault in ('live', 'offline_joint', 'mixed', 'excess'):
            with self.subTest(fault=fault):
                hand, _, driver = self.driver()
                self.start(driver)
                driver.tick(frame(1.01), diagnostics(1.01), 1.01)
                self.assertTrue(driver.active)
                offset = len(hand.calls)
                row = frame(1.15)
                if fault=='live':
                    hand.mode = 1
                if fault=='offline_joint':
                    hand.online_joints_count = lambda: Item(get=lambda: 19)
                if fault=='mixed':
                    row['joints'][1]['effort_A'] = .01
                if fault=='excess':
                    row['joints'][1]['effort_Nm'] = .15
                driver.tick(row, diagnostics(1.15), 1.15)
                self.assertEqual(hand.calls[offset:], [('disable',), ('close',)])
                self.assertFalse(driver.active)
                self.assertTrue(driver.status()['stop_confirmed'])

    def test_late_start_and_matching_late_keepalive_do_not_revive_a_lease(self):
        hand, source, driver = self.driver(1)
        with self.assertRaises(ValueError):
            driver.start(command(issued_at=.1), frame(1., 'mit'), test_glove.ready(1.), 1.)
        self.assertEqual(hand.calls, [])
        self.start(driver, 'mit')
        source.update([.2]*20, 2, 2, 1.95)
        driver.command(dict(name='hardware_keepalive', lease='a'*32), None, None, 1.95)
        driver.tick(frame(1.95, 'mit'), diagnostics(1.95), 1.95)
        self.assertFalse(driver.active)
        self.assertTrue(driver.status()['stop_confirmed'])


class GloveModeIntent(unittest.TestCase):
    def test_paired_hand_mode_and_policy_reach_the_real_follow_queue_and_snapshot(self):
        from glove_agent import worker_glove
        sdk,_ = transport.GloveWorkerLifecycleTests().sdk()
        commands, starts, snapshots = queue.Queue(), [], []
        began = time.monotonic()
        policy = dict(control_mode='MitV2', torque_limit_Nm=.08, kp=1., kd=.02)

        def hand_worker(address,serial,selected,requests,events,*args):
            events.put(dict(type='identity', device_id=serial, profile=selected['id']))
            events.put(dict(type='state', connection='connected', device_id=serial, metrics={},
                            hardware=dict(active=False, stop_confirmed=True, commissioning_policy=policy),
                            latest=frame(time.monotonic())))
            first = requests.get(timeout=3)
            if first['name']=='hardware_start':
                starts.append(first)
                commands.put(dict(name='glove_disconnect'))
                requests.get(timeout=3)
            events.put(dict(type='closed', hardware=dict(active=False, stop_confirmed=True)))
            events.put(dict(type='hand_session_closed', cleanup_confirmed=True))

        class Events(queue.Queue):
            prepared = False
            def put(self,event):
                super().put(event)
                if event['type']!='glove_state':
                    return
                state = event['state']
                if time.monotonic() > began + 2:
                    commands.put(dict(name='glove_disconnect'))
                elif state.get('glove_serial') and not self.prepared:
                    self.prepared = True
                    commands.put(dict(name='glove_prepare', serial='SYNTHETIC-HAND', address=''))
                elif state['feedback'].get('device_id')=='SYNTHETIC-HAND' and not snapshots:
                    snapshots.append(state)
                    commands.put(dict(name='glove_follow', workspace_clear=True, lease='a'*32))

        commands.put(dict(name='glove_open', serial='SYNTHETIC-GLOVE', user_id='owner', timeout_ms=250))
        source = Mock()
        source.target.return_value = [.1]*20
        source.snapshot.return_value = dict(fresh=True, q=[.1]*20, seq=1, age_ms=0, timeout_ms=250)
        events = Events()
        with patch.dict(sys.modules, wuji_sdk=sdk), patch.dict('os.environ', WUJI_HAND_PROFILE='hand2_right'), \
                patch('glove_agent.sys.platform','win32'), patch('glove_agent.GloveSource',return_value=source), \
                patch('glove_agent.paired_hand_worker',side_effect=hand_worker):
            worker_glove(commands, events)
        self.assertEqual(len(starts), 1, list(events.queue))
        self.assertEqual(starts[0]['expected_control_mode'], 'MitV2')
        self.assertGreaterEqual(starts[0]['issued_at'], began)
        self.assertEqual(snapshots[0]['parameters'], policy)
        self.assertIsNone(snapshots[0]['feedback']['latest']['joints'][0]['effort_A'])
        self.assertEqual(snapshots[0]['feedback']['latest']['joints'][0]['effort_Nm'], .001)

    def test_late_catalog_and_stale_start_cannot_transfer_to_new_mode(self):
        for timing in ('during', 'after'):
            with self.subTest(timing=timing):
                bridge = gate.FollowSDKGateTests().bridge()
                target = bridge.state['feedback']
                target['latest'] = frame(1., 'mit')
                def refresh():
                    if timing=='during':
                        target['latest'] = frame(1.01)
                    return release_fixture()
                bridge.release_resolver = refresh
                with self.assertRaises(ValueError):
                    bridge.verify_follow_sdk()
                    target['latest'] = frame(1.01)
                    bridge.last_update = time.monotonic()
                    bridge.action(dict(name='glove_follow', workspace_clear=True))
                self.assertEqual(bridge.stdin.getvalue(), '')
                self.assertIsNone(bridge.lease)
