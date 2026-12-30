"""Offline camera and the WUJI SDK's computation-only worker. No device operations."""
import base64
import json
import os
import math
import subprocess
import sys
import time
import threading
from pathlib import Path

from official_policy import LOWER_RAD, UPPER_RAD
from vision_owner import SIDES
from vision_tracking import FrameTracker

# No SDK manager, network connection or camera frames in Linux. Only current
# per-side MediaPipe world coordinates in metres reach these two sessions.
SOLVER = """
import sys,json
import wuji_sdk as sdk
sessions={}
print('ready',flush=True)
for line in sys.stdin:
    request=json.loads(line)
    hands=request['points']
    for side in list(sessions):
        if side not in hands or request['reset']:del sessions[side]
    result={}
    for side,points in hands.items():
        if side not in sessions:
            which=sdk.Handedness.Left if side=='left' else sdk.Handedness.Right
            sessions[side]=sdk.RetargetSession.for_hand(sdk.HandModel.WujiHand2,side=which)
        result[side]=sessions[side].step(points).tolist()
    print(json.dumps([request['seq'],result],allow_nan=False),flush=True)
"""


def number(x,lo,hi):
    return type(x) in (int,float) and lo<=x<=hi


def quality_metrics(obj):
    if (isinstance(obj,dict) and number(obj.get('light'),0,255)
            and number(obj.get('sharpness'),0,255) and number(obj.get('gain'),1,4)
            and type(obj.get('enhanced')) is bool and type(obj.get('blurred')) is bool):
        return {key:obj[key] for key in ('light','sharpness','gain','enhanced','blurred')}


def check_q(q,*,raw_side=None):
    limits=zip(LOWER_RAD,UPPER_RAD)
    if raw_side:
        # The official MJCF stores rounded radians, including -1.187 and
        # -1.484 at the thumb. Account for float32 only at the SDK boundary.
        from device_profiles import native_ranges
        native=native_ranges('hand2_'+raw_side)
        limits=((min(a,c)-1e-6,max(b,d)+1e-6) for (a,b),(c,d) in zip(limits,native,strict=True))
    if (not isinstance(q,list) or len(q)!=20
            or not all(number(x,lo,hi) for x,(lo,hi) in zip(q,limits,strict=True))):
        raise ValueError('映射结果超出关节范围 / Invalid SDK target')


def verify_target(v,side):
    if (side not in SIDES or not isinstance(v,dict) or set(v)!={'seq','captured','q','side'}
            or v['side']!=side or type(v['seq']) is not int or v['seq']<1
            or not number(v['captured'],time.time()-.24,time.time())):
        raise ValueError('相机画面已过期 / Camera target stale or invalid')
    check_q(v['q'])


def validate_frame(frame,last_seq=0,last_time=0):
    if (not isinstance(frame,dict) or frame.get('type')!='frame'
            or type(frame.get('seq')) is not int or frame['seq']<=last_seq
            or not number(frame.get('captured'),0,time.time()+.01) or frame['captured']<=last_time
            or not isinstance(frame.get('hands'),list) or len(frame['hands'])>2
            or not isinstance(frame.get('image'),str) or len(frame['image'])>750000):
        raise ValueError('相机帧无效 / Invalid camera frame')
    data=base64.b64decode(frame['image'],validate=True)
    if not (data.startswith(b'\xff\xd8') and data.endswith(b'\xff\xd9')):
        raise ValueError('Invalid camera image')
    seen=set()
    for h in frame['hands']:
        if (not isinstance(h,dict) or h.get('side') not in SIDES or h['side'] in seen
                or not number(h.get('score'),0,1)):
            raise ValueError('左右手识别不明确 / Ambiguous hand identity')
        seen.add(h['side'])
        for name,size,lo,hi in (('points',3,-.6,.6),('landmarks',2,-1,2)):
            points=h.get(name)
            if not isinstance(points,list) or len(points)!=21 or not all(
                    isinstance(p,list) and len(p)==size and all(number(x,lo,hi) for x in p) for p in points):
                raise ValueError('手部关键点无效 / Invalid hand landmarks')
        if not .022<math.dist(h['points'][0],h['points'][9])<.19:
            raise ValueError('手部比例无效 / Invalid palm scale')


class Mapping:
    def __init__(self):
        self.prev={}

    def apply(self,side,q,settings):
        check_q(q,raw_side=side)
        # Amplitude controls excursion. Sensitivity adjusts the response
        # around neutral while preserving the selected excursion at each limit.
        result=[]
        for x,lo,hi in zip(q,LOWER_RAD,UPPER_RAD):
            limit=hi if x>=0 else lo
            t=min(1.,x/limit)
            t=t*(1.+(settings['sensitivity']-1.)*(1.-t))
            result.append(limit*settings['amplitude']*t)
        if side in self.prev:
            weight=settings['smoothing']
            def smooth(a,b):
                keep=weight
                if settings.get('adaptive',True) and weight:
                    # Per joint, after amplitude correction. A quick thumb
                    # movement must not release the filter on the other digits.
                    speed=min(1.,abs(b-a)/(.35*settings['amplitude']))
                    keep=min(.90,weight*(1.40-1.12*speed))
                return a*keep+b*(1.-keep)
            result=[smooth(a,b) for a,b in zip(self.prev[side],result)]
        result=[max(a,min(b,x)) for x,a,b in zip(result,LOWER_RAD,UPPER_RAD)]
        self.prev[side]=result
        return result


class Pipeline:
    def __init__(self):
        self.owners=[]
        self.mapping=Mapping()
        self.tracker=FrameTracker()
        self.generation=None
        self.closed=False
        self.lock=threading.Lock()

    def launch(self,argv,*,pipe=False):
        from windows_process_job import OwnedProcess
        env=dict(os.environ,PYINSTALLER_RESET_ENVIRONMENT='1')
        # Never propagate a private fleet capability to the detector.
        env.pop('WUJI_FLEET_OWNER_TOKEN',None)
        with self.lock:
            if self.closed:raise ValueError('Camera session cancelled')
            owner=OwnedProcess(argv,stdin=subprocess.PIPE if pipe else subprocess.DEVNULL,
                               stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,env=env)
            self.owners.append(owner)
            return owner.process

    def start(self,index,cancelled):
        from managed_runtime import args, PYTHON, registered
        from vision_payload import verify
        if sys.platform!='win32':raise ValueError('相机跟随需要 Windows / Camera mode requires Windows')
        exe=verify(Path(__file__).resolve().parent/'vision')
        if cancelled.is_set():return
        if not registered():raise ValueError('请先安装内置控制环境 / Install the integrated controller first')
        program=base64.b64encode(SOLVER.encode()).decode()
        self.sdk=self.launch(args([PYTHON,'-IBu','-c',f"import base64;exec(base64.b64decode('{program}'))"]),pipe=True)
        if self.sdk.stdout.readline(128).strip()!=b'ready':
            raise ValueError('官方重定向组件启动失败 / Could not start the WUJI retargeting SDK')
        if cancelled.is_set():return
        self.camera=self.launch([str(exe)]+([] if index is None else ['--camera',str(index)]))

    def close(self):
        # Retain failed owners for an explicit retry. Close the camera first.
        with self.lock:
            self.closed=True
            for owner in list(reversed(self.owners)):
                if owner.close(timeout=2) is not True:raise RuntimeError('Process exit unconfirmed')
                self.owners.remove(owner)

    def read(self,seq,captured,side,settings,generation):
        line=self.camera.stdout.readline(1000000)
        if not line:raise ValueError('相机已断开 / Camera disconnected')
        f=json.loads(line)
        if 'fixture' in f:raise ValueError('Offline sample rejected by live camera')
        if f.get('type')=='error':raise ValueError(str(f.get('message','Camera unavailable'))[:260])
        invalid=False
        try:validate_frame(f,seq,captured)
        except ValueError:
            # A partial/ambiguous detection is a tracking loss, never a
            # reason to reuse the previous pose. Keep the camera preview.
            f['hands']=[]
            validate_frame(f,seq,captured)
            invalid=True
        f['quality']=quality_metrics(f.get('quality'))
        dt=f['captured']-captured
        reset=self.generation!=generation or dt>.24
        self.generation=generation
        if reset:
            self.mapping=Mapping()
            self.tracker=FrameTracker()
        if invalid or not 0<=time.time()-f['captured']<=.20:
            self.tracker=FrameTracker()
            good,f['reason']={},'invalid' if invalid else 'stale'
        else:
            good,f['reason']=self.tracker.select(f,side,settings,dt)
        for key in SIDES:
            if key not in good:self.mapping.prev.pop(key,None)
        request=dict(seq=f['seq'],points=good,reset=reset)
        self.sdk.stdin.write(json.dumps(request,allow_nan=False).encode()+b'\n')
        self.sdk.stdin.flush()
        index,result=json.loads(self.sdk.stdout.readline(8192))
        if index!=f['seq'] or set(result)!=set(good):raise ValueError('Retarget frame mismatch')
        for h in f['hands']:
            key=h['side']
            h.pop('points')
            h['q']=None
            if key in result:
                try:h['q']=self.mapping.apply(key,result[key],settings)
                except ValueError:
                    self.mapping.prev.pop(key,None)
                    self.tracker.previous.pop(key,None)
                    self.tracker.pair={}
                    f['reason']='mapping'
        return f
