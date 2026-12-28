"""Exercise the console reader, local capture and offline HTTP paths without devices."""
import hashlib
import http.client
import io
import json
from http.server import ThreadingHTTPServer
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock

from console_server import Controller, Handler
from local_controller import LocalFiles

RID = 'd' * 32
SERIAL = 'TEST-HAND'
MAGIC = b'\x89MCAP0\r\n'


def sample(serials=(SERIAL,)):
    from mcap.writer import Writer
    f = io.BytesIO()
    w = Writer(f)
    w.start()
    schema = w.register_schema('JointStateFrame', 'jsonschema', b'{}')
    timeline = w.register_schema('ControlModeTimelineV1', 'jsonschema', b'{}')
    for serial in serials:
        stream = w.register_channel('/' + serial + '/joint_states', 'json', schema)
        mode = w.register_channel('/' + serial + '/joint_states/control_mode', 'json', timeline)
        for i, (name, unit) in enumerate([('MIT', 'A')] * 2 + [('MIT_V2', 'N*m')] * 2):
            stamp = 1700000000000000000 + i * 200000000
            data = dict(kind='snapshot', timestamp_ns=stamp, status='ok',
                        modes=[name] * 20, effort_units=[unit] * 20)
            w.add_message(mode, stamp, json.dumps(data).encode(), stamp)
            if i == 3:
                break
            row = dict(header=dict(timestamp_us=1000 + i, seq=i), num_joints=1,
                       joints=[dict(nid=1, position=.2, velocity=0., effort=.3)])
            w.add_message(stream, stamp + 100000000, json.dumps(row).encode(), 1000000 + i * 1000)
    w.finish()
    return f.getvalue()


class RecordingTransfer(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.reports = self.base / 'reports'
        self.client = Mock(agent_directory='/opt/test-controller', recording_session='a' * 16)
        self.controller = Controller(factory=Mock(return_value=self.client), reports=self.reports)
        self.controller.session_devices[0] = SERIAL
        self.source = self.base / 'source'
        self.source.mkdir()
        self.original = sample()
        self.files = LocalFiles(self.source)
        self.remote = self.source / 'feedback.mcap'
        self.remote.write_bytes(self.original)

        def route(path, mode):
            self.assertEqual((path, mode),
                             ('/opt/test-controller/sessions/' + 'a'*16 + '/' + RID + '/feedback.mcap', 'rb'))
            return self.remote.open(mode)
        self.files.open = Mock(side_effect=route)
        self.client.open_sftp.return_value = self.files
        self.report = dict(id=RID, frames=3, reason='stopped', device_id=SERIAL,
                           raw_feedback_location='/untrusted/feedback.jsonl',
                           mcap=dict(status='complete', file_size=len(self.original), device_id=SERIAL,
                                     sha256=hashlib.sha256(self.original).hexdigest(), available=True))
        self.local = self.reports / (RID + '.mcap')

    def accept(self, generation=0):
        self.controller.event(dict(type='report', report=self.report), generation, recording_client=self.client)
        meta = self.controller.state['sessions'][0]['mcap']
        deadline = time.monotonic() + 3
        while meta.get('copying') and time.monotonic() < deadline:
            time.sleep(.01)
        self.assertFalse(meta.get('copying'))
        return meta

    def test_transfer_and_restart_recompute_availability(self):
        self.assertTrue(self.accept()['available'])
        self.assertEqual(self.local.read_bytes(), self.original)
        self.client.open_sftp.assert_called_once()
        self.assertTrue(Controller(reports=self.reports).state['sessions'][0]['mcap']['available'])
        self.local.write_bytes(self.original[:-10] + b'XX' + MAGIC)
        self.assertFalse(Controller(reports=self.reports).state['sessions'][0]['mcap']['available'])
        self.local.unlink()
        self.assertFalse(Controller(reports=self.reports).state['sessions'][0]['mcap']['available'])

    def test_foreign_hand_late_report_cannot_replace_or_download(self):
        self.controller.session_devices[0] = 'OTHER'
        self.controller.event(dict(type='report', report=self.report), 0, recording_client=self.client)
        self.assertFalse(self.controller.state['sessions'])
        self.client.open_sftp.assert_not_called()
        self.assertFalse(self.local.exists())
        self.controller.session_devices[0] = SERIAL
        self.controller.feedback_sessions[0] = dict(serial=SERIAL,client=Mock())
        self.controller.event(dict(type='report', report=self.report), 0, recording_client=self.client)
        self.assertFalse(self.controller.state['sessions'])
        self.controller.feedback_sessions[0]['client'] = self.client
        self.assertTrue(self.accept()['available'])

    def test_retired_reader_finishes_own_session_and_cannot_revive_live_owner(self):
        self.controller.generation = 1
        self.controller.state.update(device_id='NEW', connection='connecting')
        self.controller.session_devices[1] = 'NEW'
        self.assertTrue(self.accept()['available'])
        self.assertEqual(self.controller.state['device_id'], 'NEW')
        self.assertEqual(self.controller.state['connection'], 'connecting')

    def test_replacement_report_id_and_destination_are_never_overwritten(self):
        self.assertTrue(self.accept()['available'])
        old = (self.reports / (RID + '.json')).read_bytes()
        self.report['frames'] = 9
        self.report['mcap']['sha256'] = '0'*64
        self.accept()
        self.controller.event(dict(type='report', report=dict(id=RID,frames=0,reason='delayed')), 0)
        self.assertEqual(self.client.open_sftp.call_count, 1)
        self.assertEqual(self.local.read_bytes(), self.original)
        self.assertEqual((self.reports / (RID + '.json')).read_bytes(), old)
        self.assertEqual(len(self.controller.state['sessions']), 1)

    def test_no_sdk_and_incomplete_file_keep_the_report(self):
        self.report['mcap'] = dict(status='unavailable', available=True)
        self.assertFalse(self.accept()['available'])
        self.client.open_sftp.assert_not_called()
        self.assertTrue((self.reports / (RID + '.json')).is_file())

    def test_corrupt_or_interrupted_copy_is_never_published(self):
        self.remote.write_bytes(self.original[:-10] + b'XX' + MAGIC)
        self.assertFalse(self.accept()['available'])
        self.assertFalse(self.local.exists())
        self.assertFalse(list(self.reports.glob('*.pending')))
        self.assertTrue(self.remote.exists())

    def test_open_failure_does_not_lose_report_or_close_live_client(self):
        self.client.open_sftp.side_effect = EOFError()
        self.assertFalse(self.accept()['available'])
        self.assertFalse(self.local.exists())
        self.assertTrue((self.reports / (RID + '.json')).exists())
        self.client.close.assert_not_called()

    def test_bad_fleet_directory_stays_unavailable(self):
        self.client.recording_session = '../other'
        self.assertFalse(self.accept()['available'])
        self.files.open.assert_not_called()

    def test_eof_does_not_close_original_transport_during_copy(self):
        used = []
        def delayed():
            time.sleep(.06)
            if self.client.close.called:
                raise EOFError
            used.append(True)
            return self.files
        self.client.open_sftp.side_effect = delayed
        line = 'WUJI_JSON:' + json.dumps(dict(type='report', report=self.report)) + '\n'
        stream = io.StringIO(line)
        stream.channel = Mock(closed=True)
        self.client.exec_command.return_value = io.StringIO(), stream, io.StringIO()
        self.controller.send = Mock()
        self.controller.read_session({}, 0)
        self.client.close.assert_called_once()
        self.assertEqual(used, [True])
        self.assertEqual(self.local.read_bytes(), self.original)

    def test_io_does_not_hold_state_lock_or_block_reader(self):
        release, started = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        def slow():
            started.set()
            release.wait(3)
            return self.files
        self.client.open_sftp.side_effect = slow
        t = threading.Thread(target=self.controller.event, args=(dict(type='report', report=self.report), 0),
                             kwargs=dict(recording_client=self.client))
        t.start()
        try:
            self.assertTrue(started.wait(2))
            t.join(.5)
            self.assertFalse(t.is_alive())
            self.assertTrue(self.controller.lock.acquire(timeout=.5))
            self.controller.lock.release()
            self.assertTrue(self.controller.state['sessions'][0]['mcap']['copying'])
        finally:
            release.set()
            t.join(3)
        for _ in range(200):
            if self.controller.state['sessions'][0]['mcap'].get('available'):
                break
            time.sleep(.01)
        self.assertEqual(self.local.read_bytes(), self.original)

    def serve(self):
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.server.controller = self.controller
        t = threading.Thread(target=self.server.serve_forever, args=(.02,), daemon=True)
        t.start()
        self.addCleanup(t.join)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def request(self, path, data=None, **headers):
        c = http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=5)
        h = {'Host': '127.0.0.1:8781', 'X-Console-Token': self.controller.csrf,
             'Content-Type': 'application/octet-stream', **headers}
        try:
            c.request('GET' if data is None else 'POST', path, body=data, headers=h)
            response = c.getresponse()
            return response.status, response.read(), response.headers
        finally:
            c.close()

    def test_download_scope_token_and_changed_content(self):
        self.serve()
        self.accept()
        url = '/api/recording?id=' + RID
        self.assertEqual(self.request(url, **{'X-Console-Token': 'x'})[0], 403)
        for path in (url + '&id=' + RID, url + '&path=x', '/api/recording?id=../x', '/api/recording'):
            self.assertEqual(self.request(path)[0], 400)
        status, data, h = self.request(url)
        self.assertEqual(status, 200)
        self.assertEqual(data, self.original)
        self.assertIn('feedback-' + RID + '.mcap', h['Content-Disposition'])
        self.local.write_bytes(self.original[:-10] + b'XX' + MAGIC)
        self.assertEqual(self.request(url)[0], 409)

    def test_loopback_replay_never_launches_controller(self):
        self.serve()
        url = '/api/offline-recording'
        code, data, _ = self.request(url, self.original)
        self.assertEqual(code, 200, data)
        decoded = json.loads(data)
        self.assertEqual(decoded['serial'], SERIAL)
        self.assertEqual(decoded['nids'], [1])
        self.assertEqual([row[3][0] for row in decoded['frames']], ['A', None, 'N*m'])
        self.assertEqual([row[0] for row in decoded['frames']], [0, .2, .4])
        for query, headers, expected in [
            ('', {'Origin': 'https://example.invalid'}, 403), ('', {'X-Console-Token': 'x'}, 403),
            ('', {'Content-Type': 'text/plain'}, 400), ('?serial=1&serial=2', {}, 400),
            ('?path=/test', {}, 400), ('?serial=bad', {}, 400),
        ]:
            self.assertEqual(self.request(url + query, self.original, **headers)[0], expected)
        self.assertEqual(self.request(url, self.original[:-2])[0], 400)
        many = sample((SERIAL, 'SECOND'))
        code, data, _ = self.request(url, many)
        self.assertEqual(code, 409)
        self.assertCountEqual(json.loads(data)['serials'], [SERIAL, 'SECOND'])
        self.assertEqual(json.loads(self.request(url + '?serial=SECOND', many)[1])['serial'], 'SECOND')
        self.controller.factory.assert_not_called()
        self.assertFalse(self.reports.exists())
        self.assertFalse(self.controller.state['motion_enabled'])
