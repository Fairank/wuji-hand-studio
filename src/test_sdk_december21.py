"""Offline Hand 2 contracts, using synthetic SDK handles and feedback."""
from pathlib import Path
import os
import sys
import tempfile
from types import SimpleNamespace as N
import unittest
from unittest.mock import Mock, patch

import capture
from console_agent import Recorder
import sdk_runtime
from hardware_trial import LABELS
import test_capture
import test_glove
import test_hardware_showcase as fixtures


class DecemberSDKTests(unittest.TestCase):
    setUp = fixtures.HardwareTests.setUp
    tearDown = fixtures.HardwareTests.tearDown
    driver = fixtures.HardwareTests.driver
    start = fixtures.HardwareTests.start

    def test_new_wheel_requires_mode_and_fault_contract_without_opening_devices(self):
        sdk = N(**{name: N(**{member: Mock() for member in members})
                   for name, members in sdk_runtime._APIS.items()})
        sdk.WujiException = RuntimeError
        sdk.WujiGlove.hw_version = Mock()
        sdk.HwVersionResource = N(get=Mock())
        self.assertFalse(sdk_runtime._missing_api(sdk, '2026.12.7'))
        missing = sdk_runtime._missing_api(sdk, '2026.12.21')
        self.assertIn('WujiHand2.control_mode', missing)
        self.assertIn('WujiHand2.describe_error', missing)
        sdk.WujiHand2.control_mode = Mock()
        sdk.WujiHand2.describe_error = Mock()
        sdk.ControlModeResource = N(get=Mock())
        sdk.ControlMode = N(Mit=1, Unavailable=255)
        self.assertFalse(sdk_runtime._missing_api(sdk, '2026.12.21'))
        sdk.ControlMode.Unavailable = 0
        self.assertIn('ControlMode.Unavailable', sdk_runtime._missing_api(sdk, '2026.12.21'))
        sdk.WujiHand2.control_mode.assert_not_called()
        sdk.SdkManager.instance.assert_not_called()

    def test_info_logged_unchanged_and_later_disable_does_not_auto_restart(self):
        d = self.driver()
        self.start(d)
        for now, code, name in ((1.01, 3, 'Enc1BitRate'), (1.02, 7, 'Stall')):
            diag = fixtures.diagnostics(now)
            diag['joints'][0].update(error=code, error_name=name, severity='Info')
            d.observe_diagnostics(diag, now)
            d.tick(fixtures.feedback(now), diag, now)
            self.assertTrue(d.active)
            self.assertEqual(d.warnings[0]['severity'], 'Info')
        diag = fixtures.diagnostics(1.03)
        diag['joints'][0]['state'] = 1
        d.tick(fixtures.feedback(1.03), diag, 1.03)
        self.assertFalse(d.active)
        count = len(self.hand.calls)
        d.tick(fixtures.feedback(1.04), fixtures.diagnostics(1.04), 1.04)
        self.assertEqual(len(self.hand.calls), count)
        self.start(d)
        self.assertEqual(self.hand.calls.count(('enable', {})), 2)
        d.stop('done')

    def test_stop_unknown_or_missing_catalog_entry_still_blocks(self):
        for severity, name in [('Info', 'Unknown'), ('ImmediateStop', 'Enc1BitPersistent'),
                               (None, 'Stall'), ('Info', None)]:
            diag = fixtures.diagnostics(1.)
            diag['joints'][0].update(error=3, error_name=name, severity=severity)
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.driver().diagnostic(diag, 1.)
        self.assertFalse(self.hand.calls)

    def test_unavailable_and_torque_modes_never_receive_ampere_parameters(self):
        for mode in (0, 2, 5, 255, True, 1., None, 'mit', TimeoutError()):
            with self.subTest(mode=mode):
                self.hand.control_mode = Mock(return_value=N(get=Mock(side_effect=[mode])))
                with self.assertRaisesRegex(ValueError, 'MIT'):
                    self.start(self.driver())
                self.assertFalse(self.hand.calls)
                case = test_glove.GloveTests()
                hand, _, driver = case.make_driver()
                hand.control_mode = Mock(return_value=N(get=Mock(side_effect=[mode])))
                with self.assertRaisesRegex(ValueError, 'MIT'):
                    case.start(driver)
                self.assertFalse(hand.calls)

    def test_mode_change_during_parameter_round_trip_prevents_enable(self):
        self.hand.control_mode = Mock(return_value=N(get=Mock(side_effect=[1, 255])))
        d = self.driver()
        with self.assertRaisesRegex(ValueError, 'MIT'):
            self.start(d)
        self.assertIn(('disable',), self.hand.calls)
        self.assertFalse(any(c[0] in ('send', 'enable') for c in self.hand.calls))
        self.assertFalse(d.active)

    def test_pre_enable_refusal_keeps_status_and_allows_explicit_retry(self):
        # The first feedback frame was MIT. An actual mode read can still fail
        # before setup or after a parameter round trip, including for groups.
        for action in ('trial', 'probe', 'playback', 'glove'):
            for modes in ([255], [1, TimeoutError()]):
                with self.subTest(action=action, modes=modes):
                    if action == 'glove':
                        case = test_glove.GloveTests()
                        hand, _, driver = case.make_driver()
                        leases = iter(('a'*32, 'b'*32))
                        run = lambda: driver.start(dict(lease=next(leases),workspace_clear=True),
                                                   fixtures.feedback(1.,.01),test_glove.ready(1.),1.)
                    else:
                        hand = self.hand = fixtures.FakeHand()
                        hand.joints = lambda: [N(index=i, label=v) for i, v in enumerate(LABELS)]
                        driver = self.driver()
                        if action == 'playback':
                            run = lambda: self.start(driver)
                        else:
                            command = (dict(name='hardware_trial', action='official_opposition',
                                            amplitude=.25, cycles=1) if action=='trial'
                                       else dict(name='hardware_probe', index=6, direction=1))
                            command.update(lease='a'*32, workspace_clear=True)
                            row = dict(fixtures.feedback(1.), control_mode='mit')
                            diag = fixtures.HardwareTests().ready_diag(1.)
                            driver.refresh_before_enable = lambda:(fixtures.feedback(1.),diag,1.)
                            run = lambda: driver.command(command, row, diag, 1.)
                    # A fresh retry rechecks before both writes, seed and enable.
                    handle = N(get=Mock(side_effect=modes + [1]*12))
                    hand.control_mode = lambda: handle
                    with self.assertRaisesRegex(ValueError, 'MIT'):
                        run()
                    self.assertIs(driver.status()['active'], False)
                    self.assertFalse(driver.owned)
                    self.assertFalse(any(c[0] in ('send', 'enable') for c in hand.calls))
                    if len(modes) == 1:
                        self.assertFalse(hand.calls)
                        self.assertFalse(driver.action)
                    run()
                    self.assertTrue(driver.status()['active'])
                    driver.stop('done')

    def test_enable_refusal_disables_without_active_playback(self):
        self.hand.enable = Mock(side_effect=RuntimeError('not allowed'))
        d = self.driver()
        with self.assertRaisesRegex(RuntimeError, 'not allowed'):
            self.start(d)
        self.assertFalse(d.active)
        self.assertTrue(d.status()['stop_confirmed'])
        self.assertTrue(all(c[1] == [0.]*20 for c in self.hand.calls if c[0] == 'send'))

    def test_legacy_wheel_without_mode_accessor_keeps_current_feedback(self):
        for version, expected in [('2026.10.12', 'A'), ('2026.12.21', 'unknown')]:
            with patch.dict(sys.modules, wuji_sdk=N(__version__=version)):
                self.assertEqual(capture.effort_unit(capture.read_hand_mode(N())), expected)

    def test_recording_preserves_raw_effort_without_mislabelling_torque_or_unknown_units(self):
        for value, unit, key in ((1, 'A', 'effort_A'), (2, 'N*m', 'effort_Nm'),
                                 (5, 'N*m', 'effort_Nm'), (255, 'unknown', 'effort_raw')):
            with self.subTest(value=value), tempfile.TemporaryDirectory() as root, \
                    patch.dict(os.environ, WUJI_HAND_PROFILE='hand2_left'):
                mode = capture.read_hand_mode(N(control_mode=lambda: N(get=lambda: value)))
                row = capture.serialize_frame(test_capture.CaptureTests().frame(), 1., mode)
                self.assertEqual(row['joints'][0][key], .03)
                if unit != 'A':
                    self.assertIsNone(row['joints'][0]['effort_A'])
                    # The single-joint capture cannot authorize whole-hand motion.
                    with self.assertRaisesRegex(ValueError, '20关节' if value == 5 else 'MIT'):
                        self.driver().raw_position(row, 1.)
                recorder = Recorder(Path(root))
                recorder.start('baseline', 10, .9, mode=mode)
                recorder.add(row)
                self.assertEqual(recorder.finish('done', 1.1)['units']['effort'], unit)
