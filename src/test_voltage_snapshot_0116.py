"""Read-only diagnostic display, including the real worker with synthetic streams."""
import json
import queue
import unittest
from types import SimpleNamespace as NS
from unittest.mock import patch

import console_agent as agent
import hardware_showcase
from test_worker_report_order_0283 import Clock, Hand, NIDS, SERIAL


class VoltageSnapshotTests(unittest.TestCase):
    def setUp(self):
        self.diag = dict(host_s=10., joints=[
            dict(nid=n, vbus_V=23+n/100, current_A=1.) for n in reversed(NIDS)])

    def test_snapshot_in_volts_is_complete_detached_and_ordered(self):
        with patch.object(agent.time, 'time', return_value=1700000000.125):
            result = agent._bus_voltage_snapshot(self.diag, 10.125, SERIAL)
        self.diag['joints'][0]['vbus_V'] = 0.
        self.assertEqual(result, dict(device_id=SERIAL, age_ms=125., sampled_at_ms=1700000000000, samples=[
            dict(nid=n, vbus_V=23+n/100) for n in NIDS]))
        json.dumps(result, allow_nan=False)

    def test_bad_or_expired_diagnostics_are_omitted(self):
        for diag in (None, {}, dict(host_s=10., joints=[]),
                     dict(self.diag, joints=self.diag['joints'][:-1]),
                     dict(self.diag, joints=self.diag['joints'] + [self.diag['joints'][0]])):
            self.assertIsNone(agent._bus_voltage_snapshot(diag, 10., SERIAL))
        for stamp in (None, True, '10', float('nan'), float('inf'), 10.001, 7.999):
            self.assertIsNone(agent._bus_voltage_snapshot(dict(self.diag, host_s=stamp), 10., SERIAL))
        self.assertIsNotNone(agent._bus_voltage_snapshot(self.diag, 12., SERIAL))
        self.assertIsNone(agent._bus_voltage_snapshot(self.diag, 12.001, SERIAL))
        self.assertIsNone(agent._bus_voltage_snapshot(self.diag, 10., ''))

    def test_no_display_if_timestamp_unavailable(self):
        with patch.object(agent.time, 'time', side_effect=OSError('synthetic unavailable clock')):
            self.assertIsNone(agent._bus_voltage_snapshot(self.diag, 10., SERIAL))

    def test_invalid_joint_fails_the_whole_snapshot(self):
        for field, bad in [('nid', [0, 5, NIDS[0], True, 24., None, '24']),
                           ('vbus_V', [0, -1., None, True, '24', float('nan'),
                                       float('inf'), 10**400])]:
            for value in bad:
                with self.subTest(field=field, value=value):
                    row = dict(self.diag['joints'][0])
                    row[field] = value
                    diag = dict(self.diag, joints=[row, *self.diag['joints'][1:]])
                    self.assertIsNone(agent._bus_voltage_snapshot(diag, 10., SERIAL))

    def run_reader(self, fail_at=None):
        clock = Clock()
        hand = Hand(clock)
        original = hand.subscribe
        events = []
        class BrokenVoltage:
            @property
            def vbus_v_fb(self):
                raise RuntimeError('synthetic unavailable reading')

        def subscribe(diagnostics=False):
            stream = original(diagnostics)
            if diagnostics and fail_at is not None:
                recv = stream.recv
                def damaged():
                    frame = recv()
                    if frame and frame.header.seq >= fail_at:
                        bad = BrokenVoltage()
                        bad.__dict__.update(vars(frame.joints[0]))
                        frame.joints[0] = bad
                    return frame
                stream.recv = damaged
            return stream
        hand.subscribe = subscribe
        def commands():
            clock.now += .06
            if clock.now >= 1.3:
                return dict(name='disconnect')
            raise queue.Empty
        sdk = NS(SdkManager=NS(), Handedness=NS(Left='left', Right='right'), WujiHand2=NS())
        drain = agent.drain_available
        with (patch.dict('os.environ', WUJI_HAND_PROFILE='hand2_left'),
              patch.dict('sys.modules', wuji_sdk=sdk),
              patch('hardware_trial.make_trial'),
              patch.object(agent, 'time', clock),
              patch.object(hardware_showcase, 'time', clock),
              patch.object(agent, 'drain_available', lambda sub: drain(sub, clock=clock.monotonic))):
            agent.worker('', NS(get_nowait=commands), NS(put=events.append),
                         motion_factory=lambda *args: hardware_showcase.HardwareShowcase(*args),
                         prepared=(hand, NS(close=lambda: None)))
        self.assertFalse([e for e in events if e['type']=='error'], events[-2:])
        self.assertEqual(hand.calls, ['disconnect'])
        self.assertEqual(len(hand.streams), 2)
        self.assertTrue(all(stream.closed for stream in hand.streams))
        self.assertTrue(events[-1]['feedback_cleanup']['resources_released'])
        states = [e for e in events if e['type']=='state']
        self.assertTrue(states)
        json.dumps(states, allow_nan=False)
        return states

    def test_reader_publishes_without_another_subscription(self):
        states = self.run_reader()
        for state in states:
            volts = state['metrics']['bus_voltage']
            self.assertEqual(volts['device_id'], state['device_id'])
            self.assertAlmostEqual(volts['age_ms'], 60.)
            self.assertAlmostEqual(volts['sampled_at_ms'],
                                   1700000000000 + 1000*state['latest']['received_host_s'], delta=1)
            self.assertEqual(volts['samples'], [dict(nid=n, vbus_V=24.) for n in NIDS])
            self.assertNotIn('bus_voltage', state['latest'])

    def test_reader_continues_when_voltage_accessor_fails(self):
        states = self.run_reader(fail_at=1)
        for state in states:
            self.assertNotIn('bus_voltage', state['metrics'])
            self.assertEqual(len(state['latest']['joints']), 20)
            self.assertFalse(state['hardware']['active'])

    def test_incomplete_new_frame_does_not_reuse_an_old_reading(self):
        states = self.run_reader(fail_at=2)
        self.assertGreater(len(states), 1)
        self.assertIn('bus_voltage', states[0]['metrics'])
        self.assertTrue(all('bus_voltage' not in state['metrics'] for state in states[1:]))
