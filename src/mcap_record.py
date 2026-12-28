"""Single-use SDK recorder on the already connected Hand 2 worker.

No discovery, separate device handle, control writes or user-selected paths.
The SDK records the joint_states/control_mode timeline automatically.
"""
import asyncio
import hashlib
import math
import os
import stat


_MAGIC = b'\x89MCAP0\r\n'


async def _call(method, *args):
    # PyO3 can require an active loop at the moment the method is called.
    return await asyncio.wait_for(method(*args), timeout=3.)


def _count(value):
    if type(value) is not int or value < 0:
        raise ValueError('Invalid SDK recording count')
    return value


def _verified_summary(path, serial, summary, original):
    topic = '/' + serial + '/joint_states'
    channels = []
    for item in summary.channels:
        if item.channel_name not in (topic, topic + '/control_mode', '/' + serial + '/joint_diagnostics'):
            raise ValueError('Unexpected SDK recording device or channel')
        channels.append(dict(channel_name=item.channel_name, frame_count=_count(item.frame_count)))
    if topic not in [c['channel_name'] for c in channels] or len({c['channel_name'] for c in channels}) != len(channels):
        raise ValueError('Missing or duplicate SDK recording channel')
    total_frames = _count(summary.total_frames)
    if total_frames != sum(c['frame_count'] for c in channels):
        raise ValueError('Inconsistent SDK recording frame counts')
    size = _count(summary.file_size)
    duration = summary.duration_s
    if type(duration) not in (int, float) or not math.isfinite(duration) or duration < 0:
        raise ValueError('Invalid SDK recording duration')
    quality = {}
    for key in ('total_frames', 'dropped_frames', 'frame_drop_rate', 'avg_sync_offset_ms',
                'max_sync_offset_ms', 'sync_rate', 'spc_alert_count', 'duration_s'):
        value = getattr(getattr(summary, 'quality', None), key, None)
        if type(value) in (int, float) and math.isfinite(value):
            quality[key] = value

    # Only the file reserved for this recording is eligible for retrieval.
    if not os.path.samestat(original, path.lstat()):
        raise ValueError('SDK recording file replaced')
    with path.open('rb') as stream:
        current = os.fstat(stream.fileno())
        if (not stat.S_ISREG(current.st_mode) or not os.path.samestat(original, current)
                or current.st_size != size or size < 2 * len(_MAGIC)):
            raise ValueError('SDK recording size or identity mismatch')
        if stream.read(len(_MAGIC)) != _MAGIC:
            raise ValueError('Missing MCAP header')
        stream.seek(-len(_MAGIC), os.SEEK_END)
        if stream.read() != _MAGIC:
            raise ValueError('Missing MCAP trailer')
        stream.seek(0)
        digest = hashlib.sha256()
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
    return dict(status='complete', device_id=serial, file_size=size, sha256=digest.hexdigest(),
                total_frames=total_frames, duration_s=duration,
                channels=channels, quality=quality)


class NativeRecording:
    def __init__(self, directory, serial, subscription, sdk, diagnostics=None):
        self.path = directory / 'feedback.mcap'
        self.loop = self.handle = None
        self.serial = serial
        try:
            factory = getattr(sdk, 'TopicRecorder', None)
            if not callable(factory):
                self.info = dict(status='unavailable', error='SDK TopicRecorder unavailable')
                return
            recorder = factory(compression='lz4')
            recorder.record(subscription)
            if diagnostics is not None:
                # Some SDKs cannot serialize joint_diagnostics. The registered
                # joint_states topic and its automatic timeline remain useful.
                try:
                    recorder.record(diagnostics)
                except Exception:
                    pass
            # start() overwrites existing files. Reserve an exclusive file in
            # the newly created private report directory before handing it off.
            with self.path.open('xb') as reserved:
                self.original = os.fstat(reserved.fileno())
            self.loop = asyncio.new_event_loop()
            self.handle = self.loop.run_until_complete(_call(recorder.start, str(self.path)))
            if self.handle is None:
                raise ValueError('Missing SDK recording handle')
            self.info = dict(status='recording', device_id=serial)
        except (Exception, asyncio.CancelledError) as error:
            self._failed('start', error)
            self._close_loop()

    def _failed(self, stage, error):
        # Keep any partial file as local evidence. Never publish it as complete.
        self.info = dict(status='error', device_id=self.serial,
                         error='MCAP ' + stage + ' failed: ' + type(error).__name__)

    def _close_loop(self):
        if self.loop is not None:
            self.loop.close()
            self.loop = None

    def finish(self):
        # SDK stop is single use, even when reporting a channel or I/O failure.
        handle, self.handle = self.handle, None
        if handle is not None:
            try:
                summary = self.loop.run_until_complete(_call(handle.stop))
                self.info = _verified_summary(self.path, self.serial, summary, self.original)
            except (Exception, asyncio.CancelledError) as error:
                self._failed('stop', error)
            finally:
                self._close_loop()
        return self.info
