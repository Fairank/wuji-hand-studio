"""Exercise the bundled hands and real MuJoCo solver without opening OpenGL."""
import base64
import io
import json
import unittest
from unittest.mock import patch

import numpy as np
from PIL import Image

import live_physics as live


class LivePhysicsTests(unittest.TestCase):
    def start(self, side):
        patcher = patch.object(live.mj, 'Renderer')
        renderer = patcher.start()
        self.addCleanup(patcher.stop)
        renderer.return_value.render.return_value = np.zeros((32, 48, 3), dtype=np.uint8)
        engine = live.LivePhysics(side)
        self.addCleanup(engine.close)
        scene = live.mj.MjvScene(engine.model, maxgeom=256)
        renderer.return_value.scene = scene
        def update(data, camera, scene_option):
            live.mj.mjv_updateScene(engine.model, data, scene_option, None, camera,
                                    live.mj.mjtCatBit.mjCAT_ALL, scene)
        renderer.return_value.update_scene.side_effect = update
        return engine, renderer

    def test_real_contact_travel_release_and_joint_telemetry_on_both_hands(self):
        for side in ('right', 'left'):
            with self.subTest(side=side):
                engine, renderer = self.start(side)
                frames = [engine.frame(.05, 'auto', 0, 0, 0, 1) for _ in range(40)]
                self.assertAlmostEqual(frames[-1]['time'], 2.)
                self.assertFalse(frames[0]['contact'])
                self.assertTrue(frames[19]['contact'])
                self.assertGreater(frames[19]['travel'], 3)
                self.assertFalse(frames[-1]['contact'])
                self.assertLess(frames[-1]['travel'], .3)
                for item in frames:
                    json.dumps(item, allow_nan=False)
                    self.assertEqual(len(item['target']), 20)
                    self.assertEqual(len(item['position']), 20)
                    self.assertGreaterEqual(item['travel'], 0.)
                self.assertFalse(np.allclose(frames[19]['position'], frames[19]['target']))
                self.assertFalse(any(w.number for w in engine.data.warning))
                renderer.assert_called_once()
                engine.close()

    def test_paused_orbit_reset_fractional_clock_and_cleanup(self):
        engine, renderer = self.start('right')
        initial = engine.frame(0, 'manual', .8, 0, 0, 1)
        self.assertEqual(initial['time'], 0)
        self.assertGreater(max(initial['target']), 0.)
        self.assertEqual(initial['position'], [0.] * 20)
        for _ in range(24):
            active = engine.frame(1/24, 'manual', .8, 0, 0, 1)
        self.assertAlmostEqual(active['time'], 1)
        self.assertEqual(active['amount'], .8)
        self.assertTrue(active['contact'])
        direction = renderer.return_value.scene.camera[0].forward.copy()
        paused = engine.frame(.1, 'paused', 0, 180, -50, 1.6)
        self.assertFalse(np.allclose(direction, renderer.return_value.scene.camera[0].forward))
        for key in ('time', 'target', 'position', 'amount', 'contact', 'travel'):
            self.assertEqual(active[key], paused[key])
        self.assertEqual(Image.open(io.BytesIO(base64.b64decode(paused['jpeg'], validate=True))).format, 'JPEG')
        resumed = engine.frame(.02, 'manual', 0, 0, 0, 1)
        self.assertAlmostEqual(resumed['time'], 1.02)
        reset = engine.frame(.1, 'paused', 1, 0, 0, 1, reset=True)
        self.assertEqual((reset['time'], reset['travel'], reset['amount'], reset['contact']), (0., 0., 0., False))
        self.assertEqual(reset['position'], [0.] * 20)
        engine.close()
        engine.close()
        renderer.return_value.close.assert_called_once()
        with self.assertRaises(RuntimeError):
            engine.frame(.05, 'auto', 0, 0, 0, 1)

    def test_bad_inputs_cannot_advance_physics_or_select_an_arbitrary_model(self):
        with self.assertRaises(ValueError):
            live.LivePhysics('../right')
        engine, _ = self.start('left')
        for index, value in enumerate((float('nan'), 'play', 2, 181, -51, 0, 1)):
            args = [.05, 'manual', .5, 0, 0, 1, False]
            args[index] = value
            with self.assertRaises(ValueError):
                engine.frame(*args)
        self.assertEqual(engine.data.time, 0)
