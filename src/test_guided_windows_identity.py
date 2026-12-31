"""The optional Windows SDK can verify all three resources on one live handle."""
from contextlib import ExitStack,contextmanager,nullcontext,redirect_stdout
import io
import json
import os
from pathlib import Path
import subprocess
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import cli_coordination
import native_calibration
import test_calibration_guided as guided
import windows_sdk_discovery as host


class GloveFixture:
    def reset_device(self):
        self.log=[]
        self.serial='WG1_TEST'
        self.address='192.168.21.10:50001'
        device=self.device=type('Glove',(),{})()
        device.serial_number=self.serial
        self.numbers=[self.serial,self.serial]
        self.side='right'
        def read_serial():
            self.log.append('sn')
            return self.numbers.pop(0)
        def read_side():
            self.log.append('side')
            return self.side
        device.sn=lambda: SimpleNamespace(get=read_serial)
        device.handedness=lambda: SimpleNamespace(get=read_side)
        device.disconnect=Mock(side_effect=lambda:self.log.append('disconnect'))
        self.manager=Mock()
        self.manager.connect.return_value=device
        self.sdk=SimpleNamespace(WujiGlove=type(device),ConnectOptions=Mock(),
                                 SdkManager=SimpleNamespace(instance=lambda:self.manager))


class GuidedGloveIdentity(GloveFixture,unittest.TestCase):
    def setUp(self):
        self.reset_device()

    def check(self):
        host._glove_identity(self.sdk,self.address,self.serial,'right',self.guard)

    def guard(self):
        self.log.append('guard')

    def test_single_direct_handle_reads_two_independent_serial_resources(self):
        self.check()
        self.assertEqual(self.log,['guard','guard','sn','guard','side','guard','sn','guard','disconnect'])
        self.manager.connect.assert_called_once()
        self.assertEqual(self.manager.connect.call_args.kwargs['address'],self.address)
        self.assertIs(self.sdk.ConnectOptions.call_args.kwargs['enable_bridge'],False)
        self.device.disconnect.assert_called_once_with()

    def test_cached_property_is_not_enough_before_or_after_reading_side(self):
        for index in (0,1):
            with self.subTest(index=index):
                self.numbers=[self.serial,self.serial]
                self.numbers[index]='WG1_OTHER'
                with self.assertRaises(ValueError):self.check()
                self.assertEqual(self.log[-1],'disconnect')

    def test_bad_side_or_serial_property_is_rejected(self):
        self.side='left'
        with self.assertRaises(ValueError):self.check()
        self.assertEqual(self.log[-1],'disconnect')
        self.device.serial_number='WH2_OTHER'
        self.log.clear()
        with self.assertRaises(ValueError):self.check()
        self.assertNotIn('sn',self.log)
        self.assertEqual(self.log[-1],'disconnect')

    def test_changed_owner_or_link_at_each_boundary(self):
        for index in range(5):
            self.numbers=[self.serial,self.serial]
            self.guard=Mock(side_effect=[None]*index+[ValueError('stale')])
            self.manager.connect.reset_mock()
            self.device.disconnect.reset_mock()
            with self.assertRaisesRegex(ValueError,'stale'):self.check()
            if not index:self.manager.connect.assert_not_called()
            else:self.device.disconnect.assert_called_once_with()

    def test_disconnect_must_succeed(self):
        self.device.disconnect.side_effect=RuntimeError('release failed')
        with self.assertRaisesRegex(RuntimeError,'release failed'):self.check()

    def test_negative_disconnect_acknowledgement_is_not_release(self):
        self.device.disconnect.side_effect=lambda:False
        with self.assertRaisesRegex(ValueError,'disconnect'):self.check()


class GuidedWindowsHandover(GloveFixture,unittest.TestCase):
    @contextmanager
    def worker(self,*,age=0):
        """Run both worker entry points. All launch, CLI, network and SDK calls are fakes."""
        self.reset_device()
        self.side='left'
        route=dict(serial=self.serial,side=self.side,address='udp://'+self.address,
                   local='192.168.21.39',seen=time.time()-age,tick=time.monotonic()-age)
        with guided.GuidedWorkerPreflightTests().direct(discovery=route) as e,ExitStack() as stack:
            path=cli_coordination.root_folder()/'session.json'
            marker=dict(cli_coordination.reservation(),backend='windows_native')
            cli_coordination.atomic(path,marker)
            def fake(name,**kw):return stack.enter_context(patch(name,**kw))
            fake('subprocess.Popen',side_effect=AssertionError('No external process allowed'))
            fake('windows_sdk_discovery.available',return_value=True)
            fake('windows_sdk_discovery._root',return_value=Path.cwd())
            fake('os.add_dll_directory',create=True,return_value=nullcontext())
            e.load=fake('windows_sdk_discovery._load',return_value=self.sdk)
            e.registry=fake('calibration_identity.read_current_sdk_user',return_value=guided.SDK_USER)
            e.owner=fake('cli_coordination.identity',return_value=marker['start'])
            e.change_owner=lambda:cli_coordination.atomic(path,dict(marker,token='d'*32))
            e.timeouts=[]
            e.timed_out=False
            e.exit_error=False
            e.mutate=lambda output:output
            @contextmanager
            def child(argv,**options):
                self.assertEqual(argv[-3:-1],['--windows-sdk-glove-check',marker['token']])
                self.assertIs(options['stdin'],subprocess.DEVNULL)
                process=SimpleNamespace(returncode=None)
                def communicate(timeout):
                    e.timeouts.append(timeout)
                    if e.timed_out:raise subprocess.TimeoutExpired(argv,timeout)
                    output=io.StringIO()
                    with patch.dict(os.environ),redirect_stdout(output):
                        try:process.returncode=host.glove_check_main(*argv[-2:])
                        except (ValueError,RuntimeError,OSError):process.returncode=1
                    return e.mutate(output.getvalue().encode()),b''
                process.communicate=communicate
                try:yield SimpleNamespace(process=process)
                finally:
                    self.log.append('job_exit')
                    if e.exit_error:raise RuntimeError('Process job cleanup is unconfirmed')
            e.child=fake('windows_process_job.OwnedProcess',side_effect=child)
            e.pipe.side_effect=lambda argv:self.log.append('capture') or 0
            e.run=lambda:native_calibration.worker_main(e.args)
            yield e

    def assert_blocked(self,e):
        self.assertEqual(e.run(),1,e.capture.getvalue())
        e.pipe.assert_not_called()
        e.query.assert_called_once_with('user','show')
        self.assertEqual(json.loads(e.capture.getvalue())['type'],'error')

    def test_verified_child_exits_before_official_capture_without_repeat_discovery(self):
        with self.worker() as e:
            self.assertEqual(e.run(),0,e.capture.getvalue())
            self.assertEqual(self.log,['sn','side','sn','disconnect','job_exit','capture'])
            self.assertEqual(e.timeouts,[5])
            e.query.assert_called_once_with('user','show')
            e.pipe.assert_called_once_with([guided.COMPONENT['binary'],'--jsonl','calib','hand-model',
                                            '--address',self.address,'--timeout-s','900'])

    def test_job_or_reservation_change_cannot_open_the_glove(self):
        for reason in ('job','pid','reservation'):
            with self.subTest(reason=reason),self.worker() as e:
                if reason=='job':e.contained.side_effect=[True,False]
                if reason=='pid':e.owner.return_value='replacement'
                if reason=='reservation':e.load.side_effect=lambda *_:e.change_owner() or self.sdk
                self.assert_blocked(e)
                self.manager.connect.assert_not_called()

    def test_failed_or_unconfirmed_child_never_retries_another_connection(self):
        for reason in ('disconnect','job_exit','side','serial','receipt','duplicate'):
            with self.subTest(reason=reason),self.worker() as e:
                if reason=='disconnect':self.device.disconnect.side_effect=lambda:False
                if reason=='job_exit':e.exit_error=True
                if reason=='side':self.side='right'
                if reason=='serial':self.numbers[-1]='WG1_OTHER'
                if reason=='receipt':e.mutate=lambda out:out.replace(b'WG1_TEST',b'WG1_OTHER')
                if reason=='duplicate':e.mutate=lambda out:b'{"serial":"WG1_OTHER",'+out[1:]
                self.assert_blocked(e)
                self.device.disconnect.assert_called_once()
                self.assertEqual(self.log[-1],'job_exit')

    def test_final_integrity_check_cannot_hide_changed_owner_link_or_wearer(self):
        for reason in ('owner','network','source','wearer'):
            with self.subTest(reason=reason),self.worker() as e:
                def changed(*,strict):
                    self.assertIs(strict,True)
                    if reason=='owner':e.change_owner()
                    if reason=='network':e.revision.return_value+=1
                    if reason=='source':e.local.return_value={'192.168.21.88'}
                    if reason=='wearer':e.registry.return_value=dict(guided.SDK_USER,user_id='new-id')
                    return e.prepare.return_value
                e.prepare.side_effect=changed
                self.assert_blocked(e)
                e.prepare.assert_called_once_with(strict=True)
                self.assertEqual(self.log[-2:],['disconnect','job_exit'])

    def test_remaining_route_time_bounds_timeout_and_error_excludes_private_command(self):
        with self.worker(age=4) as e:
            e.timed_out=True
            self.assert_blocked(e)
            self.assertEqual(len(e.timeouts),1)
            self.assertTrue(0<e.timeouts[0]<=4)
            self.assertEqual(self.log,['job_exit'])
            message=json.loads(e.capture.getvalue())['message']
            self.assertIn('timed out',message)
            self.assertNotIn(e.args[0],message)
            self.assertNotIn('--windows-sdk-glove-check',message)

    def test_near_expiry_and_missing_sdk_keep_full_cli_identity_checks(self):
        for reason in ('near_expiry','unavailable'):
            with self.subTest(reason=reason),self.worker(age=6 if reason=='near_expiry' else 0) as e:
                e.load.side_effect=host.WindowsSDKUnavailable('not installed')
                self.assertEqual(e.run(),0,e.capture.getvalue())
                if reason=='near_expiry':e.child.assert_not_called()
                else:self.assertEqual(self.log,['job_exit','capture'])
                self.manager.connect.assert_not_called()
                self.assertEqual([call.args[1] for call in e.query.call_args_list],
                                 ['show','serial_number','hand_side','serial_number'])
