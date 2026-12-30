"""Offline Windows Viewer startup failures; no CLI, discovery or device access."""
import io
import json
from contextlib import contextmanager
from pathlib import Path
import tempfile
from threading import Event, Thread
import unittest
from unittest.mock import patch

import cli_coordination as coordination
from device_inventory import build_inventory
import official_visualization as viz
import test_official_native_viz as fixtures


SN=fixtures.SERIAL
OTHER='WG_OTHER_SYNTHETIC'
MESSAGE=('Connection timeout - please check: 1) Device IP is reachable (same subnet) '
         '2) Device static IP configuration 3) Firewall settings')


def diagnostic(**fields):
    error=dict(code=4,hint='wuji device check --sn '+SN,kind='unavailable',
               message=MESSAGE,reason='no_response')
    error.update(fields)
    return dict(type='diagnostic',text=json.dumps(dict(error=error))+'\n')


def lines(*events):
    return io.StringIO(''.join(json.dumps(event)+'\n' for event in events))


EXIT=dict(type='exit',exitstatus=4)
INTERRUPT=dict(type='diagnostic',text='interrupted, disconnecting...\n')
CTRL_C=dict(type='exit',exitstatus=130)
RUNNING=dict(type='output',text=json.dumps(dict(status='running',
    device=dict(sn=SN,device_type='wuji_glove',handedness='right'),viewer=dict(url=fixtures.VIEWER)))+'\n')


class ViewerTimeoutTests(unittest.TestCase):
    @contextmanager
    def session(self):
        with tempfile.TemporaryDirectory() as folder, \
                patch.object(fixtures,'__file__',str(Path(folder)/'fixture.py')), \
                fixtures.NativeVisualizationTests().fixture() as items:
            value,job,_,prepare,*_=items
            prepare.return_value=dict(fixtures.COMPONENT,version='2026.12.21')
            value.state['devices'].append(dict(sn=OTHER,device_type='wuji_glove',handedness='left'))
            value.start(SN)
            job.process.stderr=io.StringIO()
            job.process.stdout=lines(diagnostic(),EXIT)
            yield value,job

    def test_only_confirmed_failure_leaves_discovery_fresh_for_all_devices(self):
        with self.session() as (value,job):
            before=value.snapshot()['scanned_at']
            value._run_native(SN,'light')
            state=value.snapshot()
            self.assertEqual(state['phase'],'error')
            self.assertEqual(state['native_release'],'startup_failed')
            self.assertIsNone(state['error'])
            self.assertIn('接入超时',state['viewer_error'])
            self.assertIn('firmware',state['viewer_error'])
            self.assertEqual(state['scanned_at'],before)
            self.assertFalse(state['busy'] or state['active'] or state['reserved'] or state['session_id'])
            self.assertTrue(state['can_start'])
            self.assertEqual(coordination.reservation(value.folder),{})
            devices=build_inventory(viz=state)['devices']
            self.assertEqual({r['sn'] for r in devices if r['selectable'] and r['official_available']},{SN,OTHER})
            self.assertTrue(all(r['stale'] for r in build_inventory(viz=state,now=before+31)['devices']))
            value.start(OTHER)
            self.assertIsNone(value.snapshot().get('viewer_error'))

    def test_nonmatching_diagnostics_or_worker_failure_are_not_reclassified(self):
        duplicate=diagnostic()
        duplicate['text']=duplicate['text'].replace('"code": 4','"code": 5, "code": 4')
        for events in ([EXIT],[diagnostic()],[diagnostic(),diagnostic(),EXIT],[duplicate,EXIT],
                [diagnostic(hint='wuji device check --sn '+OTHER),EXIT],[diagnostic(code=4.0),EXIT],
                [diagnostic(reason='unreachable'),EXIT],[diagnostic(kind='device'),EXIT],
                [diagnostic(message='other failure'),EXIT],[diagnostic(),dict(type='exit',exitstatus=3)],
                [diagnostic(),dict(type='error',message='worker error'),EXIT],
                [diagnostic(),EXIT,dict(type='output',text='late')]):
            with self.subTest(events=events),self.session() as (value,job):
                job.process.stdout=lines(*events)
                value._run_native(SN,'light')
                self.assert_unconfirmed(value)

    def assert_unconfirmed(self,value):
        state=value.snapshot()
        self.assertTrue(state['error'])
        self.assertFalse(state.get('viewer_error') or state['devices_fresh'])
        self.assertEqual(state['native_release'],'unconfirmed')

    def test_cleanup_cancel_running_and_replacement_preserve_protection(self):
        for scenario in ('process','job','relay','marker','cancel','running','timeout','replacement','descendants'):
            with self.subTest(scenario=scenario),self.session() as (value,job):
                if scenario=='process':job.process.exit_code=1
                if scenario=='descendants':job.active_processes.return_value=None
                if scenario=='job':job.close.return_value=False
                if scenario=='relay':value._close_transport=lambda:False
                def events():
                    if scenario=='cancel':value.native_stop.set()
                    if scenario=='running':
                        value.state.update(phase='running',active=True,reported_device={'sn':SN})
                    if scenario=='timeout':value.state.update(phase='error',error='timeout')
                    if scenario=='replacement':
                        row=coordination.reservation(value.folder)
                        coordination.atomic(value.folder/'session.json',dict(row,token='c'*32))
                    yield from lines(diagnostic(),EXIT)
                job.process.stdout=events()
                release=viz.release
                with patch.object(viz,'release',lambda *args:None if scenario=='marker' else release(*args)):
                    value._run_native(SN,'light')
                self.assert_unconfirmed(value)
                if scenario in ('job','relay','marker','replacement'):
                    self.assertTrue(coordination.reservation(value.folder))
                if scenario=='marker':
                    self.assertEqual(value.token,coordination.reservation(value.folder)['token'])
                if scenario=='replacement':
                    self.assertEqual(coordination.reservation(value.folder)['token'],'c'*32)

    def test_rescan_clears_previous_timeout_without_reusing_a_viewer_session(self):
        with self.session() as (value,job):
            value._run_native(SN,'light')
            self.assertTrue(value.snapshot().get('viewer_error'))
            with patch.object(value,'_network_revision',return_value=None):
                token=value._begin_scan()
                self.assertIsNone(value.snapshot().get('viewer_error'))
                self.assertTrue(value._finish_scan(token))
                self.assertFalse(value.snapshot()['reserved'])

    def test_switch_reports_viewer_failure_without_owning_the_device(self):
        import test_connection_switch as switches
        case=switches.SwitchTests()
        with case.environment(mode=None) as e:
            def handle(command):
                self.assertEqual(command['name'],'official_viz_start')
                e.vs.update(phase='error',active=False,busy=False,error=None,viewer_error='接入超时')
            e.c.action.side_effect=handle
            with self.assertRaisesRegex(ValueError,'接入超时'):
                e.service.start(case.command(e))
            self.assertIsNone(e.service.state['receipt'])
            e.c.official_viz.stop_owned.assert_not_called()

    def test_stop_owned_confirms_exact_windows_1221_interrupt_after_running(self):
        for code in (130,3221225786,-1073741510):
            with self.subTest(code=code):
                self.check_owned_interrupt(code)

    def check_owned_interrupt(self,code):
        with self.session() as (value,job),patch.object(value,'_browser_url',side_effect=lambda url:url):
            running=Event();cancelled=Event()
            token=value.token
            job.process.stdin.flush=cancelled.set
            def events():
                yield from lines(RUNNING,dict(type='diagnostic',text='Press Ctrl+C to stop.\n'))
                running.set()
                if not cancelled.wait(3):return
                yield from lines(dict(type='diagnostic',text='\n'),INTERRUPT,dict(type='exit',exitstatus=code))
            job.process.stdout=events()
            value.thread=Thread(target=value._run_native,args=(SN,'light'),daemon=True)
            value.thread.start()
            self.assertTrue(running.wait(3))
            state=value.stop_owned(SN,token)
            self.assertEqual(state['native_release'],'graceful')
            self.assertTrue(value.native_cancel_sent)
            self.assertFalse(state['error'] or state['active'] or state['reserved'])
            job.terminate_and_wait.assert_not_called()

    def test_unexpected_incomplete_or_late_interrupt_never_confirms_handover(self):
        for case in ('unsolicited','before_running','no_cancel','early','no_diagnostic','forced','relay','marker','worker','other','crash','wrong_code'):
            with self.subTest(case=case),self.session() as (value,job),patch.object(value,'_browser_url',side_effect=lambda url:url):
                def events():
                    if case!='before_running':yield from lines(RUNNING)
                    if case=='early':yield from lines(INTERRUPT)
                    if case!='unsolicited':
                        value.state.update(phase='stopping',busy=True)
                        value.native_stop.set()
                        if case!='no_cancel':value._cancel_native(job.process,value.token)
                    if case=='forced':value.state['native_release']='unconfirmed'
                    if case=='relay':value._close_transport=lambda:False
                    if case=='worker':job.process.exit_code=1
                    if case=='other':value.state['reported_device']={'sn':OTHER}
                    if case=='marker':
                        row=coordination.reservation(value.folder)
                        coordination.atomic(value.folder/'session.json',dict(row,token='c'*32))
                    if case not in ('early','no_diagnostic'):yield from lines(INTERRUPT)
                    code={'crash':0xC0000005,'wrong_code':131,'early':130}.get(case,0xC000013A)
                    yield from lines(dict(type='exit',exitstatus=code))
                job.process.stdout=events()
                value._run_native(SN,'light')
                self.assert_unconfirmed(value)
                if case=='marker':self.assertEqual(coordination.reservation(value.folder)['token'],'c'*32)
