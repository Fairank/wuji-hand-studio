"""Real spawn and IPC. All engines below are synthetic and device-free."""
from functools import partial
import multiprocessing as mp
import os
import threading
import time
import unittest
from unittest.mock import patch

import live_physics_service as live


A, B, C = 'a' * 32, 'b' * 32, 'c' * 32
OPEN = dict(action='open', session=A, side='left')
PING = dict(action='ping', session=A)
FRAME = dict(action='frame', session=A, mode='auto', amount=0.5,
             azimuth=-180, elevation=50, zoom=0.7, reset=False)
CLOSE = dict(action='close', session=A)


class Engine:
    def __init__(self, side, *, started=None, stopped=None, block=None, fail=None):
        self.side, self.started, self.stopped = side, started, stopped
        self.block, self.fail, self.count = block, fail, 0
        if fail == 'open':
            raise RuntimeError('private loader detail')

    def frame(self, dt, mode, amount, azimuth, elevation, zoom, reset=False):
        if self.started is not None:
            self.started.set()
        if self.block is not None:
            self.block.wait(10)
        if self.fail == 'frame':
            raise RuntimeError('private renderer detail')
        if self.fail == 'crash':
            os._exit(2)
        self.count += 1
        return dict(jpeg='YWJj', time=dt, position=[0.0] * 20, target=[amount] * 20,
                    travel=self.count, contact=reset, amount=amount, side=self.side,
                    pid=os.getpid(), camera=[azimuth, elevation, zoom], mode=mode)

    def close(self):
        if self.stopped is not None:
            self.stopped.set()


class TestLivePhysics(unittest.TestCase):
    def setUp(self):
        self.ctx = mp.get_context('spawn')
        self.service = live.LivePhysicsService()
        self.addCleanup(self.service.shutdown)
        self.request = self.service.request

    def start(self, message=OPEN, **kwargs):
        with patch.object(live, '_make_engine', partial(Engine, **kwargs)):
            self.assertEqual(self.request(message), dict(ok=True, session=message['session']))

    def refused(self, *messages):
        for message in messages:
            with self.subTest(message=message), self.assertRaises(ValueError):
                self.request(message)

    def test_idle_construction_strict_protocol_and_shutdown(self):
        with patch.object(live.mp, 'get_context', side_effect=AssertionError('unexpected spawn')):
            idle = live.LivePhysicsService()
            idle.shutdown()
            self.refused(None, [], {}, FRAME, PING, CLOSE, dict(OPEN, action='start'),
                         dict(OPEN, session='A'*32), dict(OPEN, session=1), dict(OPEN, session='a'*31),
                         dict(OPEN, session='a'*32+'\n'), dict(OPEN, side='Left'), dict(OPEN, side=[]),
                         dict(OPEN, amount=1), dict(CLOSE, side='left'), dict(PING, reset=True), PING)
            self.refused(OPEN)  # Even an early close fences the delayed open.
            self.service.shutdown()
            self.refused(dict(OPEN, session=B))

    def test_only_requested_frames_advance_and_bad_messages_do_not_poison_session(self):
        stopped = self.ctx.Event()
        self.start(stopped=stopped)
        self.refused(*(dict(FRAME, **{field:value}) for field, value in (
            ('mode','other'), ('mode',[]), ('amount',True), ('amount',1.001), ('amount',-1),
            ('amount',10**600), ('amount','1'), ('azimuth',180.1), ('azimuth',float('inf')),
            ('elevation',-51), ('zoom',0.6), ('zoom',1.61), ('zoom',float('nan')),
            ('reset',1), ('reset',None), ('side','right'))))
        self.refused(*({k:v for k,v in FRAME.items() if k != field} for field in FRAME))
        self.assertEqual(self.request(PING), dict(ok=True,session=A))
        frame = self.request(FRAME)
        self.assertNotEqual(frame['pid'], os.getpid())
        self.assertEqual((frame['ok'],frame['session'],frame['travel'],frame['side']), (True,A,1,'left'))
        self.assertTrue(0 <= frame['time'] <= 0.1)
        self.assertEqual(self.request(dict(FRAME, mode='paused'))['travel'], 2)
        # Spend more than one capped frame paused, regardless of clock resolution.
        time.sleep(0.12)
        self.assertEqual(self.request(PING), dict(ok=True,session=A))
        state = self.request(dict(FRAME, mode='manual', amount=1, reset=True, zoom=1.6, azimuth=180, elevation=-50))
        self.assertEqual(state['time'], 0.0)  # No paused wall time charged on resume.
        self.assertEqual(state['camera'], [180,-50,1.6])
        self.assertEqual(state['target'], [1]*20)
        self.assertTrue(state['contact'])
        self.assertEqual(self.request(CLOSE), dict(ok=True,session=A))
        self.assertTrue(stopped.is_set())

    def test_exclusivity_replay_and_late_close(self):
        self.start()
        self.refused(OPEN, dict(OPEN,session=B), dict(CLOSE,session=B), dict(PING,session=B))
        self.assertEqual(self.request(FRAME)['travel'], 1)
        self.request(CLOSE)
        self.refused(OPEN, CLOSE, dict(OPEN,session=B))
        self.start(dict(OPEN,session=C,side='right'))
        self.refused(FRAME, PING, CLOSE, OPEN)
        self.assertEqual(self.request(dict(FRAME,session=C))['side'], 'right')

    def test_reap_idle_worker_and_allow_fresh_retry(self):
        stopped = self.ctx.Event()
        with patch.object(live, '_IDLE_SECONDS', 0.3):
            self.start(stopped=stopped)
        session = self.service._current
        self.assertTrue(stopped.wait(5))
        self.assertTrue(session.done.wait(5))
        self.refused(FRAME, PING, OPEN)
        self.start(dict(OPEN, session=B))

    def test_worker_failure_and_explicit_retry(self):
        with patch.object(live, '_make_engine', partial(Engine,fail='open')):
            with self.assertRaises(ValueError) as failure:
                self.request(OPEN)
        self.assertNotIn('private',str(failure.exception))
        self.refused(OPEN)
        self.start(dict(OPEN,session=B),fail='frame')
        self.refused(dict(FRAME,session=B))
        self.start(dict(OPEN,session=C),fail='crash')
        self.refused(dict(FRAME,session=C))

    def blocked(self):
        entered, unblock = self.ctx.Event(), self.ctx.Event()
        self.start(started=entered,block=unblock)
        results = []
        def render():
            try:
                results.append(self.request(FRAME))
            except ValueError:
                results.append('retired')
        thread = threading.Thread(target=render, daemon=True)
        thread.start()
        self.assertTrue(entered.wait(5))
        return results, thread, unblock

    def test_shutdown_does_not_wait_for_renderer(self):
        results, thread, _ = self.blocked()
        self.refused(FRAME, PING)
        started = time.monotonic()
        self.service.shutdown()
        self.assertLess(time.monotonic()-started, 3)
        thread.join(3)
        self.assertEqual(results, ['retired'])
        self.refused(dict(OPEN,session=B))
        self.assertIsNone(self.service._current)

    def test_close_discards_inflight_reply(self):
        results, thread, unblock = self.blocked()
        session = self.service._current
        closer = threading.Thread(target=self.request,args=(CLOSE,),daemon=True)
        closer.start()
        self.assertTrue(session.stopping.wait(3))
        unblock.set()
        closer.join(3)
        self.assertFalse(closer.is_alive())
        self.start(dict(OPEN,session=B))
        thread.join(3)
        self.assertEqual(results, ['retired'])
        self.assertEqual(self.request(dict(FRAME,session=B))['travel'], 1)

    def test_frame_timeout_retires_only_matching_worker(self):
        unblock = self.ctx.Event()
        self.start(block=unblock)
        with patch.object(live, '_FRAME_TIMEOUT', 0.1):
            self.refused(FRAME)
        self.refused(OPEN)
        self.start(dict(OPEN,session=B))
