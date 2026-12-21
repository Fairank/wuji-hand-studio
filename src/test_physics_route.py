"""The simulation endpoint accepts no controller verbs and owns no device."""
import io
import json
import os
from types import SimpleNamespace
import threading
import unittest
from unittest.mock import Mock,patch

from console_server import ConsoleHTTPServer, Handler, ORIGIN

class LivePhysicsRoute(unittest.TestCase):
    def setUp(self):
        self.controller=SimpleNamespace(lock=threading.RLock(),csrf='test',action=Mock(side_effect=AssertionError('physical API')))
        self.server=object.__new__(ConsoleHTTPServer)
        self.server.controller=self.controller
        self.worker=Mock()
        self.server._live_physics=self.worker
        self.session='1'*32
        self.payload=dict(action='open',side='right',session=self.session)
        self.worker.request.return_value=dict(ok=True,session=self.session)
    def request(self,payload=None,**extra):
        raw=json.dumps(payload or self.payload).encode()
        r=object.__new__(Handler)
        r.path='/api/live-physics'
        r.server=self.server
        r.headers={'Content-Type':'application/json','Content-Length':str(len(raw)),'Origin':ORIGIN,'X-Console-Token':'test',**extra}
        r.rfile=io.BytesIO(raw)
        r.allowed_host=lambda:True
        r.reply=Mock()
        Handler.do_POST(r)
        self.controller.action.assert_not_called()
        r.reply.assert_called_once()
        return r.reply.call_args.args
    def test_no_desktop_controller_actions(self):
        code,result=self.request()
        self.assertEqual((code,result),(200,dict(ok=True,session=self.session)))
        self.worker.request.assert_called_once_with(self.payload)
    def test_existing_controller_token_origin_and_task_guards(self):
        for h in [{'X-Console-Token':'old'},{'Origin':'null'},{'Content-Type':'text/plain'},
                  {'X-Task-Id':'2'*24,'X-Task-Context':'3'*64},{'Content-Length':'5000'}]:
            self.assertGreaterEqual(self.request(**h)[0],400)
        with patch.dict(os.environ,WUJI_FLEET_PARENT=ORIGIN):
            self.assertGreaterEqual(self.request()[0],400)
        self.worker.request.assert_not_called()
    def test_shutdown_prevents_new_open_but_permits_close(self):
        self.controller.desktop_closing=True
        self.assertGreaterEqual(self.request()[0],400)
        self.worker.request.assert_not_called()
        self.assertEqual(self.request(dict(action='close',session=self.session))[0],200)
    def test_lazy_server_close_and_propagated_validation(self):
        self.worker.request.side_effect=ValueError('Session retired')
        self.assertEqual(self.request()[0],400)
        with patch('http.server.ThreadingHTTPServer.server_close'):
            self.server.server_close()
        self.worker.shutdown.assert_called_once()
        self.assertGreaterEqual(self.request()[0],400)
    def test_never_route_device_commands(self):
        self.assertGreaterEqual(self.request(dict(name='hardware_stop'))[0],400)
        self.worker.request.assert_not_called()
