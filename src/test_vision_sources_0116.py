"""DirectShow source selection with synthetic endpoints, no camera, SDK or device."""
import io
import json
import os
import subprocess
import sys
import threading
import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

import vision_camera as worker
import vision_input as inputs
import vision_service as api


def endpoint(index, path, name='USB Camera'):
    return NS(index=index, path=path, name=name)


ROW = dict(name='外接 Camera', index=10, id='a'*64)
SELECTOR = dict(index=ROW['index'], id=ROW['id'])
OPEN = dict(name='open', camera=SELECTOR, run='f'*32, side='right',
            settings=dict(amplitude=.5, sensitivity=1., smoothing=.4))


class Sources(unittest.TestCase):
    def test_list_uses_only_directshow_never_loading_inference_or_opening(self):
        rows = [endpoint(0, 'private-A'), endpoint(1, 'private-B')]
        enumerate_cameras = Mock(return_value=rows)
        fake = {'cv2_enumerate_cameras': NS(enumerate_cameras=enumerate_cameras),
                'cv2_enumerate_cameras.windows_backend': NS(CAP_DSHOW=700)}
        with patch.dict(sys.modules, fake), patch.object(sys, 'argv', ['worker', '--list-cameras']), \
                patch.object(worker, 'model_bytes') as model, patch.object(worker, 'capture') as capture, \
                patch.object(sys, 'stdout', new_callable=io.StringIO) as out:
            self.assertEqual(worker.main(), 0)
        model.assert_not_called()
        capture.assert_not_called()
        enumerate_cameras.assert_called_once_with(700)
        self.assertNotIn('private', out.getvalue().lower())
        choices = json.loads(out.getvalue())['cameras']
        self.assertEqual([x['index'] for x in choices], [0, 1])
        self.assertNotEqual(choices[0]['id'], choices[1]['id'])
        self.assertRegex(choices[0]['id'], r'^[a-f0-9]{64}$')
        self.assertEqual(choices[0]['id'], worker.camera_choices([endpoint(3, 'PRIVATE-A')])[0]['id'])

    def test_ambiguous_and_missing_identity_never_become_named_choices(self):
        self.assertEqual(worker.camera_choices([]), [])
        rows = [endpoint(0, 'a'), endpoint(1, 'A'), endpoint(2, None),
                endpoint(3, 'source'), endpoint(3, 'other')]
        self.assertEqual(worker.camera_choices(rows), [])
        self.assertEqual(worker.camera_choices([endpoint(4, 'unique', r'\\?\device')])[0]['name'], 'Camera')
        with self.assertRaises(worker.CameraError):
            worker.run(NS(camera_id='a'*64, camera=None, list_cameras=True))

    def test_replacement_or_reorder_before_and_during_open_never_delivers_pixels(self):
        old = [endpoint(0, 'old'), endpoint(1, 'new')]
        changed = [endpoint(0, 'new'), endpoint(1, 'old')]
        identity = worker.camera_choices(old)[0]['id']
        for scans, opened in [([changed], 0), ([[]], 0), ([old, changed], 1), ([old, []], 1)]:
            with self.subTest(scans=scans), patch.object(worker, 'directshow_cameras', side_effect=scans):
                dev = Mock()
                cv = NS(CAP_DSHOW=700, VideoCapture=Mock(return_value=dev))
                stream = worker.Latest()
                worker.capture(cv, stream, 0, identity)
                self.assertEqual(cv.VideoCapture.call_count, opened)
                self.assertEqual(dev.release.call_count, opened)
                dev.read.assert_not_called()
                self.assertEqual(stream.sequence, 0)
                self.assertIn('Camera changed', stream.error)

    def test_verified_source_reads_then_disconnects_no_fallback(self):
        rows = [endpoint(7, 'source')]
        stream = worker.Latest()
        dev = Mock()
        dev.read.side_effect = [(True, 'frame'), (False, None)]
        cv = NS(CAP_DSHOW=700, VideoCapture=Mock(return_value=dev))
        with patch.object(worker, 'directshow_cameras', return_value=rows) as discover:
            worker.capture(cv, stream, 7, worker.camera_choices(rows)[0]['id'])
        self.assertEqual(discover.call_count, 2)
        cv.VideoCapture.assert_called_once_with(7, 700)
        dev.release.assert_called_once()
        self.assertEqual(stream.sequence, 1)
        self.assertIsNone(stream.frame)


class CameraComponent(unittest.TestCase):
    def test_valid_selectors_and_pipeline_use_exact_arguments(self):
        for key, args in [(None, []), (0, ['--camera', '0']), (9, ['--camera', '9']),
                          (SELECTOR, ['--camera', '10', '--camera-id', 'a'*64])]:
            self.assertEqual(api.validate(dict(OPEN, camera=key)), 'open')
            runtime = NS(args=lambda argv: argv, PYTHON='sdk', registered=lambda: True)
            pipeline = inputs.Pipeline()
            with patch.dict(sys.modules, {'managed_runtime': runtime}), \
                    patch.object(inputs, 'camera_executable', return_value='verified'), \
                    patch.object(pipeline, 'launch', return_value=NS(stdout=io.BytesIO(b'ready\n'))) as launch:
                pipeline.start(key, threading.Event())
            launch.assert_called_with(['verified'] + args)

    def test_malformed_selector_is_never_automatic(self):
        for value in [False, 10, -1, '0', {}, [], ROW, dict(SELECTOR, index=True),
                      dict(SELECTOR, index=256), dict(SELECTOR, index=1.0),
                      dict(SELECTOR, id='A'*64), dict(SELECTOR, id='a'*63), dict(SELECTOR, id=None)]:
            with self.subTest(source=value), self.assertRaises(ValueError):
                api.validate(dict(OPEN, camera=value))
        with self.assertRaises(ValueError):
            api.validate(dict(name='cameras', run=OPEN['run']))

    def test_component_must_verify_before_launch(self):
        with patch.object(sys, 'platform', 'win32'), patch('vision_payload.verify', side_effect=ValueError('private')), \
                patch('windows_process_job.OwnedProcess') as launch:
            with self.assertRaises(ValueError) as error:
                inputs.CameraCatalog().read()
            self.assertNotIn('private', str(error.exception))
            launch.assert_not_called()

    def test_scan_launch_uses_job_omits_capability_and_reaps(self):
        job = Mock()
        job.close.return_value = True
        job.process = NS(stdout=io.BytesIO(json.dumps(dict(cameras=[ROW])).encode()), wait=Mock(return_value=0))
        with patch.object(inputs, 'camera_executable', return_value='verified'), \
                patch.dict(os.environ, {'WUJI_FLEET_OWNER_TOKEN': 'private'}), \
                patch('windows_process_job.OwnedProcess', return_value=job) as launch:
            self.assertEqual(inputs.CameraCatalog().read(), dict(cameras=[ROW]))
        self.assertEqual(launch.call_args.args, (['verified', '--list-cameras'],))
        self.assertNotIn('WUJI_FLEET_OWNER_TOKEN', launch.call_args.kwargs['env'])
        self.assertIs(launch.call_args.kwargs['stdin'], subprocess.DEVNULL)
        job.process.wait.assert_called_once_with(timeout=5)
        job.close.assert_called_once()

    def test_output_limits_reject_extra_fields_duplicates_and_paths(self):
        self.assertEqual(inputs._camera_rows(b'{"cameras":[]}'), dict(cameras=[]))
        for rows in [[ROW, dict(ROW, index=1)], [ROW, dict(ROW, id='b'*64)],
                     [dict(ROW, path='secret')], [dict(ROW, name=r'\\?\private')], [None]]:
            with self.assertRaises(ValueError):
                inputs._camera_rows(json.dumps(dict(cameras=rows)).encode())
        with self.assertRaises(ValueError):
            inputs._camera_rows(b'{"cameras":[]}' + b' '*65536)

    def test_timeout_and_failed_cleanup_retain_exact_owner_for_retry(self):
        job = Mock()
        job.close.side_effect = [False, True]
        job.process = NS(stdout=io.BytesIO(), wait=Mock(side_effect=subprocess.TimeoutExpired('scan', 5)))
        good = Mock()
        good.close.return_value = True
        good.process = NS(stdout=io.BytesIO(b'{"cameras":[]}'), wait=Mock(return_value=0))
        catalog = inputs.CameraCatalog()
        with patch.object(inputs, 'camera_executable', return_value='verified'), \
                patch.object(inputs, '_owned_process', side_effect=[job, good]):
            with self.assertRaisesRegex(RuntimeError, 'unconfirmed'):
                catalog.read()
            self.assertIs(catalog.owner, job)
            self.assertEqual(catalog.read(), dict(cameras=[]))
            self.assertIsNone(catalog.owner)
            self.assertEqual(job.close.call_count, 2)


class CameraAPI(unittest.TestCase):
    def test_scan_requires_main_token_and_same_origin(self):
        service = api.VisionService(None)
        service.catalog.read = Mock(return_value=dict(cameras=[ROW]))
        c = NS(lock=threading.Lock(), csrf='token')
        server = NS(controller=c, _vision=service)
        payload = b'{"name":"cameras"}'
        headers = {'Content-Length': str(len(payload)), 'Content-Type': 'application/json'}
        h = NS(server=server, path='/api/vision', headers=headers, rfile=io.BytesIO(payload),
               reply=lambda status, body: (status, body), allowed_host=lambda: True)
        with patch.dict(os.environ, {'WUJI_FLEET_PARENT': ''}):
            self.assertEqual(api.handle(h, 'here', 'here', 1)[0], 403)
            headers['X-Console-Token'] = c.csrf
            self.assertEqual(api.handle(h, 'other', 'here', 1)[0], 403)
            with patch.dict(os.environ, {'WUJI_FLEET_PARENT': 'here'}):
                self.assertEqual(api.handle(h, 'here', 'here', 1)[0], 403)
            self.assertEqual(api.handle(h, 'here', 'here', 1), (200, dict(ok=True, vision=dict(cameras=[ROW]))))
        service.catalog.read.assert_called_once()
        self.assertFalse(service.run)
        self.assertFalse(service.used)

    def test_active_session_blocks_scan_and_late_result_is_discarded(self):
        service = api.VisionService(None)
        service.run = OPEN['run']
        with patch.object(service.catalog, 'read') as read:
            with self.assertRaises(ValueError):
                service.command(dict(name='cameras'))
            read.assert_not_called()
        service.run = ''
        start, release = threading.Event(), threading.Event()
        result = []
        def delayed():
            start.set()
            release.wait(2)
            return dict(cameras=[ROW])
        def scan():
            try:
                result.append(service.command(dict(name='cameras')))
            except ValueError as error:
                result.append(str(error))
        with patch.object(service.catalog, 'read', side_effect=delayed):
            thread = threading.Thread(target=scan, daemon=True)
            thread.start()
            try:
                self.assertTrue(start.wait(1))
                self.assertTrue(service.lock.acquire(timeout=.5))
                try:
                    service.shutdown()
                finally:
                    service.lock.release()
            finally:
                release.set()
                thread.join(2)
        self.assertEqual(len(result), 1)
        self.assertIn('Camera session changed', result[0])
