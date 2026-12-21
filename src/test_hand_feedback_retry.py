"""Hand feedback only. The real controller and switch receive isolated reader events."""
from pathlib import Path
from types import SimpleNamespace as N
from unittest.mock import Mock, patch
import tempfile
import threading
import unittest

from console_server import Controller, Handler
from device_profiles import profile

SN='WH2JA00000000001'
PROFILE='hand2_left'


class RetryHandTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.c=c=Controller(factory=Mock(side_effect=AssertionError('No SDK transport')),reports=Path(tmp.name)/'reports')
        self.switch=s=c.connection_switch
        self.patch(c.teleoperation_handover,'_runtime',Mock())
        self.saved=Mock(side_effect=profile)
        for target,value in [('device_profiles.save_profile',self.saved),('bridge_config.load_config',Mock(return_value={'mode':'wsl'}))]:
            swap=patch(target,value);swap.start();self.addCleanup(swap.stop)
        self.clock=0.;s.clock=lambda:self.clock;s.sleep=self.wait
        self.rows=[];self.reader_ready=threading.Event();self.seq=0
        c.generation=c.hardware_generation=1
        c.session_epochs[1]=1
        self.old=dict(serial=SN,thread=N(join=Mock(side_effect=self.end),is_alive=lambda:False))
        c.feedback_sessions[1]=self.old
        self.identity(1);self.frame(1,900)
        self.saved.reset_mock()
        self.patch(c,'read_session',self.reader)
        self.calls=Mock(wraps=c.action);self.patch(c,'action',self.calls)
        self.entry=self.command()
        self.addCleanup(c.factory.assert_not_called)

    def patch(self,obj,name,value):
        p=patch.object(obj,name,value);p.start();self.addCleanup(p.stop)

    def identity(self,generation,sn=SN,preset=PROFILE):
        self.c.event(dict(type='identity',device_id=sn,profile=preset),generation)

    def frame(self,generation,age=3,sn=SN,*,latest=None):
        self.c.event(dict(type='state',connection='connected',device_id=sn,
            message='synthetic',latest=latest or dict(seq=1,host_s=10.,joints=[dict(nid=i,position_rad=0.) for i in range(20)]),
            metrics=dict(age_ms=age),
            recording=dict(active=False),joint_rates=[],hardware=dict(active=False,
                stop_confirmed=False,enable_attempted=False)),generation)

    def end(self,*_):
        self.old.update(worker_closed=True,transport_closed=True,reader_finished=True,
            hardware=dict(active=False,enable_attempted=False,stop_confirmed=False),
            feedback_cleanup=dict(version=1,kind='readonly_feedback',serial=SN,profile=PROFILE,
                                  enable_attempted=False,resources_released=True))

    def reader(self,command,generation):
        self.rows.append(command)
        try:self.respond(generation)
        finally:self.reader_ready.set()

    def respond(self,generation):
        self.identity(generation);self.frame(generation)

    def wait(self,_):
        self.reader_ready.wait(1);self.clock+=2.

    def command(self,**changes):
        state=self.c.snapshot()
        self.seq+=1
        return dict(name='connection_switch',request_id=f'{self.seq:032x}',
                    expected_owner=state['connection_switch']['expected_owner'],
                    target=dict(dict(mode='hand',serial=SN,profile=PROFILE,retry_session=1),**changes))

    def unchanged(self):
        self.assertEqual(self.c.generation,1);self.assertFalse(self.rows)
        self.old['thread'].join.assert_not_called()
        self.assertTrue(all(call.args[0]['name']=='connection_switch' for call in self.calls.call_args_list))

    def test_stale_retry_waits_for_exact_release_and_first_fresh_feedback(self):
        self.assertTrue(self.c.snapshot()['connection_switch']['can_retry_hand'])
        result=self.c.action(self.entry)
        receipt=result['connection_switch_receipt']
        self.assertEqual(receipt['target'],self.entry['target'])
        self.assertFalse(result['connection_switch']['unchanged'])
        self.assertTrue(result['connection_switch']['source_released'])
        self.assertEqual(self.rows,[dict(name='connect',serial=SN,auto_detect=True)])
        self.assertEqual([call.args[0]['name'] for call in self.calls.call_args_list],
                         ['connection_switch','disconnect','connect'])
        self.old['thread'].join.assert_called_once()
        self.frame(1,950)
        state=self.c.snapshot()
        self.assertEqual(state['session_generation'],3);self.assertFalse(state['stale'])
        self.assertFalse(state['connection_switch']['can_retry_hand'])
        self.assertEqual(state['connection_switch']['expected_owner'],result['connection_switch']['expected_owner'])
        with self.assertRaises(ValueError):self.c.action(self.entry)
        self.assertEqual(len(self.rows),1)

    def test_regular_view_remains_noop_for_stale_hand(self):
        self.entry['target'].pop('retry_session')
        self.assertTrue(self.c.action(self.entry)['connection_switch']['unchanged'])
        self.unchanged()

    def test_retry_refuses_changed_target_extra_options_and_unverified_readers(self):
        for change in [dict(retry_session=v) for v in (True,None,0,2,'1',1.)]+[
                dict(mode='official'),dict(mode='teleoperation'),dict(serial='OTHER'),dict(profile='hand1_left'),
                dict(profile='hand2_right'),dict(timeout_ms=300),dict(address='ignored')]:
            with self.subTest(change=change),self.assertRaises(ValueError):self.c.action(self.command(**change))
        with self.assertRaises(ValueError):self.c.action(dict(self.command(),expected_owner='0'*64))
        self.c.feedback_sessions.clear()
        with self.assertRaises(ValueError):self.c.action(self.entry)
        self.unchanged()

    def test_fresh_unconfirmed_active_and_recording_are_blocked(self):
        c=self.c
        for scope,patches in [(c.state['hardware'],[{'active':True},{'active':None},{'enable_attempted':True}]),
                 (c.state['recording'],[dict(active=True)]),(c.state['metrics'],[dict(age_ms=1),dict(age_ms=None)])]:
            for change in patches:
                with self.subTest(change=change),patch.dict(scope,change):
                    self.assertFalse(c.snapshot()['connection_switch']['can_retry_hand'])
                    with self.assertRaises(ValueError):c.action(self.command())
        with patch.object(c.program,'snapshot',return_value=dict(active=True)),patch.object(c.program,'stop') as stop:
            with self.assertRaises(ValueError):c.action(self.command())
            stop.assert_not_called()
        self.unchanged()

    def test_fresh_frame_during_preflight_keeps_owner(self):
        self.switch.preflight_check=lambda _:self.frame(1)
        with self.assertRaises(ValueError):self.c.action(self.entry)
        self.unchanged()

    def test_stop_without_release_never_opens_another_reader(self):
        self.old['thread'].join.side_effect=None
        with self.assertRaises(ValueError):self.c.action(self.entry)
        state=self.c.snapshot()
        self.assertFalse(self.rows);self.assertTrue(state['connection_switch']['cleanup_error'])
        self.assertFalse(state['connection_switch']['source_released'])

    def test_cancelled_progress_read_never_attempts_to_write_a_second_reply(self):
        handler=N(allowed_host=lambda:True,server=N(controller=self.c),
                  path='/api/connection-switch?request_id='+self.entry['request_id'])
        self.c.action(self.entry)
        for error in (ConnectionAbortedError, BrokenPipeError, ConnectionResetError):
            with self.subTest(error=error):
                handler.reply=Mock(side_effect=error)
                Handler.do_GET(handler)
                self.assertEqual(handler.reply.call_count,1)
                self.assertEqual(handler.reply.call_args.args[0],200)

    def test_malformed_first_sample_cannot_confirm_a_reconnect(self):
        def broken(generation):
            self.identity(generation)
            for frame in (dict(joints=[dict(nid=0,position_rad=0.)]),dict(seq=0,joints=[]),
                          dict(seq=1,joints=[dict(nid=0,position_rad=None)])):
                self.frame(generation,latest=frame)
                self.observed.append(self.c.snapshot()['latest'])
        self.observed=[]
        self.respond=broken
        with self.assertRaises(ValueError):self.c.action(self.entry)
        self.assertEqual(self.observed,[None,None,None])
        self.assertIsNone(self.c.snapshot()['connection_switch']['receipt'])

    def test_stale_first_frame_is_not_success(self):
        def stale(generation):self.identity(generation);self.frame(generation,900)
        self.respond=stale
        with self.assertRaises(ValueError):self.c.action(self.entry)
        self.assertEqual(len(self.rows),1)
        self.assertIsNone(self.c.snapshot()['connection_switch']['receipt'])

    def test_wrong_hand_never_commits_a_different_profile(self):
        def switch(generation):self.identity(generation,preset='hand2_right');self.frame(generation)
        self.respond=switch
        with self.assertRaises(ValueError):self.c.action(self.entry)
        self.saved.assert_not_called()
        self.assertEqual(self.c.snapshot()['device_profile']['id'],PROFILE)
        self.assertIsNone(self.c.snapshot()['connection_switch']['receipt'])

    def test_foreign_ack_never_changes_journal_or_exact_cleanup_owner(self):
        def foreign(generation):
            self.identity(generation)
            self.c.termination.observe('hand','OTHER',dict(active=None),0)
            for kind in ('state','closed'):
                self.c.event(dict(type=kind,device_id='OTHER',
                    hardware=dict(active=False,stop_confirmed=True)),generation)
            self.frame(generation)
        self.respond=foreign
        with self.assertRaises(ValueError):self.c.action(self.entry)
        state=self.c.snapshot()
        self.assertEqual(state['connection'],'error')
        self.assertTrue(any(r['device_id']=='OTHER' for r in state['unconfirmed_devices']))
        self.assertEqual(state['hand_feedback_session']['serial'],SN)
        self.assertEqual(self.c.session_devices[3],SN)
        self.assertFalse(self.c.feedback_sessions[3]['worker_closed'])

    def test_negative_feedback_age_cannot_be_a_live_receipt(self):
        def negative(generation):self.identity(generation);self.frame(generation,-900)
        self.respond=negative
        with self.assertRaises(ValueError):self.c.action(self.entry)
        self.assertIsNone(self.c.snapshot()['connection_switch']['receipt'])

    def test_recovered_at_disconnect_boundary_is_not_a_cleanup_failure(self):
        original=self.c.stop_feedback_confirmed
        def race(*args,**kwargs):
            self.frame(1)
            return original(*args,**kwargs)
        self.patch(self.c,'stop_feedback_confirmed',race)
        with self.assertRaises(ValueError):self.c.action(self.entry)
        self.unchanged()
        self.assertIsNone(self.c.snapshot()['connection_switch']['cleanup_error'])

    def test_cancel_during_release_does_not_dispatch_reader(self):
        def cancel(*args):
            self.end()
            self.switch.cancel(dict(name='connection_switch_cancel',request_id=self.entry['request_id'],
                                    attempt_id=self.switch.state['attempt_id']))
        self.old['thread'].join.side_effect=cancel
        with self.assertRaises(ValueError):self.c.action(self.entry)
        self.assertFalse(self.rows)
        self.assertTrue(self.c.snapshot()['connection_switch']['source_released'])

    def test_changed_generation_after_release_never_releases_replacement(self):
        def changed(*args):
            self.end()
            self.c.generation+=1
        self.old['thread'].join.side_effect=changed
        with self.assertRaises(ValueError):self.c.action(self.entry)
        self.assertFalse(self.rows)
        self.assertEqual([call.args[0]['name'] for call in self.calls.call_args_list],
                         ['connection_switch','disconnect'])

