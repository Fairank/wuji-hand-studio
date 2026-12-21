"""One on-demand simulation per workbench. No graphics imports in the host."""
import math
import multiprocessing as mp
from multiprocessing.connection import wait
import os
import re
import threading
import time


_IDLE_SECONDS = 20
_OPEN_TIMEOUT = 20
_FRAME_TIMEOUT = 6
_RANGES = {'amount': (0, 1), 'azimuth': (-180, 180), 'elevation': (-50, 50), 'zoom': (0.7, 1.6)}


def _validate(payload):
    if type(payload) is not dict:
        raise ValueError('Invalid simulation request')
    action, session = payload.get('action'), payload.get('session')
    if (type(session) is not str or not re.fullmatch('[a-f0-9]{32}', session)
            or type(action) is not str or action not in ('open', 'frame', 'ping', 'close')):
        raise ValueError('Invalid simulation session or action')
    fields = {'action', 'session'}
    if action == 'open':
        fields.add('side')
        if type(payload.get('side')) is not str or payload['side'] not in ('left', 'right'):
            raise ValueError('Invalid simulation side')
    elif action == 'frame':
        fields.update(_RANGES)
        fields.update(('mode', 'reset'))
        if (type(payload.get('mode')) is not str or payload['mode'] not in ('auto', 'manual', 'paused')
                or type(payload.get('reset')) is not bool):
            raise ValueError('Invalid simulation mode or reset flag')
        for name, (low, high) in _RANGES.items():
            value = payload.get(name)
            if type(value) not in (int, float) or not low <= value <= high or not math.isfinite(value):
                raise ValueError('Invalid simulation ' + name)
    if set(payload) != fields:
        raise ValueError('Unexpected simulation request fields')
    return action, session


def _make_engine(side):
    from live_physics import LivePhysics
    return LivePhysics(side)


def _watch_parent(sentinel):
    # A lost parent cannot send close, including during graphics startup.
    wait([sentinel])
    os._exit(1)


def _worker(link, side, factory, idle_seconds):
    threading.Thread(target=_watch_parent, args=(mp.parent_process().sentinel,), daemon=True).start()
    try:
        engine = factory(side)
        try:
            last = time.perf_counter()
            link.send({})
            while link.poll(idle_seconds):
                message = link.recv()
                if message is None:
                    break
                if message == 'ping':
                    link.send({})
                    continue
                now = time.perf_counter()
                # Pings keep ownership only. A resumed frame starts a new clock.
                dt = 0.0 if last is None else min(0.1, max(0.0, now - last))
                last = None if message['mode'] == 'paused' else now
                link.send(engine.frame(dt, **message))
        finally:
            engine.close()
    except Exception:
        # Never send native error details, local paths, or a partial frame.
        pass
    finally:
        link.close()


class _Session:
    def __init__(self, name, side):
        self.name = name
        self.busy = True
        self.done = threading.Event()
        self.stopping = threading.Event()
        context = mp.get_context('spawn')
        self.link, child = context.Pipe()
        try:
            self.process = context.Process(target=_worker, name='LivePhysics', daemon=True,
                                           args=(child, side, _make_engine, _IDLE_SECONDS))
            self.process.start()
        except BaseException:
            self.link.close()
            raise
        finally:
            child.close()


class LivePhysicsService:
    def __init__(self):
        self._lock = threading.Lock()
        self._closed = False
        self._current = None
        self._used = set()

    def _reap(self, owner):
        # Also collect abandoned sessions when no further browser requests arrive.
        owner.process.join()
        with self._lock:
            if self._current is owner:
                self._current = None
            if not owner.busy:
                owner.link.close()
            owner.process.close()
            owner.done.set()

    def _begin_stop(self, owner):
        if not owner.stopping.is_set():
            owner.stopping.set()
            try:
                owner.link.send(None)
            except (OSError, EOFError):
                pass

    def _finish_stop(self, owner):
        if not owner.done.wait(0.35):
            with self._lock:
                if self._current is owner:
                    owner.process.kill()
            if not owner.done.wait(1):
                raise ValueError('模拟进程退出尚未确认 / Simulation exit unconfirmed')

    def shutdown(self):
        with self._lock:
            self._closed = True
            owner = self._current
            if owner:
                self._begin_stop(owner)
        if owner:
            self._finish_stop(owner)

    def request(self, payload):
        action, name = _validate(payload)
        with self._lock:
            if self._closed:
                raise ValueError('Simulation service is closed')
            owner = self._current
            if action == 'open':
                if name in self._used:
                    raise ValueError('请重新打开模拟 / Start a fresh simulation')
                # Fence declined opens too: a retry must not seize a later vacancy.
                self._used.add(name)
                if owner:
                    raise ValueError('已有模拟正在运行 / Simulation already in use')
                try:
                    owner = _Session(name, payload['side'])
                    self._current = owner
                    threading.Thread(target=self._reap, args=(owner,), daemon=True).start()
                except Exception:
                    if self._current is not None:
                        self._current.process.kill()
                        self._current.process.join()
                        self._current.process.close()
                        self._current.link.close()
                        self._current = None
                    raise ValueError('无法启动模拟 / Cannot start simulation') from None
            else:
                if action == 'close':
                    self._used.add(name)  # A close can overtake the initial open.
                if not owner or owner.name != name or owner.stopping.is_set():
                    raise ValueError('模拟会话已结束 / Simulation session expired')
                if action == 'close':
                    self._begin_stop(owner)
                elif owner.busy:
                    raise ValueError('模拟帧处理中 / Simulation request in progress')
                else:
                    owner.busy = True
        if action == 'close':
            self._finish_stop(owner)
            return dict(ok=True, session=name)
        return self._exchange(owner, action, payload)

    def _exchange(self, owner, action, payload):
        # At most one reader per session. Never hold the service lock while
        # waiting for a model, a large image or a renderer that might hang.
        try:
            if action != 'open':
                command = 'ping' if action == 'ping' else {k:v for k,v in payload.items() if k not in ('session','action')}
                with self._lock:
                    if owner.stopping.is_set() or self._current is not owner:
                        raise EOFError
                    owner.link.send(command)
            timeout = _OPEN_TIMEOUT if action == 'open' else _FRAME_TIMEOUT
            if not owner.link.poll(timeout):
                raise TimeoutError
            result = owner.link.recv()
            if type(result) is not dict:
                raise ValueError
            with self._lock:
                if self._current is not owner or owner.stopping.is_set():
                    raise EOFError
                owner.busy = False
                return dict(result, ok=True, session=owner.name)
        except Exception:
            with self._lock:
                owner.busy = False
                if self._current is owner:
                    self._begin_stop(owner)
                else:
                    owner.link.close()
            self._finish_stop(owner)
            raise ValueError('模拟已中断，请重新打开 / Simulation interrupted; reopen to retry') from None
