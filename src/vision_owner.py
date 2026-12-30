"""Camera follows an existing Hand 2 owner. No camera, discovery or SDK opens here."""
import json
import re
import secrets
import threading
import time
from urllib.request import Request, urlopen

SIDES=('left','right')


class VisionStart(dict):
    """Internal capability. Browser JSON cannot construct an instance."""


def available(c, workspace):
    with c.lock:
        h=c.state['hardware']
        identity=c.state.get('identified_device') or {}
        profile=c.state.get('device_profile') or {}
        serial=c.state.get('device_id')
        side=profile.get('side')
        if (side not in SIDES or profile.get('id')!='hand2_'+side
                or identity.get('source')!='sdk_identity' or identity.get('serial')!=serial
                or identity.get('profile')!=profile['id'] or not serial or not c.stdin
                or h.get('vision_follow_version')!=1 or h.get('control_mode') not in ('Mit','MitV2')
                or h.get('probe_ready') is not True or h.get('active') is not False
                or c.state['connection']!='connected' or c.state['recording']['active']
                or c.hardware_lease or c.glove.busy or c.snapshot()['stale']):
            return None
        if not hasattr(c,'_vision_service_id'):
            c._vision_service_id=secrets.token_hex(16)
        return dict(workspace=workspace,serial=serial,side=side,profile=profile['id'],
                    mode=h['control_mode'],generation=c.generation,service=c._vision_service_id)


def dispatchable(c,cmd):
    with c._vision_cancel_lock:
        return cmd.ticket not in c._vision_retired and 0<=time.time()-cmd['vision']['captured']<=.22


def prepare(c,cmd):
    """Called at the same final, locked boundary as the other hardware starts."""
    target=cmd.target
    if target!=available(c,target['workspace']) or not dispatchable(c,cmd):
        raise ValueError('相机画面或设备连接已改变，请重新确认 / Camera frame or hand session changed')
    return dict(name='hardware_start',action='vision_follow',workspace_clear=True,
                expected_serial=target['serial'],vision=cmd['vision'])


def owner_action(c,body):
    """Private parent to child dispatch. Never reuse a ticket across attempts."""
    if body=={'op':'query','workspace':body.get('workspace')}:
        return available(c,body['workspace'])
    if set(body)!={'op','ticket','target','vision'}:raise ValueError('Invalid vision operation')
    op,ticket,target,v=(body[k] for k in ('op','ticket','target','vision'))
    if (not isinstance(ticket,str) or not re.fullmatch('[0-9a-f]{32}',ticket)
            or not isinstance(target,dict) or type(target.get('generation')) is not int):
        raise ValueError('Invalid vision identity')
    if op!='stop':
        from vision_input import verify_target
        verify_target(v,target.get('side'))
    else:
        with c._vision_cancel_lock:c._vision_retired.add(ticket)
    with c.lock:
        matches=(target.get('service')==getattr(c,'_vision_service_id',None)
                 and target.get('generation')==c.generation and target.get('serial')==c.state.get('device_id'))
        if op=='stop':
            if matches and getattr(c,'_vision_owner',None)==(ticket,target,c.hardware_lease):
                c.send(dict(name='hardware_stop',lease=c.hardware_lease))
            return
        with c._vision_cancel_lock:
            if not matches or ticket in c._vision_retired:raise ValueError('Camera session expired')
        if op=='frame':
            identity=c.state.get('identified_device') or {}
            h=c.state['hardware']
            age=c.state['metrics'].get('age_ms')
            if (not c.hardware_lease or getattr(c,'_vision_owner',None)!=(ticket,target,c.hardware_lease)
                    or c.hardware_lease_generation!=c.generation or c.hardware_lease_device!=target['serial']
                    or c.state['connection']!='connected' or h.get('control_mode')!=target['mode']
                    or h.get('active') is False or h.get('vision_start_rejected')
                    or h.get('phase')=='stop_unconfirmed' or c.glove.busy
                    or h.get('active') is True and h.get('action')!='vision_follow'
                    or c.state['device_profile'].get('id')!=target['profile']
                    or identity.get('source')!='sdk_identity' or identity.get('serial')!=target['serial']
                    or identity.get('profile')!=target['profile']
                    or age is None or not 0<=age+max(0,time.monotonic()-c.last_update)*1000<=500
                    or not 0<=time.monotonic()-c._vision_beat<=.45
                    or v['seq']<=c._vision_seq or not 0<v['captured']-c._vision_captured<=.25):
                raise ValueError('实机跟随已结束或连接已改变 / Follow ended or owner changed')
            c._vision_seq,c._vision_captured=v['seq'],v['captured']
            c.send(dict(name='vision_target',lease=c.hardware_lease,vision=v))
            if time.monotonic()-c._vision_beat>=.18:
                c.send(dict(name='hardware_keepalive',lease=c.hardware_lease))
                c._vision_beat=time.monotonic()
            return
        if op!='start' or target!=available(c,target['workspace']):
            raise ValueError('设备状态已改变，请重新确认 / Hand identity or readiness changed')
    cmd=VisionStart(name='hardware_start',action='vision_follow',workspace_clear=True,
                    expected_generation=target['generation'],expected_control_mode=target['mode'],
                    expected_profile=target['profile'],expected_serial=target['serial'],vision=v)
    cmd.ticket=ticket
    cmd.target=target
    # Enter all normal workflow, firmware, CLI, journal and owner guards.
    c.action(cmd)


class VisionRouter:
    def __init__(self,server):
        self.server=server
        self.lock=threading.Lock()
        self.cancelled=set()

    def call(self,workspace,body):
        if workspace=='main':return owner_action(self.server.controller,body)
        fleet=getattr(self.server,'_fleet',None)
        if fleet is None:raise ValueError('Hand workspace closed')
        with fleet.lock:
            child=fleet.children.get(workspace)
            if not child or child['process'].poll() is not None:raise ValueError('Hand workspace closed')
            request=Request(f'http://127.0.0.1:{child["port"]}/api/vision-owner',
                            data=json.dumps(body,allow_nan=False).encode(),
                            headers={'Content-Type':'application/json','Origin':fleet.origin,
                                     'X-Workbench-Owner':child['owner_token']})
        with urlopen(request,timeout=.18 if body['op']=='frame' else .65) as r:
            response=json.load(r)
        if response.get('ok') is not True:raise ValueError('Child hand rejected camera control')
        return response['result']

    def targets(self):
        fleet=getattr(self.server,'_fleet',None)
        keys=['main']
        if fleet:
            with fleet.lock:keys.extend(fleet.children)
        rows=[self.call(key,dict(op='query',workspace=key)) for key in keys]
        valid=[r for r in rows if r]
        # No inference when multiple connected hands could match the same side.
        return [row for row in valid if sum(1 for other in valid if
                row['side']==other['side'] or row['serial']==other['serial'])==1]

    def send(self,op,ticket,targets,frame=None):
        failure=None
        if op=='stop':
            with self.lock:self.cancelled.add(ticket)
        for target in targets:
            if op!='stop':
                with self.lock:
                    if ticket in self.cancelled:return
            try:
                data=None
                if frame is not None:
                    side=target['side']
                    q=next(h['q'] for h in frame['hands'] if h['side']==side)
                    data=dict(seq=frame['seq'],captured=frame['captured'],side=side,q=q)
                self.call(target['workspace'],dict(op=op,target=target,ticket=ticket,vision=data))
            except Exception as error:
                if op!='stop':raise
                failure=error
        if failure:raise failure
