"""Check image adaptation and camera diagnostics without a capture device."""
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock

import numpy as np

import vision_camera as camera


class CameraQuality(unittest.TestCase):
    def test_adaptation_is_current_frame_only_and_protects_highlights(self):
        # Per-axis measurements are mean absolute first and second differences.
        crisp = ((3., 4.), (4., 5.))
        def report(mean, bright):
            return camera.quality_report(mean, bright, crisp)
        dim = report(15., 52)
        self.assertEqual(dim['gain'], 4.)
        self.assertTrue(dim['enhanced'])
        self.assertEqual(dim['light'], 15.)
        self.assertEqual(dim['sharpness'], 4.5)
        self.assertLessEqual(report(35., 160)['gain'], 1.5)
        for mean, bright in ((0., 0), (1., 5), (35., 252), (103., 163), (255., 255)):
            with self.subTest(mean=mean):
                normal = report(mean, bright)
                self.assertFalse(normal['enhanced'])
                self.assertFalse(normal['blurred'])
                self.assertEqual(normal['gain'], 1.)
        self.assertEqual(dim, report(15., 52))

    def test_flat_scenes_and_both_directions_of_smear(self):
        for axes, expected in [
            (((0., 0.), (0., 0.)), False),
            (((3., 1.), (4., 5.)), True),
            (((4., 5.), (3., 1.)), True),
            (((5., 6.), (3., 4.)), False),
        ]:
            with self.subTest(axes=axes):
                info = camera.quality_report(105, 225, axes)
                self.assertEqual(info['blurred'], expected)
                self.assertEqual(info['enhanced'], expected)

    def test_packet_distinguishes_no_hand_from_ambiguous_pair(self):
        empty = NS(handedness=[], hand_landmarks=[], hand_world_landmarks=[])
        self.assertFalse(camera.packet(1, 1., b'jpeg', empty)['ambiguous'])
        labels = [[NS(category_name='Left', score=.96)]] * 2
        points = [[NS(x=.25, y=.5, z=0.)] * 21] * 2
        duplicate = NS(handedness=labels, hand_landmarks=points, hand_world_landmarks=points)
        frame = camera.packet(2, 2., b'jpeg', duplicate)
        self.assertTrue(frame['ambiguous'])
        self.assertEqual(frame['hands'], [])

    def test_single_inference_preserves_stamp_and_exposure_diagnostics(self):
        cv = Mock()
        raw = np.full((48, 64, 3), 12, dtype=np.uint8)
        lit = raw * 4
        cv.cvtColor.side_effect = [raw[:, :, 0], lit]
        cv.mean.side_effect = lambda mat: (float(mat.mean()),)
        cv.absdiff.side_effect = lambda a, b: np.abs(a-b)
        cv.Sobel.return_value = np.zeros((48, 64), dtype=np.int16)
        cv.convertScaleAbs.side_effect = lambda mat, alpha=1: (np.abs(mat)*alpha).astype(np.uint8)
        cv.calcHist.return_value = np.bincount(raw[:, :, 0].ravel(), minlength=256)
        cv.imencode.return_value = True, b'jpeg'
        mp = Mock()
        det = Mock()
        det.detect_for_video.return_value = NS(handedness=[], hand_landmarks=[],
                                                hand_world_landmarks=[])
        row = camera.detect(cv, mp, det, (6, 12.5, 0, raw), 147)
        self.assertEqual((row['seq'], row['captured']), (6, 12.5))
        self.assertEqual(row['quality']['light'], 12.)
        self.assertEqual(row['quality']['gain'], 4.)
        det.detect_for_video.assert_called_once_with(mp.Image.return_value, 147)
        np.testing.assert_array_equal(cv.cvtColor.call_args.args[0], lit)
        np.testing.assert_array_equal(raw, np.full_like(raw, 12))


if __name__ == '__main__':
    unittest.main()
