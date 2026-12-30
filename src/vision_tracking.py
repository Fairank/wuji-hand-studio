"""Session-local checks on mirrored screen landmarks. No camera or device I/O."""
import math

PALM=(0,5,9,13,17)


def palm(hand):
    xy=hand['landmarks']
    center=tuple(sum(xy[i][j] for i in PALM)/len(PALM) for j in (0,1))
    span=max(math.dist(xy[0],xy[i]) for i in PALM)
    return xy[0],center,span


def fit_fingers(points,options):
    """Scale each digit around its base, preserving wrist and measured palm geometry."""
    result=list(points)
    for base in (1,5,9,13,17):
        scale=options.get('thumbScale' if base==1 else 'fingerScale',1.)
        if scale==1.:continue
        anchor=points[base]
        for i in range(base+1,base+4):
            result[i]=[a+(v-a)*scale for a,v in zip(anchor,points[i])]
    return result


def screen_check(hand,region):
    if hand['score']<.8:return 'low_score'
    xy=hand['landmarks']
    if not all(.005<=v<=.995 for p in xy for v in p):return 'edge'
    if region:
        x,y,u,v=region
        if any(not (x<=a<=u and y<=b<=v) for a,b in xy):return 'outside'
    return ''


def conflict(pair,prior):
    if len(pair)!=2:return ''
    (a,p,r),(b,q,s)=pair.values()
    # A single hand can be reported twice under motion blur. Reject both
    # hypotheses before selecting a side, even for single-hand follow.
    if math.dist(p,q)<.5*min(r,s) and math.dist(a,b)<.85*max(r,s):
        return 'overlap'
    if len(prior)==2:
        (c,_,_),(d,_,_)=(prior[k] for k in pair)
        direct=math.dist(a,c)+math.dist(b,d)
        swapped=math.dist(a,d)+math.dist(b,c)
        if swapped+.035<direct*.60:return 'jump'
    return ''


class FrameTracker:
    def __init__(self):
        self.previous={}
        self.pair={}

    def select(self,frame,side,options,dt):
        previous=self.previous
        pair=self.pair
        self.previous={}
        self.pair={}
        hands=frame['hands']
        if not hands:return {},'ambiguous' if frame.get('ambiguous') else 'missing'
        region=options.get('region')
        palms={h['side']:palm(h) for h in hands}
        issue=conflict(palms,pair)
        if issue:return {},issue
        accepted={}
        reason=''
        for h in hands:
            key=h['side']
            if side not in ('both',key):continue
            problem=screen_check(h,region)
            if problem:
                reason=problem
                continue
            wrist,center,radius=palms[key]
            if key in previous:
                old,mid,size=previous[key]
                # A larger interval allows more motion. Hard cap across dropped
                # frames; a changed target must re-qualify from scratch.
                limit=min(.22,.16+.6*dt)
                if (math.dist(wrist,old)>limit or math.dist(center,mid)>limit
                        or min(radius,size)<.44*max(radius,size)):
                    self.previous={}
                    return {},'jump'
            accepted[key]=fit_fingers(h['points'],options)
            self.previous[key]=palms[key]
        # Retain both measured identities for swap detection even if only one
        # was requested. The unselected hand never enters the SDK or renderer.
        if len(palms)==2 and all(not screen_check(h,None) for h in hands):
            self.pair=palms
        if not reason and not accepted:reason='side'
        if not reason and side=='both' and len(accepted)<2:reason='missing'
        if not reason and any(r<.045 for _,_,r in self.previous.values()):reason='small'
        return accepted,reason


class Intent:
    """Require a deliberate horizontal translation in the current uninterrupted view.

    This guards against static lookalikes. It is not biometric identification.
    Both the wrist and palm must travel, with an intermediate position.
    """
    def __init__(self):
        self.paths={}
        self.verified=set()

    def observe(self,hands,required):
        for h in hands:
            key=h['side']
            if key not in required or key in self.verified or h.get('q') is None:continue
            wrist,center,_=palm(h)
            x,c=wrist[0],center[0]
            # Track both extrema so opening the preview in the middle of a
            # side-to-side motion doesn't leave the origin stuck at the midpoint.
            for direction in (-1,1):
                path=(key,direction)
                a,b,mid,age=self.paths.get(path,(x,c,False,0))
                offset=min(direction*(x-a),direction*(c-b))
                if offset<0 or age>=45:
                    self.paths[path]=(x,c,False,0)
                elif mid and offset>=.06:
                    self.verified.add(key)
                    break
                else:
                    self.paths[path]=(a,b,mid or .015<=offset<.06,age+1)
