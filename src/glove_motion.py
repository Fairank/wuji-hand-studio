"""Hand 2 live retarget adapters. Run beside feedback on the Linux controller.

Reuses existing identity, feedback, official fault and publisher handling.
No browser pose injection, recording replay, automatic resume or gain preset.
"""
import re
from hardware_showcase import HardwareShowcase,vector
from official_policy import LOWER_RAD,UPPER_RAD
from motion_parameters import COMMAND_SPEED_RAD_S,PATH_SPEED_RAD_S,MIN_TRANSITION_S


def _check_lease(start,now):
    if type(start) not in (int,float) or not 0<=now-start<=.8:
        raise ValueError('网页控制连接中断 / Browser lease expired')


class LiveMotion(HardwareShowcase):
    """Shared enable, transition, cadence and stop policy for native inputs."""
    def __init__(self,*args,source,**kwargs):
        super().__init__(*args,**kwargs)
        self.source=source;self.raw_target=None
        self._used_leases=set()

    def target_from_source(self,now):
        q=vector(self.source.target(now))
        if any(not lo<=x<=hi for x,lo,hi in zip(q,LOWER_RAD,UPPER_RAD)):
            raise ValueError('映射目标超出官方关节行程 / Retarget output outside documented limits')
        return q

    def start_follow(self,c,row,diag,now,*,action,reason):
        if self.active or self.owned:raise ValueError('已有动作或停用状态待确认')
        lease=c.get('lease')
        if (c.get('workspace_clear') is not True or not isinstance(lease,str)
                or not re.fullmatch('[0-9a-f]{32}',lease) or lease in self._used_leases):
            raise ValueError('需要明确开始与有效会话')
        issued=c.get('issued_at',now)
        _check_lease(issued,now)
        if not self.check_probe_ready(row,diag,now):raise ValueError(self.probe_reason)
        from capture import canonical_motion_mode
        if 'expected_control_mode' in c and c['expected_control_mode']!=canonical_motion_mode(row.get('control_mode')):
            raise ValueError('灵巧手控制模式已改变，请重新确认 / Hand control mode changed before follow')
        from hardware_trial import LABELS
        joints=sorted(self.hand.joints(),key=lambda j:j.index)
        if [j.index for j in joints]!=list(range(20)) or [j.label for j in joints]!=LABELS:
            raise ValueError('SDK joint order does not match retarget firmware order')
        q=self.raw_position(row,now);self.target_from_source(now)
        self.run_profile=self.motion_profile(row,lower_rad=LOWER_RAD,upper_rad=UPPER_RAD,
            max_velocity_rad_s=min(COMMAND_SPEED_RAD_S,PATH_SPEED_RAD_S))
        self._used_leases.add(lease)
        self.action=action;self.lease=lease;self.elapsed=0.;self.last_beat=issued
        self.raw_target=None;self.group_sync=None
        self.probe=self.trial=None;self.enabled_indices=list(range(20));self.owned=True;self.disable_confirmed=False
        from motion_timing import PublishTiming
        self.publish_timing=PublishTiming()
        try:
            self.configure_control()
            if self.refresh_before_enable:
                row,diag,now=self.refresh_before_enable()
                _check_lease(self.last_beat,now)
                if not self.check_probe_ready(row,diag,now):raise ValueError(self.probe_reason)
                q=self.raw_position(row,now)
            self.target_from_source(now)
            self.follow_origin=q[:]
            self.enable_verified(q,now,source_check=self.target_from_source)
            self.reason=reason
        except Exception as e:
            self.stop('启动失败：'+str(e));raise

    def tick_follow(self,row,diag,now):
        if not self.active:return
        try:
            _check_lease(self.last_beat,now)
            q=self.raw_position(row,now);self.diagnostic(diag,now)
            if any(not a<=x<=b for x,a,b in zip(q,LOWER_RAD,UPPER_RAD)):
                raise ValueError('实际姿态超出官方文档行程')
            desired=self.target_from_source(self.check_write_time());self.raw_target=desired
            if self.phase=='enabling':
                if all(j['state']==2 for j in diag['joints']):
                    self.phase='following';self.last_tick=now;self.follow_started_at=now
                elif now>self.enable_deadline:raise ValueError('关节启用超时')
                else:return
            self.diagnostic(diag,now,require_enabled=True)
            if not self.cadence.due(now):return
            dt=min(.03,max(0.,now-self.last_tick));self.last_tick=now;self.elapsed+=dt
            step=self.run_profile['max_velocity_rad_s']*dt
            # Follow the official SDK example's gradual transition from the
            # measured starting pose, while continuing to rate-limit publishes.
            alpha=min(1.,(now-self.follow_started_at)/max(1.,MIN_TRANSITION_S))
            if alpha<1.:
                desired=[a+alpha*(b-a) for a,b in zip(self.follow_origin,desired)]
            self.target=[x+max(-step,min(step,y-x)) for x,y in zip(self.target,desired)]
            self.publish(self.target)
        except Exception as e:self.stop(str(e))

    def follow_status(self,source,description):
        s=super().status()
        s.update(source=source,action_source=description,
                 teleop_version=1,raw_target_rad=self.raw_target,applied_target_rad=getattr(self,'target',None),
                 max_velocity_rad_s=min(COMMAND_SPEED_RAD_S,PATH_SPEED_RAD_S))
        return s


class GloveMotion(LiveMotion):
    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs)
        self.reason='手套遥操作 · 等待明确开始'

    def start(self,c,row,diag,now):
        self.start_follow(c,row,diag,now,action='glove_teleoperation',reason='手套跟随 · 当前控制端参数')

    def command(self,c,row,diag,now):
        if c.get('name')=='hardware_keepalive' and self.active and c.get('lease')==self.lease:
            # A delayed heartbeat cannot extend an already expired run.
            try:_check_lease(self.last_beat,now)
            except ValueError as error:
                self.stop(str(error));return
        return super().command(c,row,diag,now)

    tick=LiveMotion.tick_follow

    def status(self):
        return self.follow_status('official_sdk_live_retarget','Wuji Glove → RetargetSession → Hand 2')
