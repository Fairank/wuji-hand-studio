"""Native hand geometry driven by measured pose or the official SDK target.

Both paths update display kinematics only. SDK targets are not projected,
filtered or sent to a device by this renderer.
"""
import io
import preview_bundle
import hashlib
import json
from collections import deque
import math
import struct
from pathlib import Path
import threading
import time
import xml.etree.ElementTree as ET
from view_camera import DEFAULT as DEFAULT_CAMERA, preview_selected

HERE = Path(__file__).resolve().parent
MODEL = HERE/'assets/mjcf/left.xml'
FINGERS = ['拇指', '食指', '中指', '无名指', '小指']
# MuJoCo's GLFW backend initializes and mutates process-global window state.
# Keep native context creation/destruction serial across existing view threads.
_RENDERER_LIFECYCLE_LOCK = threading.Lock()


def load_left_model():
    from device_profiles import load_native_model
    return load_native_model('hand2_left')


def _prepare_display(model, profile_id):
    from preview_finish import PreviewFinish
    # Hand 2 points toward -Z; retain the original upright display transform.
    if profile_id.startswith('hand2'):
        model.body_quat[1] = [0, 1, 0, 0]
    model.vis.global_.offwidth = 760
    model.vis.global_.offheight = 560
    model.vis.global_.fovy = 44 if profile_id.startswith('hand1') else 41
    if getattr(model, 'nmesh', 0):
        return PreviewFinish(model)


def apply_measured_pose(model, data, state):
    """Map one feedback snapshot to qpos; never infer missing angles."""
    latest = state.get('latest')
    readings = {x['nid']:x for x in latest['joints']} if latest else {}
    rates = {x['nid']:x for x in state.get('joint_rates', [])}
    mapping = {e['index']:e for e in state.get('mapping', [])}
    device_matches = bool(state.get('device_id')) and state.get('mapping_device_id') == state.get('device_id')
    active, markers = 0, []
    data.qpos[:] = 0
    for index, joint_id in enumerate(model.actuator_trnid[:, 0]):
        jid = int(joint_id)
        entry = mapping.get(index)
        row = readings.get(entry['nid']) if entry and device_matches else None
        valid = bool(row) and not state['stale'] and rates.get(entry['nid'], {}).get('status') == 'fresh'
        status = 'unmapped'
        if valid:
            q = entry['sign'] * row['position_rad'] + entry['offset']
            if math.isfinite(q) and model.jnt_range[jid, 0]-.1 <= q <= model.jnt_range[jid, 1]+.1:
                data.qpos[model.jnt_qposadr[jid]] = q
                active += 1
                status = 'live' if entry.get('verified') else 'provisional'
            else:
                status = 'out_of_range'
        elif entry:
            status = 'stale'
        markers.append(dict(index=index, name=model.joint(jid).name,
            label=FINGERS[index//4]+f' J{index%4}', nid=entry['nid'] if entry else None,
            status=status, hz=rates.get(entry['nid'], {}).get('host_hz') if entry and valid else None))
    return active, markers


def validate_mapping(entries):
    if not isinstance(entries, list) or len(entries)>20:
        raise ValueError('最多配置20个关节')
    indices, nids = set(), set()
    output = []
    for entry in entries:
        index, nid = entry.get('index'), entry.get('nid')
        sign, offset = entry.get('sign'), entry.get('offset', 0.)
        if type(index) is not int or not 0<=index<20 or index in indices:
            raise ValueError('模型关节不能重复')
        if type(nid) is not int or not 0<=nid<=65535 or nid in nids:
            raise ValueError('设备关节编号不能重复')
        if type(sign) not in {int, float} or sign not in {-1, 1}:
            raise ValueError('方向只能选正向或反向')
        if type(offset) not in {int, float} or not math.isfinite(offset) or abs(offset)>7:
            raise ValueError('零位偏移无效')
        if entry.get('verified') is not True:
            raise ValueError('只保存已人工核对的显示映射')
        indices.add(index); nids.add(nid)
        output.append(dict(index=index, nid=nid, sign=sign, offset=offset, verified=True))
    return output


class GloveCollisionPreview:
    """Historical geometry QA helper; never used by the product render loop."""
    def __init__(self,factory):
        self.factory=factory
        self.reset()

    def _close_engine(self):
        if self.preview is not None:self.preview.close()
        self.preview=None;self.cached=None;self.last_seq=None;self.last_at=None

    def reset(self):
        if getattr(self,'preview',None) is not None:self.preview.close()
        self.preview=None;self.cached=None;self.last_seq=None;self.last_at=None
        self.key=None;self.error=None;self.retry_at=0.;self.error_seq=None

    close=reset

    @staticmethod
    def source_key(state):
        g=state.get('glove') or {};stream=g.get('stream') or {};user=g.get('user') or {}
        solver=stream.get('solver') or {};provenance=g.get('model_provenance') or {}
        scope=((state.get('device_profile') or {}).get('id'),g.get('session_id'),g.get('glove_serial'),
            user.get('user_id'),stream.get('retarget'),solver.get('engine'),solver.get('values_sha256'),provenance.get('model_sha256'))
        return json.dumps(scope,sort_keys=True,allow_nan=False,separators=(',',':'))

    def still_current(self,state,result):
        """Recheck source context after rendering; newer SDK frames are fine."""
        try:
            mode=state.get('teleoperation_view_mode','automatic');g=state.get('glove') or {};stream=g.get('stream') or {}
            if state.get('view_source')!='glove' or mode not in ('automatic','target','constrained'):return False
            if mode=='automatic' and ((g.get('feedback') or {}).get('device_id') or g.get('hardware')):return False
            profile=(state.get('device_profile') or {}).get('id');q=stream.get('q');seq=stream.get('seq')
            if (g.get('profile')!=profile or result.get('profile')!=profile
                    or not isinstance(q,(list,tuple)) or len(q)!=20
                    or not all(type(value) in (int,float) and math.isfinite(value) for value in q)
                    or type(seq) is not int or type(result.get('source_seq')) is not int or seq<result['source_seq']):return False
            if seq==result['source_seq'] and hashlib.sha256(struct.pack('<20d',*q)).hexdigest()!=result.get('source_target_sha256'):
                return False
            return (self.source_key(state)==self.key and g.get('connection')=='receiving' and g.get('busy') is True
                and stream.get('fresh') is True)
        except Exception:return False

    def update(self,state,*,now=None):
        from collision_preview import TargetFrame,SOURCE,MAX_SUBSTEPS,PreviewFrameExpired
        from mapping_collision import ALGORITHM,COVERAGE,PAIR_COUNT,MIN_CLEARANCE_M
        now=time.monotonic() if now is None else now
        mode=state.get('teleoperation_view_mode','automatic')
        g=state.get('glove');g=g if isinstance(g,dict) else {}
        if (state.get('view_source')!='glove' or mode not in ('automatic','target','constrained')
                or (mode=='automatic' and ((g.get('feedback') or {}).get('device_id') or g.get('hardware')))):
            self.reset();return None
        stream=g.get('stream');stream=stream if isinstance(stream,dict) else {}
        device=state.get('device_profile');device=device if isinstance(device,dict) else {}
        profile=device.get('id')
        base=dict(source=SOURCE,preview_only=True,hardware_validated=False,target_modified=False,
            profile=profile,bridge_session_id=g.get('session_id'),glove_serial=g.get('glove_serial'),
            source_seq=stream.get('seq'),status='blocked',
            message='映射预览等待手套数据 / Mapping preview is waiting for glove data')
        q=stream.get('q');seq=stream.get('seq');session=g.get('session_id');user=g.get('user') or {}
        age=stream.get('age_ms');timeout=stream.get('timeout_ms',250)
        finite=lambda values:isinstance(values,(list,tuple)) and len(values)==20 and all(type(x) in (int,float) and math.isfinite(x) for x in values)
        if not (type(now) in (int,float) and math.isfinite(now) and now>=0
                and g.get('connection')=='receiving' and g.get('busy') is True and stream.get('fresh') is True
                and finite(q) and type(seq) is int and seq>=0
                and type(age) in (int,float) and math.isfinite(age) and age>=0
                and type(timeout) in (int,float) and math.isfinite(timeout) and timeout>0 and age<=min(500,timeout)):
            # A pause in frames does not invalidate immutable model geometry.
            # Reuse only the same source context, and publish no frame here.
            try:same_context=self.key is not None and self.key==self.source_key(state)
            except Exception:same_context=False
            if not (same_context and g.get('connection')=='receiving' and g.get('busy') is True):self._close_engine()
            return base
        if not (g.get('profile')==profile and profile in ('hand1_left','hand1_right','hand2_left','hand2_right')
                and isinstance(g.get('glove_serial'),str) and g['glove_serial']
                and ((type(session) is int and session>=0) or (isinstance(session,str) and session))
                and isinstance(user,dict) and isinstance(user.get('user_id'),str)):
            self._close_engine();base['message']='预演来源身份不完整，未创建模型 / Preview source identity is incomplete';return base
        try:
            key=self.source_key(state)
            raw=struct.pack('<20d',*q);sha=hashlib.sha256(raw).hexdigest()
        except Exception:
            self._close_engine();base['message']='预演来源设置无效 / Invalid preview source settings';return base
        if self.key!=key:
            self.reset();self.key=key
        if self.error:
            if now<self.retry_at or seq<=self.error_seq:return dict(base,status='error',message=self.error)
            self.error=None;self.error_seq=None
        if self.last_seq is not None and seq<=self.last_seq:
            if seq==self.last_seq and self.cached is not None and self.cached.get('source_target_sha256')==sha:
                return dict(self.cached)
            self._close_engine();self.error_seq=seq;self.retry_at=now+.5
            self.error='映射数据序号冲突，等待新数据重试 / Mapping sequence changed unexpectedly; waiting to retry'
            return dict(base,status='error',message=self.error)
        try:
            started=time.perf_counter()
            if self.preview is None:self.preview=self.factory(profile,hashlib.sha256(key.encode('utf-8')).hexdigest())
            initialization_elapsed=time.perf_counter()-started
            if age+initialization_elapsed*1000>min(500,timeout):
                # Retain the loaded/certified geometry. Never submit this old
                # input, widen freshness limits, or count loading as reception.
                return dict(base,status='blocked',message='模型已载入，等待新手套数据 / Model loaded; waiting for fresh glove data')
            received_at=now-age/1000
            elapsed=.02 if self.last_at is None else min(.05,max(.002,received_at-self.last_at))
            substeps=min(MAX_SUBSTEPS,max(1,round(elapsed/.002)))
            result=self.preview.advance(TargetFrame(profile,self.preview.session_id,seq,received_at,raw),
                now=now+initialization_elapsed,substeps=substeps)
            result=dict(result,bridge_session_id=session,glove_serial=g['glove_serial'])
            self.last_seq=seq;self.last_at=received_at
            required=('max_all_contact_penetration_m','limit_excess_rad')
            known=all(type(result.get(k)) in (int,float) and math.isfinite(result[k]) and result[k]>=0 for k in required)
            if result.get('stable') is not True or not known:
                raise ValueError('原生求解状态未确认 / Native preview state is unverified')
            if result.get('source_target_sha256')!=sha:raise ValueError('预演目标校验不一致 / Preview target checksum mismatch')
            if age+(time.perf_counter()-started)*1000>min(500,timeout):
                result.update(status='blocked',message='手套数据已过期，等待下一帧 / Glove data expired; waiting for the next frame')
            elif result['limit_excess_rad']>0:
                result.update(status='blocked',message='预演超出模型行程，未更新画面 / Preview exceeded model limits; frame withheld')
            elif (result.get('frame_verified') is False and result.get('budget_limited') is True
                    or result.get('budget_limited') is True and result.get('progressed') is False):
                result.update(status='blocked',message='映射预览保持上一有效姿态，正在核验 / Mapping preview is held while geometry is checked')
            elif (result.get('algorithm')==ALGORITHM and result.get('geometry_only') is True
                    and result.get('frame_verified') is True and result.get('path_certified') is True
                    and result.get('coverage')==COVERAGE and result.get('geometry_pairs_verified')==PAIR_COUNT
                    and result.get('visual_meshes_verified')==26 and result['max_all_contact_penetration_m']==0
                    and type(result.get('minimum_verified_clearance_m')) in (int,float)
                    and math.isfinite(result['minimum_verified_clearance_m']) and result['minimum_verified_clearance_m']>=MIN_CLEARANCE_M-1e-12):
                result.update(status='ready',message='映射预览 · 碰撞约束 / Mapping preview · Collision constrained')
            else:raise ValueError('映射显示的完整几何覆盖未确认 / Complete mapping display geometry is unverified')
            if result['status']=='blocked':result.pop('display_q',None)
            self.cached=result
            return dict(result)
        except PreviewFrameExpired:
            return dict(base,status='blocked',message='手套数据已过期，等待下一帧 / Glove data expired; waiting for the next frame')
        except Exception as error:
            self._close_engine();self.error_seq=seq;self.retry_at=now+.5
            self.error='映射预览暂不可用：'+str(error)+' / Mapping preview unavailable; waiting to retry'
            return dict(base,status='error',message=self.error)


class VirtualPoseSource:
    """Display-only snapshot; no controller/device methods are exposed."""
    def __init__(self,controller):self.controller=controller

    def snapshot(self):
        state=self.controller.snapshot();glove=state.get('glove') or {}
        idle=not glove.get('busy') and glove.get('connection') in (None,'disconnected','error')
        return {**state,'view_source':'glove','teleoperation_view_mode':'target',
                'virtual_preview_idle':idle,'latest':None,'stale':True,'mapping':[]}


class DemonstrationPoseSource:
    """One display model, independently scoped from the SDK owner."""
    def __init__(self,controller,profile_id,display=None):
        from device_profiles import profile
        self.profile_id=profile(profile_id)['id']
        if display not in (None,'feedback','preview'):raise ValueError('Unknown demonstration display source')
        self.display=display
        self.controller=controller

    def snapshot(self):
        return (self.controller.demonstration_snapshot(self.profile_id) if self.display is None
                else self.controller.demonstration_snapshot(self.profile_id,display=self.display))


def _demo_final_pending(meta,current,profile):
    """Only a finite local preview that reached its exact end, never a pause."""
    before=meta.get('playback') or {}
    after=current.get('playback') or {}
    if not (meta.get('ready') is True and meta.get('mode')=='demo'
            and meta.get('demonstration_profile')==current.get('demonstration_profile')==profile
            and before.get('display_profile')==after.get('display_profile')==profile
            and before.get('active') is after.get('active') is True
            and before.get('running') is True and after.get('running') is False):
        return False
    for key in ('run_id','action'):
        value=before.get(key)
        if not isinstance(value,str) or not value or value!=after.get(key):return False
    cycles=after.get('cycles')
    duration=after.get('duration_s')
    rendered=meta.get('rendered_monotonic')
    elapsed=before.get('elapsed_s')
    end=after.get('elapsed_s')
    return (type(cycles) is int and cycles>0 and type(before.get('cycles')) is int and before['cycles']==cycles
            and all(type(v) in (int,float) and math.isfinite(v)
                    for v in (rendered,elapsed,end,duration,before.get('duration_s')))
            and 0<=time.monotonic()-rendered<=1
            and before['duration_s']==duration>0 and 0<=elapsed<end==duration*cycles)


def _target_frame_meta(meta, now):
    """The displayed target keeps its own source deadline, even in the cache."""
    meta=dict(meta)
    if meta.get('mode') not in ('glove_constrained','glove_preview'):return meta
    source=meta.get('_frame_source_monotonic');timeout=meta.get('frame_timeout_ms')
    number=lambda value:type(value) in (int,float) and math.isfinite(value)
    valid=(number(now) and number(source) and 0<=source<=now
           and number(timeout) and 0<timeout<=500)
    age=(now-source)*1000 if valid else None
    meta['frame_age_ms']=age
    if not valid or age>timeout:
        meta.update(ready=False,mode='glove_preview' if meta.get('mode')=='glove_preview' else 'glove_constrained_unavailable',render_hz=0,
            message='手套画面已过期，等待新帧 / Glove view expired; waiting for a new frame')
        if isinstance(meta.get('collision_preview'),dict):
            meta['collision_preview']={**meta['collision_preview'],'status':'blocked'}
    return meta


def _idle_key(state):
    if not state.get('virtual_preview_idle'):
        return None
    view = state.get('camera', DEFAULT_CAMERA)
    return (state.get('csrf'), state.get('display_selected'), view['azimuth'],
            view['elevation'], view['distance'], tuple(view['lookat']))


def _idle_meta(state, profile_id, markers):
    return dict(ready=True, mode='virtual_idle', device_profile=profile_id,
                message='虚拟手 · 等待手套数据 / Virtual hand; waiting for glove data',
                device_id=state.get('device_id'), view_source='glove', render_hz=None,
                camera=state.get('camera', DEFAULT_CAMERA), camera_revision=state.get('camera_revision', 0),
                rendered_monotonic=time.monotonic(), joints=markers, active_joints=0, source_seq=None,
                feedback=dict(latest=None, joint_rates=[], stale=True, metrics={}),
                preview_only=True, no_physics_step=True, no_motion_commands=True)


def _loading_still(state):
    # Only the empty virtual view at its original camera has a build-time
    # equivalent. Never reuse a device, playback, glove or selected-joint frame.
    if (not state.get('virtual_preview_idle') or state.get('display_selected') is not None
            or state.get('camera', DEFAULT_CAMERA) != DEFAULT_CAMERA):
        return None
    name = (state.get('device_profile') or {}).get('id')
    still = preview_bundle.STILLS.get(name)
    if still is None:
        return None
    image, markers = still
    meta = _idle_meta(state, name, [dict(marker) for marker in markers])
    meta.pop('rendered_monotonic')
    meta['model_loading'] = True
    return image, meta


class PoseView:
    def __init__(self, controller, *, render_once=False):
        self.controller = controller
        self.lock = threading.Lock()
        self.jpeg = None
        self.virtual_view=None
        self.demonstration_views={}
        self.demand=threading.Event();self.requested_until=0.
        self.meta = dict(ready=False, mode='loading', message='正在载入原生左手模型', joints=[], render_hz=0)
        if render_once:
            # Package generation uses the identical renderer on the build thread.
            self.requested_until = math.inf
            self.run(once=True)
        else:
            threading.Thread(target=self.run, daemon=True).start()

    def get(self,*,teleoperation=None,profile=None,display=None):
        if display is not None and (profile is None or display not in ('feedback','preview')):
            raise ValueError('Unknown demonstration display selector')
        if profile is not None:
            from device_profiles import profile as hand_profile
            profile_id=hand_profile(profile)['id']
            if teleoperation is not None:raise ValueError('Choose one display selector')
            key=(profile_id,display)
            with self.lock:
                if key not in self.demonstration_views:
                    self.demonstration_views[key]=PoseView(DemonstrationPoseSource(self.controller,profile_id,display))
                viewer=self.demonstration_views[key]
            return viewer.get()
        if teleoperation is not None:
            if teleoperation!='preview':raise ValueError('Unknown teleoperation display selector')
            with self.lock:
                if self.virtual_view is None:self.virtual_view=PoseView(VirtualPoseSource(self.controller))
                viewer=self.virtual_view
            return viewer.get()
        # Do not nest the display and controller locks or add a snapshot on
        # the live path. A rapid second selection can bypass a slow GL setup.
        still = None
        if (self.meta.get('mode') == 'loading' and isinstance(self.controller, VirtualPoseSource)
                and preview_bundle.STILLS):
            still = _loading_still(self.controller.snapshot())
        with self.lock:
            self.requested_until=time.monotonic()+.5
            self.demand.set()
            if still is not None and self.meta.get('mode') == 'loading':
                return still
            meta = _target_frame_meta(self.meta,time.monotonic())
            if meta.get('ready') and isinstance(self.controller,DemonstrationPoseSource):
                current=self.controller.snapshot()
                def playback_scope(value):
                    playback=value.get('playback') or {}
                    if value.get('view_source')=='preview' and playback.get('active') is True:
                        return playback.get('run_id'),True,playback.get('running') is True
                    return None,False,False
                expected=((current.get('device_profile') or {}).get('id'),current.get('device_id'),
                          current.get('demonstration_display'),current.get('view_source'),playback_scope(current))
                rendered=(meta.get('device_profile'),meta.get('device_id'),
                          meta.get('demonstration_display'),meta.get('view_source'),playback_scope(meta))
                if rendered!=expected:
                    # A state read can finish the run before the next render.
                    # Signal the handoff without publishing the cached JPEG as current.
                    if (self.jpeg and self.controller.display=='preview'
                            and rendered[:4]==expected[:4]==(self.controller.profile_id,None,'preview','preview')
                            and _demo_final_pending(meta,current,self.controller.profile_id)):
                        meta['demo_final_pending']=True
                    meta.update(ready=False,mode='loading',message='设备已切换，等待新画面 / Device changed; waiting for a new view')
            if meta.get('ready') and time.monotonic()-meta.get('rendered_monotonic', 0) > 1:
                meta.update(ready=False, mode='stale', message='三维渲染已中断，画面不再代表当前姿态')
            meta.pop('rendered_monotonic', None)
            meta.pop('_frame_source_monotonic',None)
            return self.jpeg, meta

    def wait_for_demand(self):
        # Rendering alone follows viewer demand. SDK reception and control
        # heartbeats run in their own workers and are never suspended here.
        while True:
            with self.lock:
                if time.monotonic()<self.requested_until:return
                self.demand.clear()
            self.demand.wait()

    def run(self, *, once=False):
        renderer = None
        try:
            self.wait_for_demand()
            import mujoco as mj
            import numpy as np
            from PIL import Image
            from device_profiles import load_native_model,FirstGenerationPreview
            profile_id=self.controller.snapshot().get('device_profile',{}).get('id','hand2_left')
            virtual = isinstance(self.controller, VirtualPoseSource)
            load_model = preview_bundle.virtual_model if virtual else load_native_model
            m = load_model(profile_id)
            d = mj.MjData(m)
            finish = _prepare_display(m, profile_id)
            with _RENDERER_LIFECYCLE_LOCK:
                renderer = mj.Renderer(m, height=560, width=760)
            render_times=deque(maxlen=60)
            camera = mj.MjvCamera()
            camera.lookat[:] = [0, 0, .115]
            camera.distance = .38
            camera.azimuth = 90
            camera.elevation = -5
            option = mj.MjvOption()
            option.geomgroup[0] = option.geomgroup[2] = 0
            if finish:
                option.sitegroup[:] = 0
            ids = m.actuator_trnid[:, 0].astype(int)
            if len(ids)!=20 or not all(m.joint(int(j)).name for j in ids):
                raise ValueError('Expected native 20-axis left model')
            # One display worker owns one context. Don't build a gesture solver
            # (including SciPy's four opposition fits) to view a glove.
            library = None
            last_pixels = None
            # One neutral JPEG per native profile, no extra models, GL contexts
            # or device frames. Moving the camera or receiving a glove bypasses it.
            idle_frames = {}
            marker_size = np.array([.003]*3)
            marker_rotation = np.eye(3).ravel()
            marker_colors = tuple(np.array(c) for c in (
                [0.04, .72, .66, 1], [.95, .55, .15, 1], [.6, .65, .7, 1]))
            while True:
                self.wait_for_demand()
                tick = time.monotonic()
                state = self.controller.snapshot()
                new_profile=state.get('device_profile',{}).get('id','hand2_left')
                if virtual and new_profile in idle_frames:
                    key, still, labels = idle_frames[new_profile]
                    if key == _idle_key(state):
                        last_pixels = None
                        with self.lock:
                            self.jpeg = still
                            self.meta = _idle_meta(state, new_profile, labels)
                        time.sleep(max(0, .05-(time.monotonic()-tick)))
                        continue
                if new_profile!=profile_id:
                    with self.lock:
                        self.jpeg = None
                        self.meta = dict(ready=False, mode='loading', joints=[], render_hz=0,
                                         message='正在切换模型 / Switching model')
                    last_pixels = library = None
                    render_times.clear()
                    with _RENDERER_LIFECYCLE_LOCK:
                        renderer.close()
                        renderer = None
                    profile_id=new_profile;m=load_model(profile_id);d=mj.MjData(m)
                    finish = _prepare_display(m, profile_id)
                    with _RENDERER_LIFECYCLE_LOCK:
                        renderer=mj.Renderer(m,height=560,width=760)
                    ids=m.actuator_trnid[:,0].astype(int)
                    if virtual:
                        # Loading can outlast a glove sample or a second selection.
                        # Take a new snapshot, never extend the original frame's TTL.
                        tick = time.monotonic()
                        state = self.controller.snapshot()
                        if state.get('device_profile',{}).get('id','hand2_left') != profile_id:
                            continue
                view = state.get('camera', DEFAULT_CAMERA)
                camera.azimuth = view['azimuth']-(90 if profile_id.startswith('hand1') else 0)
                camera.elevation = view['elevation']
                camera.distance = view['distance']
                camera.lookat[:] = view['lookat']
                if finish:
                    # Recenter the visible hand plus stand while preserving pan
                    # deltas and all existing front, back and orbit directions.
                    camera.lookat[2] -= .048 if profile_id.startswith('hand2') else .036
                latest = state.get('latest')
                active, markers = apply_measured_pose(m, d, state)
                playback=state.get('playback', {})
                show_preview = preview_selected(state)
                if show_preview:
                    if library is None:
                        from demo_player import PoseLibrary
                        library = (FirstGenerationPreview(m) if profile_id.startswith('hand1')
                                   else PoseLibrary(m,profile_id.split('_')[1]))
                        # The action may have been stopped or replaced while fitting.
                        continue
                    d.qpos[:20]=library.pose(playback['action'],playback.get('pose_elapsed_s',playback['elapsed_s']),playback.get('clock_at'),playback.get('text') or 'WUJI TECH')
                    amplitude=playback.get('amplitude',1.)
                    if amplitude!=1.:d.qpos[:20]=library.open+amplitude*(d.qpos[:20]-library.open)
                    active=0
                    for marker in markers:marker.update(status='demo',hz=None)
                elif state.get('view_source')=='preview':
                    d.qpos[:]=0;active=0;latest=None
                    for marker in markers:marker.update(status='unmapped',hz=None)
                glove_display=None
                if state.get('view_source')=='glove' and not state.get('virtual_preview_idle'):
                    from glove_view import pose as glove_pose,channel_ids
                    glove_generation=state.get('device_profile',{}).get('generation')
                    glove_channels=channel_ids(glove_generation)
                    gq,gmode,gfeedback=glove_pose(state.get('glove',{}),glove_generation,state.get('teleoperation_view_mode','automatic'))
                    if gmode=='glove_preview' and (state.get('glove') or {}).get('profile')!=profile_id:gq=None
                    if gmode in ('glove_live','glove_preview') and gq is None:
                        with self.lock:
                            # A pending/lost measured frame must never become
                            # a fresh zero pose or a generated target image.
                            self.meta=dict(ready=False,mode=gmode,
                                message=('实机反馈未更新 / Hand feedback is unavailable or stale' if gmode=='glove_live'
                                    else '手套预览数据无效或已过期 / Glove preview data is invalid or stale'),
                                active_joints=0,joints=[],render_hz=0,source_seq=None,
                                glove_seq=(state.get('glove',{}).get('stream') or {}).get('seq'),
                                feedback=gfeedback,no_motion_commands=True,no_physics_step=True,
                                device_profile=profile_id,view_source='glove')
                        time.sleep(max(0,.05-(time.monotonic()-tick)))
                        continue
                    d.qpos[:]=0;active=0;latest=None
                    if gq is not None:
                        for i,jid in enumerate(ids):d.qpos[m.jnt_qposadr[jid]]=gq[i]
                        if gmode=='glove_live':active=20;latest=gfeedback.get('latest')
                    rates={j['nid']:j for j in gfeedback.get('joint_rates') or []}
                    for i,marker in enumerate(markers):
                        marker.update(status='live' if active else 'demo' if gq is not None else 'unmapped',
                                      hz=rates.get(glove_channels[i],{}).get('host_hz') if active and glove_channels else None)
                    glove_display=(gq,gmode,gfeedback)
                # Only cache pixels, never the SDK sample, identity checks or age.
                # VirtualPoseSource excludes physical feedback and scripted motion.
                pixels = None
                target = None
                if virtual:
                    if glove_display is not None and glove_display[1]=='glove_preview':
                        target = glove_display[2]['target_frame']
                    if target:
                        pixels = (profile_id, state.get('csrf'), state.get('display_selected'),
                                  view['azimuth'], view['elevation'], view['distance'], tuple(view['lookat']),
                                  target['source_context_sha256'], target['source_target_sha256'])
                if pixels is not None and pixels == last_pixels:
                    jpeg = self.jpeg
                else:
                    mj.mj_forward(m, d)
                    renderer.update_scene(d, camera=camera, scene_option=option)
                    for index, jid in enumerate(ids):
                        if renderer.scene.ngeom >= renderer.scene.maxgeom:
                            break
                        geom = renderer.scene.geoms[renderer.scene.ngeom]
                        status = markers[index]['status']
                        color = marker_colors[0 if status=='live' else 1 if status in {'out_of_range','provisional'} else 2]
                        mj.mjv_initGeom(geom, mj.mjtGeom.mjGEOM_SPHERE, marker_size, d.xanchor[jid], marker_rotation, color)
                        hz = markers[index]['hz']
                        if state.get('display_selected') == index:
                            geom.label = f'{index+1}: {hz:.0f} Hz' if hz is not None else f'{index+1}: --'
                        renderer.scene.ngeom += 1
                    if finish:
                        finish.decorate(mj, renderer.scene)
                    rgb = renderer.render()
                    output = io.BytesIO()
                    image = Image.fromarray(rgb)
                    if finish:
                        finish.backdrop(image, fast=target is not None)
                    image.save(output, format='JPEG', quality=85)
                    jpeg = output.getvalue()
                    render_times.append(time.monotonic())
                rendered_at=time.monotonic()
                while render_times and render_times[0]<rendered_at-2.:render_times.popleft()
                meta = dict(ready=True, mode='live' if active else 'preview',
                    message=(f'{active}/20关节由实测反馈驱动' if state.get('mapping_verified') else f'{active}/20实机角度预览 · 关节对应待核对') if active else '模型预览 · 等待连接与关节对应核对',
                    active_joints=active, joints=markers,
                    source_seq=latest['seq'] if latest else None,
                    feedback=dict(device_id=state.get('device_id'),latest=latest, joint_rates=state.get('joint_rates', []),
                                  stale=state['stale'], metrics=state['metrics']),
                    render_hz=(len(render_times)-1)/max(.001,render_times[-1]-render_times[0]) if len(render_times)>1 else None,
                    rendered_monotonic=time.monotonic(),
                    camera=view,camera_revision=state.get('camera_revision',0),
                    view_source=state.get('view_source','feedback'),
                    no_physics_step=True, no_motion_commands=True,device_profile=profile_id,device_id=state.get('device_id'))
                if state.get('demonstration_profile'):
                    meta.update(demonstration_profile=state['demonstration_profile'],
                                demonstration_display=state.get('demonstration_display'))
                if show_preview:
                    meta.update(mode='demo',message='仿真动作预览 · '+playback['label']+' · '+('播放中' if playback['running'] else '已暂停或完成'),
                                source_seq=None,playback=playback,feedback=dict(latest=None,joint_rates=[],stale=True,metrics={}))
                elif not active:
                    meta['message'] = ('实机同步 · 等待真实关节反馈' if state.get('view_source')=='feedback'
                                       else '动作预览 · 请先选择并播放动作')
                    if state.get('view_source')=='preview':
                        meta['feedback']=dict(latest=None,joint_rates=[],stale=True,metrics={})
                if glove_display is not None:
                    gq,gmode,gfeedback=glove_display
                    meta.update(mode=gmode,source_seq=latest['seq'] if latest else None,
                        glove_seq=state.get('glove',{}).get('stream',{}).get('seq'),
                        message=('手套遥操作 · 实际灵巧手反馈' if active else '手套映射目标 · 非实测反馈' if gq is not None else '手套遥操作 · 等待新鲜数据'),
                        feedback=gfeedback if active else dict(latest=None,joint_rates=[],stale=True,metrics={}))
                    if gmode=='glove_preview':
                        from glove_view import target_still_current
                        info=gfeedback['target_frame']
                        original_stream=state.get('glove',{}).get('stream') or {}
                        age=original_stream.get('age_ms');timeout=original_stream.get('timeout_ms',250)
                        fresh=(type(age) in (int,float) and type(timeout) in (int,float)
                            and age+(time.monotonic()-tick)*1000<=min(500,timeout))
                        if fresh:
                            fresh=target_still_current(self.controller.snapshot(),info)
                            # The final snapshot may wait for Controller.lock.
                            # A newer source cannot renew this rendered frame.
                            fresh=fresh and age+(time.monotonic()-tick)*1000<=min(500,timeout)
                        if not fresh:
                            with self.lock:self.meta=dict(ready=False,mode='glove_preview',
                                message='手套数据已更新，等待下一帧 / Glove source changed; waiting for the next frame',
                                target_frame=info,render_hz=0,source_seq=None,
                                no_physics_step=True,no_motion_commands=True,preview_only=True,device_profile=profile_id,view_source='glove')
                            time.sleep(max(0,.05-(time.monotonic()-tick)));continue
                        meta.update(message='官方 SDK 映射预览 / Official SDK mapping preview',target_frame=info,preview_only=True,
                                    no_physics_step=True,source_seq=None,active_joints=0,
                                    _frame_source_monotonic=tick-age/1000,
                                    frame_timeout_ms=min(500,timeout))
                if virtual and state.get('virtual_preview_idle'):
                    idle_frames[profile_id] = (_idle_key(state), jpeg, markers)
                    meta = _idle_meta(state, profile_id, markers)
                with self.lock:
                    # The image lock can also wait. Keep an expired image as
                    # stale history, never publish it as a newly ready target.
                    meta=_target_frame_meta(meta,time.monotonic())
                    if meta.get('ready'):
                        self.jpeg = jpeg
                        last_pixels = pixels
                    self.meta=meta
                if once:
                    return
                period = .04 if target and meta.get('ready') else .05
                time.sleep(max(0, period-(time.monotonic()-tick)))
        except Exception as error:
            with self.lock:
                self.meta = dict(ready=False, mode='error', message='三维模型加载失败：'+str(error), joints=[], render_hz=0)
        finally:
            if renderer:
                with _RENDERER_LIFECYCLE_LOCK:
                    renderer.close()
