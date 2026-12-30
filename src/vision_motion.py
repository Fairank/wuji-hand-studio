"""Camera follow on an already owned Hand 2. No camera, connection or web API here."""
from collections import deque
import os
import queue
import re
import time

from glove_motion import LiveMotion
from hardware_showcase import vector
from official_policy import LOWER_RAD, UPPER_RAD

ACTION = 'vision_follow'
MAX_AGE_S = .25


def available():
    # The Windows capture and the managed guest share a wall clock. No
    # assumption about clock synchronization with remote SSH controllers.
    return os.environ.get('WSL_DISTRO_NAME') == 'HandWorkbenchControl'


class VisionSource:
    def __init__(self, side):
        self.side = side
        self.seq = 0

    def check(self, now):
        # Never renew a camera deadline with controller receipt time, a wall
        # clock adjustment or a keepalive. Recheck after blocking SDK calls.
        if (not self.seq or not self.received <= now <= self.deadline
                or not 0 <= time.time() - self.captured <= MAX_AGE_S):
            raise ValueError('视觉帧已过期，检查相机与控制端时钟 / Camera frame expired')

    def target(self, now):
        self.check(now)
        return self.q

    def update(self, frame, now):
        if self.seq:
            self.check(now)  # A new frame cannot bridge an expired interval.
        if type(frame) is not dict or set(frame) != {'seq', 'captured', 'side', 'q'}:
            raise ValueError('视觉帧不完整 / Incomplete camera frame')
        seq, captured = frame['seq'], frame['captured']
        if (self.side not in ('left','right') or frame['side'] != self.side or
                type(seq) is not int or not self.seq < seq <= 2**53-1 or
                type(captured) not in (int,float) or not 0 < captured < 1e11 or
                (self.seq and captured <= self.captured)):
            raise ValueError('视觉帧左右手或顺序错误 / Camera hand or sequence mismatch')
        age = time.time() - captured
        if not 0 <= age <= MAX_AGE_S:
            raise ValueError('相机图像已过期或时钟不同步 / Stale camera input or clock mismatch')
        try:
            q = vector(frame['q'])
        except OverflowError:
            raise ValueError('视觉目标数值异常 / Invalid camera target') from None
        if any(not lo <= value <= hi for value,lo,hi in zip(q, LOWER_RAD, UPPER_RAD)):
            raise ValueError('视觉目标超出关节范围 / Camera target outside joint limits')
        self.seq, self.captured, self.received = seq, captured, now
        self.deadline = now + (MAX_AGE_S - age)
        self.q = q


class VisionMotion(LiveMotion):
    """Retain normal showcase/probe behavior between explicit follow sessions."""
    def __init__(self, hand, device_id, command_factory, *, side, requests, **kwargs):
        super().__init__(hand, device_id, command_factory, source=VisionSource(side), **kwargs)
        self.device_id = device_id
        self.requests = requests
        self.deferred = deque()
        self.rejected_lease = None

    def next_request(self):
        return self.deferred.popleft() if self.deferred else self.requests.get_nowait()

    def note_rejection(self, c):
        """A rejected start cannot serve as proof that the hand stopped.

        Preserve the native owner's ability to request an exact disable after
        a failed preflight, including rejection before command dispatch.
        """
        lease = c.get('lease')
        if (c.get('name') == 'hardware_start' and c.get('action') == ACTION
                and self.device_id and c.get('expected_serial') == self.device_id
                and isinstance(c.get('vision'), dict) and c['vision'].get('side') == self.source.side
                and c.get('workspace_clear') is True and isinstance(lease,str)
                and re.fullmatch('[0-9a-f]{32}',lease) and lease not in self._used_leases
                and not (self.active or self.owned or self.rejected_lease)):
            self._used_leases.add(lease)
            if not self.disable_confirmed:
                self.rejected_lease = lease

    def start(self, c, row, diag, now):
        if c.get('action') != ACTION:
            return super().start(c, row, diag, now)
        if self.active or self.owned:
            raise ValueError('已有动作或停用状态待确认')
        if (not available() or set(c) != {'name','action','lease','workspace_clear',
                                          'expected_serial','expected_control_mode','vision'}
                or not self.device_id or c['expected_serial'] != self.device_id
                or c['expected_control_mode'] not in ('Mit','MitV2')):
            raise ValueError('请确认本机控制端和灵巧手身份 / Check the local controller and hand identity')
        source = VisionSource(self.source.side)
        source.update(c['vision'], now)
        self.source = source
        self.start_follow(c, row, diag, now, action=ACTION, reason='摄像头跟随 · 当前控制端参数')

    def configure_control(self):
        if self.action == ACTION:
            # The initial mode and joint-order checks may have blocked.
            self.check_write_time()
        super().configure_control()

    def _accept_target(self, c, now):
        if set(c) != {'name','lease','vision'}:
            raise ValueError('无效的视觉跟随指令 / Invalid camera input')
        self.source.update(c['vision'], now)

    def _check_start_queue(self, now):
        # Readbacks and opening a publisher can block. A stop,
        # disconnect or invalid frame already pending must veto the enable.
        # Leave unrelated operations queued in their original order.
        def check_cancelled(c):
            if (c['name'] == 'disconnect' or
                    c['name'] == 'hardware_stop' and c.get('lease', self.lease) == self.lease):
                raise ValueError('已取消视觉跟随 / Camera follow cancelled')
        for c in self.deferred:
            check_cancelled(c)
        for _ in range(32):
            try:
                c = self.requests.get_nowait()
            except queue.Empty:
                return
            if c['name'] == 'vision_target':
                if c.get('lease') == self.lease:
                    self._accept_target(c, now)
                continue
            self.deferred.append(c)
            check_cancelled(c)
        raise ValueError('视觉跟随启动时指令积压 / Camera startup queue backlog')

    def check_write_time(self):
        now = super().check_write_time()
        if self.action == ACTION:
            if not self.active:
                self._check_start_queue(now)
                now = super().check_write_time()
            self.source.check(now)
        return now

    def command(self, c, row, diag, now):
        name = c['name']
        if name == 'vision_target':
            if self.active and self.action == ACTION and c.get('lease') == self.lease:
                try:
                    self._accept_target(c, now)
                except ValueError as error:
                    self.stop(str(error))
            return
        if name == 'hardware_stop':
            if 'lease' in c and (c['lease'] != (self.rejected_lease or self.lease)
                    or not (self.active or self.owned or self.rejected_lease)):
                return
            super().command(c, row, diag, now)
            if self.disable_confirmed:
                self.rejected_lease = None
            return
        if self.rejected_lease and name in ('hardware_start','hardware_trial','hardware_probe'):
            raise ValueError('请先确认上一次停用状态 / Confirm the preceding stop first')
        if (self.action == ACTION and self.active and
                name not in ('hardware_keepalive', 'hardware_stop')):
            raise ValueError('视觉跟随期间请先停止 / Stop camera follow first')
        return super().command(c, row, diag, now)

    def tick(self, row, diag, now):
        if self.action == ACTION:
            return self.tick_follow(row, diag, now)
        return super().tick(row, diag, now)

    def status(self):
        if self.action == ACTION:
            status = self.follow_status('official_sdk_vision_retarget', 'MediaPipe → RetargetSession → Hand 2')
        else:
            status = super().status()
        if available():
            status['vision_follow_version'] = 1
        if self.rejected_lease:
            status['vision_start_rejected'] = True
        return status
