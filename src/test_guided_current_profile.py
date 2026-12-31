"""Synthetic Windows wearer reads. No physical device, native CLI or live SDK registry."""
import copy
import os
from contextlib import ExitStack,contextmanager
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock,patch

from calibration_cli import CalibrationCLI


USER='Preview'
SN='WG1_TEST'
IDENTITY=dict(user_id='owner-1',display_name=USER)
PROFILE=dict(name=USER,is_current=True,is_default=False,left_hand=dict(calibrated=False))


class CurrentWearerTests(unittest.TestCase):
    @contextmanager
    def environment(self):
        with tempfile.TemporaryDirectory() as folder,ExitStack() as stack:
            stack.enter_context(patch.dict(os.environ,WUJI_OFFICIAL_CLI_DATA=folder))
            def bind(name,**kwargs):return stack.enter_context(patch(name,**kwargs))
            bind('calibration_cli.load_config',return_value=dict(mode='wsl'))
            bind('official_device_discovery.use_native',return_value=True)
            bind('cli_coordination.identity',return_value='same-process')
            registry=bind('calibration_identity.read_current_sdk_user',return_value=IDENTITY)
            backup=bind('calibration_backups.CalibrationBackups.create',return_value=dict(verified=True))
            bind('native_cli.prepare',return_value=dict(version='2026.12.21'))
            bind('native_cli.json_command',side_effect=AssertionError('Unexpected second native profile read'))
            run=bind('native_calibration.NativeCalibration._start',return_value={'running':True})
            calls=[]
            status=NS(current=copy.deepcopy(PROFILE),users=[dict(name=USER)])
            def query(config,*args):
                calls.append(args)
                if args==('user','list'):return dict(users=status.users)
                if args==('user','show'):return copy.deepcopy(status.current)
                if args==('user','show',USER):return copy.deepcopy(PROFILE)
                if args in [('user','switch',USER),('user','create',USER,'--switch')]:
                    status.current=copy.deepcopy(PROFILE)
                    return {}
                raise AssertionError(args)
            command=bind('calibration_cli.cli_json',side_effect=query)
            service=CalibrationCLI(reports=Path(folder)/'reports')
            service.metadata_check=Mock()
            service.profile_read_check=Mock()
            def start(**options):
                receipt=dict(source='explicit_calibration',serial=SN,side='left',owner_pid=os.getpid(),
                             owner_start='same-process',checked_at=time.time())
                return service.start('left',SN,profile=USER,connected=receipt,**options)
            yield NS(service=service,registry=registry,calls=calls,command=command,run=run,
                     backup=backup,status=status,start=start)

    def test_current_named_wearer_needs_one_show_and_exact_worker_identity(self):
        with self.environment() as e:
            self.assertTrue(e.start()['running'])
            self.assertEqual(e.calls,[('user','show')])
            e.service.profile_read_check.assert_called_once()
            self.assertEqual(e.registry.call_count,3)
            self.assertEqual(e.run.call_args.kwargs['sdk_user'],IDENTITY)
            e.backup.assert_not_called()

    def test_before_release_current_wearer_uses_one_read_then_start_rechecks(self):
        with self.environment() as e:
            self.assertEqual(e.service.preflight_guided(USER,'left'),PROFILE)
            e.service.profile_read_check.assert_called_once()
            self.assertEqual(e.calls,[('user','show')])
            self.assertEqual(e.registry.call_count,2)
            e.run.assert_not_called()
            # A model saved during release must not inherit the earlier consent.
            e.status.current['left_hand']['calibrated']=True
            with self.assertRaisesRegex(ValueError,'replacement'):e.start()
            self.assertEqual(e.calls,[('user','show')]*2)
            e.backup.assert_not_called()
            e.run.assert_not_called()

    def test_before_release_same_name_changes_or_invalid_consent_preserve_owner(self):
        for change in ('denied','changed_id','legacy_id','reported_id','inactive','model','consent'):
            with self.subTest(change=change),self.environment() as e:
                if change=='denied':e.service.profile_read_check.side_effect=ValueError('denied')
                if change=='changed_id':e.registry.side_effect=[IDENTITY,dict(IDENTITY,user_id='other')]
                if change=='legacy_id':
                    del e.status.current['is_current']
                    e.registry.side_effect=[IDENTITY,IDENTITY,dict(IDENTITY,user_id='other')]
                if change=='reported_id':e.status.current['user_id']='other'
                if change=='inactive':e.status.current['is_current']=False
                if change=='model':e.status.current['left_hand']={}
                if change=='consent':e.status.current['left_hand']['calibrated']=True
                with self.assertRaises(ValueError):e.service.preflight_guided(USER,'left')
                if change=='legacy_id':
                    self.assertEqual(e.calls,[('user','show'),('user','list'),('user','show',USER),('user','show')])
                else:self.assertEqual(e.calls,[] if change=='denied' else [('user','show')])
                e.run.assert_not_called()
                e.backup.assert_not_called()

    def test_before_release_named_lookup_never_switches_or_creates_a_wearer(self):
        for mode in ('other','missing','duplicate','create','legacy','linux'):
            with self.subTest(mode=mode),self.environment() as e:
                if mode=='legacy':del e.status.current['is_current']
                if mode in ('other','missing','duplicate'):e.registry.side_effect=ValueError('not current')
                if mode=='duplicate':e.status.users.append(dict(name=USER))
                if mode in ('missing','create'):e.status.users=[]
                with patch('official_device_discovery.use_native',return_value=mode!='linux'):
                    if mode in ('missing','duplicate'):
                        with self.assertRaises(ValueError):e.service.preflight_guided(USER,'left')
                    else:
                        row=e.service.preflight_guided(USER,'left',create_profile=mode=='create')
                        self.assertEqual(row['name'],USER)
                if mode in ('create','missing','duplicate'):
                    self.assertEqual(e.calls,[('user','list')])
                elif mode=='legacy':
                    self.assertIn(('user','list'),e.calls)
                    self.assertIn(('user','show',USER),e.calls)
                else:self.assertEqual(e.calls,[('user','list'),('user','show',USER)])
                if mode in ('create','linux'):e.registry.assert_not_called()
                e.run.assert_not_called()
                e.backup.assert_not_called()

    def test_changed_same_name_or_lost_identity_never_reaches_backup(self):
        for when in (1,2):
            for changed in (dict(IDENTITY,user_id='replacement'),ValueError('registry changed')):
                with self.subTest(when=when,changed=changed),self.environment() as e:
                    e.registry.side_effect=[IDENTITY]*when+[changed]
                    e.status.current['left_hand']['calibrated']=True
                    with self.assertRaises(ValueError):e.start(replace=True)
                    e.run.assert_not_called()
                    e.backup.assert_not_called()

    def test_model_and_identity_contradictions_do_not_trigger_an_implicit_switch(self):
        for change in [dict(is_current=1),dict(is_current=False),dict(is_default=True),dict(name='Other'),
                       dict(user_id='other'),dict(left_hand={}),dict(left_hand=dict(calibrated=True))]:
            with self.subTest(change=change),self.environment() as e:
                e.status.current.update(change)
                with self.assertRaises(ValueError):e.start()
                self.assertEqual(e.calls,[('user','show')])
                e.backup.assert_not_called()
                e.run.assert_not_called()

    def test_missing_current_flag_never_discards_known_wearer(self):
        for conflict in ('id','late_id','name','registry',None):
            with self.subTest(conflict=conflict),self.environment() as e:
                del e.status.current['is_current']
                e.status.current['left_hand']['calibrated']=True
                if conflict=='id':e.status.current['user_id']='other'
                if conflict=='registry':e.registry.side_effect=[IDENTITY,IDENTITY,dict(IDENTITY,user_id='changed')]
                query=e.command.side_effect
                def changed(config,*args):
                    result=query(config,*args)
                    if args==('user','show') and e.calls.count(args)==2:
                        if conflict=='late_id':result['user_id']='changed'
                        if conflict=='name':result['name']='Different'
                    return result
                e.command.side_effect=changed
                if conflict:
                    with self.assertRaises(ValueError):e.start(replace=True)
                    e.run.assert_not_called()
                    e.backup.assert_not_called()
                    self.assertNotIn(('user','switch',USER),e.calls)
                else:
                    self.assertTrue(e.start(replace=True)['running'])
                    self.assertEqual(e.calls,[('user','show'),('user','list'),('user','show',USER),('user','show')])
                    self.assertEqual(e.backup.call_args.args[3],IDENTITY)

    def test_replacement_keeps_backup_and_is_bound_to_the_selected_user(self):
        with self.environment() as e:
            e.status.current['left_hand']['calibrated']=True
            e.start(replace=True)
            self.assertEqual(e.calls,[('user','show')])
            self.assertEqual(e.backup.call_args.args[:4],(USER,'left',SN,IDENTITY))
            self.assertTrue(e.run.call_args.kwargs['replace'])

    def test_missing_registry_or_different_current_user_preserves_normal_selection(self):
        for current in (True,False):
            with self.subTest(current=current),self.environment() as e:
                e.registry.side_effect=[ValueError('not current'),IDENTITY]
                if not current:e.status.current['name']='Other'
                e.start()
                expected=[('user','list'),('user','show',USER),('user','show')]
                if not current:expected.extend([('user','switch',USER),('user','show')])
                self.assertEqual(e.calls,expected)

    def test_unavailable_named_profile_and_explicit_creation_preserve_original_commands(self):
        for create in (True,False):
            with self.subTest(create=create),self.environment() as e:
                e.status.users=[]
                if create:
                    e.start(create_profile=True)
                    self.assertEqual(e.calls,[('user','list'),('user','create',USER,'--switch'),('user','show')])
                else:
                    e.registry.side_effect=ValueError('unknown')
                    with self.assertRaisesRegex(ValueError,'Unknown SDK user'):e.start()
                    self.assertEqual(e.calls,[('user','list')])
                    e.run.assert_not_called()

    def test_denied_or_cancelled_profile_read_never_starts(self):
        for case in ('denied','cancelled'):
            with self.subTest(case=case),self.environment() as e:
                if case=='denied':e.service.profile_read_check.side_effect=ValueError('denied')
                def check():
                    if e.calls:raise ValueError('cancelled')
                with self.assertRaisesRegex(ValueError,case):e.start(cancel_check=check)
                e.run.assert_not_called()
                e.backup.assert_not_called()
                if case=='denied':self.assertEqual(e.calls,[])
                else:self.assertEqual(e.calls,[('user','show')])
