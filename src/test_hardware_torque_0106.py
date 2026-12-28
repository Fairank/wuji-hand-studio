"""Exercise the real start, tick, group, feedback and history paths without hardware."""
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as N
from unittest.mock import patch

from hardware_trial import LABELS
from hardware_showcase import HardwareShowcase, validate_profile
from motion_history import summarize
import test_hardware_showcase as base


def torque_frame(now, q=None, effort=-.013):
    row = dict(base.feedback(now), control_mode='mit_v2')
    for joint, x in zip(row['joints'], q or [0.]*20):
        joint.update(effort_A=None, effort_Nm=effort, position_rad=x)
    return row


class TorqueControlTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name)/'reviewed.json'
        self.hand = h = base.FakeHand()
        h.joints = lambda: [N(index=i,label=v) for i,v in enumerate(LABELS)]
        h.mode = 5
        h.control_mode = lambda: N(get=lambda:h.mode)
        h.online_joints_count = lambda: N(get=lambda:20)
        self.command = dict(name='hardware_trial',action='fist',amplitude=.25,cycles=1,
                            workspace_clear=True,lease='t'*32)
        self.probe = dict(name='hardware_probe',index=6,direction=1,workspace_clear=True,lease='p'*32)
        self.ready = base.HardwareTests().ready_diag
        self.d = self.driver()

    def driver(self):
        def command(**fields):
            self.assertEqual(fields['effort'], 0.)
            self.assertEqual(fields['velocity'], 0.)
            return N(**fields)
        return HardwareShowcase(self.hand,'synthetic-left',command,self.path)

    def begin(self,command=None):
        self.d.command(command or self.command,torque_frame(1.),self.ready(1.),1.)

    def test_v2_trial_rebase_and_history_keep_physical_units(self):
        d = self.d
        self.assertTrue(d.check_probe_ready(torque_frame(1.),self.ready(1.),1.))
        self.assertEqual(d.status()['control_mode'],'MitV2')
        self.assertEqual(d.status()['commissioning_policy']['torque_limit_Nm'],.08)
        d.refresh_before_enable = lambda:(torque_frame(1.01,[.001]*20),self.ready(1.01),1.01)
        self.begin(dict(self.command,current_limit_A=2,torque_limit_Nm=9,kp=100))
        self.assertEqual((self.hand.cap,self.hand.params),(.08,(1.,.02)))
        self.assertNotIn('current_limit_A',d.run_profile)
        self.assertEqual(self.hand.calls[-2:], [('send',[.001]*20),('enable',{})])
        self.assertEqual(d.status()['effort_unit'],'N·m')
        for i in range(1, int((d.period+4)*100)+1):
            now = 1.01+i*.01
            row = torque_frame(now,d.target)
            d.command(dict(name='hardware_keepalive',lease='t'*32),row,base.diagnostics(now),now)
            d.tick(row,base.diagnostics(now),now)
            if not d.active:break
        self.assertFalse(d.active)
        report = d.pending_report
        self.assertTrue(report['accepted'],d.reason)
        self.assertEqual(report['kind'],'low_torque_showcase_trial')
        self.assertEqual(summarize(report)['peak_torque_Nm'],.013)
        self.assertNotIn('peak_current_A',report)
        self.assertNotIn('current_limit_A',report['control'])
        self.assertEqual(report['trace'][0]['effort_Nm'],[-.013]*20)
        self.assertEqual(report['trace'][0]['torque_Nm'],[.013]*20)
        self.assertNotIn('effort_A',report['trace'][0])
        self.assertEqual(report['control_policy']['effort_unit'],'N·m')

    def test_one_joint_mask_seed_stop_and_trace(self):
        self.begin(self.probe)
        self.assertEqual(self.hand.calls[-1], ('enable',dict(joints=[int(i==6) for i in range(20)])))
        d = self.d
        d.tick(torque_frame(1.01),self.ready(1.01,6),1.01)
        d.tick(torque_frame(1.03),self.ready(1.03,6),1.03)
        self.assertTrue(d.active)
        self.assertTrue(all(x==0 for i,x in enumerate(d.target) if i!=6))
        d.stop('test')
        self.assertEqual(d.pending_report['trace'][0]['effort_Nm'],-.013)
        self.assertEqual(d.pending_report['control']['torque_limit_Nm'],.08)

    def test_slow_rebase_resamples_before_seed_and_checks_drift(self):
        for shift in (.001,.03):
            with self.subTest(shift=shift):
                self.hand.calls.clear()
                d=self.d=self.driver()
                clock=[1.]
                def refresh():
                    q=.01 if clock[0]==1. else .01+shift
                    return torque_frame(clock[0],[q]*20),self.ready(clock[0]),clock[0]
                d.refresh_before_enable=refresh
                rebase=d.rebase_commissioning
                def slow_rebase(q,t):
                    rebase(q,t)
                    clock[0]+=.15
                d.rebase_commissioning=slow_rebase
                with patch('hardware_showcase.time.monotonic',side_effect=lambda:clock[0]):
                    if shift>.01:
                        with self.assertRaisesRegex(ValueError,'姿态发生变化'):self.begin()
                        self.assertFalse(any(c[0] in ('send','enable') for c in self.hand.calls))
                    else:
                        self.begin()
                        self.assertEqual(self.hand.calls[-2],('send',[.01+shift]*20))
                        d.stop('test')

    def test_mode_or_unit_conflict_refuses_without_writes(self):
        for case in ('other_mode','old_data','missing','mixed','ambiguous','offline','index','queued'):
            with self.subTest(case=case):
                row = torque_frame(1.)
                self.hand.mode = 2 if case=='other_mode' else 5
                if case=='old_data':row = base.feedback(1.)
                if case=='missing':row['joints'][10]['effort_Nm'] = None
                if case=='mixed':row['joints'][10]['effort_A'] = 0.
                if case=='ambiguous':row['control_mode'] = 'position'
                self.hand.online_joints_count = lambda: N(get=lambda:19 if case=='offline' else 20)
                self.hand.joints = lambda: [N(index=i+int(case=='index'),label=v) for i,v in enumerate(LABELS)]
                command = dict(self.command)
                if case=='queued':command['expected_control_mode']='Mit'
                with self.assertRaises(ValueError):
                    self.d.command(command,row,self.ready(1.),1.)
                self.assertFalse(self.hand.calls)

    def test_drift_in_refresh_or_after_seed_never_enables(self):
        for when in ('refresh','seed'):
            with self.subTest(when=when):
                self.hand.calls.clear()
                self.hand.mode = 5
                d = self.d = self.driver()
                def refresh():
                    if when=='refresh':self.hand.mode = 2
                    return torque_frame(1.01),self.ready(1.01),1.01
                def seed(commands):
                    self.hand.calls.append(('send',))
                    self.hand.mode = 1
                d.refresh_before_enable = refresh
                self.hand.send = seed
                with self.assertRaises(ValueError):self.begin()
                self.assertFalse(any(x[0]=='enable' for x in self.hand.calls))
                self.assertIn(('disable',),self.hand.calls)
                self.assertEqual(self.hand.calls[-1],('close',) if when=='seed' else ('disable',))
                self.assertEqual(sum(x[0]=='send' for x in self.hand.calls), int(when=='seed'))

    def test_fault_wrong_units_invalid_torque_expiry_or_disabled_never_resume(self):
        for case in ('missing','mode','off','lease','fault','nan','excess','live'):
            with self.subTest(case=case):
                self.hand.mode=5
                d=self.d=self.driver()
                self.begin()
                d.tick(torque_frame(1.01),base.diagnostics(1.01),1.01)
                count=len(self.hand.calls)
                now=2. if case=='lease' else 1.15
                row,diag=torque_frame(now),base.diagnostics(now)
                if case=='mode':row['control_mode']='position'
                if case=='off':diag['joints'][8]['state']=1
                if case=='missing':row.pop('control_mode')
                if case=='fault':diag['joints'][1].update(error=0x2124,severity='ImmediateStop',error_name='Gains')
                if case=='nan':row['joints'][3]['effort_Nm']=float('nan')
                if case=='excess':row['joints'][3]['effort_Nm']=-.2
                if case=='live':self.hand.mode=1
                d.tick(row,diag,now)
                self.assertFalse(d.active)
                self.assertEqual(self.hand.calls[count:],[('disable',),('close',)])
                self.assertIsNotNone(d.pending_report['fault'])
                d.tick(torque_frame(now+.01),base.diagnostics(now+.01),now+.01)
                self.assertFalse(d.active)

    def test_false_disable_remains_owned_and_refuses_restart(self):
        self.begin()
        self.hand.disable=lambda:False
        self.d.stop('test')
        self.assertTrue(self.d.owned)
        self.assertFalse(self.d.status()['stop_confirmed'])
        with self.assertRaises(ValueError):self.begin()
        self.hand.disable=lambda:None
        self.d.stop('retry')
        self.assertFalse(self.d.owned)
        self.assertFalse(self.d.active)

    def test_refused_second_run_cannot_relabel_the_session_as_never_enabled(self):
        from feedback_stream import readonly_feedback_release
        self.begin()
        self.d.stop('first confirmed')
        self.hand.cap=.03
        with self.assertRaises(ValueError):
            self.begin(dict(self.command,lease='b'*32))
        hardware=self.d.status()
        proof=dict(version=1,kind='readonly_feedback',serial='S',profile='hand2_left',
                   enable_attempted=False,resources_released=True)
        self.assertTrue(hardware['enable_attempted'])
        self.assertTrue(hardware['stop_confirmed'])
        self.assertFalse(readonly_feedback_release(proof,hardware,'S','hand2_left'))
        self.assertEqual(sum(c[0]=='enable' for c in self.hand.calls),1)

    def test_delayed_seed_or_mode_rpc_cannot_outlive_feedback_diagnostics_or_lease(self):
        for delay in ('seed','feedback','diagnostics','lease','beat'):
            with self.subTest(delay=delay):
                clock=[1.]
                self.hand.calls.clear()
                d=self.d=self.driver()
                def send(commands):
                    self.hand.calls.append(('send',))
                    if delay=='seed':clock[0]+=.11
                self.hand.send=send
                with patch('hardware_showcase.time.monotonic',side_effect=lambda:clock[0]):
                    if delay=='seed':
                        with self.assertRaises(ValueError):self.begin()
                        self.assertNotIn(('enable',{}),self.hand.calls)
                        continue
                    self.begin()
                    d.tick(torque_frame(1.01),base.diagnostics(1.01),1.01)
                    count=len(self.hand.calls)
                    def slow_mode():
                        clock[0]+=.04
                        return 5
                    self.hand.control_mode=lambda:N(get=slow_mode)
                    now=1.81 if delay=='beat' else 1.78 if delay=='lease' else 1.15
                    row=torque_frame(now-.08 if delay=='feedback' else now)
                    diag=base.diagnostics(now-.08 if delay=='diagnostics' else now)
                    if delay=='beat':
                        d.command(dict(name='hardware_keepalive',lease='t'*32),row,diag,now)
                    d.tick(row,diag,now)
                    self.assertFalse(d.active)
                    self.assertNotIn(('send',),self.hand.calls[count:])
                    self.hand.control_mode=lambda:N(get=lambda:5)

    def test_reviewed_motion_requires_exact_independent_torque_profile(self):
        command=dict(name='hardware_start',action='index',speed=.5,cycles=1,lease='a'*32)
        old=base.profile()
        self.path.write_text(json.dumps(old))
        self.d=self.driver()
        with self.assertRaises(ValueError):self.begin(command)
        self.assertFalse(self.hand.calls)
        profile=dict(old,schema=2,control_mode='MitV2',torque_limit_Nm=.08,kp=1.,kd=.02,
                     lower_rad=[-.4]*20,upper_rad=[.4]*20)
        profile.pop('current_limit_A')
        for invalid in (dict(current_limit_A=.5),dict(torque_limit_Nm=.5),dict(kp=3.),dict(kd=True),dict(control_mode='Position')):
            with self.assertRaises(ValueError):validate_profile(dict(profile,**invalid),'synthetic-left')
        self.path.write_text(json.dumps(profile))
        self.d=self.driver()
        self.begin(command)
        self.assertTrue(self.d.active)
        self.assertEqual(self.hand.cap,.08)
        self.d.stop('done')
