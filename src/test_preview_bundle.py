"""Boot preview contract. No graphics context, browser, SDK or hardware."""
import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as N
import unittest
from unittest.mock import patch

import mujoco as mj
import numpy as np

from device_profiles import load_native_model
import preview_bundle as bundle
from pose_view import PoseView, VirtualPoseSource
from view_camera import DEFAULT


class PreviewBundleTests(unittest.TestCase):
    def test_first_view_tracks_latest_profile_and_scope_without_waiting_for_gl(self):
        names = ('hand1_left', 'hand2_right', 'hand1_right', 'hand2_left')
        stills = {name: (name.encode(), [{'index': i, 'status': 'unmapped'} for i in range(20)])
                  for name in names}
        state = dict(camera=DEFAULT, camera_revision=3, glove={}, latest={'seq': 20})
        with patch.object(bundle, 'STILLS', stills), patch('threading.Thread.start'):
            root = PoseView(N(snapshot=state.copy))
            for name in (*names, names[0]):
                state['device_profile'] = {'id': name}
                image, meta = root.get(teleoperation='preview')
                self.assertEqual((image, meta['device_profile']), (name.encode(), name))
                self.assertTrue(meta['model_loading'] and meta['preview_only'] and meta['no_motion_commands'])
                self.assertEqual((meta['mode'], meta['active_joints'], meta['source_seq']), ('virtual_idle', 0, None))
                self.assertEqual(meta['camera_revision'], 3)
                self.assertIsNone(meta['feedback']['latest'])
                self.assertEqual(meta['joints'][0]['status'], 'unmapped')
                meta['joints'][0]['status'] = 'changed'
            self.assertIsNone(root.get()[0])
            self.assertIsNone(root.get(profile=names[0], display='preview')[0])
            for change in ({'camera':dict(DEFAULT, azimuth=45)}, {'display_selected':0},
                           {'device_profile':{'id':'unknown'}}, {'glove':{'busy':True}},
                           {'glove':{'connection':'receiving'}}, {'glove':{'connection':'connecting'}}):
                with self.subTest(change=change), patch.dict(state, change):
                    self.assertIsNone(root.get(teleoperation='preview')[0])
            root.virtual_view.meta = {'mode':'error', 'ready':False}
            self.assertIsNone(root.get(teleoperation='preview')[0])

    def test_worker_wins_race_against_initial_snapshot(self):
        def snapshot():
            view.jpeg, view.meta = b'new', dict(mode='glove_preview', ready=False)
            return dict(device_profile={'id':'hand1_left'})
        with patch('threading.Thread.start'), patch.object(bundle, 'STILLS', {'hand1_left':(b'old', [])}):
            view = PoseView(VirtualPoseSource(N(snapshot=snapshot)))
            image, meta = view.get()
            self.assertEqual((image, meta['mode'], meta['ready']), (b'new', 'glove_preview', False))
            self.assertNotIn('model_loading', meta)

    def test_native_axes_match_and_unverified_bytes_never_reach_loader(self):
        name = 'hand1_right'
        original = load_native_model(name)
        buf = np.empty(mj.mj_sizeModel(original), dtype=np.uint8)
        mj.mj_saveModel(original, None, buf)
        with TemporaryDirectory() as folder, patch.object(bundle, '_DIRECTORY', Path(folder)), \
             patch.object(bundle, 'VERSION', mj.__version__), \
             patch.object(bundle, 'MODELS', {name:(len(buf), hashlib.sha256(buf).hexdigest())}), \
             patch('device_profiles.load_native_model', return_value=original) as fallback:
            path = Path(folder) / (name + '.mjb')
            path.write_bytes(buf)
            model = bundle.virtual_model(name)
            fallback.assert_not_called()
            self.assertEqual(model.names, original.names)
            for field in ('mesh_vert','jnt_range','actuator_trnid','actuator_ctrlrange','qpos0'):
                np.testing.assert_array_equal(getattr(model,field), getattr(original,field))
            with patch('mujoco.MjModel.from_binary_path', side_effect=TypeError('incompatible loader')):
                self.assertIs(bundle.virtual_model(name), original)
            with patch('mujoco.MjModel.from_binary_path') as binary:
                with patch.object(bundle, 'VERSION', 'different'):
                    self.assertIs(bundle.virtual_model(name), original)
                buf[-1] ^= 1
                path.write_bytes(buf)
                self.assertIs(bundle.virtual_model(name), original)
                path.write_bytes(b'short')
                self.assertIs(bundle.virtual_model(name), original)
                path.unlink()
                self.assertIs(bundle.virtual_model(name), original)
                binary.assert_not_called()
            with self.assertRaises(ValueError):
                bundle.virtual_model('../hand1_right')
            self.assertEqual(fallback.call_count, 5)
