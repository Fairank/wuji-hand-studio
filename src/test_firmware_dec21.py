"""Synthetic 12.21 CLI firmware responses. No device, download or real PTY."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from cli_coordination import atomic, reservation
from device_versions import parse_official_check_json
from firmware_host import FirmwareHost
from firmware_service import FirmwareService, ReadOnlyQueryUnconfirmed
from test_firmware_host import FakeProcess, FakeReadOwner, FakeReadProcess
from test_firmware_service import FakeHost, SN


CLI = '2026.12.21'


def reply(body, code=0):
    return dict(exited=True, returncode=code, stdout=json.dumps(body), stderr='')


def check(current='2.6.0', latest='3.3.0', status='update_available', **fields):
    row = dict(sn=SN, device_type='wuji_hand_2', current_version=current, latest_version=latest,
               status=status, error=None)
    row.update(fields)
    return reply(dict(devices=[row], next_command='wuji firmware update --all' if status=='update_available' else None))


def dry_run(**fields):
    device = dict(sn=SN, status='would_update', firmware_before='2.6.0', target_version='3.3.0',
                  firmware_after=None, joints_disabled=None, duration_s=None, detail=None)
    device.update(fields)
    return reply(dict(dry_run=True, status='would_update', reason=None, devices=[device]))


class FirmwareDecember21(unittest.TestCase):
    def setUp(self):
        self.fake = FakeHost()
        self.fake.cli['version'] = CLI
        self.service = self.fake.service(refresh_device=self.fake.device)

    def join(self):
        self.service.thread.join(3)
        self.assertFalse(self.service.thread.is_alive())
        return self.service.snapshot()

    def read(self, response=None, automatic=False):
        self.fake.results = [response or check()]
        self.service.start_check(SN, notification_only=automatic)
        return self.join()

    def open(self, *responses):
        before = self.read()
        self.assertTrue(before['can_upgrade'], before['error'])
        self.fake.results = list(responses)
        token = before['preview']['token']
        self.service.start_upgrade(token, confirmed=True)
        state = self.join()
        with self.assertRaises(ValueError):
            self.service.start_upgrade(token, confirmed=True)
        return state

    def test_fixed_version_allows_legacy_hand2_only_via_human_prompt_and_exact_readback(self):
        automatic = self.read(automatic=True)
        self.assertEqual(automatic['phase'], 'available')
        self.assertFalse(automatic['can_upgrade'])
        self.assertEqual(len(self.fake.calls), 1)
        result = self.open(dry_run(), reply({}), check(current='3.3.0', status='up_to_date'))
        self.assertEqual(result['phase'], 'verified', result['error'])
        self.assertTrue(result['result']['version_verified'])
        self.assertEqual([arg for arg, _ in self.fake.calls], [
            ['upgrade','--sn',SN,'--check','--json'], ['upgrade','--sn',SN,'--check','--json'],
            ['upgrade','--sn',SN,'--dry-run','--json'], ['upgrade','--sn',SN],
            ['upgrade','--sn',SN,'--check','--json']])
        self.assertEqual([(kw['mutating'],kw['interactive']) for _,kw in self.fake.calls],
                         [(False,False)]*3+[(True,True),(False,False)])
        self.assertEqual(len(self.fake.acquired), len(self.fake.released))

    def test_ambiguous_reports_or_history_never_authorize_writing(self):
        error = dict(code=3, kind='device', reason='check_failed', message='One joint offline', hint=None)
        for bad in (check(sn='OTHER'), check(device_type='wuji_glove'), check(status='unchanged'),
                    check(error=error), check(version_groups={'3.2.0':['joint']}), check(status='not_checked'),
                    check(status='busy',error=error), check(status='unreachable')):
            self.assertFalse(self.read(bad)['can_upgrade'])
        state = self.read(check(status='last_update_failed',last_update_target='3.3.0',
                                last_update_result='unknown',last_failed_stage='reboot',
                                last_failure_cause='lost connection'))
        self.assertFalse(state['can_upgrade'])
        self.assertIsNone(state['notification'])
        self.assertEqual(state['current_version'], '2.6.0')
        self.assertIn('reboot', state['error'])
        self.assertIn('lost connection', state['error'])
        self.assertFalse(any(k['mutating'] for _, k in self.fake.calls))
        self.assertTrue(self.read()['can_upgrade'])

    def test_malformed_or_mixed_checks_are_not_readback(self):
        raw = check()['stdout']
        for body in (raw.replace('"next_command":','"next_command": null, "next_command":'),
                     raw.replace('"next_command":','"error": {}, "next_command":'),
                     raw.replace('"next_command":','"unexpected":'),
                     raw.replace('"wuji firmware update --all"', 'true'),
                     raw.replace('"wuji firmware update --all"', 'NaN')):
            self.assertIsNone(parse_official_check_json(body,SN))
        self.assertEqual(self.open(dry_run(), reply({}), check())['result']['verdict'],'unchanged')
        self.assertFalse(self.open(dry_run(), reply({}), check(sn='OTHER'))['result'].get('version_verified'))

    def test_preflight_requires_exact_device_versions_and_read_only_success(self):
        base = json.loads(dry_run()['stdout'])
        for bad in (dry_run(sn='OTHER'), dry_run(status='ok'), dry_run(firmware_before='3.1.0'),
                    dry_run(target_version='3.4.0'), dry_run(firmware_after='3.3.0'),
                    dry_run(joints_disabled=False), dry_run(joints_disabled=True),
                    dry_run(duration_s={}), dry_run(detail=[]), dry_run(firmware_git_hash_before={}),
                    dry_run(error={'message':'unavailable'}), reply(dict(base,error={})),
                    reply(dict(base,dry_run=1)), reply(dict(base,devices=base['devices']*2)),
                    reply(dict(base,status='cancelled')), reply(base,code=3),
                    dict(dry_run(),stdout=dry_run()['stdout'].replace('"dry_run":', '"dry_run":false,"dry_run":'))):
            with self.subTest(bad=bad):
                result = self.open(bad)
                self.assertEqual(result['phase'], 'failed')
                self.assertFalse(result['locked'])
                self.assertEqual(result['preflight_report']['stdout'], bad['stdout'])
        self.assertFalse(any(k['mutating'] for _, k in self.fake.calls))
        self.assertEqual(len(self.fake.acquired),len(self.fake.released))

    def test_preflight_rechecks_cli_identity_device_and_deadline(self):
        for change in (lambda: self.fake.cli.update(sha256='other'),
                       lambda: self.fake.row.update(conflict=True),
                       lambda: setattr(self.fake,'now',self.fake.now+50)):
            self.setUp()
            def executor(argv, **options):
                value = self.fake.execute(argv, **options)
                if '--dry-run' in argv:
                    change()
                return value
            self.service.executor = executor
            self.assertEqual(self.open(dry_run())['phase'], 'failed')
            self.assertFalse(any(k['mutating'] for _, k in self.fake.calls))

    def test_unknown_preflight_exit_retains_reservation_without_launching_writer(self):
        state = self.open(ReadOnlyQueryUnconfirmed('unknown exit'))
        self.assertTrue(state['locked'])
        self.assertEqual(len(self.fake.released),1)
        self.assertFalse(any(k['mutating'] for _, k in self.fake.calls))
        token = self.fake.acquired[-1][1]
        self.fake.recovery=dict(sn=SN,reservation_token=token,no_write_started=True,process_exited=True)
        self.assertEqual(self.service.verify_recovery()['result']['verdict'],'official_write_not_started')

    def test_hand1_and_legacy_package_never_reach_firmware_cli(self):
        self.fake.row.update(generation='hand1')
        with self.assertRaisesRegex(ValueError, 'Hand 1'):
            self.service.start_check(SN)
        self.fake.row.update(kind='glove',generation='glove1')
        fw = self.fake.service(claim_package=Mock(),validate_package=Mock(),file_readback=Mock())
        with self.assertRaisesRegex(ValueError, '2026.11.23'):
            fw.start_file_upgrade(SN, 'fake',confirmed=True)
        self.assertFalse(self.fake.calls)

    def test_native_dry_run_is_bound_to_writer_reservation_and_supported_binary(self):
        with TemporaryDirectory() as tmp:
            runner = Mock(return_value=SimpleNamespace(returncode=0, stdout='', stderr=''))
            host = FirmwareHost(Mock(),folder=Path(tmp),runner=runner)
            host._component = Mock(return_value=dict(binary='fake',version=CLI))
            host._interactive = Mock()
            args = ['upgrade','--sn',SN,'--dry-run','--json']
            with self.assertRaises(ValueError):
                host(args)
            host.pending_serial=SN
            token=host.acquire('firmware')
            try:
                with self.assertRaises(ValueError):
                    host(args,background=True)
                host._component.return_value['version']='2026.12.7'
                with self.assertRaises(ValueError):
                    host(args)
                host._component.return_value['version']=CLI
                host(args)
                runner.assert_called_once()
                self.assertEqual(runner.call_args.args[0], ['fake','firmware','update','--sn',SN,'--dry-run','--json'])
                host(['upgrade','--sn',SN],mutating=True,interactive=True)
                self.assertEqual(host._interactive.call_args.args[0], ['fake','firmware','update','--sn',SN])
            finally:
                host.release(token)

    def test_failed_preflight_cannot_release_a_changed_owner(self):
        for changes in (dict(serial='OTHER'),dict(token='b'*32),dict(kind='firmware_check'),
                        dict(writer_stage='starting'),dict(child_pid=54321),dict(child_start='1234')):
            with self.subTest(changes=changes), TemporaryDirectory() as tmp:
                root = Path(tmp)
                host = FirmwareHost(Mock(),folder=root,runner=Mock())
                host.pending_serial = SN
                host._component = Mock(return_value=dict(binary='fake',version=CLI))
                token = host.acquire('firmware')
                original = reservation(root)
                def replace(*args, **kwargs):
                    atomic(root/'session.json',dict(original, **changes))
                    return SimpleNamespace(**dry_run(status='failed'))
                host.runner.side_effect = replace
                host(['upgrade','--sn',SN,'--dry-run','--json'])
                with self.assertRaises(ValueError):
                    host.release(token)
                self.assertEqual(reservation(root),dict(original,**changes))
                atomic(root/'session.json',original)
                host.release(token)
                self.assertEqual(reservation(root),{})

    def test_real_host_boundary_interrupted_dry_run_then_explicit_retry_and_readback(self):
        with TemporaryDirectory() as tmp:
            fake = self.fake
            process = FakeProcess()
            commands = []
            def runner(argv, **kwargs):
                commands.append(argv[1:])
                return SimpleNamespace(**fake.results.pop(0))
            def spawn(argv, **kwargs):
                commands.append(argv[1:])
                return process
            controller = Mock()
            controller.calibration_devices.return_value = [fake.row]
            host = FirmwareHost(controller,folder=tmp,runner=runner,spawn=spawn)
            host._component = Mock(return_value=dict(binary='fake',version=CLI,binary_sha256='abc'))
            self.service = FirmwareService(host,host.cli_identity,fake.idle_check,host.acquire,host.release,
                host.device,recovery_check=host.recovery_check,refresh_device=host.refresh_device,clock=lambda:fake.now)
            token = self.read()['preview']['token']
            read = FakeReadProcess(unconfirmed=True)
            with patch.object(host,'runner',None), patch.object(host,'_spawn_background',return_value=FakeReadOwner(read)):
                self.service.start_upgrade(token, confirmed=True)
                self.assertTrue(self.join()['locked'])
                with self.assertRaises(ValueError):
                    self.service.verify_recovery()
                read.returncode = -9
                result = self.service.verify_recovery()
                self.assertEqual(result['result']['verdict'],'official_write_not_started')
                self.assertFalse(result['locked'])
            self.assertEqual(commands,[['firmware','check','--sn',SN,'--json']])
            state = self.open(dry_run(),check(current='3.3.0', status='up_to_date'))
            self.assertEqual(state['phase'],'verified',state['error'])
            self.assertEqual(commands[1:], [
                ['firmware','check','--sn',SN,'--json'],
                ['firmware','update','--sn',SN,'--dry-run','--json'],
                ['firmware','update','--sn',SN],
                ['firmware','check','--sn',SN,'--json']])
            self.assertFalse(process.writes)
