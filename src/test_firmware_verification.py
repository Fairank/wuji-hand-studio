"""Post-upgrade readback with synthetic official envelopes; never opens hardware."""
import json
import threading
import unittest

from firmware_service import ReadOnlyQueryUnconfirmed
from test_firmware_service import FakeHost, SN


def report(current='2.5.0',latest='2.5.1',*,serial=SN,kind='wuji_hand_2'):
    row=dict(sn=serial,device_type=kind,current_version=current,latest_version=latest,
             status='up to date' if current==latest else 'update available',error=None)
    return dict(exited=True,returncode=0,stdout=json.dumps(dict(devices=[row])),stderr='')


class FirmwareVerificationTests(unittest.TestCase):
    def setUp(self):
        self.host=FakeHost();self.service=self.host.service()

    def join(self):
        self.service.thread.join(3)
        self.assertFalse(self.service.thread.is_alive())
        return self.service.snapshot()

    def prepare(self):
        self.host.results=[report()]
        self.service.start_check(SN);state=self.join()
        self.assertEqual(state['phase'],'available')
        return state['preview']['token']

    def run_upgrade(self,after):
        token=self.prepare()
        self.host.results=[dict(exited=True,returncode=0,stdout='Official session ended',stderr=''),after]
        self.service.start_upgrade(token,confirmed=True)
        return self.join()

    def test_hand_refresh_must_match_checked_identity_and_route(self):
        self.host.row.update(address='10.0.0.3',transport='udp')
        for change in (dict(sn='WH2JA01000000002'),dict(address='10.0.0.4'),dict(side='left'),
                       dict(generation='hand1'),dict(conflict=True,selectable=False),dict(stale=True)):
            with self.subTest(change=change):
                token=self.prepare()
                self.service.refresh_device=lambda sn:dict(self.host.device(sn),**change)
                with self.assertRaises(ValueError):self.service.start_upgrade(token,confirmed=True)
                self.assertFalse(self.service.snapshot()['locked'])
                self.assertFalse(any(options['interactive'] for _,options in self.host.calls))
                with self.assertRaises(ValueError):self.service.start_upgrade(token,confirmed=True)

    def test_well_formed_check_for_wrong_device_or_multiple_hands_is_not_legacy(self):
        from test_device_versions import table
        mixed=report()
        mixed['stdout']=json.dumps({'devices':[json.loads(report(serial=sn)['stdout'])['devices'][0]
                                               for sn in (SN,'WH2JA01000000002')]})
        wrong_table=dict(report(),stdout=table([('WH2JA01000000002','wuji_hand_2','2.5.0','2.5.1','update available')]))
        for response in (report(serial='WH2JA01000000002'),report(kind='wuji_hand'),mixed,wrong_table):
            self.host.results=[response]
            self.service.start_check(SN)
            self.assertFalse(self.join()['can_upgrade'])

    def test_deadline_is_rechecked_after_final_cli_inspection(self):
        token=self.prepare()
        self.service.refresh_device=self.host.device
        def identity():
            if self.host.acquired[-1][0]=='firmware':self.host.now+=65
            return self.host.identity()
        self.service.cli_identity=identity
        self.service.start_upgrade(token,confirmed=True)
        self.assertEqual(self.join()['phase'],'failed')
        self.assertEqual(len(self.host.calls),1)

    def test_changed_inventory_after_reservation_prevents_launch(self):
        token=self.prepare()
        self.service.refresh_device=self.host.device
        def acquire(kind):
            self.host.row.update(conflict=True,selectable=False)
            return self.host.acquire(kind)
        self.service.acquire=acquire
        self.service.start_upgrade(token,confirmed=True)
        self.assertEqual(self.join()['phase'],'failed')
        self.assertEqual(len(self.host.released),2)
        self.assertEqual(len(self.host.calls),1)

    def test_expired_directory_is_refreshed_once_and_late_results_are_refused(self):
        for delay in (1,65):
            self.setUp()
            token=self.prepare()
            self.host.now+=35
            calls=[]
            def refresh(sn):
                calls.append(sn)
                self.host.now+=delay
                self.host.row['observed_at']=self.host.now
                return self.host.device(sn)
            self.service.refresh_device=refresh
            if delay>60:
                with self.assertRaises(ValueError):self.service.start_upgrade(token,confirmed=True)
                self.assertEqual(len(self.host.calls),1)
            else:
                self.service.start_upgrade(token,confirmed=True)
                self.join()
                self.assertEqual(self.host.calls[1][0],['upgrade','--sn',SN])
            self.assertEqual(calls,[SN])

    def test_target_readback_finishes_without_manual_rescan_and_can_recheck(self):
        state=self.run_upgrade(report('2.5.1','2.5.1'))
        self.assertEqual(state['phase'],'verified');self.assertTrue(state['result']['version_verified'])
        self.assertEqual(state['result']['verdict'],'target_version_verified')
        self.assertEqual(state['current_version'],'2.5.1');self.assertFalse(state['notification']['update_available'])
        self.assertEqual([call[0] for call in self.host.calls],[['upgrade','--sn',SN,'--check','--json'],['upgrade','--sn',SN],['upgrade','--sn',SN,'--check','--json']])
        self.assertFalse(self.host.calls[-1][1]['mutating']);self.assertFalse(self.host.calls[-1][1]['interactive'])
        self.assertEqual(len(self.host.released),2)
        self.host.results=[report('2.5.1','2.5.1')];self.service.start_check(SN)
        self.assertEqual(self.join()['phase'],'up_to_date')

    def test_no_confirmation_or_cancel_does_not_claim_update(self):
        state=self.run_upgrade(report())
        self.assertEqual(state['phase'],'completed');self.assertEqual(state['result']['verdict'],'unchanged')
        self.assertFalse(state['result']['version_verified']);self.assertIsNone(state['error'])
        self.assertEqual(state['current_version'],'2.5.0');self.assertTrue(state['notification']['update_available'])

    def test_changed_catalog_cannot_move_original_target(self):
        state=self.run_upgrade(report('2.5.1','2.5.2'))
        self.assertEqual(state['phase'],'verified');self.assertEqual(state['target_version'],'2.5.1')
        self.assertEqual(state['notification']['latest'],'2.5.2');self.assertTrue(state['notification']['update_available'])

    def test_different_installed_version_is_not_target_success(self):
        state=self.run_upgrade(report('2.5.2','2.5.2'))
        self.assertEqual(state['phase'],'completed');self.assertFalse(state['result']['version_verified'])
        self.assertEqual(state['result']['verdict'],'version_not_matched');self.assertTrue(state['error'])

    def test_wrong_serial_family_or_unreadable_report_never_confirms(self):
        values=[report('2.5.1','2.5.1',serial='ANOTHER'),report('2.5.1','2.5.1',kind='wuji_glove'),
                dict(exited=True,returncode=0,stdout='unrecognized report',stderr=''),
                dict(exited=True,returncode=1,stdout='',stderr='Device reconnecting')]
        for value in values:
            with self.subTest(value=value):
                self.setUp();state=self.run_upgrade(value)
                self.assertEqual(state['phase'],'completed');self.assertTrue(state['error'])
                self.assertIsNone(state['current_version']);self.assertIsNone(state['notification'])
                self.assertNotEqual(state['result']['verdict'],'target_version_verified')
                self.assertFalse(state['locked']);self.assertEqual(state['verification_report']['stdout'],value['stdout'])

    def test_readback_displays_confirmed_20261123_stdout_error_message(self):
        message = 'Selected device is still rebooting'
        raw = json.dumps(dict(error=dict(code=4, kind='unavailable', reason='no_response',
                                         message=message, hint=None)), indent=2)
        state = self.run_upgrade(dict(exited=True, returncode=4, stdout=raw, stderr=''))
        self.assertEqual(state['phase'], 'completed')
        self.assertTrue(state['error'].endswith(message))
        self.assertEqual(state['verification_report']['stdout'], raw)
        self.assertNotEqual(state['result']['verdict'], 'target_version_verified')
        self.assertIsNone(state['current_version'])

    def test_readback_retains_reservation_until_query_exits(self):
        token=self.prepare();entered,resume=threading.Event(),threading.Event()
        original=self.host.execute
        def execute(argv,**options):
            if not options['mutating']:
                entered.set();self.assertTrue(resume.wait(2));return report('2.5.1','2.5.1')
            return original(argv,**options)
        self.service.executor=execute;self.service.start_upgrade(token,confirmed=True)
        self.assertTrue(entered.wait(2));state=self.service.snapshot()
        self.assertTrue(state['busy']);self.assertEqual(state['phase'],'verifying');self.assertEqual(len(self.host.released),1)
        with self.assertRaises(ValueError):self.service.start_check(SN)
        resume.set();self.assertEqual(self.join()['phase'],'verified')

    def test_readback_unknown_exit_does_not_release_maintenance(self):
        state=self.run_upgrade(ReadOnlyQueryUnconfirmed('Query remains alive'))
        self.assertTrue(state['locked']);self.assertEqual(state['phase'],'unknown')
        self.assertEqual(len(self.host.released),1)
        self.assertNotEqual(state['result']['verdict'],'target_version_verified')

    def test_unavailable_readback_can_be_checked_after_device_returns_without_reflash(self):
        state=self.run_upgrade(dict(exited=True,returncode=1,stdout='',stderr='Device reconnecting'))
        self.assertEqual(state['phase'],'completed');self.assertFalse(state['locked'])
        self.host.results=[report('2.5.1','2.5.1')]
        self.service.start_check(SN);state=self.join()
        self.assertEqual(state['phase'],'up_to_date');self.assertEqual(state['current_version'],'2.5.1')
        self.assertEqual(sum(options['mutating'] for _,options in self.host.calls),1)

    def test_no_verified_preflight_target_cannot_be_invented_from_readback(self):
        self.service.start_check(SN);token=self.join()['preview']['token']
        self.host.results=[dict(exited=True,returncode=0,stdout='',stderr=''),report('2.5.1','2.5.1')]
        self.service.start_upgrade(token,confirmed=True);state=self.join()
        self.assertEqual(state['phase'],'completed');self.assertFalse(state['result']['version_verified'])
        self.assertIsNone(state['result']['expected_version'])


if __name__=='__main__':unittest.main()
