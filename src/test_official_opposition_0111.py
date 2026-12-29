"""Hand 2 v2026.12.21 opposition. Offline data, real planners and simulated feedback only."""
import hashlib
import io
import json
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from demonstration_scope import DemonstrationScope
from demo_player import PoseLibrary, PERIOD
from device_profiles import profile
from gesture_library import catalog
from hardware_trial import make_trial
from motion_parameters import PATH_SPEED_RAD_S, COMMAND_SPEED_RAD_S
from official_policy import LOWER_RAD, UPPER_RAD
import official_replay as replay
from performance_program import segment_peak


NEW = 'official_opposition_202612'
OLD = 'official_opposition'
SHA = {'left': 'a997bcb4295826a918b672b32baca8380c6a2473f907b3e9c7fb81c103e28bde',
       'right': '3a0314717328666fac9408c161d708b2fe5cb0bc65cdc225cf781a238b6320a5'}


class NewOpposition(unittest.TestCase):
    def test_two_independent_hand2_catalogs_and_no_duplicate_hand1_candidate(self):
        for side, sha in SHA.items():
            value = catalog('hand2_' + side)
            actions = {a['id']: a for a in value['actions']}
            self.assertEqual(len(actions), 59)
            self.assertEqual(value['actions'][0]['id'], OLD)
            self.assertTrue(actions[NEW]['hardware'])
            self.assertEqual(actions[NEW]['zh'], '官方对指 · 新版')
            self.assertIn('New', actions[NEW]['en'])
            self.assertEqual(actions[NEW]['source_sha256'], sha)
            self.assertEqual(actions[NEW]['recording_side'], side)
            self.assertNotEqual(actions[NEW]['source_commit'], actions[OLD]['source_commit'])
            self.assertEqual(value['official_inventory'][1]['source_sha256'], sha)
            self.assertNotIn(NEW, {a['id'] for a in catalog('hand1_' + side)['actions']})

    def test_exact_artifacts_timestamps_closed_loop_and_corruption(self):
        root = Path(__file__).with_name('official_data') / 'opposition_202612'
        self.assertEqual(hashlib.sha256((root / 'LICENSE').read_bytes()).hexdigest(),
                         '463dfb867696523ae4f880fa6ee4b8155daa5a317a6d3162b5612d9ec4e00281')
        for side, sha in SHA.items():
            raw = (root / (side + '.replay')).read_bytes()
            self.assertEqual(hashlib.sha256(raw).hexdigest(), sha)
            self.assertEqual(len(replay.load_replay(side, NEW)), 14601)
            self.assertEqual(len(replay.load_replay(side, OLD)), 30000)
            self.assertEqual(replay.preview_pose(14.6, side, NEW), [0.] * 20)
            bad = bytearray(raw)
            bad[replay.HEADER.size + replay.FRAME.size] ^= 1
            with self.assertRaisesRegex(ValueError, 'timestamp'):
                replay.decode_replay(bad, side, check_new_timing=True)
            with patch.object(Path, 'read_bytes', return_value=bad), self.assertRaisesRegex(ValueError, '校验'):
                replay.load_replay.__wrapped__(side, NEW)
        with self.assertRaises(ValueError):replay.load_replay('left', '../bad')

    def test_side_specific_parallel_previews_are_isolated_with_no_hand1_fallback(self):
        scope = DemonstrationScope()
        for side in SHA:
            scope.command(dict(name='demo_start', action=NEW, display_profile='hand2_'+side, speed=1., cycles=1))
        snapshots = scope.snapshot()
        for side, sha in SHA.items():
            snap = snapshots['hand2_' + side]
            self.assertEqual(snap['source_sha256'], sha)
            self.assertEqual(snap['duration_s'], 14.6)
            self.assertFalse(snap['hardware_motion'])
            self.assertEqual(snap['label'], '官方对指 · 新版')
            model = SimpleNamespace(side=side, np=SimpleNamespace(array=list))
            self.assertEqual(PoseLibrary.pose(model, NEW, 5.), list(replay.load_replay(side, NEW)[5000]))
        self.assertEqual(PERIOD[OLD], 30.999)
        self.assertNotEqual(replay.preview_pose(5., 'left', NEW), replay.preview_pose(5., 'right', NEW))
        with self.assertRaises(ValueError):
            scope.command(dict(name='demo_start', action=NEW, display_profile='hand1_right', speed=1., cycles=1))
        with patch('official_replay.load_replay', side_effect=FileNotFoundError), self.assertRaises(ValueError):
            scope.command(dict(name='demo_start', action=NEW, display_profile='hand2_right', speed=1., cycles=1))
        self.assertEqual(scope.snapshot('hand2_right')['run_id'], snapshots['hand2_right']['run_id'])

    def test_plans_scale_from_measured_start_limit_each_segment_and_return(self):
        start = [.02] * 20
        for side, sha in SHA.items():
            poses = replay.load_replay(side, NEW)
            indices = replay.path_indices(side, NEW)
            for amp in (.25, 1.):
                with patch('device_profiles.controller_profile', return_value=profile('hand2_'+side)):
                    plan = make_trial(start, NEW, amp, 1)
                self.assertEqual(plan['source_sha256'], sha)
                self.assertFalse(plan['physical_contact_verified'])
                points = plan['points']
                self.assertEqual(points[0]['q'], start)
                self.assertEqual(points[-1]['q'], start)
                self.assertEqual(sum(bool(p.get('verify_hold')) for p in points), 3)
                for k, i in enumerate(indices):
                    point = points[k+2 if k else 1]
                    self.assertEqual(point['q'], [a + amp*(b-a) for a,b in zip(start, poses[i])])
                for a, b in zip(points, points[1:]):
                    self.assertGreater(b['t'], a['t'])
                    self.assertTrue(all(lo <= x <= hi for lo,x,hi in zip(LOWER_RAD, b['q'], UPPER_RAD)))
                    self.assertLessEqual(segment_peak(a, b), min(PATH_SPEED_RAD_S, COMMAND_SPEED_RAD_S)+1e-8)
        with patch('device_profiles.controller_profile', return_value=profile('hand1_left')), self.assertRaises(ValueError):
            make_trial(start, NEW, .25, 1)
        with self.assertRaises(ValueError):make_trial(start, NEW, .35, 1)
        with self.assertRaises(ValueError):make_trial([float('nan')]*20, NEW, .25, 1)

    def test_old_controller_blocked_before_writing_and_new_controller_receives_action_id(self):
        from console_server import Controller
        with tempfile.TemporaryDirectory() as tmp:
            c = Controller(reports=Path(tmp)/'reports')
            c.stdin = io.StringIO()
            c.state.update(connection='connected', metrics=dict(age_ms=0.), device_profile=profile('hand2_right'))
            c.last_update = time.monotonic()
            hw = c.state['hardware']
            hw.update(active=False, trial_ready=True, trial_controls_version=3, gesture_library_version=4)
            cmd = dict(name='hardware_trial', action=NEW, amplitude=.25, speed=1., cycles=1, workspace_clear=True)
            with self.assertRaisesRegex(ValueError, '动作库版本'):c.action(cmd)
            self.assertEqual(c.stdin.getvalue(), '')
            self.assertIsNone(c.hardware_lease)
            hw['gesture_library_version'] = 5
            hw['control_mode'] = 'MitV2'
            serial='WH2JA00000000002'
            identity=dict(source='sdk_identity',serial=serial,profile='hand2_right')
            c.state.update(device_id=serial,identified_device=identity)
            intent=dict(expected_generation=c.generation,expected_control_mode='MitV2',
                        expected_profile='hand2_right',expected_serial=serial)
            def rejected(body):
                with self.assertRaises(ValueError):c.action(body)
                self.assertEqual(c.stdin.getvalue(), '')
                self.assertIsNone(c.hardware_lease)
            rejected(cmd)
            for key in intent:
                missing=intent.copy()
                del missing[key]
                rejected(dict(cmd,**missing))
            cmd.update(intent)
            rejected(dict(cmd,expected_generation=c.generation-1))
            rejected(dict(cmd,expected_control_mode='Mit'))
            rejected(dict(cmd,expected_serial=serial+'1'))
            rejected(dict(cmd,expected_profile='hand2_left'))
            for invalid in (None,{},dict(identity,source='discovery'),dict(identity,serial='old'),dict(identity,profile='hand2_left')):
                c.state['identified_device']=invalid
                rejected(cmd)
            c.state['identified_device']=identity
            for unsupported in ('Position',None):
                hw['control_mode']=unsupported
                rejected(dict(cmd,expected_control_mode=unsupported))
            hw['control_mode']='MitV2'
            c.action(cmd)
            self.assertEqual(json.loads(c.stdin.getvalue())['action'], NEW)
