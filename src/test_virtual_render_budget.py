"""Exercise the display worker with native kinematics, no GL, SDK or hardware."""
import copy
import threading
import unittest
from types import SimpleNamespace as N
from unittest.mock import patch

import numpy as np
from pose_view import PoseView, VirtualPoseSource
from test_pose_collision_preview import fixture
from view_camera import DEFAULT


class End(BaseException):
    pass


class VirtualBudgetTests(unittest.TestCase):
    def exercise(self, steps):
        state = fixture('hand2_right')
        state.update(camera=copy.deepcopy(DEFAULT), camera_revision=0, joint_rates=[], latest=None, mapping=[])
        obj = PoseView.__new__(PoseView)
        obj.controller = VirtualPoseSource(N(snapshot=lambda: copy.deepcopy(state)))
        obj.jpeg, obj.meta, obj.lock = None, {}, threading.Lock()
        draws, frames = [], []

        class Renderer:
            def __init__(self, model, **opts):
                self.scene = N(ngeom=0, maxgeom=0)

            def update_scene(self, data, **opts):
                self.pose = tuple(data.qpos)

            def render(self):
                draws.append(self.pose)
                return np.full((8, 8, 3), len(draws)*25, dtype=np.uint8)

            def close(self):
                pass

        step = iter(steps)
        first = True

        def demand():
            nonlocal first
            if first:
                first = False
                return
            if obj.meta:
                frames.append((len(draws), obj.jpeg, obj.meta))
            fn = next(step, None)
            if fn is None:
                raise End
            fn(state)

        obj.wait_for_demand = demand
        with patch('mujoco.Renderer', Renderer), patch('preview_finish.PreviewFinish.decorate'), \
                patch('demo_player.PoseLibrary') as solver, patch('pose_view.time.sleep'):
            with self.assertRaises(End):
                obj.run()
        self.assertEqual(len(frames), len(steps))
        return frames, solver

    def test_idle_reuses_only_pixels_and_does_not_solve_demonstration_poses(self):
        def idle(s):
            s['glove'] = dict(connection='disconnected', busy=False)
        frames, solver = self.exercise([idle, idle, lambda s: s['camera'].update(azimuth=171.),
                                        lambda s: s.update(display_selected=2), idle])
        solver.assert_not_called()
        self.assertEqual([r[0] for r in frames], [1, 1, 2, 3, 3])
        self.assertTrue(all(r[2]['mode']=='virtual_idle' for r in frames))

    def test_revisiting_an_idle_model_needs_no_model_rebuild_or_new_render(self):
        def idle(profile):
            return lambda s: s.update(device_profile={'id':profile,'generation':profile.split('_')[0]},
                                      glove={'connection':'disconnected','busy':False})
        from device_profiles import load_native_model
        with patch('device_profiles.load_native_model', wraps=load_native_model) as load:
            frames, _ = self.exercise([idle('hand2_right'), idle('hand1_left'), idle('hand2_right'),
                                       idle('hand1_left'), lambda s: s.update(csrf='replacement'),
                                       idle('hand2_right')])
        self.assertEqual([f[0] for f in frames], [1, 2, 2, 2, 3, 4])
        self.assertEqual(load.call_count, 3)
        self.assertEqual(frames[2][1], frames[0][1])
        self.assertEqual(frames[3][1], frames[1][1])
        self.assertEqual(frames[2][2]['device_profile'], 'hand2_right')
        self.assertIsNone(frames[2][2]['source_seq'])
        self.assertTrue(all(f[2]['active_joints']==0 and f[2]['mode']=='virtual_idle' for f in frames))

    def test_held_targets_keep_live_deadlines_and_refuse_expired_inputs(self):
        def set_seq(n, **kwargs):
            return lambda s: s['glove']['stream'].update(seq=n, **kwargs)
        frames, _ = self.exercise([set_seq(2), set_seq(3), set_seq(4, age_ms=400),
                                   set_seq(5, age_ms=1, q=[.13]*20),
                                   lambda s: s['glove'].update(session_id=9),
                                   lambda s: s.update(device_profile={'id':'hand1_left','generation':'hand1'},
                                                      glove=fixture('hand1_left')['glove'])])
        self.assertEqual([r[0] for r in frames], [1, 1, 1, 2, 3, 4])
        self.assertEqual(frames[0][1], frames[1][1])
        self.assertEqual(frames[1][2]['target_frame']['source_seq'], 3)
        self.assertFalse(frames[2][2]['ready'])
        self.assertEqual(frames[4][2]['target_frame']['bridge_session_id'], 9)
        self.assertEqual(frames[5][2]['device_profile'], 'hand1_left')
        self.assertTrue(all(r[2]['no_motion_commands'] for r in frames))
