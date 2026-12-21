"""Deterministic Hand 1 source tests. No physical SDK or wall-clock waits."""
import os
import queue
import sys
import unittest
from types import SimpleNamespace as N
from unittest.mock import patch

import first_generation
from device_profiles import native_ranges
from glove_agent import GloveSource

A, B = 'a' * 32, 'b' * 32


def start(lease=A):
    return dict(name='hardware_start', lease=lease, workspace_clear=True)


def beat(lease=A):
    return dict(name='hardware_keepalive', lease=lease)


def frame(seq):
    return N(position=[0.] * 20, header=N(seq=seq, timestamp_us=1000 * seq))


class HandOneFollowStop(unittest.TestCase):
    def run_sequence(self, steps, *, delay=None, replay=False, disable_fail=False,
                     close_fail=False, standalone=False, refuse=None):
        """Each step is (elapsed milliseconds, operator command, incoming feedback)."""
        steps = list(steps) + [(steps[-1][0] + 1, dict(name='disconnect'), [])]
        events, calls, source = queue.Queue(), [], GloveSource(100 if replay else 2000)
        target = [(lo + hi) / 2 for lo, hi in native_ranges('hand1_left')]
        pending = iter(())
        index = -1
        now = 0.

        def advance(_):
            nonlocal index, now, pending
            index += 1
            if index >= len(steps):
                raise AssertionError('Worker ignored the disconnect')
            ms, _, rows = steps[index]
            now = ms / 1000.
            pending = iter(rows)
            seq = 1 if replay else index + 1
            source.update(target, seq, seq * 1000, now)

        def mark(operation):
            nonlocal now
            calls.append((operation, index))
            if delay == (operation, index):
                now += .120
            if refuse == (operation, index):
                return False

        def receive():
            value = next(pending, None)
            if value is not None and delay == ('receive', index):
                mark('receive')
            return value

        def request():
            op = steps[index][1]
            if op is None:
                raise queue.Empty
            return op

        def release(*_):
            mark('exit')
            if close_fail:
                raise RuntimeError('controller release unconfirmed')

        def disable():
            result = mark('disable')
            return False if disable_fail else result

        sdk = N(SdkManager=N(instance=lambda: N()), DeviceType=N(),
                JointCommand=lambda *args: args, LowPass=lambda **kwargs: kwargs)
        controller = N(__enter__=lambda: mark('enter'), __exit__=release,
                       set_target_position=lambda q: mark('target'))
        sub = N(recv=receive, close=lambda: mark('close'))
        hand = N(serial_number='H1', handedness_name=lambda: 'left',
                 joint_states=lambda: N(subscribe=lambda: sub),
                 joint_command=lambda: N(publish=lambda: N(send=lambda q: mark('publish'), close=lambda: None)),
                 set_all_effort_limit=lambda v: mark('limit'), enable=lambda: mark('enable'),
                 disable=disable, realtime_controller=lambda p: controller,
                 disconnect=lambda: mark('disconnect'))
        advance(0)
        with patch.dict(sys.modules, wuji_sdk=sdk), patch.dict(os.environ, WUJI_HAND_PROFILE='hand1_left'), \
                patch('device_versions.read_handle_version', return_value=None), \
                patch.object(first_generation, 'time', N(monotonic=lambda: now, sleep=advance)):
            first_generation.worker_first('', N(get_nowait=request), events, prepared_hand=hand,
                                          source=None if standalone else source)
        rows = list(events.queue)
        self.assertFalse([e for e in rows if e['type'] == 'error'], rows)
        self.assertEqual(rows[-1]['type'], 'closed')
        self.assertEqual(calls.count(('disconnect', len(steps) - 1)), 1)
        return calls, rows

    def test_stale_start_and_delayed_receive_never_enable(self):
        for rows, delay in (([], None), ([frame(2)], ('receive', 1))):
            with self.subTest(delay=delay):
                calls, _ = self.run_sequence([(0, None, [frame(1)]), (101, start(), rows)], delay=delay)
                self.assertNotIn(('enable', 1), calls)

    def test_feedback_expires_before_recovery_even_if_a_new_packet_arrives(self):
        for sample in ([], [frame(3)]):
            with self.subTest(incoming=bool(sample)):
                calls, _ = self.run_sequence([(0, start(), [frame(1)]), (100, None, []),
                                              (101, None, sample), (110, None, [frame(4)])])
                self.assertIn(('target', 1), calls)
                self.assertIn(('disable', 2), calls)
                self.assertFalse(any(op == 'target' and i >= 2 for op, i in calls))

    def test_duplicate_or_reordered_feedback_never_renews_freshness(self):
        repeated = N(position=[0.] * 20)
        for first, second in ((frame(2), frame(2)), (frame(2), frame(1)), (repeated, repeated),
                              (frame(2), N(position=[0.] * 20))):
            with self.subTest(first=first, second=second):
                calls, _ = self.run_sequence([(0, start(), [first]), (70, None, [second]), (101, None, [])])
                self.assertIn(('disable', 2), calls)
                self.assertNotIn(('target', 2), calls)

    def test_late_heartbeat_cannot_revive_lease_and_only_new_start_can_retry(self):
        steps = [(n, start() if n == 0 else None, [frame(n + 1)]) for n in range(0, 801, 50)]
        steps.extend([(801, beat(), [frame(802)]), (820, start(), [frame(821)]),
                      (840, start(B), [frame(841)]), (860, start(), [frame(861)])])
        calls, _ = self.run_sequence(steps)
        self.assertIn(('target', 16), calls)
        self.assertIn(('disable', 17), calls)
        self.assertEqual([i for op, i in calls if op == 'enable'], [0, 19])
        self.assertNotIn(('disable', 20), calls)

    def test_only_current_live_lease_renews(self):
        for token in (A, B):
            steps = [(n, start() if n == 0 else beat(token) if n == 600 else None, [frame(n + 1)])
                     for n in range(0, 851, 50)]
            calls, _ = self.run_sequence(steps)
            self.assertEqual(('target', 17) in calls, token == A)
            self.assertEqual(('disable', 17) in calls, token != A)

    def test_bounded_backlog_discards_tail_before_granting_new_start(self):
        for running in (True, False):
            with self.subTest(running=running):
                burst = [frame(i) for i in range(2, 258)]
                calls, _ = self.run_sequence([(0, start() if running else None, [frame(1)]),
                                              (10, None, burst), (20, start(B), [frame(258)]),
                                              (30, None, [frame(259)])])
                if running:
                    self.assertIn(('disable', 1), calls)
                self.assertNotIn(('enable', 2), calls)
                self.assertFalse(any(op == 'target' and i > 0 for op, i in calls))

    def test_slow_startup_never_enables_or_seeds_stale_feedback(self):
        for operation in ('limit', 'enable', 'enter'):
            with self.subTest(operation=operation):
                calls, _ = self.run_sequence([(0, start(), [frame(1)]), (150, None, [frame(2)])],
                                             delay=(operation, 0))
                self.assertFalse(any(op == 'target' for op, _ in calls))
                if operation == 'limit':
                    self.assertNotIn(('enable', 0), calls)
                else:
                    self.assertIn(('disable', 0), calls)

    def test_glove_replay_expires_at_user_timeout(self):
        calls, _ = self.run_sequence([(0, start(), [frame(1)]), (60, None, [frame(2)]),
                                      (101, None, [frame(3)])], replay=True)
        self.assertIn(('disable', 2), calls)
        self.assertNotIn(('target', 2), calls)

    def test_negative_acknowledgement_stops_startup_without_publishing(self):
        for operation in ('limit', 'enable'):
            with self.subTest(operation=operation):
                calls, _ = self.run_sequence([(0, start(), [frame(1)])], refuse=(operation, 0))
                self.assertNotIn(('target', 0), calls)
                self.assertEqual(('disable', 0) in calls, operation == 'enable')

    def test_failed_disable_requires_explicit_confirmation_then_a_fresh_start(self):
        calls, _ = self.run_sequence([
            (0, start(), [frame(1)]), (60, dict(name='hardware_stop'), [frame(2)]),
            (120, start(B), [frame(3)]), (180, dict(name='hardware_stop'), [frame(4)]),
            (240, start(B), [frame(5)]), (300, start('c' * 32), [frame(6)])],
            refuse=('disable', 1))
        self.assertEqual([i for op, i in calls if op == 'enable'], [0, 5])
        self.assertEqual([i for op, i in calls if op == 'disable'], [1, 3, 6])

    def test_unknown_release_does_not_permit_restart_or_claim_clean_stop(self):
        for field in ('disable_fail', 'close_fail'):
            with self.subTest(field=field):
                calls, rows = self.run_sequence([(0, start(), [frame(1)]),
                    (60, dict(name='hardware_stop'), [frame(2)]), (120, start(B), [frame(3)])],
                    **{field: True})
                self.assertEqual([i for op, i in calls if op == 'enable'], [0])
                self.assertIsNone(rows[-1]['hardware']['active'])
                self.assertIs(rows[-1]['hardware']['stop_confirmed'], False)
                self.assertIsNone(rows[-1]['feedback_cleanup'])

    def test_standalone_trial_retains_normal_timing(self):
        command = dict(name='hardware_trial', lease=A, action='open', workspace_clear=True,
                       speed=1., amplitude=1., cycles=1)
        calls, _ = self.run_sequence([(0, command, [frame(1)]), (200, None, []),
                                      (500, None, []), (501, None, [])], standalone=True)
        self.assertIn(('publish', 1), calls)
        self.assertIn(('publish', 2), calls)
        self.assertIn(('disable', 3), calls)
