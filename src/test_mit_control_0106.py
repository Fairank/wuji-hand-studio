"""Synthetic Hand 2 configuration. No SDK manager, network or motor commands."""
from enum import IntEnum
import struct
import sys
from types import SimpleNamespace as N
import unittest
from unittest.mock import Mock, patch

import capture


def f32(v):
    return struct.unpack('f', struct.pack('f', v))[0]


def fixture(mode=5):
    events = []
    limits = [.3] * 20
    params = [N(kp=0., kd=0.) for _ in range(20)]

    def set_limit(v):
        events.append(('limit', v))
        limits[:] = [f32(v)] * 20

    def set_params(v):
        events.append(('gains', v))
        params[:] = [N(kp=f32(v[0]), kd=f32(v[1])) for _ in range(20)]

    resource = N(get=Mock(side_effect=lambda: events.append('mode') or mode))
    effort = N(set=Mock(side_effect=set_limit), get=Mock(side_effect=lambda: events.append('read_limit') or list(limits)))
    gains = N(set=Mock(side_effect=set_params), get=Mock(side_effect=lambda: events.append('read_gains') or list(params)))
    return N(control_mode=lambda: resource, effort_limit=lambda: effort, mit_params=lambda: gains, events=events)


class ModeTests(unittest.TestCase):
    def test_exact_codes_names_and_bound_sdk_enums_only(self):
        class Mode(IntEnum):
            Mit = 1
            MitV2 = 5
            Position = 2
        class Other(IntEnum):
            Mit = 1
        with patch.dict(sys.modules, wuji_sdk=N(ControlMode=Mode)):
            for mode, name, frame in [(Mode.Mit, 'Mit', 'mit'), (Mode.MitV2, 'MitV2', 'mit_v2')]:
                for value in (mode, int(mode), name, frame):
                    self.assertEqual(capture.canonical_motion_mode(value), name)
                self.assertEqual(capture.read_hand_mode(fixture(mode)), frame)
            for v in (True, False, 3, 2, 0, 255, 1., 5., Other.Mit, Mode.Position, None, {}, [],
                      'MIT_V2', 'mitv2', 'Mit ', ' Mit', 'legacy', '5', 'unavailable', 'unknown'):
                with self.subTest(value=v):
                    self.assertIsNone(capture.canonical_motion_mode(v))

    def test_sdk_read_never_accepts_serialized_mode_names_or_unsupported_codes(self):
        for v in ('mit', 'MitV2', 'mit_v2', 'Mit', 3, True, 5., None, object()):
            self.assertEqual(capture.read_hand_mode(fixture(v)), 'unknown')
        for v, name in ((0, 'off'), (2, 'position'), (255, 'unavailable')):
            self.assertEqual(capture.read_hand_mode(fixture(v)), name)


class ConfigurationTests(unittest.TestCase):
    def setUp(self):
        import mit_control
        self.settings = mit_control.motion_settings
        self.apply = mit_control.configure_control

    def test_separate_units_no_legacy_conversion(self):
        self.assertEqual(self.settings('MitV2'), dict(control_mode='MitV2', effort_unit='N·m',
                         torque_limit_Nm=.08, kp=1., kd=.02))
        self.assertEqual(self.settings('mit', current_limit_A=.3, legacy_gains=(3., .05)),
                         dict(control_mode='Mit', effort_unit='A', current_limit_A=.3, kp=3., kd=.05))
        for kwargs in (dict(current_limit_A=.08), dict(legacy_gains=(1., .02))):
            with self.assertRaisesRegex(ValueError, 'MIT'):
                self.settings('mit_v2', **kwargs)
        for mode in (None, 2, 3, 255, 'legacy', 'position', 'off', 'unknown', True):
            with self.assertRaisesRegex(ValueError, 'MIT'):
                self.settings(mode)

    def test_writes_in_current_mode_only_and_verifies_twenty_float32_values(self):
        for mode, unit, limit, gains in ((1, 'A', .3, (3., .05)), (5, 'N·m', .08, (1., .02))):
            hand = fixture(mode)
            profile = self.settings(mode, **(dict(current_limit_A=limit, legacy_gains=gains) if mode == 1 else {}))
            self.assertEqual(profile['effort_unit'], unit)
            self.assertIsNone(self.apply(hand, dict(profile, additional_motion_field='kept')))
            hand.effort_limit().set.assert_called_once_with(limit)
            hand.mit_params().set.assert_called_once_with(gains)
            for step in [('limit', limit), ('gains', gains)]:
                self.assertEqual(hand.events[hand.events.index(step) - 1], 'mode')
            self.assertEqual(hand.events[-1], 'mode')
            self.assertIn('read_gains', hand.events)
            self.assertIn('read_limit', hand.events[hand.events.index(('gains', gains)) + 1:])
            self.apply(hand, profile)  # Equal f32 readback is valid on an explicit retry.

    def test_stricter_or_missing_existing_torque_limits_prevent_both_writes(self):
        for bad in (.079999, 0, -1, None, float('nan'), True, float('inf'), '0.1'):
            h = fixture()
            h.effort_limit().get.side_effect = [[.3]*19 + [bad]]
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, 'MIT'):
                self.apply(h, self.settings(5))
            h.effort_limit().set.assert_not_called()
            h.mit_params().set.assert_not_called()

    def test_mode_change_or_timeout_before_each_write_and_after_readback(self):
        for modes, writes in (([1], 0), ([5, 1], 0), ([5, 5, 2], 1), ([5, 5, TimeoutError()], 1),
                              ([5, 5, 5, 255], 2), ([5, 5, 5, 1], 2)):
            h = fixture()
            h.control_mode().get.side_effect = modes
            with self.subTest(modes=modes), self.assertRaisesRegex(ValueError, 'MIT'):
                self.apply(h, self.settings(5))
            self.assertEqual(h.effort_limit().set.call_count + h.mit_params().set.call_count, writes)

    def test_tampered_or_incomplete_profile_rejected_before_writes(self):
        for mode, changes in ((5, dict(effort_unit='A')), (5, dict(current_limit_A=None)), (5, dict(kp=True)),
                              (5, dict(torque_limit_Nm=.081)), (5, dict(kp=5.)), (5, dict(kd=0.04)),
                              (1, dict(current_limit_A=2.1)), (1, dict(torque_limit_Nm=.08)),
                              (1, dict(kp=float('inf'))), (1, dict(kd=-1)), (1, dict(control_mode='mit'))):
            h = fixture(mode)
            profile = dict(self.settings(mode), **changes)
            with self.subTest(changes=changes), self.assertRaisesRegex(ValueError, 'MIT'):
                self.apply(h, profile)
            h.effort_limit().set.assert_not_called()
            h.mit_params().set.assert_not_called()
        for key in self.settings(5):
            h = fixture()
            profile = self.settings(5)
            del profile[key]
            with self.assertRaisesRegex(ValueError, 'MIT'):
                self.apply(h, profile)
            h.effort_limit().set.assert_not_called()

    def test_missing_or_malformed_ack_stops_before_the_next_step(self):
        for name in ('effort_limit', 'mit_params'):
            for ack in (False, 0, True, 'ok', TimeoutError()):
                h = fixture()
                getattr(h, name)().set.side_effect = [ack]
                with self.subTest(name=name, ack=ack), self.assertRaisesRegex(ValueError, 'MIT'):
                    self.apply(h, self.settings(5))
                if name == 'effort_limit':
                    h.mit_params().set.assert_not_called()
        h = fixture()
        del h.mit_params().get
        with self.assertRaisesRegex(ValueError, 'MIT'):
            self.apply(h, self.settings(5))
        h.effort_limit().set.assert_not_called()

    def test_readback_never_accepts_incomplete_or_clipped_values(self):
        for mode in (1, 5):
            for field in ('effort_limit', 'mit_params'):
                settings = self.settings(mode)
                good = (settings.get('torque_limit_Nm', settings.get('current_limit_A')) if field == 'effort_limit'
                        else N(kp=settings['kp'], kd=settings['kd']))
                for bad in (None, [], [good]*19, [good]*21, [good]*19 + [None], TimeoutError(),
                            [good]*19 + [.07], [good]*19 + [N(kp=True, kd=.02)], [good]*19 + [N(kp=1., kd=float('nan'))]):
                    h = fixture(mode)
                    getattr(h, field)().get.side_effect = ([[.3]*20] if mode == 5 and field == 'effort_limit' else []) + [bad]
                    with self.subTest(mode=mode, field=field, bad=bad), self.assertRaisesRegex(ValueError, 'MIT'):
                        self.apply(h, settings)


if __name__ == '__main__':
    unittest.main()
