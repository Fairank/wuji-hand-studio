"""Synthetic camera frames, real Hand 2 worker and separate native-channel tests."""
import json
import os
from pathlib import Path
import queue
from types import SimpleNamespace as N
import unittest
from unittest.mock import patch

import console_agent as agent
import hardware_showcase
from hardware_trial import LABELS
from official_policy import UPPER_RAD
from test_glove import ready
from test_glove_motion_0106 import frame
from test_hardware_showcase import diagnostics, FakeHand
import test_worker_report_order_0283 as sim

LEASE = 'b'*32
OTHER = 'c'*32


def pose(seq=1, captured=1700000001., side='left', q=.3):
    return dict(seq=seq, captured=captured, side=side, q=[q]*20)


def start(lease=LEASE, **extra):
    return dict(dict(name='hardware_start', action='vision_follow', lease=lease, vision=pose(),
                     workspace_clear=True, expected_serial=sim.SERIAL, expected_control_mode='MitV2'), **extra)


def target(lease=LEASE, **changes):
    return dict(name='vision_target', lease=lease, vision=dict(pose(2, 1700000001.02), **changes))


class VisionTransport(unittest.TestCase):
    def test_chained_frames_do_not_give_web_or_glove_access_to_internal_poses(self):
        self.assertNotIn('vision_target', agent.HARDWARE_COMMANDS)
        for request in (start(), target(), dict(target(), name='hardware_keepalive')):
            with self.subTest(command=request['name']):
                with self.assertRaises(ValueError):
                    agent.validate_command(request)
                with self.assertRaises(ValueError):
                    agent.transport_command(request, glove_mode=True)
        for request in (start(), target()):
            self.assertEqual(agent.transport_command(request, glove_mode=False), request)

    def test_coalesced_stop_and_partial_input_do_not_stall_the_worker(self):
        stream = N(fileno=lambda: 15)
        data = bytearray()
        stop = dict(name='hardware_stop', lease=LEASE)
        with patch.object(agent.select, 'select', return_value=([stream], [], [])) as poll, \
                patch.object(agent.os, 'read', side_effect=[b'{"na', b'me":"record"}\n'+json.dumps(stop).encode()+b'\n', b'']):
            self.assertIsNone(agent.read_request(stream, data))
            self.assertEqual(json.loads(agent.read_request(stream, data)), dict(name='record'))
            self.assertEqual(json.loads(agent.read_request(stream, data)), stop)
            self.assertEqual(poll.call_count, 2)
            self.assertFalse(agent.read_request(stream, data))

    def test_real_worker_tracks_new_targets_and_stops_when_input_disappears(self):
        for stop in (False, True):
            with self.subTest(explicit_stop=stop):
                clock = sim.Clock()
                hand = sim.Hand(clock)
                hand.control_mode = lambda: N(get=lambda: 5)
                hand.online_joints_count = lambda: N(get=lambda: 20)
                hand.joints = lambda: [N(index=i, label=v) for i, v in enumerate(LABELS)]
                sdk = N(SdkManager=N(instance=lambda: N()), Handedness=N(Left='left', Right='right'),
                        JointCommand=N, WujiHand2=N(describe_error=lambda code: {}))
                rows = []
                def requests():
                    if not hand.calls:
                        return start()
                    if hand.calls[-1]=='disable' or 'publisher_close' in hand.calls:
                        return dict(name='disconnect')
                    if clock.now > 2.:
                        self.fail('synthetic stop deadline exceeded')
                    if stop and clock.now >= 1.21:
                        return dict(name='hardware_stop', lease=LEASE)
                    if clock.now < 1.15:
                        return target(seq=int(clock.now*1000), captured=clock.time(), q=[-.2]*20)
                    return dict(name='hardware_keepalive', lease=LEASE)
                # No prequeued frames during enable. Incoming camera data begins
                # on the next worker iteration, when the clock advances.
                def read():
                    if clock.now == 1. and started[0]:
                        raise queue.Empty
                    started[0] = True
                    return requests()
                started = [False]
                def sleep(seconds):
                    clock.now += .01
                tm = N(monotonic=clock.monotonic, time=clock.time, sleep=sleep, perf_counter=clock.monotonic)
                drain = agent.drain_available
                with (patch.dict(os.environ, WUJI_HAND_PROFILE='hand2_left', WSL_DISTRO_NAME='HandWorkbenchControl'),
                      patch.dict('sys.modules', wuji_sdk=sdk), patch.object(agent, 'time', tm),
                      patch.object(hardware_showcase, 'time', tm), patch('vision_motion.time', tm),
                      patch.object(agent, 'drain_available', lambda sub: drain(sub, clock=clock.monotonic)),
                      patch('hardware_trial.make_trial')):
                    agent.worker('', N(get_nowait=read), N(put=rows.append), prepared=(hand, N(close=lambda: None)))
                self.assertFalse([e for e in rows if e['type'] in ('error', 'notice')], rows[-2:])
                self.assertEqual(hand.calls, ['enable','disable','publisher_close','disconnect'])
                self.assertTrue(all(v<0 for v in hand.q))
                self.assertTrue(any(r.get('hardware',{}).get('action')=='vision_follow' for r in rows))
                final = rows[-1]['hardware']
                self.assertEqual(final['vision_follow_version'], 1)
                self.assertTrue(final['stop_confirmed'])
                self.assertEqual(final['handled_lease'], LEASE)
                self.assertLess(clock.now, 1.26 if stop else 1.43)


class VisionMotionTests(unittest.TestCase):
    def setUp(self):
        self.clock = sim.Clock()
        self.enterContext(patch.dict(os.environ, WSL_DISTRO_NAME='HandWorkbenchControl'))
        self.enterContext(patch('vision_motion.time', self.clock))
        self.enterContext(patch.object(hardware_showcase, 'time', N(monotonic=self.clock.monotonic,
            time=self.clock.time, perf_counter=self.clock.monotonic)))

    def driver(self, side='left', mode=5):
        from vision_motion import VisionMotion
        self.hand = hand = FakeHand()
        hand.mode = mode
        hand.control_mode = lambda: N(get=lambda: hand.mode)
        hand.online_joints_count = lambda: N(get=lambda: 20)
        hand.joints = lambda: [N(index=i, label=v) for i, v in enumerate(LABELS)]
        self.requests = queue.Queue()
        self.d = VisionMotion(hand, sim.SERIAL, N, side=side, requests=self.requests,
                              profile_path=Path('no-such-vision-profile'))
        return self.d

    def issue(self, request, mode='mit_v2'):
        now = self.clock.now
        self.d.command(request, frame(now, mode), ready(now), now)

    def tick(self, now, mode='mit_v2'):
        self.clock.now = now
        self.d.tick(frame(now, mode), diagnostics(now), now)

    def test_mit_and_torque_left_right_hold_seed_limits_and_manual_stop(self):
        for code, mode, expected in ((1, 'mit', 'Mit'), (5,'mit_v2','MitV2')):
            for side in ('left','right'):
                with self.subTest(mode=mode,side=side):
                    self.clock.now = 1.
                    d = self.driver(side, code)
                    self.issue(start(vision=pose(side=side), expected_control_mode=expected), mode)
                    self.tick(1.01, mode)
                    self.tick(1.03, mode)
                    self.assertTrue(d.active, d.reason)
                    self.assertEqual(d.status()['action'], 'vision_follow')
                    self.assertEqual(d.status()['control_mode'], expected)
                    sent = [q[1] for q in self.hand.calls if q[0]=='send']
                    self.assertEqual(sent[0], [.01]*20)
                    self.assertTrue(all(0<x-.01<=.020001*d.run_profile['max_velocity_rad_s'] for x in sent[-1]))
                    self.issue(dict(name='hardware_stop'), mode)
                    self.assertTrue(d.status()['stop_confirmed'])

    def test_bad_start_or_nonmanaged_controller_does_not_write(self):
        for change in [dict(expected_serial='wrong'), dict(expected_control_mode=None),
                       dict(expected_control_mode='Mit'), dict(workspace_clear=False), dict(lease='x'*32),
                       dict(vision=pose(side='right')), dict(vision=pose(seq=True)),
                       dict(vision=pose(captured=self.clock.time()-.251)), dict(vision=pose(captured=self.clock.time()+.01)),
                       dict(vision=pose(q=float('nan'))), dict(vision=pose(q=2**1024)),
                       dict(vision=pose(q=4)), dict(vision=dict(pose(),q=[.1]*19)),dict(speed=4)]:
            with self.subTest(change=str(change)[:60]):
                self.driver()
                with self.assertRaises(ValueError):
                    self.issue(start(**change))
                self.assertEqual(self.hand.calls, [])
        with patch.dict(os.environ, WSL_DISTRO_NAME='other'):
            self.driver()
            self.assertNotEqual(self.d.status().get('vision_follow_version'), 1)
            with self.assertRaises(ValueError):
                self.issue(start())
            self.assertEqual(self.hand.calls, [])

    def test_bad_or_duplicate_frame_stops_owner_but_never_restarts(self):
        for bad in [target(seq=1), target(captured=self.clock.time()), target(side='right'),
                    target(q=[True]*20), target(q=[float('inf')]*20), target(q=[x+.01 for x in UPPER_RAD]),
                    target(captured=self.clock.time()+.1), dict(target(), vision=None), dict(target(), extra=True)]:
            with self.subTest(frame=bad):
                self.clock.now = 1.
                d = self.driver()
                self.issue(start())
                self.clock.now = 1.03
                self.issue(bad)
                self.assertTrue(d.status()['stop_confirmed'])
                self.issue(target())
                self.assertFalse(d.active)
                with self.assertRaises(ValueError):
                    self.issue(start())
                self.assertEqual(self.hand.calls.count(('enable',{})), 1)

    def test_stale_transport_and_stop_cannot_change_replacement(self):
        d = self.driver()
        self.issue(start())
        self.issue(dict(name='hardware_stop', lease=LEASE))
        self.issue(start(lease=OTHER))
        self.issue(dict(target(),vision=None))
        self.issue(dict(name='hardware_stop', lease=LEASE))
        self.assertTrue(d.active)
        self.assertEqual(d.lease, OTHER)
        self.issue(dict(name='hardware_stop', lease=OTHER))
        self.assertFalse(d.active)
        self.assertEqual(self.hand.calls.count(('disable',)), 2)

    def test_interruption_or_stale_pose_during_seed_does_not_enable(self):
        for failure in ('age','stop','disconnect','invalid'):
            with self.subTest(failure=failure):
                self.clock.now = 1.
                d = self.driver()
                def seed(commands):
                    if failure=='age': self.clock.now += .04
                    elif failure=='invalid': self.requests.put(target(side='right'))
                    elif failure=='stop': self.requests.put(dict(name='hardware_stop', lease=LEASE))
                    else: self.requests.put(dict(name='disconnect'))
                self.hand.send = seed
                with self.assertRaises(ValueError):
                    self.issue(start(vision=pose(captured=self.clock.time()-.22)))
                self.assertNotIn(('enable',{}), self.hand.calls)
                self.assertTrue(d.status()['stop_confirmed'])

    def test_stop_or_expiry_during_mode_read_blocks_gain_writes(self):
        for change in ('stop','expiry'):
            with self.subTest(change=change):
                self.clock.now = 1.
                self.driver()
                def read_mode():
                    if change=='expiry':
                        self.clock.now += .06
                    else:
                        self.requests.put(dict(name='hardware_stop', lease=LEASE))
                    return 5
                self.hand.control_mode = lambda: N(get=read_mode)
                with self.assertRaises(ValueError):
                    self.issue(start(vision=pose(captured=self.clock.time()-.21)))
                self.assertFalse(any(c[0] in ('limit','params','send','enable') for c in self.hand.calls))

    def test_coalesced_start_start_stop_cancels_both_queued_requests(self):
        d = self.driver()
        self.requests.put(start(lease=OTHER))
        self.requests.put(dict(name='hardware_stop'))
        with self.assertRaises(ValueError):
            self.issue(start())
        with self.assertRaises(ValueError):
            self.issue(d.next_request())
        self.assertFalse(any(c[0] in ('limit','params','send','enable') for c in self.hand.calls))
        self.issue(d.next_request())
        self.assertTrue(d.status()['stop_confirmed'])

    def test_rejected_queued_start_requires_exact_stop_not_retry_or_pose(self):
        d = self.driver()
        request = start(vision=pose(captured=self.clock.time()-.28))
        with self.assertRaises(ValueError):
            self.issue(request)
        d.note_rejection(request)
        self.assertTrue(d.status()['vision_start_rejected'])
        self.issue(dict(name='hardware_stop', lease=OTHER))
        self.issue(target())
        self.assertFalse(self.hand.calls)
        self.assertFalse(d.status()['stop_confirmed'])
        with self.assertRaises(ValueError):
            self.issue(start(lease=OTHER))
        self.issue(dict(name='hardware_stop', lease=LEASE))
        self.assertTrue(d.status()['stop_confirmed'])
        self.assertFalse(d.status().get('vision_start_rejected'))
        with self.assertRaises(ValueError):
            self.issue(start())
        self.issue(start(lease=OTHER))
        self.issue(dict(name='hardware_stop', lease=LEASE))
        self.assertTrue(d.active)
        self.issue(dict(name='hardware_stop'))

    def test_mismatched_hand_rejection_does_not_create_scoped_disable_authority(self):
        d = self.driver()
        for item in (start(expected_serial='elsewhere'), start(vision=pose(side='right'))):
            with self.assertRaises(ValueError):
                self.issue(item)
            d.note_rejection(item)
            self.issue(dict(name='hardware_stop', lease=LEASE))
            self.assertFalse(d.status().get('vision_start_rejected'))
            self.assertFalse(self.hand.calls)

    def test_new_frame_after_gap_and_rollback_cannot_extend_old_deadline(self):
        for frame_after_gap in (True,False):
            with self.subTest(frame_after_gap=frame_after_gap):
                self.clock.now = 1.
                d = self.driver()
                self.issue(start())
                self.clock.now = 1.251
                if frame_after_gap:
                    self.issue(target(captured=self.clock.time()))
                else:
                    with patch.object(self.clock, 'time', return_value=1700000001.1):
                        self.tick(self.clock.now)
                self.assertFalse(d.active)
                self.assertIn(('disable',), self.hand.calls)

    def test_streaming_cannot_replace_browser_lease_or_hide_mode_drift(self):
        for drift in (False,True):
            with self.subTest(drift=drift):
                self.clock.now = 1.
                d = self.driver()
                self.issue(start())
                for seq in range(2,11):
                    self.clock.now = 1.+(seq-1)*.1
                    self.issue(target(seq=seq,captured=self.clock.time()))
                    if drift: self.hand.mode = 1
                    self.tick(self.clock.now)
                    if not d.active: break
                self.assertTrue(d.status()['stop_confirmed'])
                self.assertIn('模式' if drift else '网页', d.reason)

    def test_reject_pause_and_failed_disable_preserves_ownership(self):
        d = self.driver()
        self.issue(start())
        with self.assertRaises(ValueError):
            self.issue(dict(name='hardware_pause',lease=LEASE))
        self.hand.disable = lambda: False
        self.issue(dict(name='hardware_stop',lease=LEASE))
        self.assertIsNone(d.status()['active'])
        with self.assertRaises(ValueError):
            self.issue(start(lease=OTHER))
        self.hand.disable = lambda: True
        self.issue(dict(name='hardware_stop',lease=LEASE))
        self.assertTrue(d.status()['stop_confirmed'])

    def test_probe_after_camera_stop_keeps_original_trajectory_path(self):
        d = self.driver()
        self.issue(start())
        self.issue(dict(name='hardware_stop'))
        self.issue(dict(name='hardware_probe',lease=OTHER,index=5,direction=1,workspace_clear=True))
        self.issue(dict(name='hardware_stop',lease=LEASE))
        self.issue(target())
        diag = ready(1.03)
        diag['joints'][5].update(state=2, state_name='Enabled')
        d.tick(frame(1.03), diag, 1.03)
        self.assertTrue(d.active,d.reason)
        self.assertEqual(d.status()['action'], 'single_joint_check')
        self.assertEqual(d.status()['source'], 'bounded_single_joint_check')
        self.issue(dict(name='hardware_stop'))

if __name__ == '__main__':
    unittest.main()
