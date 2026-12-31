"""Prepare only renderer code. A fresh owned glove authorizes the live stream."""
from types import SimpleNamespace
import json
from unittest import TestCase
from unittest.mock import Mock,patch
from urllib.parse import urlsplit
import official_viewer as viewer


class PrepareTests(TestCase):
    def setUp(self):
        self.serial='WG1_TEST'
        self.session='7'*32
        self.row=dict(phase='starting',backend='windows_native',session_id=self.session,
                      device=dict(sn=self.serial,device_type='wuji_glove',handedness='right'))
        self.viz=Mock()
        self.viz.reserve_renderer.return_value=7001
        self.viz.activate_renderer.return_value=7001
        self.server=SimpleNamespace(server_address=('127.0.0.1',8123),preparations={})
        self.stub=patch.object(viewer,'_resources',return_value=self.server)
        self.stub.start()
        self.addCleanup(self.stub.stop)

    def register(self):
        value=viewer.prepare_url(self.viz,self.row,8790)
        self.assertTrue(value.startswith('http://127.0.0.1:8123/prepare/'))
        self.assertNotIn(self.session,value)
        return urlsplit(value).path.split('/')[-1]

    def test_only_explicit_windows_glove_start(self):
        for change in [dict(phase='running'),dict(error='bad'),dict(session_id='bad'),
                       dict(backend='macos_native'),dict(device={'sn':'WH2_test'})]:
            self.assertIsNone(viewer.prepare_url(self.viz,{**self.row,**change},8790))
        ticket=self.register()
        self.assertEqual(ticket,self.register())
        shell=(b'<script src="re_viewer.js"></script> wasm_with_progress(); new URLSearchParams(window.location.search)'
               b'.then(on_app_started) window.parent.postMessage("READY", "*"); function on_wasm_error(error) {')
        with patch.object(viewer,'asset',return_value=(shell,'text/html')):
            html,_,policy=viewer._prepared_resource(self.server,'prepare',ticket)
        self.viz.reserve_renderer.assert_called_once_with(self.session,self.serial)
        self.assertIn(b'127.0.0.1:7001/proxy',html)
        self.assertIn(b'get_active_recording_id()',html)
        self.assertIn(b'data.session!==',html)
        self.assertNotIn(b'window.location.search',html)
        self.assertIn("connect-src 'self' http://127.0.0.1:7001;",policy)
        self.assertNotIn('127.0.0.1:*',policy)
        self.viz.activate_renderer.assert_not_called()

    def test_live_rechecks_owner_and_binds_only_reported_port(self):
        ticket=self.register()
        body,_,policy=viewer._prepared_resource(self.server,'live',ticket)
        self.viz.activate_renderer.assert_called_once_with(self.session,self.serial,'right')
        self.assertEqual(json.loads(body),{'port':7001})
        self.assertIn("connect-src 'self';",viewer.content_security_policy({8790}))
        with self.assertRaises(ValueError):viewer._prepared_resource(self.server,'live',ticket)

    def test_expiry_replacement_and_unverified_stream_fail_closed(self):
        ticket=self.register()
        with patch.object(viewer.time,'monotonic',return_value=10**12):
            with self.assertRaises(ValueError):viewer._prepared_resource(self.server,'prepare',ticket)
        viewer.prepare_url(self.viz,{**self.row,'session_id':'0'*32},8790)
        with self.assertRaises(ValueError):viewer._prepared_resource(self.server,'live',ticket)
        self.viz.activate_renderer.assert_not_called()
        self.viz.activate_renderer.side_effect=ValueError('Stale owner')
        ticket=self.register()
        with self.assertRaisesRegex(ValueError,'Stale owner'):viewer._prepared_resource(self.server,'live',ticket)
        with self.assertRaises(ValueError):viewer._prepared_resource(self.server,'live',ticket)
        self.viz.activate_renderer.assert_called_once()

    def test_no_phantom_server_after_thread_start_failure(self):
        with patch.object(viewer,'_server',None),patch.object(viewer,'ThreadingHTTPServer') as server,\
                patch.object(viewer.threading.Thread,'start',side_effect=RuntimeError('thread unavailable')):
            with self.assertRaises(RuntimeError):self.stub.temp_original(8790)
            self.assertIsNone(viewer._server)
            server.return_value.server_close.assert_called_once()
