"""Offline protocol and tracking regressions. No hardware or camera access."""
import io
import json
import math
import time
import threading
import unittest
from types import SimpleNamespace as NS
from test_vision_service_0112 import SET, RUN, pose, sample
from vision_input import Pipeline, Mapping
from vision_service import validate, VisionService

OPTIONS=dict(SET,adaptive=True,region=None,thumbScale=1.,fingerScale=1.)

def hand(side='right',x=.50,scale=.32,**extra):
    h=pose(side,**extra)
    h['landmarks']=[[x+(u-.5)*scale,.5+(v-.5)*scale] for u,v in h['landmarks']]
    return h

def mapped(side='right',x=.50):
    h=hand(side,x,q=[0.]*20)
    h.pop('points')
    return h

class Feed:
    def __init__(self):
        self.p=Pipeline()
        self.seq=0
        self.when=time.time()-0.15
        self.error=False
    def step(self,hands,side='right',options=OPTIONS,generation=1,**extra):
        self.seq+=1
        self.when+=.01
        packet=dict(sample(self.seq,hands),captured=self.when,**extra)
        self.p.camera=NS(stdout=io.BytesIO(json.dumps(packet).encode()+b'\n'))
        self.p.sdk=NS(stdin=io.BytesIO(),stdout=self)
        return self.p.read(self.seq-1,self.when-.01,side,options,generation)
    def readline(self,_):
        self.request=json.loads(self.p.sdk.stdin.getvalue())
        keys=self.request['points']
        result={k:[10. if self.error else .1]*20 for k in keys}
        return json.dumps([self.seq,result]).encode()

class PipelineChecks(unittest.TestCase):
    def test_switch_to_new_hand_stops_before_sdk_and_resets(self):
        f=Feed()
        for start,end in [(.25,.65),(.7,.35)]:
            self.assertTrue(f.step([hand(x=start)])['hands'][0]['q'])
            out=f.step([hand(x=end)])
            self.assertIsNone(out['hands'][0]['q'])
            self.assertEqual(f.request['points'],{})
            self.assertEqual(out['reason'],'jump')
            self.assertEqual(f.p.mapping.prev,{})
            self.assertFalse(f.step([])['hands'])

    def test_region_applies_to_entire_mirrored_hand_and_resets_on_change(self):
        f=Feed()
        settings=dict(OPTIONS,region=[.1,.1,.52,.95])
        self.assertEqual(f.step([hand()],options=settings)['reason'],'outside')
        self.assertEqual(f.request['points'],{})
        self.assertTrue(f.step([hand(x=.30)],options=settings)['hands'][0]['q'])
        self.assertTrue(f.step([hand(x=.72)],generation=2)['hands'][0]['q'])
        self.assertTrue(f.request['reset'])

    def test_pair_must_not_be_one_hand_duplicated_or_swapped(self):
        f=Feed()
        for side in ('both','right'):
            out=f.step([hand('left'),hand(x=.505)],side=side)
            self.assertEqual(out['reason'],'overlap')
            self.assertEqual(f.request['points'],{})
        for pair in ([hand('left',.44),hand(x=.56)],[hand(x=.56),hand('left',.44)]):
            f.step(pair,'both')
            self.assertEqual(set(f.request['points']),{'left','right'})
        out=f.step([hand('left',.56),hand(x=.44)],'both')
        self.assertEqual(out['reason'],'jump')
        self.assertEqual(f.request['points'],{})

    def test_single_selection_still_checks_visible_pair_in_both_orders(self):
        for side in ('right','left'):
            for order in (1,-1):
                f=Feed()
                f.step([hand('left',.44),hand(x=.56)][::order],side)
                self.assertEqual(list(f.request['points']),[side])
                out=f.step([hand(x=.44),hand('left',.56)][::order],side)
                self.assertEqual(out['reason'],'jump')
                self.assertEqual(f.request['points'],{})

    def test_invalid_mapping_low_score_edges_wrong_side_and_stale(self):
        f=Feed()
        for hs,why in (([hand(score=.799)],'low_score'),([hand('left')],'side'),
                       ([hand(x=.98)],'edge'),([], 'missing'),([hand(points=[[0]*3]*21)],'invalid')):
            self.assertEqual(f.step(hs)['reason'],why)
            self.assertEqual(f.request['points'],{})
        self.assertEqual(f.step([],ambiguous=True)['reason'],'ambiguous')
        f.error=True
        self.assertEqual(f.step([hand()])['reason'],'mapping')
        f.when-=1.
        self.assertEqual(f.step([hand()])['reason'],'stale')
        self.assertEqual(f.request['points'],{})

    def test_default_and_custom_hand_proportions(self):
        f=Feed()
        original=hand()['points']
        f.step([hand()])
        self.assertEqual(f.request['points']['right'],original)
        f.step([hand()],options=dict(OPTIONS,thumbScale=1.12,fingerScale=.92),generation=2)
        changed=f.request['points']['right']
        self.assertEqual(changed[0],original[0])
        for i in (1,5,9,13,17):
            self.assertEqual(changed[i],original[i])
            self.assertAlmostEqual(math.dist(changed[i],changed[i+3])/math.dist(original[i],original[i+3]),
                                   1.12 if i==1 else .92)

    def test_adaptive_filter_reduces_noise_and_lag_and_honors_zero(self):
        def move(delta,**opts):
            m=Mapping()
            a=m.apply('left',[0.]*20,OPTIONS)
            return m.apply('left',[delta]*20,dict(OPTIONS,**opts))[0]-a[0]
        self.assertLess(move(.01),move(.01,adaptive=False))
        self.assertGreater(move(.5),move(.5,adaptive=False))
        self.assertEqual(move(.2,smoothing=0),.1)

    def test_settings_and_invalid_quality(self):
        for options in (SET,OPTIONS,dict(OPTIONS,region=[0,0,1,1])):
            self.assertEqual(validate(dict(name='open',run=RUN,camera=None,side='both',settings=options)),'open')
        for patch in (dict(region=[.5,0,.4,1]),dict(region='bad'),dict(adaptive=1),dict(thumbScale=True),
                      dict(fingerScale=float('nan')),dict(x=1),dict(region=[.8,.5,1.1,1.])):
            with self.assertRaises(ValueError):
                validate(dict(name='configure',run=RUN,side='left',revision=0,settings=dict(OPTIONS,**patch)))
        out=Feed().step([hand()],quality=dict(light=float('inf')))
        self.assertIsNone(out.get('quality'))

class VerificationChecks(unittest.TestCase):
    def setUp(self):
        self.events=[]
        self.s=VisionService(NS(send=lambda *a:self.events.append(a)))
        s=self.s
        s.run=RUN
        s.status='preview'
        s.beat=s.received=time.monotonic()
        s.renderer=NS(error='',image=lambda *args:'shown',offer=lambda *args:None)
        s.targets=[dict(side='right',generation=7,service='x',workspace='main',
                        serial='R',profile='hand2_right',mode='MitV2')]
        self.follow=dict(name='follow',run=RUN,revision=0,targets=s.targets,workspace_clear=True)

    def drive(self,script):
        s=self.s
        s.stop_event=threading.Event()
        def read(seq,*args):
            hands=script(seq)
            if hands is None:
                s.stop_event.set()
                return sample(seq+1,[])
            return sample(seq+1,hands)
        s.stream=NS(start=lambda *args:None,read=read)
        s._pump(RUN,None)
        self.assertTrue(s.stop_event.is_set())

    def snapshot(self):
        return self.s.command(dict(name='read',run=RUN,after=0))

    def test_sweep_starting_in_middle_and_not_just_one_jump(self):
        intent=self.s.intent
        for x in (.50,.45,.55,.45):
            intent.observe([mapped(x=x)],['right'])
        self.assertFalse(intent.verified)
        for x in (.47,.49,.51,.53):
            intent.observe([mapped(x=x)],['right'])
        self.assertEqual(intent.verified,{'right'})

    def test_stationary_jitter_cannot_pass_until_a_deliberate_move_then_loss_invalidates(self):
        def script(i):
            if i==10:
                state=self.snapshot()
                self.assertEqual(state['stats']['reason'],'verify')
                self.assertEqual(state['stats']['streak'],5)
                self.assertFalse(state['ready'])
                with self.assertRaises(ValueError):self.s.command(self.follow)
            if i==14:
                with self.assertRaises(ValueError):self.s.command(self.follow)
                self.assertTrue(self.snapshot()['ready'])
                self.s.command(self.follow)
            if i==15:return []
            if i==22:
                self.assertFalse(self.snapshot()['ready'])
                self.assertFalse(self.s.flight)
                with self.assertRaises(ValueError):self.s.command(self.follow)
                return None
            x=.4+.001*(i%3) if i<10 else min(.49,.4+.023*(i-9))
            return [mapped(x=x)]
        self.drive(script)
        self.assertEqual([a[0] for a in self.events],['start','stop'])

    def test_pair_requires_individual_motion_and_scope_is_reset_on_reconfigure(self):
        s=self.s
        s.side='both'
        def script(i):
            if i==6:
                snap=self.snapshot()
                self.assertFalse(snap['ready'])
                self.assertEqual(snap['stats']['verified'],['right'])
            if i==11:
                self.assertTrue(self.snapshot()['ready'])
                answer=s.command(dict(name='configure',run=RUN,revision=s.revision,
                                      side='right',settings=OPTIONS))
                self.assertFalse(answer['ready'])
                self.assertEqual(answer['stats']['verified'],[])
                self.assertFalse(s.read_once)
                # The outstanding frame was acquired under the old settings.
                return [mapped(x=.65)]
            if i==12:
                self.assertIsNone(s.frame)
                return None
            return [mapped('left',.2+min(.1,.025*max(0,i-5))),mapped(x=.6+min(.1,.025*i))]
        self.drive(script)
        self.assertFalse(self.events)

    def test_stale_read_cannot_leak_old_approval(self):
        self.s.frame=sample(4,[mapped()])
        self.s.streak=6
        self.s.intent.verified.add('right')
        self.s.frame['captured']-=.35
        state=self.snapshot()
        self.assertEqual(state['stats']['verified'],[])
        self.assertEqual(state['stats']['reason'],'stale')
        self.assertFalse(self.s.read_once)
        self.assertFalse(state['ready'])

    def test_advance_cursor_and_missing_render_cannot_arm_follow(self):
        s=self.s
        s.frame=sample(7,[mapped()])
        s.last_seq=7
        s.streak=5
        s.intent.verified.add('right')
        for after,preview in ((8,'shown'),(7,'shown'),(0,'')):
            s.renderer.image=lambda *args:preview
            s.command(dict(name='read',run=RUN,after=after))
            self.assertFalse(s.read_once)
            with self.assertRaises(ValueError):s.command(self.follow)
        s.renderer.image=lambda *args:'shown'
        self.snapshot()
        self.assertTrue(s.read_once)
        self.assertTrue(s.command(self.follow)['active'])


if __name__=='__main__':unittest.main()
