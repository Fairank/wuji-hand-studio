"""Root-only vision session. Pixels never leave the local private response."""
import json
import os
import re
import secrets
import threading
import time
from collections import deque

from vision_input import CameraCatalog, Pipeline, camera_args, number
from vision_owner import SIDES, VisionRouter, owner_action
from vision_preview import CameraPreview
from vision_tracking import Intent

FIELDS={
    'status':set(),'cameras':set(),'open':{'run','side','settings','camera'},'close':{'run'},
    'read':{'run','after'},'configure':{'run','side','settings','revision'},
    'follow':{'run','targets','revision','workspace_clear'},'stop':{'run','revision'},
}
LIMITS={'amplitude':(.1,1.),'sensitivity':(.5,1.5),'smoothing':(0.,.85)}
SCALE={'thumbScale':(.85,1.15),'fingerScale':(.85,1.15)}


def options_valid(s):
    if not isinstance(s,dict) or not set(LIMITS)<=s.keys():return False
    if s.keys()-(set(LIMITS)|set(SCALE)|{'region','adaptive'}):return False
    if type(s.get('adaptive',True)) is not bool:return False
    if any(not number(s[k],*bounds) for k,bounds in (LIMITS|SCALE).items() if k in s):return False
    r=s.get('region')
    return r is None or (type(r) is list and len(r)==4 and all(number(x,0,1) for x in r)
                         and r[2]-r[0]>=.2-1e-9 and r[3]-r[1]>=.2-1e-9)


def validate(body):
    name=body.get('name')
    if not isinstance(name,str) or name not in FIELDS or set(body)!=FIELDS[name]|{'name'}:
        raise ValueError('Invalid camera request')
    if 'run' in body and (not isinstance(body['run'],str) or not re.fullmatch('[a-f0-9]{32}',body['run'])):
        raise ValueError('Invalid camera session')
    for key in ('revision','after'):
        if key in body and (type(body[key]) is not int or not 0<=body[key]<=2**53-1):
            raise ValueError('Invalid camera sequence')
    if 'settings' in body:
        s=body['settings']
        if body['side'] not in (*SIDES,'both') or not options_valid(s):
            raise ValueError('请核对跟随设置 / Check camera settings')
    if name=='open':camera_args(body['camera'])
    return name


def selected(side):
    return SIDES if side=='both' else (side,)


class VisionService:
    def __init__(self,router,pipeline=Pipeline,preview=CameraPreview):
        self.router=router
        self.pipeline=pipeline
        self.catalog=CameraCatalog()
        self.preview=preview
        self.lock=threading.RLock()
        self.used=set()
        self.run=''
        self.status='idle'
        self.message=''
        self.revision=0
        self.closed=False
        self.flight=None
        self.frame=None
        self.last_seq=0
        self.targets=[]
        self.settings=dict(amplitude=.5,sensitivity=1.,smoothing=.4)
        self.side='right'
        self.epoch=0
        self.streak=0
        self.intent=Intent()
        self.times=deque(maxlen=30)
        self.configured=0.
        self.latency=0
        self.read_once=False

    def _ready(self):
        f=self.frame
        return bool(f and self.streak>=5 and set(selected(self.side))<=self.intent.verified
                    and 0<=time.time()-f['captured']<=.20
                    and time.monotonic()-self.received<=.20 and not self.renderer.error)

    def _stats(self):
        f=self.frame
        span=self.times[-1]-self.times[0] if len(self.times)>1 else 0.
        reason=f.get('reason','') if f else ''
        current=bool(f and 0<=time.time()-f['captured']<=.20)
        if f and not current:reason='stale'
        elif self.streak and not set(selected(self.side))<=self.intent.verified:reason='verify'
        return dict(fps=round((len(self.times)-1)/span,1) if current and span>0 else 0,
                    latency=self.latency,streak=min(5,self.streak) if current else 0,
                    reason=reason,quality=f.get('quality') if f else None,
                    verified=sorted(self.intent.verified) if current else [])

    def _snapshot(self,after=None):
        f=self.frame
        changed=f and after is not None and f['seq']>after
        hands=[]
        if f and after is not None and 0<=time.time()-f['captured']<=.25:
            for h in f['hands']:
                image=self.renderer.image(self.epoch,h['side']) if changed and h['q'] is not None else ''
                hands.append(dict(h,preview=image))
        return dict(run=self.run,status=self.status,message=self.message,side=self.side,
                    settings=self.settings,seq=self.last_seq,image=f['image'] if changed else '',
                    hands=hands,ready=self._ready(),targets=self.targets,
                    active=bool(self.flight),revision=self.revision,stats=self._stats())

    def command(self,body):
        name=validate(body)
        if name=='cameras':
            with self.lock:
                if self.closed or self.run or self.flight:
                    raise ValueError('请先关闭相机 / Close the camera before refreshing')
                revision=self.revision
            # Component verification and waiting for DirectShow must never
            # delay a stop, heartbeat or session change.
            result=self.catalog.read()
            with self.lock:
                if self.closed or self.run or self.flight or revision!=self.revision:
                    raise ValueError('相机会话已变更 / Camera session changed')
                return result
        with self.lock:
            run=body.get('run')
            if name=='status':return self._snapshot()
            if name=='open':
                if self.closed or self.run or run in self.used:
                    raise ValueError('相机正被使用或请求已过期 / Camera in use or request expired')
                self.used.add(run)
                self.stop_event=threading.Event()
                self.stream=self.pipeline()
                self.renderer=self.preview()
                self.run=run
                self.status='starting'
                self.last_seq=0
                self.message=''
                self.targets=[]
                self.revision+=1
                self._configure(body)
                self.began=self.beat=self.received=time.monotonic()
                self.read_once=False
                self.worker=threading.Thread(target=self._pump,args=(run,body['camera']),daemon=True)
                self.worker.start()
                threading.Thread(target=self._monitor,args=(run,self.stop_event),daemon=True).start()
                return self._snapshot()
            if name=='close':
                # A close that overtakes a delayed open consumes that ID too.
                self.used.add(run)
                if run==self.run:self._close('')
                return self._snapshot()
            if run!=self.run:
                raise ValueError(self.message or '相机会话已结束 / Camera session ended')
            now=time.monotonic()
            if now-self.beat>3.:
                self._close('相机预览已超时 / Camera view expired')
                raise ValueError('Camera view expired')
            if self.flight and now-self.beat>.45:
                self._stop('画面控制已超时，请手动重新开始 / View expired, restart manually')
            if name=='read':
                self.beat=now
                snap=self._snapshot(body['after'])
                shown={h['side'] for h in snap['hands'] if h.get('preview') and h.get('q') is not None}
                if snap['ready'] and snap['image'] and set(selected(self.side))<=shown:
                    self.read_once=True
                return snap
            # The same view may stop while its start response is in flight.
            if name=='stop' and self.flight and body['revision']==self.flight['intent']:
                self._stop('停止请求已发送，请核对设备 / Stop requested, verify devices')
                return self._snapshot()
            if self.status in ('error','stopping') or body['revision']!=self.revision:
                raise ValueError('相机会话已改变，请刷新 / Camera session changed')
            if name=='configure':
                if self.flight:raise ValueError('请先停止跟随 / Stop following first')
                self._configure(body)
            elif name=='stop':
                if not self.flight:self.revision+=1
                self._stop('停止请求已发送，请核对实机状态 / Stop requested, verify motor state')
                return self._snapshot()
            elif name=='follow':
                required=selected(self.side)
                targets=[r for r in self.targets if r['side'] in required]
                if (self.flight or not self._ready() or not self.read_once or time.monotonic()-self.beat>.45
                        or body['workspace_clear'] is not True or len(targets)!=len(required)
                        or sorted(targets,key=lambda r:r['side'])!=sorted(body['targets'],key=lambda r:r['side'])
                        or any(type(r.get('generation')) is not int for r in body['targets'])
                        or any(not self.renderer.image(self.epoch,side) for side in required)):
                    raise ValueError('先核对当前姿态、左右手和已连接的设备 / Check tracking, preview and hand identity')
                self.flight=dict(ticket=secrets.token_hex(16),targets=targets,start=time.monotonic(),sent=False,intent=self.revision)
                self.status='following'
                self.message='请求实机跟随，请核对设备反馈 / Follow requested, verify feedback'
            self.revision+=1
            return self._snapshot()

    def _configure(self,body):
        self.side=body['side']
        self.settings=body['settings'].copy()
        if self.settings.get('region'):self.settings['region']=list(self.settings['region'])
        self.configured=time.time()
        self._reset_tracking()

    def _reset_tracking(self):
        self.epoch+=1
        self.streak=0
        self.intent=Intent()
        self.times.clear()
        self.latency=0
        self.read_once=False
        self.frame=None

    def _stop(self,message):
        flight=self.flight
        if not flight:return
        self.flight=None
        self.targets=[]
        self.message=message
        self.status='preview'
        self.revision+=1
        self._reset_tracking()
        try:self.router.send('stop',flight['ticket'],flight['targets'])
        except Exception:
            self.message='停止未确认，请核对设备并使用全局停止 / Stop unconfirmed, verify each hand'

    def _close(self,reason):
        if not self.run or self.status=='stopping':return
        self._stop('停止请求已发送，请核对设备 / Verify motor stop')
        if 'Stop unconfirmed' in self.message:reason=self.message
        self.stop_event.set()
        self.status='stopping'
        self.message=reason
        self.revision+=1
        self._reset_tracking()
        self.targets=[]
        self.renderer.close()
        threading.Thread(target=self._reap,args=(self.run,),daemon=True).start()

    def _reap(self,run):
        safe=False
        try:
            self.stream.close()
            self.worker.join(3.)
            if not self.worker.is_alive():
                self.stream.close()
                safe=True
        except Exception:
            pass
        with self.lock:
            if run!=self.run:return
            if safe:
                self.run=''
                self.status='error' if self.message else 'idle'
            else:
                self.message='相机释放未确认，重试关闭 / Camera exit unconfirmed, retry close'
                self.status='error'

    def close_current(self):
        with self.lock:self._close('')

    def shutdown(self):
        with self.lock:
            self.closed=True
            self._close('')

    def _monitor(self,run,event):
        scan=0.
        while not event.wait(.05):
            with self.lock:
                if run!=self.run or event.is_set():return
                now=time.monotonic()
                if now-self.beat>3.:
                    self._close('相机预览已超时 / Camera view expired')
                    return
                if now-self.received>(30. if self.status=='starting' else 3.):
                    self._close('没有收到相机画面 / No camera frames received')
                    return
                if self.flight and (now-self.beat>.45 or not self._ready()):
                    self._stop('跟踪中断，需手动重新开始 / Tracking interrupted, restart manually')
                if now<scan or self.flight:continue
                scan=now+.75
                revision=self.revision
            try:targets=self.router.targets()
            except Exception:targets=[]
            with self.lock:
                if run==self.run and revision==self.revision and not self.flight and not event.is_set():
                    self.targets=targets

    def _pump(self,run,index):
        seq=captured=0
        try:
            self.stream.start(index,self.stop_event)
            while not self.stop_event.is_set():
                with self.lock:
                    side,settings,epoch=self.side,self.settings,self.epoch
                f=self.stream.read(seq,captured,side,settings,epoch)
                gap=f['captured']-captured
                seq,captured=f['seq'],f['captured']
                with self.lock:
                    if self.run!=run or self.stop_event.is_set():return
                    if epoch!=self.epoch:continue
                    if captured<self.configured:
                        # Discard queued pre-change inputs and their SDK/filter history.
                        self._reset_tracking()
                        continue
                    self.received=time.monotonic()
                    self.last_seq=seq
                    if self.status=='starting':self.status='preview'
                    if self.renderer.error:self.message=self.renderer.error
                    valid={h['side'] for h in f['hands'] if h['q'] is not None}
                    tracked=(set(selected(side))<=valid and 0<=time.time()-captured<=.2)
                    if not tracked or gap>.24:
                        if self.streak:
                            self._reset_tracking()
                            self.revision+=1
                    self.times.append(captured)
                    self.latency=max(0,round(1000*(time.time()-captured)))
                    if tracked:
                        self.streak+=1
                        self.intent.observe(f['hands'],selected(side))
                    self.frame=f
                    self.renderer.offer(self.epoch,f['hands'])
                    flight=self.flight
                    if not flight:continue
                    if (not self._ready() or self.received-self.beat>.45
                            or not flight['sent'] and self.received-flight['start']>.24):
                        self._stop('跟踪中断，需手动重新开始 / Tracking interrupted, restart manually')
                        continue
                    op='frame' if flight['sent'] else 'start'
                    flight['sent']=True
                # Never hold the camera lock across a start or a pipe write.
                try:
                    self.router.send(op,flight['ticket'],flight['targets'],f)
                except Exception:
                    with self.lock:
                        if self.flight is flight:
                            self._stop('跟随已中断，请检查设备反馈 / Follow interrupted, check device feedback')
        except Exception as error:
            with self.lock:
                if run==self.run and not self.stop_event.is_set():
                    self._close(str(error)[:260] if isinstance(error,ValueError) else
                                '相机或映射进程异常 / Camera or SDK worker failed')


def handle(handler,origin,expected,port):
    server=handler.server
    c=server.controller
    parent=os.environ.get('WUJI_FLEET_PARENT')
    private=handler.path=='/api/vision-owner'
    token=os.environ.get('WUJI_FLEET_OWNER_TOKEN')
    if private:
        authorized=(parent and origin==parent and token
                    and secrets.compare_digest(handler.headers.get('X-Workbench-Owner',''),token))
    else:
        authorized=(not parent and origin in {expected,f'http://localhost:{port}'} and
                    secrets.compare_digest(handler.headers.get('X-Console-Token',''),c.csrf))
    if not handler.allowed_host() or not authorized:
        return handler.reply(403,dict(ok=False,error='Camera session authorization required'))
    try:
        size=int(handler.headers.get('Content-Length','0'))
        if not 0<size<=4096 or handler.headers.get('Content-Type','').split(';')[0]!='application/json':
            raise ValueError('Invalid camera request')
        handler._post_body_read=True
        body=json.loads(handler.rfile.read(size))
        if type(body) is not dict:raise ValueError('Invalid camera operation')
        if private:
            result=owner_action(c,body)
            return handler.reply(200,dict(ok=True,result=result))
        with c.lock:
            if not hasattr(server,'_vision'):
                server._vision=VisionService(VisionRouter(server))
                c._vision_session=server._vision
            if getattr(c,'desktop_closing',False) and body.get('name') not in ('stop','close','status'):
                raise ValueError('工作台正在关闭 / Workbench closing')
            service=server._vision
        return handler.reply(200,dict(ok=True,vision=service.command(body)))
    except (ValueError,KeyError,TypeError,AttributeError,RuntimeError) as error:
        return handler.reply(409,dict(ok=False,error=str(error)[:260]))
