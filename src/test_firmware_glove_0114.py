"""Anonymized 12.21 glove check format. No hardware or firmware writer."""
import json
import unittest

from device_versions import parse_official_check_json
from test_firmware_service import FakeHost

SN='WG1KA00000000001'
HINT='wuji firmware update --sn '+SN


def body(**fields):
    row=dict(device_type='wuji_glove',sn=SN,current_version='1.0.4',latest_version='1.2.1',
             status='update_available',hint=HINT,error=None)
    row.update(fields)
    return json.dumps(dict(devices=[row],next_command=HINT))


class GloveReport(unittest.TestCase):
    def read(self,raw,automatic=False):
        fake=FakeHost()
        fake.cli['version']='2026.12.21'
        fake.row.update(sn=SN,serial=SN,kind='glove',generation='glove1',model='Wuji Glove 1',address='udp://192.168.2.101:50001')
        fake.results=[dict(stdout=raw,stderr='',returncode=0,exited=True)]
        service=fake.service(refresh_device=fake.device)
        service.start_check(SN,notification_only=automatic,**({} if automatic else {'request_id':'4'*32}))
        service.thread.join(3)
        self.assertFalse(service.thread.is_alive())
        self.assertEqual(len(fake.calls),1)
        self.assertFalse(fake.calls[0][1]['mutating'] or fake.calls[0][1]['interactive'])
        return service.snapshot()

    def test_modern_glove_hint_is_not_an_instruction(self):
        state=self.read(body())
        self.assertEqual(state['phase'],'available',state['error'])
        self.assertEqual(state['current_version'],'1.0.4')
        self.assertEqual(state['target_version'],'1.2.1')
        self.assertTrue(state['can_guided_upgrade'])
        self.assertFalse(state['can_rollback'])
        self.assertNotIn('hint',state['notification'])
        self.assertNotIn('hint',state['preview'])

    def test_reminder_is_display_only_and_current_status_accepts_null_hint(self):
        status=self.read(body(),True)
        self.assertEqual(status['phase'],'available')
        self.assertFalse(status['can_upgrade'] or status['can_guided_upgrade'])
        report=json.loads(body(current_version='1.2.1',status='up_to_date',hint=None))
        report['next_command']=None
        state=self.read(json.dumps(report))
        self.assertEqual(state['phase'],'up_to_date')
        self.assertFalse(state['can_upgrade'])

    def test_changed_serial_broader_commands_errors_and_invalid_fields_stay_rejected(self):
        for extra in (dict(sn='OTHER'),dict(device_type='wuji_hand_2'),dict(status='up_to_date'),
                      dict(latest_version='1.0.3'),dict(error={'code':4}),dict(unknown=True),
                      dict(hint=True),dict(hint={'command':HINT}),dict(hint=HINT+'\n'),
                      dict(hint='wuji firmware update --all'),dict(hint=HINT+'X')):
            with self.subTest(extra=extra):
                self.assertIsNone(parse_official_check_json(body(**extra),SN,'wuji_glove'))
                self.assertFalse(self.read(body(**extra))['can_upgrade'])
        for raw in (body().replace('"hint":','"hint": null, "hint":'),
                    body(hint=None).replace('"next_command": "'+HINT,'"next_command": "'+HINT+'Y'),
                    body().replace('"next_command": "'+HINT,'"next_command": "'+HINT+'Y')):
            self.assertFalse(self.read(raw)['can_upgrade'])
