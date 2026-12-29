"""Explicit commissioning trials and calibrated hardware playback.

Trajectory points are in SDK joint order/radians, never a provisional MJCF map.
The profile is provisioned locally after calibration, not accepted over HTTP.
Bounded commissioning is separate and never creates a fake reviewed profile.
"""
import json
import math
import time
from copy import deepcopy
from bisect import bisect_right,bisect_left
from pathlib import Path
from capture import read_hand_mode, canonical_motion_mode
from mit_control import motion_settings, configure_control
from official_policy import LOWER_RAD,UPPER_RAD,classify_device_error,settings
from official_replay import OPPOSITION_ACTIONS
from motion_parameters import PROBE_SPEED_RAD_S
from motion_timing import CommandCadence,PublishTiming,segment_position,COMMAND_HZ,EXECUTION_VERSION

PROFILE = Path(__file__).with_name('hardware_showcase_profile.json')
NIDS = [finger*5+joint+1 for finger in range(5) for joint in range(4)]
NID_INDEX = {nid:i for i,nid in enumerate(NIDS)}


def frame_mode(row):
    mode = canonical_motion_mode(row.get('control_mode'))
    if not mode:
        raise ValueError('当前控制模式不支持实机动作，请核对 MIT 或 MIT_V2 / Unsupported control mode')
    return mode


def control_policy(profile):
    policy = settings()
    if profile['control_mode'] == 'MitV2':
        from parameter_file import MIT_V2_DEFAULTS
        # editable_parameters is the sync receipt for the entire settings file.
        # The A-based limits and legacy firmware gains never apply here.
        policy.pop('current_limit_A')
        policy.pop('current_basis')
        policy.update(id='workbench_mit_v2_commissioning_v1',
            parameter_source='https://docs.wuji.tech/zh/wuji-hand2/v2.2/sdk-practice/mit-sweep',
            gains_basis='mit_v2_starting_gains' if (profile['kp'],profile['kd'])==(
                MIT_V2_DEFAULTS['MIT_V2_KP'],MIT_V2_DEFAULTS['MIT_V2_KD']) else 'user_configuration',
            kp_unit='N·m/rad',kd_unit='N·m·s/rad',torque_basis='workbench_initial_limit',
            excluded_parameters=['KP','KD','CURRENT_LIMIT_A'])
    policy.update(control_fields(profile))
    return policy


def control_fields(profile):
    return {key:profile[key] for key in ('control_mode','effort_unit','kp','kd','current_limit_A','torque_limit_Nm')
            if key in profile}


def vector(values, length=20):
    if not isinstance(values,list) or len(values)!=length or any(
        type(x) not in {int,float} or not math.isfinite(x) for x in values):
        raise ValueError('需要完整有限数值关节数组')
    return [float(x) for x in values]


def validate_profile(p, device_id):
    if (not isinstance(p,dict) or type(p.get('schema')) is not int or p['schema'] not in (1,2) or p.get('device_id')!=device_id
        or p.get('side')!='left' or p.get('hardware_reviewed') is not True
        or not isinstance(p.get('calibration_record'),str) or not p['calibration_record'].strip()):
        raise ValueError('缺少与当前左手匹配的实机动作校准')
    lo,hi=vector(p.get('lower_rad')),vector(p.get('upper_rad'))
    if any(not -3. <= a < b <= 3. for a,b in zip(lo,hi)):
        raise ValueError('实机限位无效')
    rate=p.get('max_velocity_rad_s')
    if type(rate) not in {int,float} or not 0<rate<=.3:
        raise ValueError('实机动作速度上限无效')
    if p['schema']==1:
        cap=p.get('current_limit_A')
        if (type(cap) not in {int,float} or not 0<cap<=.5 or 'torque_limit_Nm' in p
                or p.get('control_mode','Mit')!='Mit' or p.get('effort_unit','A')!='A'):
            raise ValueError('实机动作 MIT 电流档案无效')
        control=motion_settings('Mit',current_limit_A=cap,legacy_gains=(3.,.05))
    else:
        control=motion_settings('MitV2')
        if (p.get('control_mode')!='MitV2' or 'current_limit_A' in p or
                p.get('effort_unit','N·m')!='N·m' or
                any(type(p.get(k)) not in {int,float} or p[k]!=control[k]
                    for k in ('kp','kd','torque_limit_Nm'))):
            raise ValueError('实机动作 MIT_V2 力矩档案与已核验的控制参数不符')
        if any(a<x or b>y for a,b,x,y in zip(lo,hi,LOWER_RAD,UPPER_RAD)):
            raise ValueError('实机动作 MIT_V2 限位超出文档范围')
    actions=p.get('actions')
    if not isinstance(actions,dict) or not 1<=len(actions)<=12:
        raise ValueError('没有已核验的实机动作')
    from demo_player import CATALOG
    result={}
    for name,action in actions.items():
        if name not in CATALOG or action.get('hardware_reviewed') is not True:
            raise ValueError('动作未单独核验')
        points=action.get('points')
        if not isinstance(points,list) or not 2<=len(points)<=1000:
            raise ValueError('动作轨迹长度无效')
        checked=[]
        for point in points:
            t=point.get('t'); q=vector(point.get('q'))
            if type(t) not in {int,float} or not math.isfinite(t) or not 0<=t<=180:
                raise ValueError('动作时间无效')
            if any(not a<=x<=b for x,a,b in zip(q,lo,hi)):
                raise ValueError('动作超出已核验限位')
            if checked:
                dt=t-checked[-1]['t']
                if dt<=0 or any(abs(x-y)/dt>rate+1e-9 for x,y in zip(q,checked[-1]['q'])):
                    raise ValueError('动作时间或速度超限')
            elif t!=0:raise ValueError('动作必须从零时刻开始')
            checked.append(dict(t=float(t),q=q))
        if max(abs(a-b) for a,b in zip(checked[0]['q'],checked[-1]['q']))>1e-6:
            raise ValueError('循环首尾必须连续')
        result[name]=checked
    return dict(device_id=device_id,lower_rad=lo,upper_rad=hi,max_velocity_rad_s=float(rate),
                actions=result,**control)


def load_profile(device_id, path=PROFILE):
    try:
        if path.stat().st_size>1024*1024:raise ValueError('校准文件过大')
        return validate_profile(json.loads(path.read_text(encoding='utf-8')),device_id),''
    except FileNotFoundError:return None,'尚未完成实机动作校准'
    except (ValueError,KeyError,TypeError,OSError,AttributeError) as e:return None,str(e)


class HardwareShowcase:
    def __init__(self,hand,device_id,command_factory,profile_path=PROFILE):
        self.hand,self.command_factory=hand,command_factory
        self.profile,self.reason=load_profile(device_id,profile_path)
        self.active=False;self.owned=False;self.paused=False;self.publisher=None;self.disable_confirmed=False
        self.enable_attempted=False
        self.phase='idle';self.lease='';self.last_beat=0.;self.last_send=0.
        self.elapsed=0.;self.cycles=1;self.action='';self.error=None
        self.run_profile=None;self.probe=None;self.probe_result=None
        self.feedback_mode=None
        self.last_mode_check=None
        self.enabled_indices=list(range(20));self.probe_ready=False
        self.probe_reason='等待完整反馈与诊断';self.pending_report=None
        self.comm_stable_since=None;self.comm_counters=None;self.comm_healthy=False
        self.last_diag_host=None
        self.warnings=[]
        self.trial=None;self.trial_result=None
        self.latest_observation=None
        self.refresh_before_enable=None
        self.group_sync=None
        self.single_pause_started_at=None
        self.publish_timing=PublishTiming()

    def motion_profile(self,row,*,reviewed=None,**fields):
        mode=frame_mode(row)
        if reviewed and reviewed['control_mode']!=mode:
            raise ValueError('动作校准档案与当前 MIT / MIT_V2 模式不符')
        self.verify_live_mode(mode)
        if mode=='MitV2':
            from hardware_trial import LABELS
            joints=sorted(self.hand.joints(),key=lambda j:j.index)
            if [j.index for j in joints]!=list(range(20)) or [j.label for j in joints]!=LABELS:
                raise ValueError('SDK joint order does not match MIT_V2')
        # Trajectory generators carry legacy defaults, never control authority.
        for key in ('current_limit_A','torque_limit_Nm','kp','kd','control_policy'):
            fields.pop(key,None)
        fields.update(control_fields(reviewed) if reviewed else motion_settings(mode))
        fields['control_policy']=control_policy(fields)
        self.feedback_mode=mode
        return fields

    def verify_live_mode(self,mode):
        if not mode or canonical_motion_mode(read_hand_mode(self.hand))!=mode:
            raise ValueError('MIT / MIT_V2 模式已变化或读回失败，请重新核对连接')
        if mode=='MitV2':
            count=self.hand.online_joints_count().get()
            if type(count) is not int or count!=20:
                raise ValueError('MIT_V2 需要 20 个关节全部在线')

    def configure_control(self):
        # enable_attempted belongs to the whole connection. A rejected
        # subsequent start cannot turn a used session into read-only feedback.
        self.last_mode_check=None
        configure_control(self.hand,self.run_profile)

    def require_run_mode(self,row):
        if frame_mode(row)!=self.run_profile['control_mode']:
            raise ValueError('MIT / MIT_V2 反馈模式变化，停止动作')

    def status(self):
        profile_ready=bool(self.profile and self.feedback_mode==self.profile['control_mode'])
        profile=self.run_profile if self.owned else None
        if profile is None and self.feedback_mode:
            profile=motion_settings(self.feedback_mode)
        policy=control_policy(profile) if profile else settings()
        return dict(ready=profile_ready,active=None if self.owned and not self.active else self.active,
            stop_confirmed=self.disable_confirmed and not self.owned,enable_attempted=self.enable_attempted,paused=self.paused,
            phase=self.phase,reason=self.reason,action=self.action,elapsed_s=self.elapsed,
            actions=list(self.profile['actions']) if profile_ready else [],
            source=('supervised_low_torque_trial' if self.torque else 'supervised_low_current_trial') if self.trial else 'bounded_single_joint_check' if self.probe else 'calibrated_sdk_trajectory',feedback_source='real_joint_states',
            **(control_fields(profile) if profile else {}),
            probe_ready=self.probe_ready and not self.owned,probe_reason=self.probe_reason,
            probe_result=self.probe_result,probe_index=self.probe['index'] if self.probe else None,
            warnings=self.warnings,comm_stable=self.comm_healthy,
            trial_controls_version=3,gesture_library_version=5,warning_policy='official_sdk_severity',
            group_sync_version=1,controller_clock_id=__import__('group_timing').clock_id(),group_sync=__import__('group_hardware').status(self),
            commissioning_policy=policy,
            execution_version=EXECUTION_VERSION,command_timing=dict(self.publish_timing.snapshot(),
                missed_deadlines=getattr(getattr(self,'cadence',None),'missed',0)),
            speed_factor=self.run_profile.get('speed_factor',1.) if self.run_profile else None,
            trial_ready=self.probe_ready and not self.owned,trial_result=self.trial_result,
            trial_phase=self.trial['label'] if self.trial else None,
            text=self.run_profile.get('text','') if self.run_profile else '',
            token_index=self.trial.get('token_index',-1) if self.trial else -1,
            trial_amplitude=self.trial['amplitude'] if self.trial else None,
            action_source=self.run_profile.get('source') if self.run_profile else None,
            planned_duration_s=self.period*self.cycles if self.trial else None,
            cycle=min(self.cycles,int(self.elapsed/self.period)+1) if self.trial else None,
            cycles=self.cycles)

    def start_trial(self,command,row,diag,now):
        from hardware_trial import make_trial,LABELS
        if self.active or self.owned:raise ValueError('已有实机动作或停用状态待确认')
        if command.get('group_sync') is not None:
            from group_hardware import validate_spec
            validate_spec(command['group_sync'],command.get('action'))
        lease=command.get('lease')
        if command.get('workspace_clear') is not True or not isinstance(lease,str) or len(lease)!=32:
            raise ValueError('先确认底座固定且手指周围无人无物')
        if not self.check_probe_ready(row,diag,now):raise ValueError(self.probe_reason)
        if [j.label for j in sorted(self.hand.joints(),key=lambda j:j.index)]!=LABELS:
            raise ValueError('设备SDK关节标签与候选姿态不符')
        q=self.raw_position(row,now)
        plan=make_trial(q,command.get('action'),command.get('amplitude'),command.get('cycles'),speed=command.get('speed',1.),clock_at=command.get('clock_at'),text=command.get('text','WUJI TECH'))
        plan=self.motion_profile(row,**plan)
        self.group_sync=None
        self.probe=None;self.trial_result=None
        self.run_profile=plan;self.points=plan['points'];self.enabled_indices=list(range(20))
        if command.get('group_sync') is not None:
            self.group_sync=dict(token=command['group_sync']['token'],start_s=None,deadline=now+12.,control_epoch=0,applied_epoch=0,pending_control=None)
        self.action=plan['action'];self.speed=1.;self.cycles=plan['cycles'];self.lease=lease
        self.trial=dict(label=plan['label'],action=plan['action'],amplitude=plan['amplitude'],
            baseline=q[:],last=q[:],peak=[0.]*20,trace=[],commands_sent=0,
            started_unix=time.time(),started=now,deadline=now+plan['points'][-1]['t']*self.cycles*1.5+30,
            settled_since=None,pose_checks=[],checked_holds=set(),fault=None,peak_samples=[None]*20,
            tracking_max_error_deg=0.,tracking_samples=0)
        self.trial[self.peak_key]=[0.]*20
        self.begin(q,now)

    @property
    def torque(self):
        return bool(self.run_profile and self.run_profile.get('control_mode')=='MitV2')

    @property
    def peak_key(self):
        return 'peak_torque' if self.torque else 'peak_current'

    @property
    def effort_key(self):
        return 'effort_Nm' if self.torque else 'effort_A'

    def observe_diagnostics(self,diag,now):
        """Display-only communication statistics; never a Warning motion gate."""
        self.warnings=[dict(nid=j['nid'],code=j['error'],name=j.get('error_name'),
            severity=j.get('severity'),description=j.get('error_description')) for j in diag['joints'] if j['error']]
        c=diag.get('comm',{})
        if self.last_diag_host is not None and now-self.last_diag_host>.1:
            self.comm_stable_since=None;self.comm_counters=None
        self.last_diag_host=now
        keys=('e2e_lost','e2e_reordered','e2e_duplicates','rpc_timeouts','comm_get_failures','sdk_dropped')
        values=[c.get(k) for k in keys]+[j.get('bus_timeouts') for j in sorted(diag['joints'],key=lambda j:j['nid'])]
        valid=(0<=now-diag['host_s']<=.1 and len(diag['joints'])==20 and
            {j['nid'] for j in diag['joints']}==set(NIDS) and
            type(c.get('age_ms')) is int and 0<=c['age_ms']<=1500 and
            c.get('e2e_window_loss_x100')==0 and c.get('e2e_received',0)>0 and
            all(j.get('response_pct')==100 for j in diag['joints']) and
            all(type(v) is int and 0<=v<65535 for v in values))
        if not valid:
            self.comm_stable_since=None;self.comm_counters=None;self.comm_healthy=False;return
        counters=tuple(values)
        if counters!=self.comm_counters:
            self.comm_counters=counters;self.comm_stable_since=now
        self.comm_healthy=self.comm_stable_since is not None and now-self.comm_stable_since>=3.

    def check_probe_ready(self,row,diag,now):
        """Read-only preflight; never fabricates a reviewed trajectory profile."""
        if not self.owned:self.feedback_mode=None
        try:
            q=self.raw_position(row,now);self.diagnostic(diag,now,allow_bus_warning=True)
            self.feedback_mode=frame_mode(row)
            if any(j.get('state_name')!='Ready' or j.get('state')!=1 for j in diag['joints']):
                raise ValueError('首次试动要求20关节均为Ready；请先停止其他控制程序')
            outside=[(i,x,a,b) for i,(x,a,b) in enumerate(zip(q,LOWER_RAD,UPPER_RAD)) if not a<=x<=b]
            if outside:
                i,x,a,b=outside[0];name=('拇指','食指','中指','无名指','小指')[i//4]
                raise ValueError(f'软件按文档行程检查：{name} S{i%4+1}反馈{math.degrees(x):.2f}°，范围{math.degrees(a):g}～{math.degrees(b):g}°；需核对姿态/零点（不是设备停机故障）')
            self.probe_ready=True;self.probe_reason='反馈就绪，可按初调参数播放；Info 和 Warning 仅记录'
        except (ValueError,KeyError,TypeError) as error:
            self.probe_ready=False;self.probe_reason=str(error)
        return self.probe_ready

    def raw_position(self,row,now):
        if row is None or not 0<=now-row['host_s']<=.1:raise ValueError('实机反馈过期，停止动作')
        if getattr(self,'_sample',None) is not row or self._sample_now!=now:
            self._sample=row
            self._sample_now=now
            self._sample_clock=time.monotonic()
        mode=frame_mode(row)
        if self.owned:
            self.require_run_mode(row)
            # A frame's mode comes from the session. Cross-check the device at
            # bounded intervals, never issue blocking mode RPCs for every frame.
            if self.last_mode_check is None or now-self.last_mode_check>=.1:
                self.verify_live_mode(mode)
                self.last_mode_check=now
        entries={j['nid']:j for j in row['joints']}
        if set(entries)!=set(NIDS) or len(row['joints'])!=20:raise ValueError('20关节反馈不完整')
        key,other=('effort_Nm','effort_A') if mode=='MitV2' else ('effort_A','effort_Nm')
        if any(j.get(other) is not None or j.get('effort_raw') is not None for j in row['joints']):
            raise ValueError('关节反馈单位冲突')
        efforts=vector([entries[n].get(key) for n in NIDS])
        if self.owned and self.torque and any(abs(x)>self.run_profile['torque_limit_Nm']+1e-6 for x in efforts):
            raise ValueError('实测力矩超出本次试运行上限，停止动作')
        vector([entries[n].get('velocity_rad_s') for n in NIDS])
        return vector([entries[n]['position_rad'] for n in NIDS])

    def start_probe(self,command,row,diag,now):
        if self.active or self.owned:raise ValueError('已有实机动作或停用状态待确认')
        index=command.get('index');direction=command.get('direction');lease=command.get('lease')
        if (type(index) is not int or not 0<=index<20 or type(direction) is not int or direction not in {-1,1}
            or command.get('workspace_clear') is not True or not isinstance(lease,str) or len(lease)!=32):
            raise ValueError('请选择关节、方向，并确认手指周围没有人或物体')
        if not self.check_probe_ready(row,diag,now):raise ValueError(self.probe_reason)
        q=self.raw_position(row,now);goal=q[:];goal[index]+=direction*math.radians(3)
        if not LOWER_RAD[index]<=goal[index]<=UPPER_RAD[index]:
            raise ValueError('试动目标超出官方文档关节行程，请换方向')
        self.run_profile=self.motion_profile(row,lower_rad=LOWER_RAD[:],upper_rad=UPPER_RAD[:],
            max_velocity_rad_s=PROBE_SPEED_RAD_S)
        self.group_sync=None
        self.trial=None
        self.probe=dict(index=index,direction=direction,initial=q[:],peak=[0.]*20,last=q[:],
            directed_peak=0.,commands_sent=0,started_unix=time.time(),deadline=now+15.,settled_since=None,trace=[])
        self.probe_result=None;self.enabled_indices=[index]
        self.action='single_joint_check';self.speed=1.;self.cycles=1;self.lease=lease
        self.points=[dict(t=0.,q=q),dict(t=1.2,q=goal),dict(t=1.6,q=goal),dict(t=2.8,q=q),dict(t=3.4,q=q)]
        self.begin(q,now)

    def position(self,row,now):
        q=self.raw_position(row,now)
        entries={j['nid']:j for j in row['joints']}
        if not (self.probe or self.trial or self.torque) and any(
                abs(entries[n]['effort_A'])>self.run_profile['current_limit_A']+.05 for n in NIDS):
            raise ValueError('反馈电流超过展示上限')
        if any(not a<=x<=b for x,a,b in zip(q,self.run_profile['lower_rad'],self.run_profile['upper_rad'])):
            raise ValueError('实际姿态超出官方文档行程' if self.probe or self.trial else '实际姿态超出已核验范围')
        return q

    def diagnostic(self,diag,now,require_enabled=False,allow_bus_warning=False):
        if diag is None or not 0<=now-diag['host_s']<=.1 or len(diag['joints'])!=20:
            raise ValueError('实机诊断未就绪或过期')
        if {j['nid'] for j in diag['joints']}!=set(NIDS):raise ValueError('关节诊断不完整')
        self._diagnostic_s=diag['host_s']
        for joint in diag['joints']:
            if joint['error']:
                category=classify_device_error(joint['error'],joint.get('severity'),joint.get('error_name'))
                if category not in ('warning', 'info'):
                    raise ValueError(f"节点{joint['nid']}：{joint.get('error_name') or '未知设备错误'} "
                        f"(0x{joint['error']:04X}, {joint.get('severity') or '未分类'})；按官方控制流程请求停用")
            if joint.get('position_limit_active'):raise ValueError('设备报告关节限位')
            index=NID_INDEX[joint['nid']]
            if require_enabled and index in self.enabled_indices and joint['state']!=2:raise ValueError('关节未处于已启用状态')
            if require_enabled and self.probe and index not in self.enabled_indices and joint.get('state_name')!='Ready':
                raise ValueError('非选定关节状态发生变化')

    def start(self,command,row,diag,now):
        if self.profile is None:raise ValueError(self.reason)
        if self.active or self.owned:raise ValueError('已有实机动作正在执行')
        action=command.get('action');speed=command.get('speed');cycles=command.get('cycles')
        lease=command.get('lease')
        if action not in self.profile['actions'] or type(speed) not in {int,float} or speed not in {.25,.5,1.}:
            raise ValueError('选择已校准动作与速度')
        if type(cycles) is not int or cycles not in {0,1,3,10} or not isinstance(lease,str) or len(lease)!=32:
            raise ValueError('循环或控制会话无效')
        if self.profile['control_mode']=='MitV2' and not self.check_probe_ready(row,diag,now):
            raise ValueError(self.probe_reason)
        self.run_profile=self.motion_profile(row,reviewed=self.profile,**self.profile)
        self.group_sync=None
        self.probe=None;self.trial=None;self.enabled_indices=list(range(20))
        q=self.position(row,now);self.diagnostic(diag,now)
        self.action,self.speed,self.cycles,self.lease=action,speed,cycles,lease
        self.points=self.profile['actions'][action]
        self.begin(q,now)

    def index_path(self):
        self.period=self.points[-1]['t']
        self.point_times=[p['t'] for p in self.points]
        official=self.action in OPPOSITION_ACTIONS
        self.holds=[(i,b) for i,(a,b) in enumerate(zip(self.points,self.points[1:]))
                    if a['q']==b['q'] and (not official or b.get('verify_hold'))]
        self.hold_ends=[b['t'] for _,b in self.holds]

    def rebase_commissioning(self,q,now):
        """Rebuild from the post-RPC feedback; no stale-pose jump or drift gate."""
        if self.trial:
            if q!=self.trial['baseline']:
                from hardware_trial import make_trial
                plan=make_trial(q,self.action,self.trial['amplitude'],self.cycles,
                    speed=self.run_profile['speed_factor'],clock_at=self.run_profile.get('clock_at'),text=self.run_profile.get('text','WUJI TECH'))
                plan.pop('current_limit_A',None)
                plan.update(control_fields(self.run_profile),control_policy=self.run_profile['control_policy'])
                self.run_profile=plan
                self.points=self.run_profile['points']
            self.trial.update(baseline=q[:],last=q[:],started=now,
                deadline=now+self.points[-1]['t']*self.cycles*1.5+30)
        elif self.probe:
            old=self.probe['initial']
            points=[dict(p,q=[x+a-b for x,a,b in zip(p['q'],q,old)]) for p in self.points]
            if any(not a<=x<=b for p in points for x,a,b in zip(p['q'],LOWER_RAD,UPPER_RAD)):
                raise ValueError('更新后的试动目标超出官方文档关节行程')
            self.points=points;self.probe.update(initial=q[:],last=q[:],deadline=now+15.)
        self.index_path()

    def begin(self,q,now):
        self.latest_observation=None
        self.last_trial_row=None
        self.publish_timing=PublishTiming()
        self.index_path()
        self.target=q[:];self.elapsed=0.;self.last_beat=now;self.last_tick=now;self.last_send=now
        self.pre_enable_seed=q[:]
        self.phase='enabling';self.paused=False;self.single_pause_started_at=None;self.enable_deadline=now+5.;self.reason='正在启用低速展示'
        self.approach_deadline=now+30.
        self.owned=True;self.disable_confirmed=False
        try:
            self.configure_control()
            if self.refresh_before_enable is not None:
                row,diag,fresh_now=self.refresh_before_enable()
                self.capture_observation(row,diag,fresh_now)
                actual=self.position(row,fresh_now)
                self.diagnostic(diag,fresh_now,allow_bus_warning=bool(self.probe or self.trial))
                if self.probe or self.trial:
                    if not self.check_probe_ready(row,diag,fresh_now):
                        raise ValueError(self.probe_reason)
                    self.rebase_commissioning(actual,fresh_now)
                    # Planning a long routine may outlive the sample used to
                    # construct it. Validate one fresh hold, never relax TTLs
                    # or chase a moving hand with repeated re-planning.
                    if self.trial and time.monotonic()-self._sample_clock>=.025:
                        row,diag,fresh_now=self.refresh_before_enable()
                        self.capture_observation(row,diag,fresh_now)
                        if not self.check_probe_ready(row,diag,fresh_now):
                            raise ValueError(self.probe_reason)
                        latest=self.position(row,fresh_now)
                        if max(abs(a-b) for a,b in zip(latest,actual))>.01:
                            raise ValueError('规划期间姿态发生变化，未启用电机')
                        actual=latest
                elif self.torque and not self.check_probe_ready(row,diag,fresh_now):
                    raise ValueError(self.probe_reason)
                elif max(abs(a-b) for a,b in zip(actual,q))>.01:
                    raise ValueError('参数读回期间姿态发生变化，未启用电机；请重新检查起始姿态')
                self.target=actual[:];q=actual
                now=fresh_now
            self.enable_verified(q,now)
        except Exception as error:
            if self.trial:self.trial['fault']=deepcopy(self.latest_observation)
            self.stop('启动失败：'+str(error)+'；已请求停用')
            raise

    def check_write_time(self):
        # The caller's logical clock is sampled before blocking SDK calls.
        # Charge elapsed RPC time against all three independent deadlines.
        now=self._sample_now+(time.monotonic()-self._sample_clock)
        if not 0<=now-self.last_beat<=.8:
            raise ValueError('网页控制连接中断 / Browser lease expired')
        if not 0<=now-self._sample['host_s']<=.1 or not 0<=now-self._diagnostic_s<=.1:
            raise ValueError('反馈或诊断已过期，停止动作 / Feedback or diagnostics expired')
        return now

    def enable_verified(self,q,now,*,source_check=None):
        """Seed only the measured hold pose, then enable on every explicit start.

        Firmware 3.3 disables joints on disconnect. Never reuse an earlier
        enable. Both tick paths wait for Enabled before moving off this pose.
        """
        self.verify_live_mode(self.run_profile['control_mode'])
        self.check_write_time()
        self.last_mode_check=now
        self.phase='enabling';self.paused=False;self.single_pause_started_at=None
        self.enable_deadline=now+5.;self.approach_deadline=now+30.
        self.last_tick=now;self.last_send=now;self.target=q[:]
        self.cadence=CommandCadence(now)
        # From the first attempted publisher open onward, cleanup needs an
        # explicit disable receipt even if transport raises before returning.
        self.enable_attempted=True
        self.publisher=self.hand.joint_command().publish()
        self.publish(q)
        self.verify_live_mode(self.run_profile['control_mode'])
        if source_check is not None:source_check(self.check_write_time())
        self.check_write_time()
        if self.probe:result=self.hand.enable(joints=[int(i in self.enabled_indices) for i in range(20)])
        else:result=self.hand.enable()
        if result is False:raise RuntimeError('关节启用失败 / Joint enable failed')
        self.check_write_time()
        self.active=True;self.reason='正在启用低速展示'

    def publish(self,q):
        # 【SDK命令字段】position=目标关节角(rad)，velocity=目标速度(rad/s)。
        # 当前velocity=0使Kd项提供阻尼；不是把实际关节速度强制设为0。
        # 零前馈。MIT_V2 按 N·m 计算闭环力矩，旧 MIT 按 A 计算电流。
        commands=[self.command_factory(position=x,velocity=0.,effort=0.) for x in q]
        self.check_write_time()
        send_start=time.perf_counter()
        if self.publisher.send(commands) is False:raise RuntimeError('指令发布失败')
        self.publish_timing.add(send_start,time.perf_counter())
        if self.probe:self.probe['commands_sent']+=1
        if self.trial:self.trial['commands_sent']+=1

    def command(self,c,row,diag,now):
        name=c['name']
        if name in ('hardware_start','hardware_probe','hardware_trial') and 'expected_control_mode' in c:
            if not row or canonical_motion_mode(c['expected_control_mode'])!=frame_mode(row):
                raise ValueError('MIT / MIT_V2 模式在等待启动时已改变')
        if name=='hardware_start':return self.start(c,row,diag,now)
        if name=='hardware_probe':return self.start_probe(c,row,diag,now)
        if name=='hardware_trial':return self.start_trial(c,row,diag,now)
        if name=='hardware_stop':return self.stop('用户停止实机展示',force_disable=True)
        if name=='hardware_keepalive':
            if self.active and c.get('lease')==self.lease:
                if not 0<=now-self.last_beat<=.8:
                    self.stop('网页控制连接中断 / Browser lease expired')
                    return
                self.last_beat=now
            return
        if not self.active or c.get('lease')!=self.lease:raise ValueError('实机控制会话已过期')
        if name=='hardware_group_commit':return __import__('group_hardware').commit(self,c,now)
        if name in ('hardware_group_pause','hardware_group_resume'):return __import__('group_hardware').control(self,c,now)
        if self.group_sync:raise ValueError('编组期间请使用整组停止 / Use group stop during synchronized playback')
        if self.probe or self.phase not in ('enabling','approach','playing'):
            raise ValueError('当前动作阶段不能暂停或继续 / Playback cannot pause or resume in this phase')
        if name=='hardware_pause':
            if self.paused:return
            self.target=self.position(row,now);self.single_pause_started_at=now
            self.paused=True;self.reason='已暂停，保持当前位置'
        elif name=='hardware_resume':
            if not self.paused:return
            duration=max(0.,now-self.single_pause_started_at)
            if self.trial:self.trial['deadline']+=duration
            if self.phase in ('enabling','approach'):self.approach_deadline+=duration
            self.last_tick=now;self.single_pause_started_at=None
            self.paused=False;self.reason='继续实机展示'
        else:raise ValueError('未知实机操作')

    def capture_observation(self,row,diag,now):
        # Preserve the actual frame BEFORE any guard can terminate this trial.
        # This includes diagnostic faults and over-current, formerly absent from traces.
        if self.trial:
            # Agent creates new row/diagnostic dictionaries per frame and never
            # mutates them. Copy only when retaining a fault/final report; a
            # deepcopy of all 20 joints on every control poll wastes 1 kHz time.
            self.latest_observation=dict(host_s=now,feedback=row,diagnostics=diag,
                target_rad=self.target[:],phase=self.phase,action_phase=self.trial['label'],
                elapsed_s=self.elapsed)

    def tick(self,row,diag,now):
        if not self.active:return
        self.capture_observation(row,diag,now)
        try:
            if now-self.last_beat>.8:raise ValueError('网页控制连接中断')
            if self.probe and now>self.probe['deadline']:raise ValueError('单关节试动达到15秒上限')
            if self.trial and not self.paused and now>self.trial['deadline']:raise ValueError('整套试运行达到时间上限')
            q=self.position(row,now);self.diagnostic(diag,now)
            self.check_write_time()
            if self.trial and row is not self.last_trial_row:
                self.observe_trial(row,q,now)
                self.last_trial_row=row
            if self.probe:
                self.probe['last']=q[:]
                self.probe['peak']=[max(p,abs(x-y)) for p,x,y in zip(self.probe['peak'],q,self.probe['initial'])]
                i=self.probe['index']
                joint=next(j for j in row['joints'] if j['nid']==NIDS[i])
                self.probe['peak_effort']=max(self.probe.get('peak_effort',0.),abs(joint[self.effort_key]))
                self.probe['directed_peak']=max(self.probe['directed_peak'],self.probe['direction']*(q[i]-self.probe['initial'][i]))
                trace=self.probe['trace']
                if not trace or self.elapsed-trace[-1]['t']>=.05:
                    trace.append(dict(t=self.elapsed,q=q[i],target=self.target[i],**{self.effort_key:joint[self.effort_key]}))
            if self.phase=='enabling':
                if all(j['state']==2 for j in diag['joints'] if NID_INDEX[j['nid']] in self.enabled_indices):
                    self.phase='approach';self.last_tick=now
                elif now>self.enable_deadline:raise ValueError('关节启用超时')
                else:return
            self.diagnostic(diag,now,require_enabled=True)
            if __import__('group_hardware').wait(self,now):return
            __import__('group_hardware').apply_control(self,q,now)
            if not (self.probe or self.trial) and max(abs(a-b) for a,b in zip(q,self.target))>.20:
                raise ValueError('实际姿态与指令偏差过大')
            if not self.cadence.due(now):return
            dt=min(.03,max(0.,now-self.last_tick));self.last_tick=now;self.last_send=now
            if self.paused:desired=self.target
            elif self.phase=='approach':
                if now>self.approach_deadline:raise ValueError('起始姿态过渡超时')
                desired=self.points[0]['q']
                if max(abs(a-b) for a,b in zip(q,desired))<.03:self.phase='playing'
            else:
                if self.group_sync and self.group_sync.get('start_s') is not None:
                    self.elapsed=max(0.,now-self.group_sync['start_s'])
                else:self.elapsed+=dt*self.speed
                if self.cycles and self.elapsed>=self.period*self.cycles:
                    if not self.probe and not self.trial:
                        self.stop('循环完成，已请求停用电机',completed=True);return
                    self.phase='returning'
                    if self.probe:
                        record=self.probe;i=record['index']
                        joint=next(j for j in row['joints'] if j['nid']==NIDS[i])
                        settled=abs(q[i]-record['initial'][i])<=math.radians(1) and abs(joint['velocity_rad_s'])<.03
                    else:
                        record=self.trial
                        settled=max(abs(x-y) for x,y in zip(q,record['baseline']))<=math.radians(2) and max(abs(j['velocity_rad_s']) for j in row['joints'])<.05
                    if not settled:record['settled_since']=None
                    elif record['settled_since'] is None:record['settled_since']=now
                    elif now-record['settled_since']>=.2:
                        self.stop('实测返回完成，已请求停用电机',completed=True);return
                    if self.elapsed>=self.period*self.cycles+2.:
                        self.stop('实际返回未在2秒内达到要求，已请求停用');return
                    t=self.period
                else:t=self.elapsed%self.period
                index=min(len(self.points)-2,max(0,bisect_right(self.point_times,t)-1))
                a,b=self.points[index:index+2]
                desired=segment_position(a,b,t)
                if self.trial:self.trial.update(label=b['label'],token_index=b.get('token_index',-1))
            step=self.run_profile['max_velocity_rad_s']*dt
            self.target=[x+max(-step,min(step,y-x)) for x,y in zip(self.target,desired)]
            self.publish(self.target)
        except Exception as error:
            if self.trial:self.trial['fault']=deepcopy(self.latest_observation)
            self.stop(str(error))

    def observe_trial(self,row,q,now):
        p=self.trial;p['last']=q[:]
        entries={j['nid']:j for j in row['joints']}
        efforts=[entries[n][self.effort_key] for n in NIDS]
        magnitudes=[abs(x) for x in efforts]
        if self.phase=='playing' and not self.paused:
            p['tracking_samples']+=1
            p['tracking_max_error_deg']=max(p['tracking_max_error_deg'],
                math.degrees(max(abs(a-b) for a,b in zip(q,self.target))))
        for i,(x,start) in enumerate(zip(q,p['baseline'])):
            if abs(x-start)>p['peak'][i]:
                p['peak_samples'][i]=dict(nid=NIDS[i],t=now-p['started'],q=x,target=self.target[i],
                    **{self.effort_key:efforts[i]},seq=row.get('seq'),device_timestamp_us=row.get('device_timestamp_us'))
        p['peak']=[max(a,abs(x-y)) for a,x,y in zip(p['peak'],q,p['baseline'])]
        p[self.peak_key]=[max(a,b) for a,b in zip(p[self.peak_key],magnitudes)]
        trace=p['trace']
        if not self.paused and (not trace or now-p['started']-trace[-1]['t']>=.1):
            trace.append(dict(t=now-p['started'],q=q[:],target=self.target[:],
                **{'torque_Nm' if self.torque else 'current_A':magnitudes,self.effort_key:efforts},
                seq=row.get('seq'),device_timestamp_us=row.get('device_timestamp_us'),
                feedback_age_ms=(now-row['host_s'])*1000,phase=self.phase,label=p['label']))
        if self.paused:return
        # One check near the end of every held pose, not a claim of contact.
        cycle=min(self.cycles-1,int(self.elapsed/self.period))
        t=self.elapsed-cycle*self.period
        k=bisect_left(self.hold_ends,t)
        if k<len(self.holds):
            i,b=self.holds[k]
            key=(cycle,i)
            hold_start=self.points[i]['t']
            check_start=b['t']-min(.1,(b['t']-hold_start)/2)
            if check_start<=t<=b['t'] and key not in p['checked_holds']:
                error=math.degrees(max(abs(x-y) for x,y in zip(q,b['q'])))
                p['pose_checks'].append(dict(cycle=cycle+1,label=b['label'],max_error_deg=error,within_3deg=error<=3.))
                p['checked_holds'].add(key)

    def stop(self,reason,completed=False,force_disable=False):
        was_active=self.active or self.owned
        stopped_phase=self.phase
        if self.trial and was_active:
            self.trial['stop_observation']=deepcopy(self.latest_observation)
        self.active=False;self.paused=False;self.single_pause_started_at=None;self.phase='stopped';self.reason=reason
        if self.owned or force_disable:
            self.owned=True;self.disable_confirmed=False
            try:
                if self.hand.disable() is False:raise RuntimeError('设备拒绝停用')
            except Exception as error:
                self.reason += '；停用未确认：'+str(error)
                self.phase='stop_unconfirmed'
                # Keep ownership so final cleanup retries instead of reporting success.
            else:self.owned=False;self.disable_confirmed=True
        if self.publisher:
            try:self.publisher.close()
            except Exception as error:self.reason+='；指令通道关闭失败：'+str(error)
            finally:self.publisher=None
        if self.probe and was_active:
            p=self.probe;i=p['index'];peak=math.degrees(p['peak'][i])
            returned=math.degrees(abs(p['last'][i]-p['initial'][i]))
            directed=math.degrees(p['directed_peak'])
            other=math.degrees(max(x for j,x in enumerate(p['peak']) if j!=i))
            self.probe_result=dict(control_mode=self.run_profile['control_mode'],effort_unit=self.run_profile['effort_unit'],
                **{'peak_torque_Nm' if self.torque else 'peak_current_A':p.get('peak_effort')},
                index=i,nid=NIDS[i],command_delta_deg=p['direction']*3,
                peak_actual_delta_deg=peak,directed_peak_deg=directed,other_joints_peak_deg=other,
                return_error_deg=returned,commands_sent=p['commands_sent'],
                completed=completed,stop_confirmed=not self.owned,
                feedback_motion_observed=peak>=1.5,returned_to_start=returned<=1.,
                accepted=bool(completed and not self.owned and directed>=1.5 and returned<=1. and other<=3.),
                full_action_calibrated=False,reason=self.reason,started_unix=p['started_unix'])
            self.pending_report=dict(self.probe_result)
            self.pending_report['trace']=p['trace']
            self.pending_report['control']=dict(control_fields(self.run_profile),max_velocity_rad_s=PROBE_SPEED_RAD_S)
            self.pending_report['control_policy']=self.run_profile['control_policy']
            self.pending_report['acceptance_basis']='project_motion_measurement_not_factory_certification'
        if self.trial and was_active:
            p=self.trial
            error=math.degrees(max(abs(x-y) for x,y in zip(p['last'],p['baseline'])))
            expected_checks=len(self.holds)*self.cycles
            poses_ok=len(p['pose_checks'])==expected_checks and all(c['within_3deg'] for c in p['pose_checks'])
            tracking_ok=self.action not in OPPOSITION_ACTIONS or (p['tracking_samples']>0 and p['tracking_max_error_deg']<=3.)
            self.trial_result=dict(kind='low_torque_showcase_trial' if self.torque else 'low_current_showcase_trial',
                control_mode=self.run_profile['control_mode'],effort_unit=self.run_profile['effort_unit'],action=p['action'],amplitude=p['amplitude'],
                requested_cycles=self.cycles,speed_factor=self.run_profile.get('speed_factor',1.),finished_cycles=min(self.cycles,int(self.elapsed/self.period)),
                schema=3,execution_version=EXECUTION_VERSION,peak_actual_delta_deg=math.degrees(max(p['peak'])),
                displacement_at_stop_deg=error,return_error_deg=error if completed or stopped_phase=='returning' else None,
                return_evaluated=bool(completed or stopped_phase=='returning'),stopped_phase=stopped_phase,stopped_action_phase=p['label'],
                **{'peak_torque_Nm' if self.torque else 'peak_current_A':max(p[self.peak_key])},commands_sent=p['commands_sent'],
                completed=completed,stop_confirmed=not self.owned,pose_checks=p['pose_checks'],
                accepted=bool(completed and not self.owned and error<=2. and poses_ok and tracking_ok),
                action_source=self.run_profile.get('source'),source_url=self.run_profile.get('source_url'),
                source_commit=self.run_profile.get('source_commit'),source_sha256=self.run_profile.get('source_sha256'),
                planned_duration_s=self.period*self.cycles,tracking_max_error_deg=p['tracking_max_error_deg'],
                tracking_samples=p['tracking_samples'],
                physical_contact_verified=False,full_action_calibrated=False,
                control_policy=self.run_profile['control_policy'],acceptance_basis='project_motion_measurement_not_factory_certification',
                reason=self.reason,started_unix=p['started_unix'])
            self.pending_report=dict(self.trial_result,trace=p['trace'],
                clock_at=self.run_profile.get('clock_at'),
                initial_q=p['baseline'],fault=p['fault'],stop_observation=p.get('stop_observation'),
                peak_samples=p['peak_samples'],
                control=dict(control_fields(self.run_profile),max_velocity_rad_s=self.run_profile['max_velocity_rad_s']))
        if was_active and self.pending_report is not None:
            timing=self.publish_timing.report()
            timing['missed_deadlines']=getattr(getattr(self,'cadence',None),'missed',0)
            self.pending_report['command_timing']=timing
