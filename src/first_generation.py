"""First-generation adapter based on official subscribe/publish/grasp examples.

The first generation has different messages and a LowPass controller. It must
never be passed to the Hand 2 diagnostic/MIT-parameter code. Only open/curl
motions are enabled here; other shapes remain preview-only candidates.
"""
import collections,math,queue,time
from device_profiles import controller_profile,require_identity
from motion_parameters import CURRENT_LIMIT_A

SOURCE='https://github.com/wuji-technology/wuji-sdk/blob/b0e48652dd94f4bc33df61cdc23a6d5dc598f93d/examples/python/wuji_hand/2.grasp_loop.py'
PUB_HZ=200;CUTOFF_HZ=5.
FOLLOW_FEEDBACK_S=.100
FOLLOW_LEASE_S=.800


class _FollowFeedback:
    """Only a drained, advancing Hand 1 sample may renew a follow.

    Device stamps, when present, establish order, not host time. A headerless
    hand may legitimately report the same positions while stationary.
    """
    def __init__(self):
        self.last_frame=None
        self.sequence=self.stamp=None
        self.discard_tail=False
        self.polled=None

    def advances(self,frame):
        header=getattr(frame,'header',None)
        seq=getattr(header,'seq',None)
        stamp=getattr(header,'timestamp_us',None)
        for value,previous in ((seq,self.sequence),(stamp,self.stamp)):
            if value is None and previous is None:continue
            if type(value) is not int or (previous is not None and value<=previous):return False
        if seq is None and stamp is None and frame is self.last_frame:return False
        self.sequence,self.stamp,self.last_frame=seq,stamp,frame
        return True

    def receive(self,sub):
        from feedback_stream import drain_available
        frames,empty=drain_available(sub,clock=time.monotonic,limit=256)
        now=time.monotonic()
        # A bounded read that hits either limit must reach an empty queue,
        # then observe a new sample. Never date the remainder as live data.
        discard=(not empty or self.discard_tail
                 or self.polled is not None and now>self.polled+FOLLOW_FEEDBACK_S)
        self.polled=now
        self.discard_tail=not empty
        accepted=[(frame,received) for frame,received in frames if self.advances(frame)]
        return None if discard else accepted

def serialize_first(frame,now,seq):
    values=list(frame.position)
    if len(values)!=20 or not all(math.isfinite(float(x)) for x in values):raise ValueError('Invalid first-generation positions')
    # Array channels are display indices, not invented hardware CAN node IDs.
    header=getattr(frame,'header',None);stamp=getattr(header,'timestamp_us',None)
    velocity=getattr(frame,'velocity',None)
    if velocity is not None and (len(velocity)!=20 or not all(math.isfinite(float(v)) for v in velocity)):
        velocity=None
    return dict(seq=seq,device_timestamp_us=stamp if type(stamp) is int else None,host_s=now,
        frame_id='hand1-finger-major',channel_id_source='array_index',effort_unit='unavailable',
        joints=[dict(nid=i,position_rad=float(v),velocity_rad_s=float(velocity[i]) if velocity is not None and len(velocity)==20 else None,effort_A=None) for i,v in enumerate(values)])

def target_at(start,action,amplitude,speed,cycles,elapsed):
    transition=1.5/speed;cycle_time=2./speed
    duration=transition*2+cycle_time*cycles
    def smooth(u):return u*u*u*(10+u*(-15+6*u))
    if elapsed<transition:
        blend=smooth(max(0,elapsed/transition));return [v*(1-blend) for v in start],duration
    if elapsed<transition+cycles*cycle_time:
        q=[0.]*20
        if action=='fist':
            curl=(1-math.cos(math.pi*(elapsed-transition)*speed))*.8*amplitude
            for f in (1,2,3,4):
                for j in (0,2,3):q[f*4+j]=curl
        return q,duration
    blend=smooth(min(1,(elapsed-transition-cycles*cycle_time)/transition))
    return [v*blend for v in start],duration

def worker_first(address,requests,events,prepared_hand=None,source=None):
    from wuji_sdk import SdkManager,DeviceType,JointCommand,LowPass
    from console_agent import Recorder
    selected=controller_profile();manager=SdkManager.instance();hand=sub=publisher=lowpass=None
    latest=None;seq=0;recent=collections.deque(maxlen=500);recorder=Recorder();last=time.monotonic();last_emit=0.
    active=False;paused=False;owned=False;disable_confirmed=False;lease='';last_beat=0.;elapsed=0.;tick=0.;next_send=0.;sent=0;run_started=0.
    enable_attempted=False;device_id=None
    handled_lease=None
    feedback=_FollowFeedback() if source is not None else None
    seen_starts=set()
    action='';reason='一代手仅开放官方张开/握拳适配，其他动作可预览';plan=None;duration=0.;applied=None;raw_target=None
    from device_profiles import native_ranges
    from motion_parameters import COMMAND_SPEED_RAD_S, PATH_SPEED_RAD_S
    ranges=native_ranges(selected['id'])
    def glove_target(now):
        from hardware_showcase import vector
        q=vector(source.target(now))
        if any(not lo<=x<=hi for x,(lo,hi) in zip(q,ranges)):
            raise ValueError('映射目标超出一代手官方模型行程 / Retarget output outside Hand 1 model limits')
        return q
    def follow_ready(now):
        return latest is not None and last<=now<=last+FOLLOW_FEEDBACK_S
    def require_follow(now):
        if not follow_ready(now):raise ValueError('一代手反馈已过期，请手动重新开始 / Hand feedback expired')
        if not last_beat<=now<=last_beat+FOLLOW_LEASE_S:
            raise ValueError('网页控制连接中断 / Browser lease expired')
    def stop_if_expired(now):
        if active and action=='glove_teleoperation':
            try:require_follow(now)
            except ValueError as error:stop(str(error))
    def valid_target():
        now=time.monotonic()
        require_follow(now)
        target=glove_target(now)
        require_follow(time.monotonic())
        return target
    def receive_follow(*,starting=False):
        nonlocal seq,latest,last
        frames=feedback.receive(sub)
        if frames is None:
            latest=None
            return
        # Crossing the deadline while reading cannot be erased by the next
        # dequeue. A stopped controller needs a new, explicit follow request.
        now=time.monotonic()
        if starting:require_follow(now)
        else:stop_if_expired(now)
        for frame,received in frames:
            seq+=1;latest=serialize_first(frame,received,seq);last=received
            recent.append(latest);recorder.add(latest)
    def stop(message,force_disable=False):
        nonlocal active,paused,owned,publisher,lowpass,reason,disable_confirmed
        active=False;paused=False;reason=message
        if publisher:
            try:publisher.close()
            except Exception as error:reason+='; publisher: '+str(error)
            publisher=None
        if lowpass is not None:
            try:
                lowpass.__exit__(None,None,None)
                lowpass=None
            except Exception as error:reason+='; controller: '+str(error)
        if (owned or force_disable) and hand:
            owned=True;disable_confirmed=False
            try:
                if hand.disable() is False:raise RuntimeError('Disable was not acknowledged')
                if lowpass is None:owned=False;disable_confirmed=True
            except Exception as error:reason+='; disable 未确认: '+str(error)
    def finish_record(message,retry=False):
        if getattr(recorder,'pending_report',None) is not None and not retry:return
        if latest is not None and (recorder.active or getattr(recorder,'pending_report',None) is not None):
            emit_state(time.monotonic())
        try:report=recorder.finish(message,time.monotonic())
        except (OSError,ValueError,TypeError):
            events.put(dict(type='notice',message='录制摘要尚未保存；已有原始文件保留，请检查存储后点击停止采集重试 / Recording summary is not saved; existing raw files are retained. Check storage, then use Stop recording to retry.'))
            return
        if report:
            if report.get('raw_feedback_flush_confirmed') is False:
                events.put(dict(type='notice',message='录制摘要已保存，但原始数据写入完整性仍未确认 / Recording summary saved; raw feedback completeness remains unconfirmed.'))
            events.put(dict(type='report',report=report))
    def emit_state(now):
        nonlocal last_emit
        span=recent[-1]['host_s']-recent[0]['host_s'] if len(recent)>1 else 0.
        hz=(len(recent)-1)/span if span>.2 else None
        age_ms=(now-last)*1000 if latest or feedback is None else None
        fresh=follow_ready(now) if feedback is not None else now-last<=.1
        rates=[dict(nid=i,host_hz=hz,device_hz=None,age_ms=age_ms,status='fresh' if fresh else 'stale',missing_in_received_frames=0,missing_stream_slots=None,samples=len(recent)) for i in range(20)]
        hw=dict(active=None if owned and not active else active,ready=False,trial_ready=latest is not None and not owned,probe_ready=False,probe_reason=reason,reason=reason,actions=['open','fist'],trial_controls_version=3,gesture_library_version=1,paused=paused,elapsed_s=elapsed,action=action,trial_phase='LowPass · '+action,trial_amplitude=plan['amplitude'] if plan else None,planned_duration_s=duration,cycles=plan['cycles'] if plan else 1,cycle=1,stop_confirmed=disable_confirmed and not owned,enable_attempted=enable_attempted,handled_lease=handled_lease,warnings=[],command_timing=dict(requested_hz=PUB_HZ),source='official_hand1_lowpass_adaptation',action_source=SOURCE,diagnostics_available=False,effort_unit='unavailable',kp_kd_applicable=False)
        if source is not None:
            hw.update(probe_ready=not owned and follow_ready(now),raw_target_rad=raw_target,applied_target_rad=applied,
                      action_source='Wuji Glove → RetargetSession → Hand 1 LowPass',hardware_validated=False,
                      current_limit_A=CURRENT_LIMIT_A,lowpass_cutoff_hz=CUTOFF_HZ,max_velocity_rad_s=min(COMMAND_SPEED_RAD_S,PATH_SPEED_RAD_S))
            hw['command_timing']['host_publish_hz']=sent/(now-run_started) if active and now-run_started>.2 else None
        events.put(dict(type='state',connection='connected' if latest else 'connecting',message='一代手反馈 · 设备频率/电流未由此接口提供，显示—',latest=latest,device_id=device_id,device_version=device_version,joint_rates=rates,metrics=dict(host_hz=hz,device_hz=None,age_ms=age_ms),recording=recorder.state(),hardware=hw));last_emit=now
    try:
        if prepared_hand is not None:hand=prepared_hand
        else:
            devices=[d for d in manager.scan() if d.device_type==DeviceType.WujiHand and (not address or str(d.address)==address)]
            if not devices:raise RuntimeError('未发现一代手 / No first-generation hand found')
            if len(devices)>1 and not address:raise ValueError('检测到多个一代手，请填写设备地址')
            hand=manager.connect(sn=devices[0].sn,device_name='wuji_hand')
        require_identity(hand,selected)
        device_id=str(hand.serial_number)
        if prepared_hand is None:
            events.put(dict(type='identity',profile=selected['id'],device_id=device_id))
        from device_versions import read_handle_version
        device_version=read_handle_version(hand,device_id)
        sub=hand.joint_states().subscribe()
        while True:
            now=time.monotonic()
            if feedback is None:
                for _ in range(256):
                    frame=sub.recv()
                    if frame is None:break
                    seq+=1;latest=serialize_first(frame,time.monotonic(),seq);last=latest['host_s'];recent.append(latest);recorder.add(latest)
            else:
                stop_if_expired(now)
                receive_follow()
            try:command=requests.get_nowait()
            except queue.Empty:command=None
            if feedback is not None:
                now=time.monotonic()
                # A late heartbeat cannot renew an already expired lease.
                stop_if_expired(now)
                if command and command['name']=='hardware_start':
                    token=command.get('lease')
                    if not isinstance(token,str) or len(token)!=32 or token in seen_starts:
                        command=None
                    else:
                        seen_starts.add(token)
                        if active or owned:
                            events.put(dict(type='notice',message='请先确认上次跟随已停止'))
                            command=None
            if command:
                name=command['name']
                if name=='disconnect':stop('已断开');finish_record('disconnected',retry=True);break
                if name=='hardware_stop':stop('用户停止',force_disable=True)
                elif name=='hardware_keepalive' and active and command.get('lease')==lease:last_beat=now
                elif name=='hardware_pause' and command.get('lease')==lease:paused=True
                elif name=='hardware_resume' and command.get('lease')==lease:paused=False;tick=now
                elif name in {'hardware_start','hardware_probe','hardware_trial'}:
                    try:
                        following=source is not None and name=='hardware_start'
                        if not following and (name!='hardware_trial' or command.get('action') not in {'open','fist'}):raise ValueError('一代实机支持张开/握拳及手套跟随；其他编排动作仅预览')
                        if active or owned or recorder.active or latest is None or now-last>.5:raise ValueError('请等待反馈并停止当前任务')
                        if command.get('workspace_clear') is not True or len(command.get('lease',''))!=32:raise ValueError('需要明确开始与有效控制会话')
                        if following:
                            last_beat=now
                            valid_target();plan=None
                        else:
                            if command.get('amplitude') not in (.25,.5,.75,1.) or command.get('speed') not in (.25,.5,1.) or command.get('cycles') not in (1,3):raise ValueError('Invalid motion selection')
                            plan=dict(start=[j['position_rad'] for j in latest['joints']],action=command['action'],amplitude=command['amplitude'],speed=command['speed'],cycles=command['cycles'])
                        limit_result=hand.set_all_effort_limit(CURRENT_LIMIT_A)
                        if following:
                            if limit_result is False:raise ValueError('Effort limit was not acknowledged')
                            require_follow(time.monotonic())
                            receive_follow(starting=True)
                            valid_target()
                        # Record ownership before enable so a partial failure still disables.
                        owned=True;disable_confirmed=False;enable_attempted=True
                        enabled=hand.enable()
                        if following:
                            if enabled is False:raise ValueError('Enable was not acknowledged')
                            require_follow(time.monotonic())
                        controller=hand.realtime_controller(LowPass(cutoff_hz=CUTOFF_HZ))
                        if following:require_follow(time.monotonic())
                        lowpass=controller;lowpass.__enter__()
                        if following:
                            require_follow(time.monotonic())
                            receive_follow(starting=True)
                            valid_target()
                            applied=[j['position_rad'] for j in latest['joints']]
                            lowpass.set_target_position(applied)
                        else:publisher=hand.joint_command().publish()
                        lease=command['lease'];last_beat=now;tick=now;next_send=now;elapsed=0.;sent=0;active=True;paused=False;action='glove_teleoperation' if following else plan['action'];reason='一代官方LowPass示例适配'
                        run_started=now
                    except Exception as error:stop(str(error));events.put(dict(type='notice',message=reason))
                    finally:handled_lease=command.get('lease')
                elif name=='record':
                    if active or owned:events.put(dict(type='notice',message='先停止动作再采集'))
                    else:recorder.start(command['label'],command['seconds'],now)
                elif name=='stop':finish_record('user_stop',retry=True)
            if active:
                if action=='glove_teleoperation':
                    now=time.monotonic()
                    stop_if_expired(now)
                elif now-last>.5 or now-last_beat>2.5:stop('反馈或控制会话已过期')
                if active and now>=next_send:
                    dt=max(0,now-tick)
                    if not paused:elapsed+=dt
                    tick=now
                    try:
                        if source is not None and action=='glove_teleoperation':
                            raw_target=valid_target()
                            step=min(COMMAND_SPEED_RAD_S,PATH_SPEED_RAD_S)*min(.03,dt)
                            if not paused:applied=[x+max(-step,min(step,y-x)) for x,y in zip(applied,raw_target)]
                            require_follow(time.monotonic())
                            lowpass.set_target_position(applied)
                            require_follow(time.monotonic())
                        else:
                            q,duration=target_at(**plan,elapsed=elapsed)
                            publisher.send([JointCommand(v,0.,0.) for v in q])
                            if elapsed>=duration:stop('动作完成，已请求停用')
                        sent+=1;next_send=now+1/PUB_HZ
                    except Exception as error:stop(str(error))
            if recorder.active and recorder.pending_report is None and now-recorder.started>=recorder.seconds:finish_record('completed')
            if now-last>3:raise RuntimeError('连续3秒无反馈')
            emit_now=time.monotonic()
            if emit_now-last_emit>=.05:emit_state(emit_now)
            time.sleep(.0005)
    except Exception as error:events.put(dict(type='error',message=str(error)))
    finally:
        stop('连接结束');finish_record('disconnected')
        close_errors=[]
        for resource,method in ((sub,'close'),(hand,'disconnect')):
            if resource is None:continue
            try:
                if getattr(resource,method)() is False:raise RuntimeError('Hand resource release was not acknowledged')
            except Exception as error:close_errors.append(str(error))
        if close_errors:raise RuntimeError('Hand resource cleanup is unconfirmed: '+'; '.join(close_errors))
        proof=(dict(version=1,kind='readonly_feedback',serial=device_id,profile=selected['id'],enable_attempted=False,resources_released=True)
            if device_id is not None and hand is not None and not owned and enable_attempted is False else None)
        events.put(dict(type='closed',hardware=dict(active=None if owned else False,stop_confirmed=disable_confirmed and not owned,
            enable_attempted=enable_attempted,handled_lease=handled_lease,reason=reason),feedback_cleanup=proof))
