"""Local control and camera lifecycle tests. No camera, network discovery or physical hand."""
import io
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace

from vision_service import VisionService
from vision_input import validate_frame, Mapping
from vision_owner import owner_action, available, VisionRouter
from device_profiles import profile

SET=dict(amplitude=.5,sensitivity=1.,smoothing=.4)
RUN='a'*32

def pose(side='right', **changes):
    data=dict(side=side,score=.97,points=[[0,0,0]]+[[.02*i,.04+j*.02,0] for i in range(-2,3) for j in range(4)],
              landmarks=[[.5,.8]]+[[.5+i*.11,.7-j*.13] for i in range(-2,3) for j in range(4)])
    return dict(data,**changes)

def sample(n, hands=None):
    return dict(type='frame',seq=n,captured=time.time(),image='/9j/2Q==',hands=[pose()] if hands is None else hands)

def device(tmp,side='right'):
    from console_server import Controller
    c=Controller(reports=Path(tmp)/side/'reports')
    c.stdin=io.StringIO()
    pid='hand2_'+side
    sn='WH2JA00000001'+side[0].upper()
    c.state.update(connection='connected',metrics=dict(age_ms=0.),device_profile=profile(pid),device_id=sn,
                   identified_device=dict(source='sdk_identity',serial=sn,profile=pid))
    c.last_update=time.monotonic()
    c.state['hardware'].update(active=False,probe_ready=True,control_mode='MitV2',vision_follow_version=1)
    return c

class CameraOwner(unittest.TestCase):
    def test_stale_after_journal_never_dispatched(self):
        with tempfile.TemporaryDirectory() as tmp:
            c=device(tmp)
            target=available(c,'main')
            original=c.termination.observe
            v=dict(side='right',seq=1,captured=time.time(),q=[.1]*20)
            def delayed(*args):
                original(*args)
                v['captured']-=.3
            with patch.object(c.termination,'observe',delayed),self.assertRaises(ValueError):
                owner_action(c,dict(op='start',target=target,ticket=RUN,vision=v))
            self.assertIsNone(c.hardware_lease)
            self.assertFalse(c.stdin.getvalue())
            self.assertEqual(c.termination.rows,[])
            self.assertEqual(json.loads(c.termination.path.read_bytes())['rows'],[])

    def test_private_only_identity_lease_and_exact_stop(self):
        with tempfile.TemporaryDirectory() as tmp:
            c=device(tmp)
            target=available(c,'main')
            self.assertEqual(target['side'],'right')
            v=dict(side='right',seq=1,captured=time.time(),q=[.1]*20)
            start=dict(name='hardware_start',action='vision_follow',vision=v,workspace_clear=True)
            for attempt in (start,dict(name='vision_target',vision=v)):
                with self.assertRaises(ValueError):c.action(attempt)
            def send(op,t=target,ticket=RUN):
                return owner_action(c,dict(op=op,target=t,ticket=ticket,vision=None if op=='stop' else v))
            for key,bad in [('serial','wrong'),('side','left'),('service','replaced'),('generation',-1),('mode','Mit'),('profile','hand1_right')]:
                with self.assertRaises(ValueError):send('start',dict(target,**{key:bad}))
            with self.assertRaises(ValueError):send('frame')
            self.assertFalse(c.stdin.getvalue())
            c.last_update=time.monotonic()
            v.update(captured=time.time())
            send('start')
            msg=json.loads(c.stdin.getvalue())
            self.assertEqual(msg['action'],'vision_follow')
            self.assertEqual(c.hardware_lease,msg['lease'])
            self.assertIsNone(available(c,'main'))
            v.update(seq=2,captured=time.time())
            send('frame')
            before=c.stdin.getvalue()
            self.assertIn('vision_target',before)
            send('stop',ticket='b'*32)
            self.assertEqual(c.stdin.getvalue(),before)
            send('stop')
            self.assertEqual(json.loads(c.stdin.getvalue().splitlines()[-1])['lease'],msg['lease'])
            with self.assertRaises(ValueError):send('frame')
            with self.assertRaises(ValueError):send('start')
    def test_no_implicit_connection_or_missing_identity(self):
        with tempfile.TemporaryDirectory() as tmp:
            c=device(tmp)
            for key,val in [('connection','disconnected'),('identified_device',None),('device_id','wrong')]:
                with patch.dict(c.state,{key:val}):self.assertIsNone(available(c,'main'))
            for key,val in [('vision_follow_version',0),('control_mode','Position'),('probe_ready',False),('active',None)]:
                with patch.dict(c.state['hardware'],{key:val}):self.assertIsNone(available(c,'main'))
            self.assertFalse(c.stdin.getvalue())

class CameraData(unittest.TestCase):
    def test_rounded_sdk_limit_is_bounded_before_dispatch(self):
        from official_policy import LOWER_RAD
        from vision_input import verify_target
        q=[-1.187000036239624]+[0.]*19
        v=dict(q=q,seq=1,captured=time.time(),side='left')
        with self.assertRaises(ValueError):verify_target(v,'left')
        v['q']=Mapping().apply('left',q,dict(SET,amplitude=1.))
        self.assertEqual(v['q'][0],LOWER_RAD[0])
        verify_target(v,'left')
        with self.assertRaises(ValueError):Mapping().apply('left',[-1.188]+q[1:],SET)

    def test_incomplete_stale_and_ambiguous_frames(self):
        for item in [dict(sample(1),seq=True),dict(sample(2),captured=float('nan')),dict(sample(3),image='💧'),sample(1,[pose(points=[[0]*3]*21)]),sample(1,[pose(),pose()])]:
            with self.assertRaises(ValueError):validate_frame(item)
        with self.assertRaises(ValueError):validate_frame(sample(1),2,0)
        validate_frame(sample(1,[pose('left'),pose()]))
    def test_mapping_reset_and_smoothing(self):
        mapping=Mapping()
        a=mapping.apply('right',[.2]*20,SET)
        b=mapping.apply('right',[.4]*20,SET)
        self.assertAlmostEqual(a[0],.1)
        self.assertTrue(.1<b[0]<.2)
        self.assertAlmostEqual(mapping.apply('left',[.4]*20,SET)[0],.2)
        with self.assertRaises(ValueError):mapping.apply('left',[float('nan')]*20,SET)
        with self.assertRaises(ValueError):mapping.apply('left',[100.]*20,SET)


class CameraSession(unittest.TestCase):
    def setUp(self):
        self.commands=[]
        self.s=VisionService(SimpleNamespace(send=lambda *args:self.commands.append(args)))
        self.s.run=RUN
        self.s.status='preview'
        self.s.read_once=True
        self.s.beat=self.s.received=time.monotonic()
        self.s.streak=5
        self.s.intent.verified.add('right')
        self.s.frame=dict(sample(10),hands=[dict(side='right',q=[0.]*20)])
        self.s.renderer=SimpleNamespace(error='',image=lambda *args:'shown')
        self.s.targets=[dict(side='right',generation=7,service='x',workspace='main',serial='S',profile='hand2_right',mode='MitV2')]
        self.follow=dict(name='follow',run=RUN,revision=0,targets=self.s.targets,workspace_clear=True)

    def test_no_unconfirmed_duplicates_or_stale_follow(self):
        for changes in (dict(workspace_clear=1),dict(run='b'*32),dict(revision=False),dict(targets=[]),
                        dict(vision={}),dict(targets=[dict(self.s.targets[0],generation=8)])):
            with self.assertRaises(ValueError):self.s.command(dict(self.follow,**changes))
        self.assertIsNone(self.s.flight)
        self.s.command(self.follow)
        with self.assertRaises(ValueError):self.s.command(self.follow)
        self.s.command(dict(name='stop',run=RUN,revision=0))
        self.assertIsNone(self.s.flight)
        self.assertEqual([c[0] for c in self.commands],['stop'])
        with self.assertRaises(ValueError):self.s.command(self.follow)

    def test_expired_read_cannot_rearm_or_reschedule(self):
        self.s.command(self.follow)
        self.s.beat-=.46
        result=self.s.command(dict(name='read',run=RUN,after=0))
        self.assertFalse(result['active'])
        self.assertFalse(result['ready'])
        self.assertEqual(self.commands[0][0],'stop')

    def test_retire_before_late_open_or_follow(self):
        self.s.command(dict(name='stop',run=RUN,revision=0))
        with self.assertRaises(ValueError):self.s.command(self.follow)
        s=VisionService(None)
        s.command(dict(name='close',run=RUN))
        for index in (None,False,10,'--fixture'):
            with self.assertRaises(ValueError):
                s.command(dict(name='open',run=RUN,settings=SET,side='left',camera=index))
        self.assertEqual(s.run,'')

    def test_dual_hand_stop_preempts_the_second_start(self):
        began,stopping,completed=(threading.Event() for _ in range(3))
        operations=[]
        class Router(VisionRouter):
            def call(self,side,msg):
                op=msg['op']
                operations.append((op,side))
                if op=='start' and side=='left':
                    began.set()
                    stopping.wait(2)
                if op=='stop' and side=='left':
                    stopping.set()
                    completed.wait(2)
        r=Router(None)
        targets=[dict(workspace=x,side=x) for x in ('left','right')]
        f=sample(1,[dict(side=t['side'],q=[.1]*20) for t in targets])
        def initiate():
            try:r.send('start',RUN,targets,f)
            finally:completed.set()
        worker=threading.Thread(target=initiate)
        worker.start()
        self.assertTrue(began.wait(2))
        r.send('stop',RUN,targets)
        worker.join(2)
        self.assertFalse(worker.is_alive())
        self.assertEqual(operations,[('start','left'),('stop','left'),('stop','right')])

    def test_loss_stops_both_and_good_frames_do_not_restart(self):
        self.s.side='both'
        self.s.stop_event=threading.Event()
        self.s.renderer.offer=lambda *args:None
        self.s.targets.append(dict(self.s.targets[0],workspace='second',serial='L',side='left',profile='hand2_left'))
        self.s.stream=SimpleNamespace(start=lambda *args:None)
        # Pre-fill using the pump so the freshness gap is measured from a
        # real previous capture, not from a fabricated zero-time sample.
        self.s.streak=0
        self.s.intent.verified.clear()
        self.s.read_once=False
        self.s.frame=None
        def rig(seq,*args):
            if seq==15:
                self.assertTrue(self.s.command(dict(name='read',run=RUN,after=0))['ready'])
                self.s.command(dict(self.follow,revision=self.s.revision))
            if seq>=19:self.s.stop_event.set()
            offset=((seq or 10)-10)*.017
            return sample((seq or 10)+1,[dict(side=h,q=[.1]*20,landmarks=[[.35+offset,.4]]*21) for h in
                          (('right',) if seq==17 else ('right','left'))])
        self.s.stream.read=rig
        self.s._pump(RUN,None)
        self.assertEqual([op[0] for op in self.commands],['start','frame','stop'])
        self.assertEqual(len(self.commands[-1][2]),2)
        self.assertIsNone(self.s.flight)
