"""Native visual scene checks without a GL context, hardware, or SDK."""
import unittest

import mujoco as mj
import numpy as np
from PIL import Image

from device_profiles import PROFILES, load_native_model
from preview_finish import PreviewFinish


class PreviewFinishTests(unittest.TestCase):
    def test_backdrop_preserves_lit_pixels_and_is_not_modified_by_a_frame(self):
        finish = PreviewFinish(load_native_model('hand2_left'))
        image = Image.new('RGB', (8, 12))
        image.putpixel((3, 7), (48, 122, 194))
        finish.backdrop(image)
        self.assertEqual(image.getpixel((0, 0)), (37, 51, 72))
        self.assertEqual(image.getpixel((0, 11)), (21, 32, 50))
        self.assertEqual(image.getpixel((3, 7)), (48, 122, 194))
        blank = Image.new('RGB', image.size)
        finish.backdrop(blank)
        self.assertEqual(blank.getpixel((3, 7)), blank.getpixel((0, 7)))

    def test_only_visual_mesh_colors_change_on_each_native_model(self):
        for profile in PROFILES:
            with self.subTest(profile=profile):
                m = load_native_model(profile)
                before = {key: getattr(m, key).copy() for key in (
                    'geom_group', 'geom_contype', 'geom_conaffinity', 'body_quat',
                    'jnt_range', 'actuator_trnid', 'jnt_qposadr', 'actuator_ctrlrange')}
                collision = m.geom_group != 1
                hidden = m.geom_rgba[collision].copy()
                PreviewFinish(m)
                for key, value in before.items():
                    np.testing.assert_array_equal(getattr(m, key), value)
                np.testing.assert_array_equal(m.geom_rgba[collision], hidden)
                self.assertEqual((m.nq, m.nu, m.ngeom), (20, 20, 52))
                visible = m.geom_rgba[~collision]
                self.assertEqual(np.count_nonzero(visible[:, 2] - visible[:, 0] > .45), 5)
                self.assertEqual(np.count_nonzero(visible[:, 2] < .5), 5)

    def test_base_and_studio_lighting_stay_in_the_scene(self):
        for profile in reversed(PROFILES):
            with self.subTest(profile=profile):
                m = load_native_model(profile)
                finish = PreviewFinish(m)
                d = mj.MjData(m)
                mj.mj_forward(m, d)
                scene = mj.MjvScene(m, maxgeom=128)
                option = mj.MjvOption()
                option.geomgroup[0] = option.geomgroup[2] = 0
                option.sitegroup[:] = 0
                for _ in range(2):
                    mj.mjv_updateScene(m, d, option, None, mj.MjvCamera(),
                                       mj.mjtCatBit.mjCAT_ALL, scene)
                    before = scene.ngeom
                    finish.decorate(mj, scene)
                    self.assertEqual(scene.ngeom, before + 3)
                    self.assertEqual(scene.nlight, 3)
                    for i in range(before, scene.ngeom):
                        self.assertEqual(scene.geoms[i].type, mj.mjtGeom.mjGEOM_CYLINDER)
                        self.assertLess(scene.geoms[i].pos[2], 0)
                self.assertEqual(d.time, 0.)
                np.testing.assert_array_equal(d.qpos, m.qpos0)
