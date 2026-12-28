"""Real recording and worker code with an isolated SDK contract, clock and files."""
import asyncio
import copy
import functools
import hashlib
import json
import math
import os
from pathlib import Path
import queue
import sys
import tempfile
from types import SimpleNamespace as N
import unittest
from unittest.mock import patch

import console_agent as agent
from test_worker_report_order_0283 import Clock, Hand, SERIAL

START = dict(name='record', label='thumb', seconds=10)
STOP = dict(name='stop')
CLOSE = dict(name='disconnect')
MAGIC = b'\x89MCAP0\r\n'
DATA = MAGIC + b'synthetic file body' + MAGIC


class Native:
    """The Python bindings require the running loop before start()/stop()."""
    def __init__(self, fail=''):
        self.fail = fail
        self.starts = []
        self.stops = []
        self.subs = []

    def factory(self, compression='lz4'):
        assert compression == 'lz4'
        return N(record=self.record, start=self.start)

    def record(self, sub):
        self.subs.append(sub)
        if self.fail == 'register' or self.fail == 'diagnostics' and len(self.subs)==2:
            raise RuntimeError('Unsupported channel')

    def start(self, path):
        loop = asyncio.get_running_loop()
        path = Path(path)
        self.starts.append(path)

        async def create():
            path.write_bytes(MAGIC)
            if self.fail == 'slow':
                self.clock.now += 1.1
            if self.fail == 'start':
                raise RuntimeError('SDK write failed')
            if self.fail == 'cancel':
                raise asyncio.CancelledError()

            async def stop():
                assert asyncio.get_running_loop() is loop
                assert not self.subs[-1].closed
                self.stops.append(path)
                path.write_bytes(DATA if self.fail != 'truncated' else DATA[:-1] + b'x')
                if self.fail == 'stop':
                    raise OSError('Stop failed')
                serial = 'another' if self.fail == 'owner' else SERIAL
                prefix = '/' + serial + '/joint_states'
                channels = [N(channel_name=prefix, frame_count=7), N(channel_name=prefix + '/control_mode', frame_count=2)]
                if self.fail != 'diagnostics':
                    channels.append(N(channel_name='/' + serial + '/joint_diagnostics', frame_count=1))
                return N(total_frames=9 + (self.fail != 'diagnostics') + (self.fail=='count'), file_size=len(DATA) + (self.fail == 'size'), duration_s=.4,
                         quality=N(total_frames=9, dropped_frames=1, frame_drop_rate=.1, avg_sync_offset_ms=math.nan),
                         channels=channels)
            return N(stop=stop)
        return create()


class RecordWorker(unittest.TestCase):
    def run_worker(self, sequence, *, fail='', mode=5, step=.06, retry=False):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        clock, native, actions, events = Clock(), Native(fail), iter(sequence), []
        native.clock=clock
        hand = Hand(clock)
        hand.control_mode = lambda: N(get=lambda: mode)
        if fail=='partial':
            def subscribe_partial():
                sub=hand.subscribe()
                read=sub.recv
                def recv():
                    frame=read()
                    if frame:
                        frame.joints.pop()
                        frame.num_joints=19
                    return frame
                sub.recv=recv
                return sub
            hand.joint_states=lambda:N(subscribe=subscribe_partial)
        sdk = N(SdkManager=N(), Handedness=N(Left='left'), WujiHand2=N())
        if fail != 'missing':
            sdk.TopicRecorder = native.factory

        def commands():
            nonlocal mode
            command = next(actions, CLOSE)
            clock.now += step
            if command == 'switch':
                mode = 1 if mode != 1 else 5
                raise queue.Empty
            if command == 'unreadable':
                mode = 255
                raise queue.Empty
            if command == 'fault':
                raise RuntimeError('Synthetic stream interrupted')
            if command == 'expired':
                clock.now += 11.
                raise queue.Empty
            if command == 'advance':
                clock.now += 1.8
                raise queue.Empty
            if command is None:
                raise queue.Empty
            return command

        replace = os.replace
        def save(src, dst):
            nonlocal retry
            if retry and Path(dst).name == 'summary.json':
                retry = False
                raise OSError('Injected summary failure')
            return replace(src, dst)
        drain = agent.drain_available
        def put(event):
            if fail=='events' and event['type']=='state' and event['recording']['active']:
                raise BrokenPipeError('State publisher lost')
            events.append(copy.deepcopy(event))
        with patch.dict(os.environ, WUJI_HAND_PROFILE='hand2_left'), \
             patch.dict(sys.modules, wuji_sdk=sdk), patch.object(agent, 'time', clock), \
             patch('hardware_trial.make_trial',return_value=None), \
             patch.object(agent, 'Recorder', functools.partial(agent.Recorder, root=root)), \
             patch.object(agent, 'drain_available', lambda sub: drain(sub, clock=clock.monotonic)), \
             patch.object(os, 'replace', save):
            agent.worker('', N(get_nowait=commands), N(put=put), prepared=(hand, None))
        self.assertTrue(hand.closed and all(s.closed for s in hand.streams))
        self.assertNotIn('enable', hand.calls)
        self.assertEqual(events[-1]['type'], 'closed')
        reports = [e['report'] for e in events if e['type'] == 'report']
        for report in reports:
            path = root/report['id']
            self.assertEqual(json.loads((path/'summary.json').read_text(encoding='utf8')), report)
            self.assertEqual(len((path/'feedback.jsonl').read_text().splitlines()), report['frames'])
        return N(root=root, events=events, hand=hand, reports=reports, native=native)

    def rows(self, case):
        return [json.loads(line) for line in (case.root/case.reports[0]['id']/'feedback.jsonl').read_text().splitlines()]

    def test_existing_subscription_one_file_per_explicit_run_duplicate_input_and_stop_retry(self):
        c = self.run_worker([START, START, dict(name='hardware_probe'), None, STOP, START, STOP, STOP, START, None, STOP], retry=True)
        self.assertEqual(len(c.reports), 2)
        self.assertEqual(len(c.hand.streams), 2)
        self.assertEqual(c.native.subs, [c.hand.streams[1],c.hand.streams[0]] * 2)
        self.assertEqual(len(set(c.native.starts)), 2)
        self.assertEqual(c.native.starts, c.native.stops)
        self.assertTrue(any(e['type']=='state' and e['recording']['mcap']['status']=='recording' for e in c.events))
        for report, path in zip(c.reports, c.native.starts):
            self.assertEqual(path, c.root/report['id']/'feedback.mcap')
            self.assertEqual(report['reason'], 'user_stop')
            self.assertEqual(report['device_id'], SERIAL)
            meta = report['mcap']
            self.assertEqual(meta['status'], 'complete')
            self.assertEqual(meta['device_id'], SERIAL)
            self.assertEqual(meta['sha256'], hashlib.sha256(DATA).hexdigest())
            self.assertEqual(meta['file_size'], len(DATA))
            self.assertEqual(meta['total_frames'], 10)
            self.assertEqual(meta['channels'][1]['frame_count'], 2)
            self.assertEqual(meta['channels'][2]['channel_name'],'/'+SERIAL+'/joint_diagnostics')
            self.assertEqual(meta['quality']['dropped_frames'], 1)
            json.dumps(meta, allow_nan=False)

    def test_live_readbacks_bracket_current_torque_and_position_without_altering_live_feedback(self):
        for code, mode, unit, field in [(1,'mit','A','effort_A'), (5,'mit_v2','N*m','effort_Nm'), (2,'position','N*m','effort_Nm')]:
            with self.subTest(mode=mode):
                c = self.run_worker([START, None, None, None, None, STOP], mode=code)
                self.assertEqual(c.reports[0]['control_mode'], mode)
                self.assertEqual(c.reports[0]['units']['effort'], unit)
                self.assertEqual(c.reports[0]['unverified_effort_frames'], 0)
                self.assertTrue(all(r['control_mode']==mode and r['joints'][0][field]==0 for r in self.rows(c)))
                self.assertTrue(all(r.get('effort_verified') is True for r in self.rows(c)))

    def test_mode_change_before_periodic_read_or_final_stop_preserves_raw_tail(self):
        for code, transition, followup in [(1,'switch',STOP), (5,'switch',None), (5,'unreadable',STOP)]:
            with self.subTest(mode=code, transition=transition):
                c = self.run_worker([START, transition, followup, None, None, None, None, STOP], mode=code)
                report, rows = c.reports[0], self.rows(c)
                self.assertEqual(report['reason'], 'control_mode_changed')
                self.assertEqual(report['units']['effort'], 'unknown')
                self.assertEqual(report['unverified_effort_frames'], len(rows))
                self.assertTrue(rows)
                for row in rows:
                    self.assertEqual(row['control_mode'], 'unknown')
                    self.assertIs(row.get('effort_verified'),False)
                    joint = row['joints'][0]
                    self.assertEqual(joint['effort_raw'], 0.)
                    self.assertIsNone(joint['effort_A'])
                    self.assertNotIn('effort_Nm', joint)
                self.assertEqual(len(c.native.stops), 1)
                self.assertEqual(report['mcap']['status'], 'complete')

    def test_prior_verified_interval_survives_drift(self):
        c = self.run_worker([START, None, None, None, None, 'switch', None, STOP])
        rows = self.rows(c)
        self.assertEqual(rows[0]['control_mode'], 'mit_v2')
        self.assertEqual(rows[-1]['control_mode'], 'unknown')
        self.assertEqual(c.reports[0]['unverified_effort_frames'], sum(r['control_mode']=='unknown' for r in rows))

    def test_sdk_and_disk_failures_keep_jsonl_and_do_not_advertise_a_valid_native_file(self):
        for failure in ('missing','register','start','cancel','stop','truncated','size','owner','count'):
            with self.subTest(failure=failure):
                c = self.run_worker([START,None,STOP,STOP], fail=failure)
                self.assertEqual(len(c.reports), 1)
                report = c.reports[0]
                self.assertGreater(report['frames'], 0)
                self.assertIs(report['raw_feedback_flush_confirmed'], True)
                self.assertEqual(report['mcap']['status'], 'unavailable' if failure=='missing' else 'error')
                self.assertFalse('sha256' in report['mcap'])
                self.assertTrue(report['mcap']['error'])
                self.assertEqual(len(c.native.stops), int(failure in ('stop','truncated','size','owner','count')))

    def test_timer_fault_disconnect_close_before_subscription_cleanup(self):
        for command, reason in [('expired','completed'),('fault','feedback_error'),(CLOSE,'disconnected')]:
            with self.subTest(reason=reason):
                c = self.run_worker([START, None, command])
                self.assertEqual(c.reports[0]['reason'], reason)
                self.assertEqual(c.reports[0]['mcap']['status'], 'complete')
                self.assertEqual(len(c.native.stops), 1)
                if command!='expired':
                    self.assertGreater(c.reports[0]['unverified_effort_frames'], 0)

    def test_no_record_command_opens_no_native_resource(self):
        c = self.run_worker([None, STOP])
        self.assertEqual(c.native.starts, [])
        self.assertEqual(c.native.subs, [])
        self.assertEqual(list(c.root.iterdir()), [])

    def test_slow_sdk_start_does_not_consume_requested_duration(self):
        # Keep feedback within its separate three second watchdog throughout.
        c = self.run_worker([START]+['advance']*5+[STOP],fail='slow')
        report = c.reports[0]
        self.assertEqual(report['reason'],'user_stop')
        self.assertLess(report['seconds'],10.)
        self.assertGreater(report['unverified_effort_frames'],0)
        self.assertEqual(report['mcap']['status'],'complete')

    def test_cached_whole_hand_mode_cannot_certify_partial_feedback(self):
        c=self.run_worker([START,None,None,None,None,None,STOP],fail='partial')
        disabled=[event['latest'] for event in c.events if event.get('latest')]
        self.assertTrue(disabled)
        for row in self.rows(c)+disabled:
            self.assertIs(row['effort_verified'],False)
            self.assertNotIn('effort_sample',row)
            self.assertIn('effort_raw',row['joints'][0])
            self.assertNotIn('effort_Nm',row['joints'][0])
        self.assertEqual(c.reports[0]['unverified_effort_frames'],c.reports[0]['frames'])

    def test_legacy_sdk_current_explicitly_identified_unknown_sdk_does_not_guess(self):
        for mode in ('legacy','unknown'):
            with patch.object(agent,'read_hand_mode',return_value=mode):
                c=self.run_worker([START,None,STOP],fail='missing')
                rows=self.rows(c)
                self.assertTrue(rows)
                for row in rows:
                    self.assertIs(row['effort_verified'],mode=='legacy')
                    key='effort_A' if mode=='legacy' else 'effort_raw'
                    self.assertEqual(row['joints'][0][key],0.)

    def test_optional_diagnostics_unsupported_keeps_the_original_joint_channel(self):
        c = self.run_worker([START,None,STOP],fail='diagnostics')
        self.assertEqual(c.native.subs[:2],[c.hand.streams[1],c.hand.streams[0]])
        self.assertEqual(c.reports[0]['mcap']['status'],'complete')
        self.assertEqual(len(c.reports[0]['mcap']['channels']),2)

    def test_fault_during_state_publication_does_not_skip_sdk_stop_or_transport_cleanup(self):
        c = self.run_worker([START,None,STOP],fail='events')
        self.assertEqual(len(c.native.stops),1)
        self.assertEqual(c.reports[0]['mcap']['status'],'complete')

    def test_live_unverified_effort_uses_raw_values_and_only_separate_confirmed_samples(self):
        for recording in (True,False):
            c = self.run_worker([START if recording else None, None, None, None, None, 'switch', None, None, None, None, STOP])
            frames = [e['latest'] for e in c.events if e.get('latest')]
            waiting = [r for r in frames if r.get('effort_verified') is False]
            self.assertTrue(waiting)
            samples = [r['effort_sample'] for r in waiting if r.get('effort_sample')]
            self.assertTrue(samples)
            for row in waiting:
                self.assertIn('effort_raw',row['joints'][0])
                self.assertNotIn('effort_Nm',row['joints'][0])
                self.assertIsNone(row['joints'][0]['effort_A'])
                if row.get('effort_sample'):
                    sample = row['effort_sample']
                    self.assertEqual(sample['control_mode'],row['control_mode'])
                    self.assertLess(sample['seq'],row['seq'])
                    self.assertLessEqual(sample['host_s'],row['host_s'])
                    self.assertLessEqual(row['host_s']-sample['host_s'],.25)
                    self.assertEqual(sample['joints'][0]['effort_Nm'],0.)
            self.assertEqual(frames[-1]['control_mode'],'unknown')
            self.assertFalse(frames[-1].get('effort_sample'))

    def test_unconfirmed_backlog_and_late_reads_do_not_relabel_or_mutate_original_rows(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(sys.modules,wuji_sdk=N()):
            rec=agent.Recorder(temp)
            rec.start('thumb',10,1.,mode='mit_v2',device_id=SERIAL,subscription=N(),queue_empty=False)
            row=dict(seq=1,host_s=1.01,joints=[dict(nid=1,effort_Nm=-.12,effort_A=None)],control_mode='mit_v2')
            rec.add(row)
            rec.queue_empty=True
            rec.add(dict(row,seq=2,host_s=1.11))
            rec.check_mode('mit_v2',1.75)
            report=rec.finish('user_stop',1.8)
            self.assertEqual(report['unverified_effort_frames'],2)
            self.assertEqual(row['joints'][0]['effort_Nm'],-.12)
            self.assertTrue(all(json.loads(line)['joints'][0]['effort_raw']==-.12 for line in (rec.path/'feedback.jsonl').read_text().splitlines()))

    def test_existing_mcap_file_is_never_overwritten(self):
        from mcap_record import NativeRecording
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/'feedback.mcap';path.write_bytes(b'keep this')
            sdk=Native()
            rec=NativeRecording(path.parent,SERIAL,N(),N(TopicRecorder=sdk.factory))
            self.assertEqual(rec.finish()['status'],'error')
            self.assertFalse(sdk.starts)
            self.assertEqual(path.read_bytes(),b'keep this')

    def test_overflow_is_not_mode_evidence(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(sys.modules,wuji_sdk=N()):
            rec=agent.Recorder(temp)
            rec.start('thumb',10,1.,mode='mit',device_id=SERIAL,subscription=N())
            for i in range(1025):
                rec.add(dict(seq=i,host_s=1.01,joints=[dict(nid=1,effort_A=.12)],control_mode='mit'))
            rec.check_mode('mit',1.2)
            report=rec.finish('user_stop',1.3)
            self.assertEqual(report['unverified_effort_frames'],1025)
            self.assertTrue(all(json.loads(line).get('effort_verified') is False for line in (rec.path/'feedback.jsonl').read_text().splitlines()))
