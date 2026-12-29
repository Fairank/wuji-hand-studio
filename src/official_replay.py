"""Data-only adapter for Wuji's MIT-licensed Hand 2 opposition recordings.

The upstream device runner is deliberately not imported. This module has no SDK
or network calls. Physical playback still passes through HardwareShowcase.
"""
import hashlib
import math
import struct
from functools import lru_cache
from pathlib import Path
from motion_parameters import (PATH_SPEED_RAD_S,COMMAND_SPEED_RAD_S,MIN_TRANSITION_S,OFFICIAL_ENDPOINT_HOLD_S,
    OFFICIAL_RETURN_HOLD_S)
from motion_timing import SMOOTH_PEAK_RATIO

COMMIT='b0e48652dd94f4bc33df61cdc23a6d5dc598f93d'
SOURCE_URL=f'https://github.com/wuji-technology/wuji-sdk/tree/{COMMIT}/examples/python/wuji_hand_2/6_opposition'
LEFT_SHA256='696784c4a64c204a50b10919c9671b44844de6b3f8349819af8350e44403c32e'
RIGHT_SHA256='fcbbebd96c0080a141b96ebaaf3ce7107816cd1bc0a7152f277879a796ce23cb'
ORIGINAL='official_opposition'
NEW_OPPOSITION='official_opposition_202612'
OPPOSITION_ACTIONS=(ORIGINAL,NEW_OPPOSITION)
NEW_COMMIT='57f7412b2c99e6a1ee0aeef1524c0668062b98d5'
NEW_SOURCE_URL=f'https://github.com/wuji-technology/wuji-sdk/tree/{NEW_COMMIT}/examples/python/wuji_hand_2/6_opposition'
NEW_SHA256={'left':'a997bcb4295826a918b672b32baca8380c6a2473f907b3e9c7fb81c103e28bde',
            'right':'3a0314717328666fac9408c161d708b2fe5cb0bc65cdc225cf781a238b6320a5'}
NEW_FRAMES=14601
NEW_DURATION=(NEW_FRAMES-1)/1000
HEADER=struct.Struct('<8sHBBI')
FRAME=struct.Struct('<I20f')
DATA=Path(__file__).with_name('official_data')/'left.replay'


def recording_metadata(side='left',action=ORIGINAL):
    if side not in ('left','right'):raise ValueError('Invalid replay side')
    if action==NEW_OPPOSITION:
        return dict(recording_side=side,source_file='opposition_202612/'+side+'.replay',
                    source_url=NEW_SOURCE_URL,source_commit=NEW_COMMIT,source_sha256=NEW_SHA256[side])
    if action!=ORIGINAL:raise ValueError('Unknown opposition recording')
    return dict(recording_side=side,source_file=side+'.replay',source_url=SOURCE_URL,
                source_commit=COMMIT,source_sha256=LEFT_SHA256 if side=='left' else RIGHT_SHA256)


def decode_replay(raw,expected_side='left',*,check_new_timing=False):
    if expected_side not in ('left','right') or len(raw)<HEADER.size:
        raise ValueError('Invalid replay side/header')
    magic,version,side,joints,count=HEADER.unpack_from(raw)
    if magic!=b'WJH2RPL\0' or version!=1 or side!=({'left':2,'right':1}[expected_side]) or joints!=20:
        raise ValueError('Replay format or handedness mismatch')
    if not 0<count<=1000000 or len(raw)!=HEADER.size+count*FRAME.size:
        raise ValueError('Invalid replay frame count/length')
    if check_new_timing and count!=NEW_FRAMES:raise ValueError('Unexpected opposition duration')
    poses=[]
    for values in FRAME.iter_unpack(memoryview(raw)[HEADER.size:]):
        if check_new_timing and values[0]!=len(poses)*1000:raise ValueError('Invalid replay timestamp')
        q=values[1:]
        if not all(math.isfinite(x) for x in q):raise ValueError('Nonfinite replay angle')
        poses.append(q)
    if check_new_timing and poses[0]!=poses[-1]:raise ValueError('Replay loop endpoints differ')
    return poses


@lru_cache(maxsize=1)
def load_left_replay():
    return load_replay('left')

@lru_cache(maxsize=8)
def load_replay(side='left',action=ORIGINAL):
    meta=recording_metadata(side,action)
    raw=(DATA.parent/meta['source_file']).read_bytes()
    if hashlib.sha256(raw).hexdigest()!=meta['source_sha256']:raise ValueError('官方动作文件校验失败')
    return tuple(decode_replay(raw,side,check_new_timing=action==NEW_OPPOSITION))


@lru_cache(maxsize=4)
def validated_left(lower,upper,side="left",action=ORIGINAL):
    poses=load_replay(side,action)
    if any(not lo<=x<=hi for pose in poses for x,lo,hi in zip(pose,lower,upper)):
        raise ValueError('官方轨迹超出当前手已配置边界')
    return poses


def check_preview_recording(profile_id,action):
    """Reject missing/corrupt or unsupported new recordings before changing the active preview."""
    if action!=NEW_OPPOSITION:return
    from device_profiles import profile
    selected=profile(profile_id)
    if selected['generation']!='hand2':raise ValueError('新版官方对指仅适用于二代灵巧手 / Hand 2 only')
    try:load_replay(selected['side'],action)
    except OSError as exc:raise ValueError('新版官方对指数据不可用 / Recording unavailable') from exc


@lru_cache(maxsize=8)
def path_indices(side="left",action=ORIGINAL):
    """Retain 10 ms samples plus bends needed for <=0.001 rad source error."""
    poses=load_replay(side,action);knots=list(range(0,len(poses)-1,10))+[len(poses)-1]
    keep=set(knots);todo=list(zip(knots,knots[1:]))
    while todo:
        a,b=todo.pop()
        worst=0.;index=None
        for i in range(a+1,b):
            r=(i-a)/(b-a)
            error=max(abs(x-(u+(v-u)*r)) for x,u,v in zip(poses[i],poses[a],poses[b]))
            if error>worst:worst,index=error,i
        if worst>.001:
            keep.add(index);todo.extend([(a,index),(index,b)])
    return tuple(sorted(keep))


def preview_pose(elapsed,side='left',action=ORIGINAL):
    poses=load_replay(side,action)
    # Only the original recording needs a one-second seam.
    period=NEW_DURATION if action==NEW_OPPOSITION else (len(poses)-1)*.001+1.
    t=max(0.,elapsed)%period
    if t<=(len(poses)-1)*.001:
        x=t*1000;i=min(len(poses)-2,int(x));r=x-i
        return [a+(b-a)*r for a,b in zip(poses[i],poses[i+1])]
    # Explicit smooth loop seam; upstream recording is not exactly cyclic.
    r=(t-(len(poses)-1)*.001)
    return [a+(b-a)*r for a,b in zip(poses[-1],poses[0])]


def build_points(q,amplitude,lower,upper,action=ORIGINAL,*,selected=None):
    """Retain the SDK-order path within .001 rad and retime every edge.

    Amplitude scales from the real start. Never mirror right data, use simulated
    IK goals, jump to the first frame, or accelerate to catch up after a delay.
    """
    from device_profiles import controller_profile
    profile=selected or controller_profile()
    if action==NEW_OPPOSITION and profile['generation']!='hand2':
        raise ValueError('新版官方对指仅适用于二代灵巧手')
    side=profile['side']
    poses=validated_left(tuple(lower),tuple(upper),side,action)
    indices=path_indices(side,action)
    points=[dict(t=0.,q=q[:],label='实际起始姿态')]
    def append(goal,label,min_duration,verify=False,smooth=False):
        old=points[-1]
        factor=SMOOTH_PEAK_RATIO if smooth else 1.
        duration=max(min_duration,factor*max(abs(a-b) for a,b in zip(goal,old['q']))/min(PATH_SPEED_RAD_S,COMMAND_SPEED_RAD_S))
        points.append(dict(t=old['t']+duration,q=goal,label=label,verify_hold=verify,
            interpolation='minimum_jerk' if smooth else 'linear'))
    for k,i in enumerate(indices):
        goal=[a+amplitude*(b-a) for a,b in zip(q,poses[i])]
        append(goal,f'官方{"左" if side=="left" else "右"}手对指 · 原轨迹{i/1000:.2f}秒',MIN_TRANSITION_S if k==0 else (i-indices[k-1])*.001,smooth=k==0)
        if k==0:append(goal[:],'官方起点 · 稳定',OFFICIAL_ENDPOINT_HOLD_S,True)
    append(points[-1]['q'][:],'官方末点 · 稳定',OFFICIAL_ENDPOINT_HOLD_S,True)
    append(q[:],'返回本次实测起点',MIN_TRANSITION_S,smooth=True)
    append(q[:],'返回原姿态 · 稳定',OFFICIAL_RETURN_HOLD_S,True)
    return points
