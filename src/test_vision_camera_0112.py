"""Vision worker checks use synthetic camera + inference objects, no live capture."""
import math
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

import vision_camera as cam


def fake_results(sides=('Left', 'Right')):
    return NS(handedness=[[NS(category_name=side, score=.95)] for side in sides],
              hand_landmarks=[[NS(x=.2 + j*.01, y=.6) for j in range(21)] for _ in sides],
              hand_world_landmarks=[[NS(x=j*.004, y=.03, z=.01) for j in range(21)] for _ in sides])


class CameraProtocol(unittest.TestCase):
    def test_color_preferred_and_explicit_selection_exact(self):
        cameras = [NS(name='USB IR UVC WebCam', index=0), NS(name='USB2.0 FHD UVC WebCam', index=1)]
        self.assertEqual(cam.select_camera(cameras, None), 1)
        self.assertEqual(cam.select_camera(cameras[::-1], 1), 1)
        self.assertEqual(cam.select_camera(cameras, 0), 0)
        for rows, index in [([], None), (cameras[:1], None), (cameras, 2), (cameras, -1)]:
            with self.subTest(index=index), self.assertRaises(cam.CameraError):
                cam.select_camera(rows, index)

    def test_mirror_preview_only(self):
        frame = cam.packet(6, 99.983, b'image', fake_results())
        self.assertEqual((frame['seq'], frame['captured'], frame['type']), (6, 99.983, 'frame'))
        self.assertEqual(frame['image'], 'aW1hZ2U=')
        self.assertEqual([x['side'] for x in frame['hands']], ['left', 'right'])
        left = frame['hands'][0]
        self.assertEqual((len(left['points']), len(left['landmarks'])), (21, 21))
        self.assertEqual(left['points'][2], [.008, .03, .01])
        self.assertEqual(left['landmarks'][0], [.8, .6])
        self.assertEqual(left['score'], .95)
        self.assertEqual(cam.packet(7, 100., b'image', fake_results(()))['hands'], [])

    def test_malformed_or_ambiguous_pair_has_no_target(self):
        for key, value in [('category_name', 'Left'), ('category_name', 'Unknown'),
                           ('score', math.nan), ('score', 1.5)]:
            bad = fake_results()
            setattr(bad.handedness[1][0], key, value)
            self.assertEqual(cam.extract_hands(bad), [])
        bad = fake_results()
        bad.hand_world_landmarks[0][4].x = math.inf
        self.assertEqual(cam.extract_hands(bad), [])
        bad = fake_results()
        bad.hand_world_landmarks.pop()
        self.assertEqual(cam.extract_hands(bad), [])
        bad = fake_results()
        bad.hand_landmarks[0].pop()
        self.assertEqual(cam.extract_hands(bad), [])

    def test_latest_frame_replaces_old_and_no_duplicate_on_timeout(self):
        stream = cam.Latest()
        stream.put(100., 10., 'first')
        stream.put(101., 11., 'second')
        self.assertEqual(stream.get(0, 0), (2, 101., 11., 'second'))
        with self.assertRaises(cam.CameraError):
            stream.get(2, 0)
        stream.fail('lost')
        with self.assertRaisesRegex(cam.CameraError, 'lost'):
            stream.get(1, 0)

    def test_camera_failure_releases_handle(self):
        released = []
        dev = NS(isOpened=lambda: True, read=lambda: (False, None),
                 release=lambda: released.append(1))
        cv = NS(CAP_DSHOW=700, VideoCapture=lambda *args: dev)
        stream = cam.Latest()
        cam.capture(cv, stream, 2)
        self.assertEqual(released, [1])
        with self.assertRaises(cam.CameraError):
            stream.get(0, 0)

    def test_read_error_discards_pending_capture(self):
        frames = iter([(True, 'first'), (False, None)])
        dev = NS(isOpened=lambda: True, read=lambda: next(frames), release=lambda: None)
        stream = cam.Latest()
        cam.capture(NS(CAP_DSHOW=700, VideoCapture=lambda *_: dev), stream, 0)
        self.assertEqual(stream.sequence, 1)
        self.assertIsNone(stream.frame)
        with self.assertRaises(cam.CameraError):
            stream.get(0, 0)

    def test_stopped_reader_does_not_consume_device_frames(self):
        released = []
        dev = NS(isOpened=lambda: True, read=lambda: self.fail('reader stopped'),
                 release=lambda: released.append(True))
        stream = cam.Latest()
        stream.stop.set()
        cam.capture(NS(CAP_DSHOW=700, VideoCapture=lambda *_: dev), stream, 0)
        self.assertEqual(released, [True])
        self.assertEqual(stream.sequence, 0)

    def test_corrupt_model_rejected_before_inference(self):
        with patch.object(cam.Path, 'read_bytes', return_value=b'bad'):
            with self.assertRaises(cam.CameraError):
                cam.model_bytes()


if __name__ == '__main__':
    unittest.main()
