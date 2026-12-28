"""A catalog check cannot approve a different follow target. Synthetic only."""
import copy
import json
import unittest
from unittest.mock import Mock

import test_sdk_follow_gate as gate
from test_sdk_lifecycle import release_fixture


class FollowIdentityTests(unittest.TestCase):
    def bridge(self):
        bridge = gate.FollowSDKGateTests().bridge()
        bridge.state.update(glove_serial='GLOVE-A', user={'user_id':'USER-A'}, profile='2_right')
        bridge.state['feedback'].update(
            identified_device=dict(serial='SYNTHETIC-HAND', source='sdk_identity', profile='2_right'),
            latest=dict(control_mode='mit_v2', sequence=1))
        bridge._save_follow_pending = Mock()
        return bridge

    def publish(self, bridge, path, value):
        state = copy.deepcopy(bridge.state)
        target = state
        *fields, key = path.split('.')
        for field in fields:
            target = target[field]
        target[key] = value
        bridge.receive(dict(type='glove_state', state=state), session=bridge.session)

    def follow(self, bridge):
        return bridge.action(dict(name='glove_follow', workspace_clear=True))

    def test_changed_identity_during_lookup_or_before_dispatch_never_starts(self):
        for path in ('glove_serial', 'user.user_id', 'profile', 'feedback.device_id',
                     'feedback.identified_device.serial', 'feedback.identified_device.profile',
                     'feedback.identified_device.source', 'feedback.latest.control_mode'):
            for phase in ('lookup', 'dispatch'):
                with self.subTest(path=path, phase=phase):
                    bridge = self.bridge()
                    def replace():
                        self.publish(bridge, path, 'REPLACED')
                        return release_fixture()
                    if phase == 'lookup':
                        bridge.release_resolver = replace
                        with self.assertRaisesRegex(ValueError, 'session changed'):
                            bridge.verify_follow_sdk()
                    else:
                        bridge.verify_follow_sdk()
                        replace()
                    with self.assertRaises(ValueError):
                        self.follow(bridge)
                    self.assertEqual(bridge.stdin.getvalue(), '')
                    self.assertIsNone(bridge.lease)
                    bridge._save_follow_pending.assert_not_called()

    def test_stop_invalidates_approval_even_if_device_is_unchanged(self):
        bridge = self.bridge()
        bridge.verify_follow_sdk()
        bridge.action({'name':'glove_stop'})
        with self.assertRaises(ValueError):
            self.follow(bridge)
        self.assertEqual(json.loads(bridge.stdin.getvalue())['name'], 'glove_stop')
        self.assertIsNone(bridge.lease)
        bridge._save_follow_pending.assert_not_called()

    def test_returning_to_original_hand_requires_a_new_check(self):
        bridge = self.bridge()
        bridge.verify_follow_sdk()
        self.publish(bridge, 'feedback.device_id', 'OTHER-HAND')
        self.publish(bridge, 'feedback.device_id', 'SYNTHETIC-HAND')
        with self.assertRaises(ValueError):
            self.follow(bridge)
        self.assertEqual(bridge.stdin.getvalue(), '')
        bridge._save_follow_pending.assert_not_called()
        bridge.verify_follow_sdk()
        self.follow(bridge)
        bridge._save_follow_pending.assert_called_once_with('SYNTHETIC-HAND')

    def test_fresh_frames_keep_approval_for_same_binding(self):
        bridge = self.bridge()
        def refresh():
            self.publish(bridge, 'feedback.latest.sequence', 2)
            return release_fixture()
        bridge.release_resolver = refresh
        bridge.verify_follow_sdk()
        self.publish(bridge, 'feedback.latest.sequence', 3)
        self.follow(bridge)
        self.assertEqual(json.loads(bridge.stdin.getvalue())['name'], 'glove_follow')
        bridge._save_follow_pending.assert_called_once_with('SYNTHETIC-HAND')
