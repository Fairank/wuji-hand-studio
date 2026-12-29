"""Synthetic 12.21 reports and a fake PTY. No discovery, network or hardware."""
import json
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from cli_coordination import atomic, reservation
from firmware_host import FirmwareHost
from firmware_service import FirmwareService
from test_firmware_dec21 import CLI, check, dry_run, reply
from test_firmware_host import FakeProcess
from test_firmware_service import FakeHost, SN

OWNER='a'*32


class GuidedWorkflow(unittest.TestCase):
    def setUp(self):
        self.fake=FakeHost()
        self.fake.cli['version']=CLI
        self.service=self.fake.service(refresh_device=self.fake.device)

    def finish(self):
        self.service.thread.join(3)
        self.assertFalse(self.service.thread.is_alive())
        return self.service.snapshot()

    def read(self, result=None, **kwargs):
        self.fake.results=[result or check()]
        self.service.start_check(SN,**kwargs)
        return self.finish()

    def guide(self, state, *responses):
        self.fake.results=list(responses)
        self.service.start_guided_upgrade(state['preview']['token'],serial=SN)
        return self.finish()

    def rollback(self, state, *responses):
        self.fake.results=list(responses)
        self.service.start_rollback(SN,expected_generation=state['operation_generation'])
        return self.finish()

    def test_offers_are_exact_expiring_and_background_reads_never_authorize(self):
        for bad in ('',123,'a'*31,'X'*32,'f'*33):
            with self.assertRaises(ValueError):self.service.start_check(SN,request_id=bad)
        with self.assertRaises(ValueError):self.service.start_check(SN,request_id=OWNER,notification_only=True)
        self.assertFalse(self.fake.calls)
        state=self.read(request_id=OWNER)
        self.assertEqual(state['request_id'],OWNER)
        self.assertTrue(state['can_guided_upgrade'])
        token=state['preview']['token']
        with self.assertRaises(ValueError):self.service.start_upgrade(token,confirmed=True)
        with self.assertRaises(ValueError):self.service.start_guided_upgrade(token,serial='OTHER')
        for state in (self.read(notification_only=True),self.read(check(sn='OTHER'))):
            self.assertIsNone(state['request_id'])
            self.assertFalse(state['can_guided_upgrade'] or state['can_rollback'])
            with self.assertRaises(ValueError):self.rollback(state)
        with self.assertRaises(ValueError):self.service.start_guided_upgrade(token,serial=SN)
        state=self.read()
        self.fake.now+=121
        self.assertFalse(self.service.snapshot()['can_rollback'])
        with self.assertRaises(ValueError):self.rollback(state)
        with self.assertRaises(ValueError):self.guide(state)
        self.assertFalse(any(options['mutating'] for _,options in self.fake.calls))

    def test_never_downgrade_and_no_fallback_to_older_cli(self):
        for status in ('ahead','unchanged','up_to_date','update_available'):
            state=self.read(check(current='3.4.0',status=status))
            self.assertFalse(state['can_guided_upgrade'])
        self.fake.cli['version']='2026.12.7'
        old=self.read(check(current='3.1.0'))
        self.assertFalse(old['can_guided_upgrade'] or old['can_rollback'])
        with self.assertRaises(ValueError):self.guide(old)
        self.assertFalse(any(options['mutating'] for _,options in self.fake.calls))

    def test_non_approval_and_preflight_mismatch_never_advance_or_retry(self):
        for invalid in (dry_run(sn='OTHER'),dry_run(target_version='3.4.0'),
                        dry_run(firmware_before='3.5.0'),dry_run(status='unchanged')):
            state=self.guide(self.read(),invalid)
            self.assertEqual(state['phase'],'failed')
            self.assertFalse(state['locked'])
        self.assertFalse(any(options['mutating'] for _,options in self.fake.calls))
        state=self.guide(self.read(),dry_run(),reply({}),check())
        self.assertEqual(state['result']['verdict'],'unchanged')
        self.assertFalse(state['result']['version_verified'])
        self.assertEqual(sum(x['mutating'] for _,x in self.fake.calls),1)

    def test_lost_readback_keeps_lease_until_host_verifies_current_device(self):
        state=self.guide(self.read(request_id=OWNER),dry_run(),reply({}),check(sn='OTHER'))
        self.assertTrue(state['locked'])
        self.assertEqual(state['request_id'],OWNER)
        with self.assertRaises(ValueError):self.read()
        restored=self.service.verify_recovery()
        self.assertEqual(restored['result']['verdict'],'recovery_verified')
        self.assertNotIn('version_verified',restored['result'])
        self.assertFalse(restored['can_rollback'] or restored['can_guided_upgrade'])
        state=self.guide(self.read(),dry_run(),reply({}),check(current='3.3.0',status='up_to_date'))
        self.assertEqual(state['phase'],'verified')

    def test_rollback_requires_current_manual_hand2_generation_and_same_version(self):
        previous=self.read()
        current=self.read(check(current='3.3.0',status='up_to_date'))
        self.assertTrue(current['can_rollback'])
        self.assertFalse(current['can_guided_upgrade'])
        for generation in (previous['operation_generation'],True,None):
            with self.assertRaises(ValueError):self.service.start_rollback(SN,expected_generation=generation)
        state=self.rollback(current,check())
        self.assertEqual(state['phase'],'failed')
        self.assertFalse(state['can_rollback'])
        self.fake.row.update(kind='glove',generation='glove1')
        glove=self.read(check(device_type='wuji_glove'))
        self.assertFalse(glove['can_rollback'])
        with self.assertRaises(ValueError):self.rollback(glove)
        self.assertFalse(any(options['mutating'] for _,options in self.fake.calls))

    def test_original_owner_cannot_resume_after_replacement_or_expiration(self):
        state=self.read()
        self.fake.row['side']='left'
        with self.assertRaises(ValueError):self.guide(state)
        with self.assertRaises(ValueError):self.guide(state)
        state=self.read()
        self.fake.cli['sha256']='replaced'
        with self.assertRaises(ValueError):self.rollback(state)
        self.assertFalse(any(options['mutating'] for _,options in self.fake.calls))

    def connect_fake_host(self):
        temp=TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder=Path(temp.name)
        self.commands=[]
        self.process=FakeProcess()
        self.after_query=lambda argv:None
        def runner(argv,**kwargs):
            self.commands.append(argv[1:])
            self.after_query(argv)
            return SimpleNamespace(**self.fake.results.pop(0))
        def spawn(argv,**kwargs):
            self.commands.append(argv[1:])
            self.marker=reservation(self.folder)
            return self.process
        controller=Mock()
        controller.calibration_devices.return_value=[self.fake.row]
        host=FirmwareHost(controller,folder=temp.name,runner=runner,spawn=spawn)
        host._component=Mock(return_value=dict(binary='fake',version=CLI,binary_sha256='abc'))
        self.transport=host
        self.service=FirmwareService(host,host.cli_identity,self.fake.idle_check,host.acquire,
            host.release,host.device,recovery_check=host.recovery_check,refresh_device=host.refresh_device,clock=lambda:self.fake.now)

    def test_real_host_pins_preflight_and_interactive_target_with_no_synthetic_input(self):
        self.connect_fake_host()
        start=self.read(request_id=OWNER)
        state=self.guide(start,dry_run(),check(current='3.3.0',latest='3.4.0'))
        self.assertEqual(state['phase'],'verified',state.get('error'))
        self.assertTrue(state['guided'] and state['result']['version_verified'])
        self.assertEqual(state['request_id'],OWNER)
        read=['firmware','check','--sn',SN,'--json']
        update=['firmware','update','--sn',SN,'--to','3.3.0']
        self.assertEqual(self.commands,[read,[*update,'--dry-run','--json'],update,read])
        self.assertFalse(self.process.writes)
        self.assertEqual(reservation(self.folder),{})
        with self.assertRaises(ValueError):self.guide(start)

    def test_real_host_rollback_does_not_claim_target_or_accept_other_models(self):
        self.connect_fake_host()
        latest=check(current='3.3.0',status='up_to_date')
        offer=self.read(latest)
        state=self.rollback(offer,latest,check())
        self.assertEqual(state['operation'],'rollback')
        self.assertIsNone(state['target_version'])
        self.assertEqual(state['phase'],'completed',state.get('error'))
        self.assertEqual(state['result']['verdict'],'rollback_readback')
        self.assertFalse(state['result']['version_verified'])
        self.assertEqual(state['result']['previous_version'],'3.3.0')
        self.assertEqual(state['current_version'],'2.6.0')
        read=['firmware','check','--sn',SN,'--json']
        self.assertEqual(self.commands,[read,read,['firmware','rollback','--sn',SN],read])
        self.assertFalse(self.process.writes)
        self.assertEqual(reservation(self.folder),{})
        self.assertEqual(self.service.restore_unknown(self.marker)['operation'],'rollback')

    def test_owner_changes_during_dry_run_do_not_release_replacement(self):
        self.connect_fake_host()
        state=self.read()
        def change(argv):
            if '--dry-run' in argv:
                self.replacement=dict(reservation(self.folder),token='b'*32)
                atomic(self.folder/'session.json',self.replacement)
        self.after_query=change
        state=self.guide(state,dry_run())
        self.assertTrue(state['locked'])
        self.assertEqual(reservation(self.folder),self.replacement)
        self.assertFalse(hasattr(self,'marker'))

    def test_interruption_and_same_serial_replacement_do_not_route_confirmation(self):
        self.connect_fake_host()
        state=self.read(request_id=OWNER)
        self.fake.results=[dry_run(),check()]
        self.process.alive=True
        self.service.start_guided_upgrade(state['preview']['token'],serial=SN)
        try:
            deadline=time.monotonic()+2
            while time.monotonic()<deadline and (self.transport.run_snapshot() or {}).get('status')!='running':
                time.sleep(.005)
            run=self.transport.run_snapshot()
            self.assertEqual(run['status'],'running')
            marker=reservation(self.folder)
            message=dict(name='firmware_terminal_input',run_id=run['id'],type='write',text='n')
            try:
                for change in (dict(target_version='9.9.9'),dict(child_pid=123),dict(command='other'),
                               dict(child_start='replacement'),dict(writer_stage='starting')):
                    atomic(self.folder/'session.json',dict(marker,**change))
                    with self.assertRaises(ValueError):self.transport.terminal_input(message)
            finally:
                atomic(self.folder/'session.json',marker)
            self.assertFalse(self.process.writes)
            self.transport.terminal_input(message)
            self.assertEqual(self.process.writes,['n'])
            with self.assertRaises(ValueError):self.service.start_guided_upgrade(state['preview']['token'],serial=SN)
            with self.assertRaises(ValueError):self.service.start_check(SN)
        finally:
            self.process.alive=False
            end=self.finish()
        self.assertFalse(end['locked'])
        with self.assertRaises(ValueError):self.transport.terminal_input(message)

    def test_failed_or_lost_writer_is_never_retried(self):
        state=self.guide(self.read(),dry_run(),reply({},code=1),check(current='3.3.0',status='up_to_date'))
        self.assertEqual(state['phase'],'failed')
        self.assertFalse(state['result']['version_verified'])
        state=self.guide(self.read(),dry_run(),dict(exited=False,returncode=None))
        self.assertTrue(state['locked'])
        with self.assertRaises(ValueError):self.read()
        self.assertEqual(sum(options['mutating'] for _,options in self.fake.calls),2)

    def test_no_tactile_hand_or_glove_rollback(self):
        self.fake.row['has_tactile']=True
        state=self.read()
        self.assertFalse(state['can_rollback'])
        with self.assertRaises(ValueError):self.rollback(state)

    def test_physical_backup_prompt_only_and_explicit_cancel(self):
        self.connect_fake_host()
        state=self.rollback(self.read(),check(),check())
        self.assertEqual(state['phase'],'completed')
        self.assertEqual(state['result']['previous_version'],state['result']['firmware_version'])
        self.assertFalse(state['result']['version_verified'])
        self.assertFalse(self.process.writes)

    def test_glove_guided_route_preserves_its_own_type_and_version_readback(self):
        self.connect_fake_host()
        self.fake.row.update(kind='glove',generation='glove1')
        state=self.read(check(device_type='wuji_glove'))
        self.assertTrue(state['can_guided_upgrade'])
        self.assertFalse(state['can_rollback'])
        result=self.guide(state,dry_run(),check(device_type='wuji_glove',current='3.3.0',status='up_to_date'))
        self.assertEqual(result['phase'],'verified',result.get('error'))
        self.assertFalse(self.process.writes)

    def test_explicit_failure_history_does_not_lock_a_confirmed_current_read_forever(self):
        self.connect_fake_host()
        failed=check(status='last_update_failed',last_update_target='3.3.0',
                     last_update_result='failed', last_failure_cause='lost link')
        self.process.status=1
        result=self.guide(self.read(),dry_run(),failed)
        self.assertFalse(result['locked'])
        self.assertEqual(result['phase'],'failed')
        self.assertEqual(result['current_version'],'2.6.0')
        self.assertFalse(result['result']['version_verified'])
        self.assertFalse(result['can_guided_upgrade'] or result['can_rollback'])
        self.assertEqual(reservation(self.folder),{})
        # Failed transport or a different serial is still inconclusive.
        bad=check(sn='OTHER',status='last_update_failed',last_update_result='failed')
        with patch('firmware_host.process_state',return_value='dead'),patch('firmware_host.identity',return_value='100'):
            self.assertTrue(self.guide(self.read(),dry_run(),bad)['locked'])
            self.fake.results=[failed]
            recovered=self.service.verify_recovery()
        self.assertEqual(recovered['phase'],'failed')
        self.assertFalse(recovered['locked'])
        self.assertFalse(recovered['result']['version_verified'])
        self.assertEqual(reservation(self.folder),{})
