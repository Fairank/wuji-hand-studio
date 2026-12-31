"""VM SDK process, read-only until explicit commissioning or playback.

All motion requires a live browser lease. Commissioning never implies a
reviewed full-action profile. stdin EOF ends the session; no auto reconnect.
"""
import collections
import io
import ipaddress
import json
import math
import multiprocessing as mp
import os
from pathlib import Path
import queue
import select
import sys
import time
import uuid

if os.environ.get('WUJI_PARAMETERS_JSON'):
    from agent_bootstrap import install_parameters
    install_parameters(os.environ['WUJI_PARAMETERS_JSON'])

from capture import require_left, serialize_frame, read_hand_mode, effort_unit, without_effort_unit, has_complete_effort
from feedback_stream import drain_available
from timing_stats import summarize_timing
from joint_stats import JointRates
from hardware_showcase import HardwareShowcase, NIDS
from mcap_record import NativeRecording

LABELS = {'baseline', 'thumb', 'index', 'middle', 'ring', 'little', 'withdrawal'}
HARDWARE_COMMANDS = {'hardware_start','hardware_probe','hardware_trial','hardware_stop','hardware_pause','hardware_resume','hardware_keepalive','hardware_group_commit','hardware_group_pause','hardware_group_resume'}
_session=os.environ.get('WUJI_SESSION_ID','')
if _session and (len(_session)!=16 or any(c not in '0123456789abcdef' for c in _session)):
    raise ValueError('Invalid controller session ID')
ROOT = Path(__file__).resolve().parent / 'sessions'
if _session:ROOT=ROOT/_session


def validate_command(command):
    if not isinstance(command, dict):
        raise ValueError('Invalid request')
    name = command.get('name')
    if command.get('action') == 'vision_follow' or 'vision' in command:
        raise ValueError('Camera poses require the native controller transport')
    if name=='sdk_user_catalog':
        if set(command)!={'name'}:raise ValueError('Invalid SDK wearer read')
        return command
    if isinstance(name,str) and name.startswith('glove_'):
        from glove_protocol import validate
        return validate(command)
    if name not in {'connect', 'discover', 'disconnect', 'record', 'stop'} | HARDWARE_COMMANDS:
        raise ValueError('Unsupported console operation')
    if name in {'connect','discover'}:
        if name=='discover' and 'include_gloves' in command and type(command['include_gloves']) is not bool:
            raise ValueError('Invalid typed discovery option')
        if type(command.get('auto_detect', False)) is not bool:
            raise ValueError('Invalid discovery mode')
        serial = command.get('serial', '')
        if not isinstance(serial, str) or len(serial)>80 or (serial and not all(c.isascii() and (c.isalnum() or c in '-_') for c in serial)):
            raise ValueError('Invalid device serial')
        address = command.get('address', '')
        if not isinstance(address, str):
            raise ValueError('Address must be IPv4 with an optional port')
        if address:
            from zenoh_route import valid_data_port
            host,separator,port=address.partition(':')
            ipaddress.IPv4Address(host)
            if separator and (not port.isascii() or not port.isdecimal() or not valid_data_port(int(port))):
                raise ValueError('Invalid device port')
    if name == 'record':
        seconds = command.get('seconds')
        if type(seconds) is not int or seconds not in {10, 30, 60}:
            raise ValueError('Choose 10, 30 or 60 seconds')
        if command.get('label') not in LABELS:
            raise ValueError('Unknown human annotation')
    return command


def transport_command(command, *, glove_mode):
    """The host-only camera channel must not be exposed in validate_command."""
    if not glove_mode and isinstance(command, dict):
        if command.get('name') == 'vision_target' or (
                command.get('name') == 'hardware_start' and command.get('action') == 'vision_follow'):
            # Deliver malformed native frames too: only the worker can check
            # the exact active lease and stop if that source is defective.
            return command
    return validate_command(command)


def read_request(stream, pending):
    """Read one JSON line without hiding a queued stop in TextIO read-ahead."""
    if b'\n' not in pending:
        if not select.select([stream], [], [], .04)[0]:
            return None
        try:
            fd = stream.fileno()
        except (AttributeError, io.UnsupportedOperation):
            return stream.readline()
        chunk = os.read(fd, 65536)
        if not chunk:
            return b''
        pending.extend(chunk)
    end = pending.find(b'\n')
    if end < 0:
        return None
    line = pending[:end+1]
    del pending[:end+1]
    return line


def rate(rows, field):
    if len(rows) < 2:
        return None
    duration = rows[-1][field] - rows[0][field]
    if field == 'device_timestamp_us':
        duration /= 1e6
    return (len(rows)-1)/duration if duration > 0 else None


class Recorder:
    def __init__(self, root=ROOT):
        self.root = Path(root)
        self.active = False
        self.frames = 0
        self.seconds = 0
        self.label = 'baseline'
        self.elapsed_s = 0.
        self.pending_report = None
        self.summary_error = None
        self.raw_feedback_error = None
        self.native = None

    def start(self, label, seconds, now, *, mode='legacy', subscription=None, device_id=None,
              queue_empty=True, diagnostics=None):
        if self.active or self.pending_report is not None:
            raise ValueError('Recording already active or its summary is awaiting save')
        validate_command(dict(name='record', label=label, seconds=seconds))
        self.id = uuid.uuid4().hex
        self.path = self.root/self.id
        self.path.mkdir(mode=0o700, parents=True, exist_ok=False)
        self.label, self.seconds, self.started = label, seconds, now
        self.mode = mode
        self.device_id = device_id
        self.unverified = 0
        self.pending_rows = []
        self.bracket = subscription is not None and mode in ('mit','position','mit_v2')
        self.queue_empty = queue_empty
        self.checked_at = now
        self.frames = 0
        self.elapsed_s = 0.
        self.summary_error = None
        self.raw_feedback_error = None
        self.host, self.device = [], []
        self.file = (self.path/'feedback.jsonl').open('x', encoding='utf-8', buffering=1024*1024)
        self.active = True
        self.native = None
        if subscription is not None:
            opening = time.monotonic()
            self.native = NativeRecording(self.path, device_id, subscription, sys.modules.get('wuji_sdk'), diagnostics)
            # The first readback still precedes startup. Only the requested
            # recording duration starts after the SDK has finished opening.
            self.started += time.monotonic() - opening

    def _write(self, row, verified):
        if self.native is not None and not has_complete_effort(row):
            verified = False
        if not verified:
            row = without_effort_unit(row)
            self.unverified += 1
        # Legacy is identified by read_hand_mode from a known, pre-mode SDK.
        # A raw JSONL consumer cannot infer that proof from a field name alone.
        row = dict(row,effort_verified=bool(verified and self.native is not None
            and row.get('control_mode')==self.mode and self.mode in ('mit','mit_v2','position','legacy')))
        try:
            self.file.write(json.dumps(row, separators=(',', ':'), allow_nan=False)+'\n')
        except OSError as error:
            self.raw_feedback_error = str(error)[:500]
            raise

    def check_mode(self, mode, now):
        """Flush only rows between matching live reads. Never guess across a gap."""
        previous = self.checked_at
        verified = self.mode == mode and previous is not None and 0 <= now-previous <= .5
        pending, self.pending_rows = self.pending_rows, []
        self.checked_at = now if mode is not None else None
        for row in pending:
            self._write(row, verified and row.get('control_mode') == mode and previous <= row['host_s'] <= now)

    def add(self, row):
        if not self.active or self.pending_report is not None:
            return
        if self.bracket and self.queue_empty:
            # Bound memory even if the SDK keeps returning full batches.
            if len(self.pending_rows) >= 1024:
                self.check_mode(None, row['host_s'])
            self.pending_rows.append(row)
        else:
            self._write(row, self.native is None or self.mode == 'legacy')
        self.host.append(dict(seq=row['seq'], host_s=row['host_s']))
        stamp = row.get('device_timestamp_us')
        if isinstance(stamp, (int, float)) and math.isfinite(stamp):
            self.device.append(dict(seq=row['seq'], host_s=stamp/1e6))
        self.frames += 1
        self.elapsed_s = row['host_s']-self.started

    def finish(self, reason, now):
        if not self.active:
            return None
        if self.pending_report is None:
            if self.native is not None:
                self.native.finish()
            # Disconnection, faults and mode drift leave an unverified tail.
            self.check_mode(None, now)
            self.elapsed_s = now-self.started
            from device_profiles import controller_profile
            selected = controller_profile()
            self.pending_report = dict(id=self.id, label=self.label, seconds=self.elapsed_s,
                requested_seconds=self.seconds, frames=self.frames, reason=reason,
                side=selected['side'], generation=selected['generation'], read_only=True, recognition_enabled=False, motion_commands_sent=False,
                annotation_source='human_selection_not_model_prediction',
                units=dict(position='rad', velocity='rad/s', effort=effort_unit(self.mode) if selected['generation']=='hand2' else 'unavailable'),
                host_arrival=summarize_timing(self.host),
                device_timestamp_intervals=summarize_timing(self.device),
                raw_feedback_location=str(self.path/'feedback.jsonl'))
            if self.native is not None:
                self.pending_report.update(device_id=self.device_id,control_mode=self.mode,
                    unverified_effort_frames=self.unverified,mcap=self.native.info)
                if self.unverified:self.pending_report['units']['effort']='unknown'
        result=self.pending_report
        try:
            try:self.file.close()
            except OSError as error:
                self.raw_feedback_error=str(error)[:500]
                result.update(raw_feedback_flush_confirmed=False,raw_feedback_integrity='unconfirmed',raw_feedback_error=self.raw_feedback_error)
                raise
            # A second close succeeding cannot recover data lost by an earlier
            # flush failure. Keep that uncertainty in the eventual report.
            if self.raw_feedback_error:
                result.update(raw_feedback_flush_confirmed=False,raw_feedback_integrity='unconfirmed',raw_feedback_error=self.raw_feedback_error)
            else:result.update(raw_feedback_flush_confirmed=True,raw_feedback_integrity='flushed')
            # Retain this clearly pending file on failure. A retry writes the
            # same frozen report; an incomplete write is never summary.json.
            pending=self.path/'summary.pending.json'
            with pending.open('w',encoding='utf-8') as stream:
                stream.write(json.dumps(result,ensure_ascii=False,indent=2));stream.flush();os.fsync(stream.fileno())
            os.replace(pending,self.path/'summary.json')
        except OSError as error:
            self.summary_error=str(error)[:500]
            raise
        self.active = False
        self.pending_report = None
        self.summary_error = None
        self.host, self.device = [], []
        return result

    def state(self):
        return dict(active=self.active, frames=self.frames, elapsed_s=self.elapsed_s,
                    mcap=self.native.info if self.native is not None else dict(status='unavailable'),
                    label=self.label, seconds=self.seconds,summary_pending=self.pending_report is not None,
                    summary_error=self.summary_error,raw_feedback_integrity='unconfirmed' if self.raw_feedback_error else 'not_finalized' if self.active else 'flushed' if hasattr(self,'file') else 'not_recorded')


def worker_auto(address, serial, requests, events):
    from device_discovery import connect_discovered, HandUnavailableBeforeConnect, SelectionRequired
    hand = route = ownership = None
    closed=None;failed=False
    class Forward:
        def put(self,event):
            nonlocal closed
            if event.get('type')=='closed':closed=event
            else:events.put(event)
    forward=Forward()
    try:
        from wuji_sdk import SdkManager
        hand, route, selected = connect_discovered(SdkManager.instance(), address, serial)
        if sys.platform.startswith('linux'):
            from device_ownership import DeviceOwnership
            ownership = DeviceOwnership(hand.serial_number)
        os.environ['WUJI_HAND_PROFILE'] = selected['id']
        events.put(dict(type='identity', profile=selected['id'], device_id=str(hand.serial_number)))
        if selected['generation'] == 'hand1':
            from first_generation import worker_first
            owned_hand = hand; hand = None
            worker_first(address, requests, forward, prepared_hand=owned_hand)
        else:
            # Keep the ownership descriptor alive until the worker returns.
            owned_hand, owned_route = hand, route;hand = route = None
            worker(address, requests, forward, prepared=(owned_hand, owned_route))
    except SelectionRequired as error:
        failed=True
        events.put(dict(type='selection', devices=error.devices, message=str(error)))
    except HandUnavailableBeforeConnect as error:
        events.put(dict(type='error',message=str(error)))
        # Discovery propagates this typed outcome only after its routes close.
        if serial:
            closed=dict(type='closed',hardware=dict(active=False,stop_confirmed=False,enable_attempted=False),
                feedback_cleanup=dict(version=1,kind='feedback_not_opened',serial=serial,
                    enable_attempted=False,resources_released=True))
    except Exception as error:
        failed=True
        events.put(dict(type='error', message=str(error)))
    finally:
        for resource,method in ((hand,'disconnect'),(route,'close'),(ownership,'close')):
            if resource is None:continue
            try:
                if getattr(resource,method)() is False:raise RuntimeError('Hand resource release was not acknowledged')
            except Exception as error:
                failed=True;events.put(dict(type='error',message=str(error)))
        if not failed and closed is not None:events.put(closed)


def startup_samples(old_row,old_diag,row,diag,now):
    """Bound the age of both streams across a blocking startup operation.

    The two device timelines can have different origins. Use deltas within
    each stream and keep the original dequeue times in recordings untouched.
    """
    def checked(before,after):
        if not before or not after:raise ValueError('启用前缺少反馈或诊断')
        start,end=before.get('device_timestamp_us'),after.get('device_timestamp_us')
        if type(start) is not int or type(end) is not int or not 0<=start<=end:
            raise ValueError('启用前设备时间戳异常')
        effective=min(after['host_s'],before['host_s']+(end-start)*1e-6)
        if not 0<=now-effective<=.1:raise ValueError('启用前设备反馈或诊断已过期')
        return dict(after,host_s=effective)
    return checked(old_row,row),checked(old_diag,diag),now


def display_feedback(row, confirmed, now):
    """Keep the newest pose separate from effort bracketed by two mode reads."""
    if row is None:
        return None
    complete=has_complete_effort(row)
    if complete and (row['control_mode']=='legacy' or row is confirmed and 0 <= now-row['host_s'] <= .25):
        return dict(row,effort_verified=True)
    # control_mode remains the connected mode for start preflight. Only the
    # original 'recent' row is ever passed to the controller, never this copy.
    result = dict(without_effort_unit(row),control_mode=row['control_mode'],effort_verified=False)
    if (complete and confirmed is not None and confirmed['control_mode']==row['control_mode']
            and confirmed['host_s']<=row['host_s']<=now<=confirmed['host_s']+.25):
        key='effort_A' if confirmed['control_mode']=='mit' else 'effort_Nm'
        result['effort_sample']=dict(seq=confirmed['seq'],host_s=confirmed['host_s'],
            control_mode=confirmed['control_mode'],joints=[{'nid':j['nid'],key:j[key]} for j in confirmed['joints']])
    return result


def _read_bus_voltage(joint):
    # A missing optional display value must not block diagnostics or control.
    try:
        return joint.vbus_v_fb
    except Exception:
        return None


def _bus_voltage_snapshot(diagnostic, now, device_id):
    """Expose one complete diagnostic at display rate, never merge old readings.

    Both timestamps refer to host receipt, not a new ADC conversion.
    """
    if not diagnostic or not isinstance(device_id, str) or not device_id.strip():
        return None
    try:
        received = diagnostic['host_s']
        joints = diagnostic['joints']
        if type(received) not in (int, float) or len(joints) != len(NIDS):
            return None
        age_ms = (now - received) * 1000
        if not 0 <= age_ms <= 2000:
            return None
        values = {}
        for joint in joints:
            nid, volts = joint['nid'], joint['vbus_V']
            if (type(nid) is not int or type(volts) not in (int, float)
                    or not math.isfinite(volts) or volts <= 0):
                return None
            values[nid] = volts
        # Looking up every expected ID also rejects duplicates and unknown IDs.
        samples = [dict(nid=nid, vbus_V=values[nid]) for nid in NIDS]
        return dict(device_id=device_id, age_ms=age_ms,
                    sampled_at_ms=int(time.time() * 1000 - age_ms), samples=samples)
    except (KeyError, TypeError, ArithmeticError, ValueError, OSError):
        return None


def worker(address, requests, events, motion_factory=HardwareShowcase, prepared=None):
    from device_profiles import controller_profile
    if controller_profile()["generation"]=="hand1":
        from first_generation import worker_first
        return worker_first(address,requests,events)
    hand = sub = diagnostics = motion = protocol_route = ownership = None
    handled_lease = None
    recorder = Recorder();emit_state=None
    def finish(reason,retry=False):
        if recorder.pending_report is not None and not retry:return
        if (recorder.active and recorder.pending_report is None and reason in ('completed','user_stop')
                and not verify_mode()):
            reason='control_mode_changed'
        if emit_state is not None and (recorder.active or recorder.pending_report is not None):
            try:emit_state(time.monotonic())
            except Exception:
                # A broken event sink must not prevent the final SDK stop.
                if reason not in ('feedback_error','disconnected'):raise
        try:report = recorder.finish(reason, time.monotonic())
        except (OSError,ValueError,TypeError):
            events.put(dict(type='notice',message='录制摘要尚未保存；已有原始文件保留，请检查存储后点击停止采集重试 / Recording summary is not saved; existing raw files are retained. Check storage, then use Stop recording to retry.'))
            return
        if report:
            if report.get('raw_feedback_flush_confirmed') is False:
                events.put(dict(type='notice',message='录制摘要已保存，但原始数据写入完整性仍未确认 / Recording summary saved; raw feedback completeness remains unconfirmed.'))
            if report.get('mcap',{}).get('status')=='error':
                events.put(dict(type='notice',message='MCAP 录制未确认，请核对 JSONL 采集结果 / MCAP recording unconfirmed. Check the JSONL capture.'))
            events.put(dict(type='report', report=report))
    try:
        from wuji_sdk import SdkManager, Handedness, WujiHand2
        from device_profiles import controller_profile
        selected=controller_profile()
        kwargs = dict(device_name='wuji_hand_2')
        if address:
            kwargs['address'] = address
        else:
            kwargs['handedness'] = Handedness.Left if selected['side']=='left' else Handedness.Right
        from zenoh_route import managed_wsl, connect_managed_hand
        if prepared is not None:
            hand, protocol_route = prepared
        elif managed_wsl():
            hand, protocol_route = connect_managed_hand(SdkManager.instance(), address, selected['side'])
        else:
            hand = SdkManager.instance().connect(**kwargs)
        require_left(hand)
        device_id = str(hand.serial_number)
        if prepared is None:
            events.put(dict(type='identity', profile=selected['id'], device_id=device_id))
        if prepared is None and sys.platform.startswith('linux'):
            from device_ownership import DeviceOwnership
            ownership=DeviceOwnership(device_id)
        from device_versions import read_handle_version
        device_version=read_handle_version(hand,device_id)
        # Pin the unit for this connection. Active motion checks the live
        # resource itself. In idle mode, detect external changes separately.
        mode=read_hand_mode(hand)
        mode_checked_at=time.monotonic()
        confirmed_effort=None
        drained=False
        command_type=None
        def make_command(**kwargs):
            nonlocal command_type
            if command_type is None:
                from wuji_sdk import JointCommand
                command_type=JointCommand
            return command_type(**kwargs)
        from vision_motion import VisionMotion, available
        next_request = requests.get_nowait
        if motion_factory is HardwareShowcase and available():
            motion = VisionMotion(hand,device_id,make_command,side=selected['side'],requests=requests)
            next_request = motion.next_request
        else:
            motion = motion_factory(hand,device_id,make_command)
        # Parse/validate public data before subscribing, not inside an active
        # 1000 Hz feedback loop where disk work could make diagnostics stale.
        from hardware_trial import make_trial
        from official_replay import OPPOSITION_ACTIONS
        for recording in OPPOSITION_ACTIONS:
            try:
                make_trial([0.]*20,recording,.25,1)
            except (ValueError,OSError) as error:
                events.put(dict(type='notice',message=f'官方动作文件未就绪 ({recording})：{error}'))
        diagnostics = hand.joint_diagnostics().subscribe()
        diagnostic = None
        error_info={0:{}}
        sub = hand.joint_states().subscribe()
        recent = collections.deque(maxlen=2000)
        joint_rates = JointRates()
        last = time.monotonic()
        last_emit = 0.
        def emit_state(now):
            nonlocal last_emit
            if not motion.active:motion.check_probe_ready(recent[-1] if recent else None,diagnostic,now)
            metrics = dict(host_hz=rate(recent, 'host_s'), device_hz=rate(recent, 'device_timestamp_us'),
                           age_ms=(now-last)*1000 if recent else None)
            if drained and recent and 0 <= metrics['age_ms'] <= 500:
                voltage = _bus_voltage_snapshot(diagnostic, now, device_id)
                if voltage is not None:
                    metrics['bus_voltage'] = voltage
            events.put(dict(type='state', connection='connected' if recent else 'connecting',
                message=('正在执行实机动作，画面跟随反馈' if motion.active else '已核对设备身份，正在接收反馈') if recent else '已连接，等待反馈',
                latest=display_feedback(recent[-1] if recent else None,confirmed_effort,now),
                device_id=device_id, device_version=device_version, joint_rates=joint_rates.snapshot(now),
                metrics=metrics,
                recording=recorder.state(),hardware=dict(motion.status(),handled_lease=handled_lease)))
            last_emit = now
        def receive():
            nonlocal last,diagnostic
            frames,state_empty=drain_available(sub)
            for frame,received in frames:
                row=serialize_frame(frame,received,mode)
                row['received_host_s']=received
                row['queue_batch_frames']=len(frames)
                recent.append(row);joint_rates.add(row);recorder.add(row);last=received
            if state_empty and recorder.active:recorder.queue_empty=True
            diag_frames,diag_empty=drain_available(diagnostics)
            for diag,received in diag_frames:
                for j in diag.joints:
                    if j.error_code_current not in error_info:
                        error_info[j.error_code_current]=WujiHand2.describe_error(j.error_code_current) or {}
                diagnostic=dict(host_s=received,seq=diag.header.seq,device_timestamp_us=diag.header.timestamp_us,
                    queue_batch_frames=len(diag_frames),joints=[dict(nid=j.nid,error=j.error_code_current,
                    state=j.status_word.ext_state,state_name=j.status_word.ext_state_name,
                    error_name=error_info[j.error_code_current].get('name'),
                    severity=error_info[j.error_code_current].get('severity'),
                    error_description=error_info[j.error_code_current].get('desc'),
                    # Voltage and temperature are snapshots (1 Hz since FW 3.3),
                    # never used to decide freshness of a joint state or fault.
                    current_A=j.current,vbus_V=_read_bus_voltage(j),temperature_C=j.mcu_temp_c_fb,
                    response_pct=j.comm_response_rate_pct,bus_timeouts=j.comm_timeout_total,
                    position_limit_active=j.status_word.position_limit_active) for j in diag.joints],
                    comm={key:getattr(diag.comm,key,None) for key in ('age_ms','e2e_received','e2e_lost',
                        'e2e_reordered','e2e_duplicates','e2e_window_loss_x100','rpc_timeouts','comm_get_failures','sdk_dropped')})
                motion.observe_diagnostics(diagnostic,received)
                # Do not silently drop a fault that appears in an intermediate
                # diagnostic frame while selecting the newest control feedback.
                if motion.active:
                    try:motion.diagnostic(diagnostic,received,require_enabled=motion.phase!='enabling')
                    except ValueError as error:
                        motion.capture_observation(recent[-1] if recent else None,diagnostic,received)
                        if motion.trial:motion.trial['fault']=motion.latest_observation
                        motion.stop(str(error))
            return state_empty and diag_empty
        startup_row=startup_diag=None
        def refresh_before_enable():
            nonlocal startup_row,startup_diag
            if not receive():raise ValueError('启用前反馈积压，未启用电机')
            startup_row,startup_diag,checked=startup_samples(startup_row,startup_diag,
                recent[-1] if recent else None,diagnostic,time.monotonic())
            return startup_row,startup_diag,checked
        motion.refresh_before_enable=refresh_before_enable
        def accept_readback(checked):
            nonlocal mode_checked_at,confirmed_effort
            if (mode in ('mit','mit_v2','position') and recent and drained and has_complete_effort(recent[-1])
                    and mode_checked_at<=recent[-1]['host_s']<=checked<=mode_checked_at+.5):
                confirmed_effort=recent[-1]
            else:
                confirmed_effort=None
            mode_checked_at=checked
        def verify_mode():
            nonlocal mode,confirmed_effort
            if mode in ('unknown','legacy'):return True
            current=read_hand_mode(hand)
            if current==mode:
                accept_readback(time.monotonic())
                if recorder.active:
                    recorder.check_mode(current,mode_checked_at)
                    recorder.queue_empty=drained
                return True
            # Never relabel queued frames or resume with the old consent.
            mode='unknown'
            confirmed_effort=None
            recent.clear()
            events.put(dict(type='notice',message='控制模式已改变或无法核验，请重新连接 / Verify mode and reconnect'))
            return False
        while True:
            now = time.monotonic()
            if not motion.active and now-mode_checked_at>=.2:
                if not verify_mode() and recorder.active:finish('control_mode_changed')
            drained=receive()
            now=time.monotonic()
            if not drained and motion.active:
                motion.capture_observation(recent[-1] if recent else None,diagnostic,now)
                if motion.trial:motion.trial['fault']=motion.latest_observation
                motion.stop('反馈队列未及时排空，已停止，不能用积压旧帧继续动作')
            try:
                command = next_request()
            except queue.Empty:
                command = None
            if command:
                name = command['name']
                if name == 'disconnect':
                    motion.stop('反馈连接断开')
                    finish('disconnected',retry=True)
                    break
                if name in HARDWARE_COMMANDS or name == 'vision_target' and isinstance(motion, VisionMotion):
                    try:
                        if name in {'hardware_start','hardware_probe','hardware_trial'} and recorder.active:
                            raise ValueError('先结束只读采集，再启动实机展示')
                        if name in {'hardware_start','hardware_probe','hardware_trial'} and not drained:
                            raise ValueError('反馈队列尚未排空，等待实时反馈后再启动')
                        if name in {'hardware_start','hardware_probe','hardware_trial'}:
                            # Carry corrected sample ages across every refresh of
                            # this start. Only a new request resets the anchors.
                            startup_row,startup_diag=recent[-1] if recent else None,diagnostic
                        motion.command(command,recent[-1] if recent else None,diagnostic,now)
                    except (ValueError,RuntimeError) as error:
                        if isinstance(motion, VisionMotion):
                            motion.note_rejection(command)
                        events.put(dict(type='notice',message=str(error)))
                    finally:
                        if name in {'hardware_start','hardware_probe','hardware_trial'}:
                            handled_lease=command.get('lease')
                if name == 'record' and (motion.active or getattr(motion,'owned',False)):
                    events.put(dict(type='notice',message='请先停止实机展示，再进行只读采集'))
                    continue
                if name == 'stop':
                    finish('user_stop',retry=True)
                if name == 'record':
                    if not recent or now-last > .5:
                        events.put(dict(type='notice', message='反馈尚未稳定，未开始采集'))
                    elif recorder.active:
                        events.put(dict(type='notice', message='已有采集正在进行'))
                    elif verify_mode():
                        # Dequeue any pre-snapshot frames before opening the files.
                        # A remaining backlog is kept raw until an empty queue.
                        empty=receive() if mode in ('mit','mit_v2','position') else drained
                        started=time.monotonic()
                        if started-last>.5:
                            events.put(dict(type='notice', message='反馈尚未稳定，未开始采集'))
                        else:
                            recorder.start(command['label'], command['seconds'], started, mode=mode,
                                           subscription=sub,device_id=device_id,queue_empty=empty,diagnostics=diagnostics)
            # Parameter writes and enable RPCs can block; drain AGAIN before
            # control instead of stamping an old queued frame as fresh.
            if command:drained=receive()
            now = time.monotonic()
            if drained:
                motion.tick(recent[-1] if recent else None,diagnostic,now)
                # Reuse bounded controller readbacks. No display RPC during motion.
                checked=getattr(motion,'last_mode_check',None)
                if motion.active and checked is not None and checked>mode_checked_at:
                    accept_readback(checked)
            elif motion.active:
                motion.capture_observation(recent[-1] if recent else None,diagnostic,now)
                if motion.trial:motion.trial['fault']=motion.latest_observation
                motion.stop('反馈队列未及时排空，已停止，不能用积压旧帧继续动作')
            if motion.pending_report:
                # Publish real disable/ownership facts before report formatting,
                # disk I/O or transport can delay the next feedback state.
                emit_state(time.monotonic())
                report=motion.pending_report;motion.pending_report=None
                if report.get('kind') in ('low_current_showcase_trial','low_torque_showcase_trial'):
                    report['feedback_tail']=list(recent)[-300:]
                report.update(id=uuid.uuid4().hex,device_id=device_id,side=selected['side'],generation=selected['generation'])
                report.setdefault('kind','single_joint_check')
                report_dir=Path(__file__).resolve().parent/'motion_reports'
                report_dir.mkdir(exist_ok=True)
                (report_dir/(report['id']+'.json')).write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
                events.put(dict(type='motion_report',report=report))
            if recorder.active and recorder.pending_report is None and now-recorder.started >= recorder.seconds:
                finish('completed')
            if now-last > 3:
                raise RuntimeError('连续3秒没有收到设备反馈，请检查连接')
            emit_now=time.monotonic()
            if emit_now-last_emit >= .05:emit_state(emit_now)
            if motion.active:
                # Reserve the final 150 us for the next command deadline. This
                # improves host cadence but is not a real-time OS guarantee.
                wait=min(.0003,max(0.,motion.cadence.next_due-time.monotonic()-.00015))
                if wait:time.sleep(wait)
            elif now-last>.0003:time.sleep(.0003)
    except Exception as error:
        finish('feedback_error')
        events.put(dict(type='error', message=str(error)))
    finally:
        close_errors=[]
        try:finish('disconnected')
        except Exception as error:close_errors.append(str(error))
        if motion is not None:motion.stop('连接结束' if motion.active else motion.reason)
        for resource,method in ((diagnostics,'close'),(sub,'close'),(hand,'disconnect'),(protocol_route,'close'),(ownership,'close')):
            if resource is None:continue
            try:
                if getattr(resource,method)() is False:raise RuntimeError('Hand resource release was not acknowledged')
            except Exception as error:close_errors.append(str(error))
        if close_errors:raise RuntimeError('Hand resource cleanup is unconfirmed: '+'; '.join(close_errors))
        hardware=dict(motion.status(),handled_lease=handled_lease) if motion is not None else {}
        proof=(dict(version=1,kind='readonly_feedback',serial=device_id,profile=selected['id'],enable_attempted=False,resources_released=True)
            if motion is not None and hardware.get('active') is False and hardware.get('enable_attempted') is False else None)
        events.put(dict(type='closed',hardware=hardware,feedback_cleanup=proof))


def emit(event):
    print('WUJI_JSON:'+json.dumps(event, ensure_ascii=False, allow_nan=False), flush=True)


def main():
    ctx = mp.get_context('spawn')
    requests, events = ctx.Queue(), ctx.Queue()
    process = None
    started = 0.
    received_feedback = False
    glove_mode = False
    pending = bytearray()
    def halt():
        nonlocal process
        if process:
            requests.put(dict(name='disconnect'))
            process.join(timeout=6.)
            if process.is_alive():
                process.terminate()
                process.join(timeout=2.)
            process = None
    continuation_version=0
    if sys.platform.startswith('linux'):
        try:
            from calibration_portability import prepare_transfer_directory
            prepare_transfer_directory();continuation_version=1
        except (ValueError,OSError):pass  # Ordinary SDK sessions remain available.
    from sdk_runtime import probe_runtime
    emit(dict(type='ready',teleop_version=1,calibration_continuation_version=continuation_version,glove_route_version=1,
              sdk_proof=probe_runtime()))
    try:
        while True:
            line = read_request(sys.stdin, pending)
            if line is not None:
                if not line:
                    break
                try:
                    command = transport_command(json.loads(line), glove_mode=glove_mode)
                    name = command['name']
                    if name=='sdk_user_catalog':
                        if process:raise ValueError('Wearer metadata requires a separate read-only session')
                        from sdk_user_catalog import main as read_catalog
                        try:emit(dict(type='sdk_user_catalog',catalog=read_catalog()))
                        except Exception as error:emit(dict(type='sdk_user_catalog',error=str(error)[:700]))
                        break
                    if name=='discover':
                        if process:raise ValueError('Discovery requires a separate session')
                        from device_discovery import scan_only
                        from wuji_sdk import SdkManager
                        options={'include_gloves':True} if command.get('include_gloves') is True else {}
                        emit(dict(type='discovery',devices=scan_only(SdkManager.instance(),command.get('address',''),**options)))
                        break
                    if name == 'glove_session':
                        if process:raise ValueError('Already connected')
                        from sdk_runtime import verify_proof
                        from sdk_release import validate_requirement
                        sdk_requirement=validate_requirement(command.get('sdk_requirement'))
                        verify_proof(probe_runtime(),sdk_requirement)
                        from glove_agent import worker_glove
                        process=ctx.Process(target=worker_glove,args=(requests,events,command.get('continuation'),sdk_requirement,command.get('glove_route')))
                        process.start();received_feedback=True;started=time.monotonic();glove_mode=True
                    elif name == 'connect':
                        if process:
                            raise ValueError('Already connecting or connected')
                        if command.get('auto_detect', False):
                            process = ctx.Process(target=worker_auto, args=(command.get('address', ''), command.get('serial', ''), requests, events))
                        else:
                            process = ctx.Process(target=worker, args=(command.get('address', ''), requests, events))
                        process.start()
                        started = time.monotonic()
                        received_feedback = False
                    elif name == 'disconnect':
                        halt()
                        while True:
                            try:
                                emit(events.get_nowait())
                            except queue.Empty:
                                break
                        emit(dict(type='closed'))
                        break
                    elif process and process.is_alive():
                        requests.put(command)
                    else:
                        raise ValueError('Connect the left hand first')
                except (ValueError, TypeError) as error:
                    emit(dict(type='notice', message=str(error)))
            # Join an exited worker before draining its last feedback/close
            # receipt. A worker that exits during this drain is reaped on the
            # next iteration, where its terminal records are now available.
            exited=process is not None and not process.is_alive()
            if exited:process.join()
            while True:
                try:
                    event = events.get_nowait()
                except queue.Empty:
                    break
                if event['type'] == 'state' and event.get('latest'):
                    received_feedback = True
                emit(event)
            if exited:break
            if process and not received_feedback and time.monotonic()-started > 15:
                halt()
                emit(dict(type='error', message='15秒内未收到灵巧手反馈；请检查电源、网线和设备地址'))
                break
    finally:
        halt()


if __name__ == '__main__':
    main()
