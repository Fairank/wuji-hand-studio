"""Hand 2 feedback capture only; no actuator command API is used.

Effort units follow the SDK control mode. No simulated torque conversion or
guessed command context is fed to the recognizer. Hardware inference awaits an explicit input mapping
and calibrated load transform, with fresh hardware-labelled validation.
"""
import argparse
import importlib.metadata
import json
import math
from pathlib import Path
import sys
import time
from timing_stats import summarize_timing


def _mode_code(value):
    """Only documented wire integers and the active SDK's own enum are evidence."""
    if type(value) is int:
        return value
    enum = getattr(sys.modules.get('wuji_sdk'), 'ControlMode', None)
    if isinstance(enum, type) and type(value) is enum:
        for name, code in (('Mit', 1), ('Position', 2), ('MitV2', 5), ('Off', 0), ('Unavailable', 255)):
            if value == getattr(enum, name, None) and value == code:
                return code
    return None


def canonical_motion_mode(mode):
    """Normalize captured labels separately from the strict live SDK read."""
    if type(mode) is str:
        return {'mit': 'Mit', 'Mit': 'Mit', 'mit_v2': 'MitV2', 'MitV2': 'MitV2'}.get(mode)
    return {1: 'Mit', 5: 'MitV2'}.get(_mode_code(mode))


def read_hand_mode(hand):
    """Read once on the connected owner, never convert a failed read into MIT."""
    sdk = sys.modules.get('wuji_sdk')
    try:
        if not hasattr(hand, 'control_mode'):
            # The legacy SDK reports current in amperes and has no mode resource.
            version = tuple(map(int, getattr(sdk, '__version__', '').split('.')))
            if len(version) == 3 and (2026, 1, 1) <= version <= (2026, 10, 12):
                return 'legacy'
            return 'unknown'
        code = _mode_code(hand.control_mode().get())
        return {1: 'mit', 2: 'position', 5: 'mit_v2', 0: 'off', 255: 'unavailable'}.get(code, 'unknown')
    except Exception:
        # A failed mode read must not discard read-only kinematics.
        return 'unknown'


def effort_unit(mode):
    if mode in ('legacy', 'mit'):return 'A'
    if mode in ('mit_v2', 'position'):return 'N*m'
    return 'unknown'


_HAND2_NIDS = frozenset(i for i in range(1,25) if i%5)


def has_complete_effort(row):
    """The SDK can fall back to a cached whole-hand mode for an offline joint."""
    joints = row['joints']
    return len(joints)==20 and {j['nid'] for j in joints} == _HAND2_NIDS


def without_effort_unit(row):
    """Keep the exact raw feedback without mutating the live control sample."""
    joints = []
    for entry in row['joints']:
        joint = dict(entry)
        joint['effort_raw'] = joint.pop('effort_Nm', joint.get('effort_raw', joint.get('effort_A')))
        joint['effort_A'] = None
        joints.append(joint)
    return dict(row, control_mode='unknown', joints=joints)


def serialize_frame(frame, host_s, mode='legacy'):
    seq=frame.header.seq;stamp=frame.header.timestamp_us
    if type(seq) is not int or type(stamp) is not int:raise ValueError('Invalid sequence/timestamp')
    joints=[];ids=set()
    unit=effort_unit(mode)
    for entry in frame.joints:
        nid=entry.nid
        if type(nid) is not int or nid in ids:raise ValueError('Invalid or repeated joint nid')
        ids.add(nid)
        values=[float(entry.position),float(entry.velocity),float(entry.effort)]
        if not all(math.isfinite(v) for v in values):raise ValueError('Nonfinite joint feedback')
        joint=dict(nid=nid,position_rad=values[0],velocity_rad_s=values[1],effort_A=values[2] if unit=='A' else None)
        if unit!='A':joint['effort_Nm' if unit=='N*m' else 'effort_raw']=values[2]
        joints.append(joint)
    if len(joints)!=int(frame.num_joints):raise ValueError('Frame joint count mismatch')
    return dict(seq=seq,device_timestamp_us=stamp,host_s=host_s,
                frame_id=str(frame.header.frame_id),joints=joints,control_mode=mode)


def require_left(hand):
    from device_profiles import require_identity
    return require_identity(hand)


def capture(hand, output, seconds, annotation='unlabelled'):
    from device_profiles import controller_profile
    selected=controller_profile()
    if selected['generation']!='hand2':raise ValueError('Use console recorder for Hand 1')
    require_left(hand)
    output=Path(output);output.mkdir(parents=True,exist_ok=False)
    session=dict(
        side=selected['side'],generation='hand2',started=time.time(),seconds=seconds,annotation=annotation,
        online_joints=hand.online_joints_count().get(),read_only=True,
        sdk_version=importlib.metadata.version('wuji-sdk'),
        control_mode='unknown',units=dict(position='rad',velocity='rad/s',effort='unknown'),
        recognition_enabled=False,reason='Requires real joint mapping, command context and load calibration',
        no_stream_rate_change=True)
    (output/'session.json').write_text(json.dumps(session,indent=2),encoding='utf-8')
    from mcap_record import NativeRecording
    native=None
    initial=mode=read_hand_mode(hand)
    checked=time.monotonic()
    sub=hand.joint_states().subscribe()
    pending=[]
    unknown=0
    drained=True
    changed=False
    timing=[];device_timing=[];counts={}
    try:
        native=NativeRecording(output,str(hand.serial_number),sub,sys.modules.get('wuji_sdk'))
        last_frame=start=last_status=time.monotonic()
        with (output/'feedback.jsonl').open('x',encoding='utf-8',buffering=1024*1024) as log:
            def flush(current):
                nonlocal mode,checked,unknown,changed,drained,pending
                end=time.monotonic()
                stable=(current==mode and effort_unit(mode)!='unknown' and 0<=end-checked<=.5)
                batch,pending=pending,[]
                for row in batch:
                    row['effort_verified']=stable and row['control_mode']==mode and has_complete_effort(row)
                    if not row['effort_verified']:
                        row=without_effort_unit(row)
                        unknown+=1
                    log.write(json.dumps(row,separators=(',',':'),allow_nan=False)+'\n')
                if mode!=current:
                    changed=True
                    drained=False
                mode,checked=current,end
            try:
                while time.monotonic()-start<seconds:
                    frame=sub.recv()
                    now=time.monotonic()
                    if frame is None:
                        drained=True
                        if now-last_frame>3:raise RuntimeError('No feedback for three seconds')
                        time.sleep(.0002)
                    else:
                        row=serialize_frame(frame,now,mode if drained else 'unknown');last_frame=now
                        pending.append(row)
                        timing.append(dict(seq=row['seq'],host_s=now))
                        device_timing.append(dict(seq=row['seq'],host_s=row['device_timestamp_us']/1e6))
                        counts[len(row['joints'])]=counts.get(len(row['joints']),0)+1
                        if now-last_status>=1:
                            status=dict(frames=len(timing),elapsed_s=now-start,
                                        observed_joint_count=len(row['joints']),read_only=True,
                                        recognition_enabled=False)
                            (output/'status.json').write_text(json.dumps(status),encoding='utf-8')
                            last_status=now
                    if now-checked>=.2 or len(pending)>=1024:
                        flush(read_hand_mode(hand))
                flush(read_hand_mode(hand))
            finally:
                if pending:flush('unknown')
    finally:
        try:
            if native is not None:native.finish()
        finally:
            sub.close()
        if timing and not unknown and not changed:
            session['control_mode']=initial
            session['units']['effort']=effort_unit(initial)
        session['initial_control_mode']=initial
        staging=output/'session.pending.json'
        staging.write_text(json.dumps(session,indent=2),encoding='utf-8')
        staging.replace(output/'session.json')
        report=dict(host_arrival=summarize_timing(timing),device_timestamp_intervals=summarize_timing(device_timing),
                    unverified_effort_frames=unknown,mcap=native.info if native else dict(status='unavailable'),
                    joint_count_histogram=counts,no_motion_commands=True,
                    note='Timing and raw feedback only, not touch-recognition accuracy; nid order remains unmodified.')
        (output/'summary.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    return report


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--output',required=True)
    parser.add_argument('--seconds',type=float,default=30)
    parser.add_argument('--address')
    parser.add_argument('--annotation',default='unlabelled')
    args=parser.parse_args()
    if not math.isfinite(args.seconds) or not 1<=args.seconds<=300:parser.error('Duration must be 1..300 seconds')
    from wuji_sdk import SdkManager,Handedness
    from device_profiles import controller_profile
    selected=controller_profile()
    if selected['generation']!='hand2':parser.error('Use console recorder for Hand 1')
    manager=SdkManager.instance()
    kwargs=dict(device_name='wuji_hand_2')
    if args.address:kwargs['address']=args.address
    else:kwargs['handedness']=Handedness.Left if selected['side']=='left' else Handedness.Right
    hand=manager.connect(**kwargs)
    try:print(json.dumps(capture(hand,args.output,args.seconds,args.annotation),ensure_ascii=False))
    finally:hand.disconnect()


if __name__=='__main__':main()
