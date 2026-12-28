"""Standalone capture must not tag an entire file with the first mode."""
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace as Obj
import unittest
from unittest.mock import Mock, patch

import capture


class CaptureModes(unittest.TestCase):
    def run_capture(self, switch_at, interrupt=False, sparse=False):
        with tempfile.TemporaryDirectory() as home:
            directory = Path(home) / 'record'
            clock = [0.]
            hand = Mock(serial_number='EXAMPLE')
            nids = [1] if sparse else [i for i in range(1,25) if i%5]
            hand.online_joints_count.return_value.get.return_value = len(nids)
            hand.control_mode.return_value.get.side_effect = lambda: 1 if clock[0] < switch_at else 5
            stream = hand.joint_states.return_value.subscribe.return_value
            def recv():
                clock[0] = round(clock[0] + .05, 3)
                if interrupt and clock[0] > .32:
                    raise RuntimeError('interrupted')
                if int(clock[0] * 20) % 2 == 0:
                    return None
                return Obj(header=Obj(timestamp_us=round(clock[0]*1e6), seq=int(clock[0]*20), frame_id='test'),
                           num_joints=len(nids), joints=[Obj(nid=i, position=.25, velocity=.0, effort=.125) for i in nids])
            stream.recv.side_effect = recv
            with (patch('capture.time', Obj(monotonic=lambda:clock[0], time=lambda:10., sleep=lambda _:None)),
                  patch('capture.require_left'), patch('capture.importlib.metadata.version', return_value='2026.12.21'),
                  patch('device_profiles.controller_profile',return_value=dict(side='left',generation='hand2'))):
                if interrupt:
                    with self.assertRaisesRegex(RuntimeError, 'interrupted'):
                        capture.capture(hand, directory, 1.)
                else:
                    capture.capture(hand, directory, 1.)
            stream.close.assert_called_once_with()
            return ([json.loads(line) for line in (directory/'feedback.jsonl').read_bytes().splitlines()],
                    json.loads((directory/'session.json').read_bytes()),
                    json.loads((directory/'summary.json').read_bytes()))

    def test_transition_and_verified_new_mode(self):
        rows, session, summary = self.run_capture(.32)
        self.assertEqual(rows[0]['joints'][0]['effort_A'], .125)
        uncertain = next(r for r in rows if r['host_s'] == .35)
        self.assertEqual(uncertain['control_mode'], 'unknown')
        self.assertFalse(uncertain['effort_verified'])
        self.assertTrue(rows[-1]['effort_verified'])
        self.assertIsNone(uncertain['joints'][0]['effort_A'])
        self.assertEqual(uncertain['joints'][0]['effort_raw'], .125)
        self.assertEqual(rows[-1]['joints'][0]['effort_Nm'], .125)
        self.assertEqual(session['units']['effort'], 'unknown')
        self.assertGreater(summary['unverified_effort_frames'], 0)
        self.assertTrue(summary['no_motion_commands'])

    def test_partial_frame_does_not_reuse_cached_mode(self):
        rows, session, summary = self.run_capture(0., sparse=True)
        self.assertEqual(session['units']['effort'], 'unknown')
        self.assertTrue(all(row['effort_verified'] is False for row in rows))
        self.assertEqual(summary['unverified_effort_frames'], len(rows))

    def test_stable_and_interrupted_ends(self):
        rows, session, _ = self.run_capture(0.)
        self.assertTrue(all(row['control_mode']=='mit_v2' for row in rows))
        self.assertEqual(session['units']['effort'], 'N*m')
        rows, _, summary = self.run_capture(0., True)
        self.assertEqual(rows[-1]['joints'][0]['effort_raw'], .125)
        self.assertTrue(summary['unverified_effort_frames'])
