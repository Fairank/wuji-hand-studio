(() => {
  const displayProfile=()=>window.WujiDemonstration?.profile()||'hand2_left';
  const displayPlayback=(value=state)=>{const profile=displayProfile(),run=value?.demonstration_playback?.[profile];return run?.display_profile===profile?run:{active:false,display_profile:profile};};
  const matchesDisplayHand=()=>{const target=window.WujiDemonstration?.selectedHand?.();return typeof target==='string'&&!!target&&state?.device_profile?.id===displayProfile()&&state?.device_id===target;};
  const panel=document.createElement('section');panel.className='panel';panel.id='playback-panel';
  panel.innerHTML=`<h2>动作展示与循环</h2><p class="hint">编排动作预览，不是已学会的轻扣策略。</p><label for="play-action">动作</label><select id="play-action"><option value="all">整套展示</option><option value="open">张开</option><option value="fist">握拳</option><option value="opposition">依次对指</option><option value="splay">左右侧摆</option><option value="wave">逐指屈伸</option><option value="joints">逐关节活动</option><option value="thumb">拇指活动</option><option value="index">食指活动</option><option value="middle">中指活动</option><option value="ring">无名指活动</option><option value="little">小指活动</option></select><div class="field-row"><label for="play-speed">速度</label><select id="play-speed"><option value="0.25">0.25 ×</option><option value="0.5" selected>0.5 ×</option><option value="1">1 ×</option></select></div><div class="field-row"><label for="play-cycles">循环</label><select id="play-cycles"><option value="1">1次</option><option value="3">3次</option><option value="10">10次</option><option value="0">持续循环</option></select></div><div class="button-row"><button id="play-start" class="primary" disabled>播放仿真动作</button><button id="play-pause" disabled>暂停</button><button id="play-stop" disabled>停止并回到实机反馈</button></div><p id="play-status" class="hint" role="status">未播放</p><p class="hint">实机动作需先完成关节方向、限位与轨迹核验。仿真播放不会使真实手运动。</p>`;
  const get=id=>document.getElementById(id);let state=null,pending=false,previewUIEpoch=0;
  const controls=document.querySelector('.controls');controls.insertBefore(panel,controls.lastElementChild);
  get('play-action').add(new Option('官方二代对指录制','official_opposition'));
  get('play-action').add(new Option('官方对指 · 新版','official_opposition_202612'));
  const hardware=document.createElement('div');hardware.className='hardware-controls';
  hardware.innerHTML=`<h3>真实左手同步展示</h3><p class="hint">使用上方动作、速度和循环设置。网页跟随实际反馈。</p><button id="hardware-start" class="primary" disabled>启动实机同步展示</button><button id="hardware-pause" disabled>暂停实机</button><button id="hardware-stop" disabled>停止实机并停用电机</button><p id="hardware-status" class="hint" role="status">等待连接及实机动作校准</p>`;
  panel.append(hardware);
  const probe=document.createElement('div');probe.className='hardware-controls';
  probe.innerHTML=`<h3>首次实机试动</h3><p class="hint">只启用选定关节：从当前位置缓慢移动3°，再返回并停用。最长15秒。参数以当前控制模式为准。用于验证真实动作，不会自动解锁整套展示。</p><label for="probe-joint">试动关节</label><select id="probe-joint"></select><label for="probe-direction">方向（SDK角度）</label><select id="probe-direction"><option value="1">正向 +3°</option><option value="-1">反向 −3°</option></select><label class="hint"><input id="probe-clear" type="checkbox"> 已固定底座，手指周围没有人或物体</label><button id="probe-start" class="primary" disabled>试动真实关节 · 3°往返</button><p id="probe-status" class="hint" role="status">连接设备后检查反馈</p><p id="probe-result" class="hint" role="status"></p>`;
  hardware.before(probe);
  ['拇指','食指','中指','无名指','小指'].forEach((finger,f)=>{for(let j=0;j<4;j++){const o=document.createElement('option');o.value=f*4+j;o.textContent=`${finger} S${j+1} · 节点${f*5+j+1}`;get('probe-joint').append(o);}});
  get('probe-joint').value='6';
  const trial=document.createElement('div');trial.className='hardware-controls';
  trial.innerHTML=`<h3>低力度整套试运行</h3><p class="hint">候选姿态尚未完成实机验收。先从25%幅度开始，慢速运行，按SDK故障等级处理。电流和力矩均不能直接表示接触力。</p><label for="trial-action">实机试运行动作</label><select id="trial-action"><option value="fist">张开与轻握</option><option value="opposition">拇指依次对指姿态</option><option value="sequence">整套低力度展示</option></select><label for="trial-amplitude">动作幅度</label><select id="trial-amplitude"><option value="0.25">25% · 首轮</option><option value="0.5">50%</option><option value="0.75">75%</option><option value="1">100%</option></select><label for="trial-cycles">实机试运行循环</label><select id="trial-cycles"><option value="1">1轮</option><option value="3">3轮</option></select><label class="hint"><input id="trial-clear" type="checkbox"> 底座固定，周围无人无物，开始低力度试运行</label><button id="trial-start" class="primary" disabled>开始实机低力度试运行</button><p id="trial-status" class="hint" role="status">等待设备连接</p><p id="trial-result" class="hint" role="status"></p><p class="hint">姿态到位不等于指尖实际接触。可用下方“停止实机”随时终止；不自动增幅或加力。</p>`;
  hardware.before(trial);
  const trialActions=document.createElement('div');
  trialActions.id='trial-result-actions';
  trialActions.hidden=true;
  trialActions.innerHTML='<div class="button-row"><button id="trial-recovery" type="button" class="primary"></button><button id="trial-dismiss" type="button"></button></div>';
  get('trial-result').after(trialActions);
  const officialOption=new Option('官方二代对指 · 限速适配','official_opposition');
  get('trial-action').add(officialOption,0);get('trial-action').value='official_opposition';
  get('trial-action').add(new Option('官方对指 · 新版','official_opposition_202612'),1);
  const officialNote=document.createElement('p');officialNote.className='hint';
  officialNote.textContent='二代官方对指原版约 30 秒，新版 14.6 秒。实机按左右手选取轨迹，从当前姿态过渡，按幅度和速度设置调整用时。尚未通过实机验收。';
  get('trial-action').after(officialNote);
  const history=document.createElement('div');history.className='hardware-controls';
  history.innerHTML='<h3>最近实机试运行记录</h3><p id="motion-history-summary" class="hint"></p><ol id="motion-history" class="hint"></ol>';
  trial.append(history);let historyKey='';
  // Keep one real-device command path; preview controls are separate and folded.
  const motionPanel=document.createElement('section');motionPanel.className='panel motion-panel';
  motionPanel.id='real-motion-panel';motionPanel.innerHTML='<h2>真实手 · 动作播放</h2><p class="hint">网页随实际关节反馈同步。动作仍处于实机试运行阶段。</p>';
  controls.insertBefore(motionPanel,controls.children[1]);motionPanel.append(trial);
  trial.querySelector('h3').remove();trial.querySelector('p').innerHTML='<span id="active-motion-parameters">连接后显示控制参数。</span> <a href="#parameters">参数调节</a> · <a href="https://docs.wuji.tech/docs/en/wuji-hand/latest/control-guide/" target="_blank" rel="noopener">官方参数说明</a>';
  get('trial-action').add(new Option('张开并返回','open'),1);
  get('trial-start').textContent='开始真实手动作';
  get('trial-action').previousElementSibling.textContent='真实手动作';
  const settings=document.createElement('div');settings.innerHTML='<label for="trial-speed">实机播放速度</label><select id="trial-speed"><option value="0.25">0.25 × · 更慢</option><option value="0.5">0.5 × · 慢速</option><option value="1" selected>1 × · 基准速度</option></select><p class="hint">1 × 仍为低速。参数只对下一次播放生效；单次总时长不超过10分钟。</p>';
  get('trial-cycles').after(settings);
  for(const id of ['trial-speed','play-speed']){for(const rate of [1.25,1.5,2])get(id).add(new Option(rate+' ×',String(rate)));}
  const rateSummary=document.createElement('p');rateSummary.id='playback-rate-summary';rateSummary.className='hint';settings.append(rateSummary);
  const tr=(zh,en)=>window.WujiLocale?.lang==='en'?en:zh;
  function updateRateSummary(){const s=Number(get('trial-speed').value),p=state?.hardware?.commissioning_policy?.editable_parameters;rateSummary.textContent=p?tr(`当前 ${s}×：轨迹峰值设定 ${(Math.min(p.PATH_SPEED_RAD_S,p.COMMAND_SPEED_RAD_S)*s).toFixed(3)} rad/s。`,`At ${s}×: configured trajectory peak ${(Math.min(p.PATH_SPEED_RAD_S,p.COMMAND_SPEED_RAD_S)*s).toFixed(3)} rad/s.`)+tr(' 倍速同时缩短过渡和停留，不改变力度或发送频率。',' Scales transitions and holds, not gains or command rate.'):tr('倍速按已加载的轨迹速度缩放；2× 用时约为 1× 的一半，不改变力度。','Playback scales loaded trajectory speeds; 2× takes about half the time, without changing gains.');}
  get('trial-speed').addEventListener('change',updateRateSummary);window.addEventListener('wuji-language',updateRateSummary);updateRateSummary();
  const playButtons=document.createElement('div');playButtons.className='button-row';
  playButtons.append(get('trial-start'),get('hardware-pause'));settings.after(playButtons);
  const clearLabel=get('trial-clear').closest('label');playButtons.before(clearLabel);
  playButtons.after(get('hardware-stop'));get('hardware-stop').classList.add('stop-motion');
  const progress=document.createElement('div');progress.className='motion-progress';
  progress.innerHTML='<progress id="trial-progress" max="100" value="0" aria-label="实机动作进度"></progress><p id="trial-progress-text" class="hint">尚未开始</p><p id="motion-blocker" role="status"></p><div id="warning-policy" class="warning-policy"><strong>官方告警分级</strong><p class="hint">已识别的 Info 和 Warning 仅记录。其他故障或未知错误会请求停用。故障清除后不会自动恢复动作。<a href="https://docs.wuji.tech/docs/en/wuji-hand/latest/troubleshooting/" target="_blank" rel="noopener">官方故障说明</a></p><p id="motion-warnings" class="hint"></p><details><summary>网页控制与动作完成条件</summary><p class="hint">网页连接中断、反馈缺失或过期、无效数据时结束控制；这些是应用通信机制。速度、播放时长及回位误差用于执行和评估所选轨迹，不是官方硬件故障阈值。</p></details></div>';
  get('hardware-stop').after(progress);
  const timingLine=document.createElement('p');timingLine.id='command-timing';timingLine.className='hint';timingLine.setAttribute('role','status');progress.append(timingLine);
  const pauseNote=document.createElement('p');pauseNote.className='hint';pauseNote.hidden=true;get('hardware-stop').after(pauseNote);
  // Basic copy reviewed from the local Fable task; it does not set control policy.
  const acceptanceNote=history.previousElementSibling;
  if(acceptanceNote?.tagName==='P')acceptanceNote.textContent='指令完成不代表动作已验收，实际动作需另行确认。';
  const historyFold=document.createElement('details');historyFold.innerHTML='<summary>查看历次实机结果</summary>';history.before(historyFold);historyFold.append(history);
  const previewFold=document.createElement('details');previewFold.className='panel folded-panel';previewFold.innerHTML='<summary>MuJoCo 动作预览 · 不驱动实机</summary>';panel.before(previewFold);previewFold.append(panel);panel.classList.remove('panel');
  const probeFold=document.createElement('details');probeFold.className='panel folded-panel';probeFold.innerHTML='<summary>单关节检查 · 3°往返</summary>';motionPanel.after(probeFold);probeFold.append(probe);
  const calibratedFold=document.createElement('details');calibratedFold.innerHTML='<summary>已验收动作通道（尚未开放）</summary>';hardware.before(calibratedFold);calibratedFold.append(hardware);
  const globalStop=document.createElement('button');globalStop.id='global-motion-stop';globalStop.className='stop-motion';globalStop.textContent='停止实机';globalStop.disabled=true;document.querySelector('.top-actions').prepend(globalStop);
  function pendingStops(){
    const rows=Array.isArray(state?.unconfirmed_devices)?state.unconfirmed_devices.filter(row=>row&&typeof row==='object').slice():[];
    const latest=new Map();
    for(const row of rows){
      if(!Number.isSafeInteger(row.session)||row.session<0)continue;
      const key=JSON.stringify([row.source,row.device_id]);latest.set(key,Math.max(latest.get(key)??-1,row.session));
    }
    const stops=rows.filter(row=>{
      if(!Number.isSafeInteger(row.session)||row.session<0)return true;
      const serial=row.source==='hand'?state?.device_id:row.source==='glove'?state?.glove?.feedback?.device_id:null;
      const active=row.source==='hand'?state?.hardware?.active:row.source==='glove'?state?.glove?.hardware?.active:null;
      return !(serial&&row.device_id===serial&&active===true&&row.session===latest.get(JSON.stringify([row.source,row.device_id])));
    });
    if(state?.glove?.hardware?.active===null&&!stops.some(row=>row.source==='glove'&&row.device_id===state.glove.feedback?.device_id))stops.push({source:'glove',device_id:state.glove.feedback?.device_id});
    return stops;
  }
  function currentStopPending(){return state?.connection==='connected'&&!!state.device_id&&pendingStops().some(row=>row.device_id===state.device_id);}
  function pendingStopNote(){
    const serials=[...new Set(pendingStops().map(row=>row.device_id||tr('未识别设备','Unidentified device')))];
    if(!serials.length)return '';
    return tr('停用待确认：','Disable unconfirmed: ')+serials.join(' · ')+(currentStopPending()?tr('。点击“停止实机”，核对当前设备 '+state.device_id+' 的停用结果。','. Click Stop hand to verify disable for the current device '+state.device_id+'.'):tr('。重连对应设备后点击“停止实机”。','. Reconnect the matching device, then click Stop hand.'));
  }
  function renderMotionPanel(h,connected,blocked,mode){
    const timing=h?.command_timing;
    const timingValue=(v,d=1)=>Number.isFinite(v)?v.toFixed(d):'—';
    get('command-timing').textContent=!connected?'指令频率：重新连接后显示实际加载的发送节拍。':!timing?'当前连接仍使用旧控制程序；停止并重新连接后加载可调频率版本。':
      `指令目标 ${timing.target_hz??timing.requested_hz??'—'} Hz · ${h.active?'运行中':'未运行 / 上次统计'} · 实测发布 ${timingValue(timing.host_publish_hz)} Hz · 最长间隔 ${timingValue(timing.max_interval_ms,2)} ms。统计为本机SDK发布，不代表设备每帧均已执行。项目动作平滑起停，官方录制保留中间轨迹。`;
    const config=h?.commissioning_policy;
    const v2=mode==='MIT_V2';
    const summary=blocked||(connected&&config?[mode,'Kp '+(config.kp??'—'),'Kd '+(config.kd??'—'),
      v2?tr('力矩上限 ','Torque limit ')+config.torque_limit_Nm+' N·m':tr('电流上限 ','Current limit ')+(config.current_limit_A??'—')+' A',
      v2?tr('独立增益','Independent gains'):''].filter(Boolean).join(' · '):tr('等待控制端参数','Waiting for controller settings'));
    get('active-motion-parameters').textContent=summary;
    const p=config?.editable_parameters;
    if(connected&&p){
      settings.querySelector('p').textContent=`1 × 路径速度${p.PATH_SPEED_RAD_S} rad/s，指令变化上限${p.COMMAND_SPEED_RAD_S} rad/s；单次计划不超过${p.MAX_TRIAL_DURATION_S}秒。参数只对下次播放生效。`;
    }else{
      settings.querySelector('p').textContent='速度和最长时长取自参数文件；连接后显示已加载值。修改文件不会改变正在进行的动作。';
    }
    probe.querySelector('p').textContent=tr('仅选定关节 3° 往返','Selected joint only, 3° out and back')+' · '+summary+
      (connected&&!blocked&&Number.isFinite(p?.PROBE_SPEED_RAD_S)?' · '+p.PROBE_SPEED_RAD_S+' rad/s':'');
    updateRateSummary();
    const first=state?.device_profile?.generation==='hand1';for(const o of get('trial-speed').options){if(Number(o.value)>1)o.disabled=first;}if(first&&Number(get('trial-speed').value)>1)get('trial-speed').value='1';
    const busy=!!h?.active||!!ownedLease||hardwarePending;
    for(const id of ['trial-action','trial-speed','trial-amplitude','trial-cycles','trial-clear'])get(id).disabled=busy;
    get('trial-clear').disabled=busy||!connected||!!blocked||h?.trial_ready!==true||h.active!==false;
    get('probe-clear').disabled=busy||!connected||!!blocked||h?.probe_ready!==true||h.active!==false;
    globalStop.disabled=get('hardware-stop').disabled;
    const elapsed=Number.isFinite(h?.elapsed_s)?h.elapsed_s:0, duration=Number.isFinite(h?.planned_duration_s)?h.planned_duration_s:0;
    const fraction=duration>0?Math.min(100,elapsed/duration*100):0;
    get('trial-progress').value=fraction;
    const stopNote=pendingStopNote(),unconfirmed=!!stopNote&&h?.active!==true;
    const phase=unconfirmed?tr('停用待确认','Disable unconfirmed'):{waiting_ready:'等待稳定（未启用）',enabling:'准备启用',approach:'过渡到起点',playing:'播放',returning:'检查回位',stopped:'已停止'}[h?.phase]||'尚未开始';
    get('trial-progress-text').textContent=duration>0?`${connected?'':'上次记录 · '}${phase} · ${elapsed.toFixed(1)} / ${duration.toFixed(1)} 秒 · ${fraction.toFixed(0)}%`:unconfirmed?phase:'尚未开始';
    let message=!state?'本机服务未连接':!connected?'设备反馈未连接，先连接设备':h?.active===null?'电机停用待确认，请先检查停止状态':state.recording?.active?'先停止数据采集':busy?(h?.reason||'准备动作'):!h?.trial_ready?(h?.probe_reason||'等待完整反馈与诊断'):!get('trial-clear').checked?'确认底座固定、周围清空后可启动':'可以开始所选动作';
    get('motion-blocker').textContent=unconfirmed?stopNote:blocked&&!busy&&h?.active===false?blocked:message;
    const warnings=Array.isArray(h?.warnings)?h.warnings:[];
    const groups=new Map();for(const w of warnings){const key=JSON.stringify([w.code,w.name,w.severity]);const group=groups.get(key)||{...w,nodes:[]};group.nodes.push(w.nid);groups.set(key,group);}
    get('motion-warnings').textContent=!connected?tr('当前无新鲜设备诊断；旧告警不作为放行依据。','No fresh diagnostics. Historical warnings do not authorize motion.'):!warnings.length?tr('本次诊断未报告设备告警。','No warnings reported.'):Array.from(groups.values()).map(w=>{
      // Mirror official_policy.classify_device_error without granting motion.
      const known=Number.isSafeInteger(w.code)&&w.code>0&&typeof w.name==='string'&&w.name.trim()&&
        !w.name.toLowerCase().startsWith('unknown')&&['Info','Warning'].includes(w.severity);
      const policy=known?tr('仅记录','Recorded only'):tr('故障或未知错误，控制时请求停用','Fault or unknown error. Request disable during motion.');
      return [w.description||w.name||tr('未知告警','Unknown warning'),tr('代码 ','Code ')+w.code,w.severity||tr('未分类','Unclassified'),
        tr(`${w.nodes.length} 个节点`,`${w.nodes.length} node${w.nodes.length===1?'':'s'}`),policy].join(' · ');
    }).join(' / ');
  }
  const degree=value=>Number.isFinite(value)?value.toFixed(2)+'°':'未记录';
  // Historical results belong to their recording mode, even after reconnecting.
  function peakText(r){
    const torque=['MitV2','mit_v2'].includes(r.control_mode)||(!r.control_mode&&r.kind==='low_torque_showcase_trial');
    const current=['Mit','mit','legacy','Legacy'].includes(r.control_mode)||(!r.control_mode&&Number.isFinite(r.peak_current_A));
    if(!torque&&!current)return tr('模式未记录','Mode unavailable');
    const unit=torque?'N·m':'A';
    const value=torque?r.peak_torque_Nm:r.peak_current_A;
    const verified=r.effort_unit==null||r.effort_unit===unit||torque&&r.effort_unit==='N*m';
    const title=torque?tr('MIT_V2 峰值力矩','MIT_V2 peak torque'):tr('MIT 峰值电流','MIT peak current');
    return title+' '+(verified&&Number.isFinite(value)?value.toFixed(3)+' '+unit:'—');
  }
  function stopExplanation(reason){
    const text=String(reason||'');
    if(text.includes('250毫秒内几乎未动'))return '本地250毫秒运动阈值触发（未标定）；未确认机械受阻';
    if(text.includes('持续受阻或跟随偏差较大'))return '本地跟随阈值触发（未标定）；未确认机械受阻';
    if(/\(0x[0-9a-f]+\)/i.test(text))return '设备告警触发上位机停止：'+text;
    return text;
  }
  function returnText(r){return r.return_evaluated===true||r.completed?`实际回位误差 ${degree(r.return_error_deg)}`:`未完成回位验收 · 中止时偏离起点 ${degree(r.displacement_at_stop_deg??r.return_error_deg)}`;}
  let ownedLease=null,hardwarePending=false,leaseDeadline=0,leaseSeenActive=false,hardwareGeneration=0;
  let hardwareRequest=null,leaseOwner=null,ownedControl=null;
  let trialStartError=null;
  function hardwareOwner(value=state){
    if(typeof value?.csrf!=='string'||!value.csrf)return null;
    const glove=value.glove||{},paired=glove.feedback||{};
    const serial=glove.busy?glove.glove_serial:value.device_id||value.hand_feedback_session?.serial;
    const session=glove.busy?glove.session_id:value.session_generation;
    if(typeof serial!=='string'||!serial||!Number.isSafeInteger(session)||session<0)return null;
    return JSON.stringify([value.csrf,glove.busy?'glove':'hand',serial,session,glove.busy?glove.profile:value.device_profile?.id,
      glove.busy?glove.user?.user_id:null,glove.busy?paired.device_id:null,glove.busy?glove.action_revision:null]);
  }
  function clearHardwareLease(){ownedLease=null;leaseOwner=null;ownedControl=null;}
  function currentHardware(request){return hardwareRequest===request&&request.generation===hardwareGeneration&&request.owner===hardwareOwner();}
  function retireHardware(){hardwareGeneration++;hardwareRequest=null;hardwarePending=false;clearHardwareLease();}
  async function hardwarePost(body,request){
    if(!request?.owner||request.owner!==hardwareOwner())throw Error(tr('实机控制会话已变化，请核对当前设备。','The hardware session changed. Review the current device.'));
    const r=await fetch('/api/action',{method:'POST',headers:{'Content-Type':'application/json','X-Console-Token':request.token},body:JSON.stringify(body),signal:AbortSignal.timeout(2000)});
    const result=await r.json();if(!r.ok||!result.ok)throw Error(result.error||'实机操作失败');return result;
  }
  function clearMotionConfirmation(id){
    const confirmation=get(id);
    if(!confirmation.checked)return;
    confirmation.checked=false;
    confirmation.dispatchEvent(new Event('change',{bubbles:true}));
  }
  function consentScope(value){
    const h=value?.hardware,p=h?.commissioning_policy;
    return JSON.stringify([value?.latest?.control_mode,h?.control_mode,h?.effort_unit,h?.torque_limit_Nm,
      p?.kp,p?.kd,p?.current_limit_A,p?.torque_limit_Nm]);
  }

  function trialRecoveryMode(){
    const h=state?.hardware;
    if(shownTrialResult()?.accepted!==false||h.active===true||h.start_pending===true)return '';
    if(state.connection!=='connected'||!matchesDisplayHand())return 'devices';
    const ready=state.stale===false&&!state.glove?.busy&&h.active===false&&h.stop_confirmed===true&&
      h.trial_ready===true&&!ownedLease&&!state.recording?.active&&!currentStopPending();
    return ready?'retry':'feedback';
  }

  let dismissedTrial=null;
  function trialResultIdentity(result){
    return JSON.stringify([state?.csrf,Number.isFinite(result.started_unix)?result.started_unix:result]);
  }
  function shownTrialResult(){
    const result=state?.hardware?.trial_result;
    return result?.accepted===false&&trialResultIdentity(result)===dismissedTrial?null:result;
  }
  function dismissTrialFailure(){
    if(!trialRecoveryMode()||hardwarePending)return;
    dismissedTrial=trialResultIdentity(state.hardware.trial_result);
    renderHardware();
  }
  function manuallyEndedTrial(result){
    return result?.accepted!==true&&result?.stop_confirmed===true&&result.reason==='用户停止实机展示'&&
      ['waiting_ready','enabling','approach','playing','returning'].includes(result.stopped_phase);
  }

  function renderTrialRecovery(){
    const mode=trialRecoveryMode(),button=get('trial-recovery'),dismiss=get('trial-dismiss');
    get('trial-result-actions').hidden=!mode;
    button.dataset.action=mode;
    button.disabled=dismiss.disabled=hardwarePending;
    button.textContent=tr('重新开始','Restart');
    button.title=mode==='devices'?tr('先接入灵巧手','Connect the hand first'):
      mode==='feedback'?tr('先核对实时反馈','Review live feedback first'):
      tr('确认现场后从头开始','Confirm the workspace and start from the beginning');
    dismiss.textContent=tr('忽略提示','Dismiss notice');
  }

  function recoverTrial(){
    const mode=trialRecoveryMode();
    if(!mode||hardwarePending||mode!==get('trial-recovery').dataset.action)return;
    if(mode==='devices'){
      if(window.WujiDeviceInventory?.show)window.WujiDeviceInventory.show('hand');
      else location.hash='#home';
    }else if(mode==='feedback'){
      location.hash='#feedback';
    }else{
      const confirmation=get('trial-clear');
      if(!confirmation.checked){confirmation.focus();return;}
      const start=get('trial-start');
      if(!start.disabled)start.click();
    }
  }

  function renderHardware(){
    const h=state?.hardware,connected=state?.connection==='connected'&&state.stale===false;
    const control=connected&&window.WujiJointFeedback.control(state.latest,state.device_profile?.id,h);
    const blocked=connected&&!matchesDisplayHand()?tr('所选手型或设备与当前灵巧手不一致，请选择对应设备并连接。','The selected model or device differs from this hand. Choose the matching hand and connect.'):control?.blocked;
    const supported=h?.actions?.includes(get('play-action').value);
    get('hardware-start').disabled=!connected||!!blocked||h?.ready!==true||!supported||h.active!==false||ownedLease||state?.recording?.active||hardwarePending;
    get('hardware-pause').disabled=!h?.active||!ownedLease||hardwarePending;
    get('hardware-pause').textContent=h?.paused?tr('继续实机','Resume hand'):tr('暂停（保持姿态）','Pause (hold pose)');
    get('hardware-stop').disabled=!state||(h?.active===false&&!ownedLease&&!hardwarePending&&!state?.glove?.busy&&!currentStopPending());
    get('hardware-stop').textContent=tr('结束本轮并停用电机','End run and disable motors');
    pauseNote.hidden=h?.active!==true;
    pauseNote.textContent=state?.device_profile?.generation==='hand2'?
      tr('暂停会保持姿态。展示反驱前，请先确认电机停用、灵巧手已停稳。','Pause holds the pose. Confirm the motors are disabled and the hand is still before demonstrating backdrivability.'):
      tr('暂停会保持姿态。','Pause holds the pose.');
    get('probe-start').disabled=!connected||!!blocked||h?.probe_ready!==true||h?.active!==false||ownedLease||state?.recording?.active||hardwarePending||!get('probe-clear').checked;
    get('probe-status').textContent=!connected?'实机未连接':h?.active?`实机执行中 · ${h.reason}`:blocked||h?.probe_reason||'等待完整反馈与诊断';
    const r=h?.probe_result;
    get('probe-result').textContent=r?`${r.accepted?'已观测到往返动作':'试动未通过'} · ${peakText(r)} · 实际最大变化 ${degree(r.peak_actual_delta_deg)} · 返回误差 ${degree(r.return_error_deg)} · ${r.stop_confirmed?'停用请求已确认':'停用待确认'} · ${r.reason||''}`:'';
    get('trial-start').disabled=!connected||!!blocked||h?.trial_ready!==true||h?.active!==false||ownedLease||state?.recording?.active||hardwarePending||!get('trial-clear').checked;
    get('trial-status').textContent=!connected?'未连接；连接后由你选择启动':h?.active&&['supervised_low_current_trial','supervised_low_torque_trial'].includes(h.source)?`${control.mode} · ${h.paused?'暂停':'试运行'} · 第${h.cycle}/${h.cycles}轮 · ${h.trial_phase} · ${h.elapsed_s.toFixed(1)}秒 / 计划${Math.ceil(h.planned_duration_s||0)}秒`:blocked||h?.probe_reason||'等待完整反馈与诊断';
    const result=shownTrialResult();
    get('trial-result').textContent=result?`${result.accepted?'指令与回位检查通过':manuallyEndedTrial(result)?'本轮已结束 · 电机停用已确认':'本次试运行未通过'} · 完成${result.finished_cycles}/${result.requested_cycles}轮 · ${peakText(result)} · ${returnText(result)} · ${stopExplanation(result.reason)} · 指尖接触尚待观察`:'';
    renderTrialRecovery();
    const records=(state?.motion_history||[]).filter(r=>['low_current_showcase_trial','low_torque_showcase_trial'].includes(r.kind));
    const key=JSON.stringify([window.WujiLocale?.lang,records]);
    if(key!==historyKey){historyKey=key;get('motion-history').replaceChildren();
      const passed=records.filter(r=>r.accepted===true).length;
      const ended=records.filter(manuallyEndedTrial).length;
      get('motion-history-summary').textContent=records.length?`最近 ${records.length} 次整套试运行：通过 ${passed} 次，主动结束 ${ended} 次，未通过 ${records.length-passed-ended} 次。单关节结果分开统计。`:'暂无整套实机记录';
      for(const r of records.slice(0,9)){const item=document.createElement('li');
        const name={fist:'张开与轻握',opposition:'依次对指',sequence:'整套展示',official_opposition:'官方二代对指（原版）',official_opposition_202612:'官方对指 · 新版'}[r.action]||r.action;
        const date=new Date(r.started_unix*1000).toLocaleTimeString('zh-CN',{hour12:false});
        item.textContent=`${date} · ${name} · ${r.amplitude*100}% · ${r.accepted?'通过':manuallyEndedTrial(r)?'主动结束':'未通过'} · 完成 ${r.finished_cycles}/${r.requested_cycles} 轮 · ${peakText(r)} · ${returnText(r)} · ${stopExplanation(r.reason)}`;
        if(stopExplanation(r.reason)!==r.reason){const raw=document.createElement('details');const title=document.createElement('summary');title.textContent='原始停止文本（保留）';const text=document.createElement('p');text.textContent=r.reason;raw.append(title,text);item.append(raw);}
        get('motion-history').append(item);}}
    get('hardware-status').textContent=pendingStops().length&&h?.active!==true?pendingStopNote():!connected?'实机未连接，不能同步执行':h?.active?`${h.paused?'暂停':'执行中'} · ${h.trial_phase||h.action} · ${h.elapsed_s.toFixed(1)}秒 · ${h.reason}`:blocked||(!h?.ready?(h?.reason||'等待实机动作校准'):!supported?'所选动作尚未完成实机核验':h.reason||'已就绪');
    get('runtime-mode').textContent=h?.active?'当前模式：实机展示':h?.active===null||pendingStops().length?'当前模式：实机状态待确认':'当前模式：只读';
    // Local demonstration preview has its own player and never drives this hand.
    renderMotionPanel(h,connected,blocked,control?.mode);
  }
  async function hardwareAction(name){
    if(!state||(hardwarePending&&name!=='hardware_stop'))return;
    const owner=hardwareOwner();if(!owner)return;
    if(['hardware_trial','hardware_probe','hardware_start'].includes(name)&&!matchesDisplayHand()){get('motion-blocker').textContent=tr('所选手型或设备与当前灵巧手不一致。','The selected model or device differs from this hand.');return;}
    const request={generation:++hardwareGeneration,owner,token:state.csrf,control:ownedControl||state.hardware_control_id};hardwareRequest=request;hardwarePending=true;renderHardware();
    const body={name,lease:ownedLease};
    if(['hardware_start','hardware_probe','hardware_trial'].includes(name)){
      body.expected_generation=state.session_generation;
      if(state.hardware?.control_mode)body.expected_control_mode=state.hardware.control_mode;
      if(state.device_id&&state.device_profile?.id){
        body.expected_profile=state.device_profile.id;
        body.expected_serial=state.device_id;
      }
    }
    if(name==='hardware_start')Object.assign(body,{action:get('play-action').value,speed:Number(get('play-speed').value),cycles:Number(get('play-cycles').value)});
    if(name==='hardware_probe')Object.assign(body,{index:Number(get('probe-joint').value),direction:Number(get('probe-direction').value),workspace_clear:get('probe-clear').checked});
    if(name==='hardware_trial'){
      Object.assign(body,{expected_profile:displayProfile(),expected_serial:window.WujiDemonstration.selectedHand(),action:get('trial-action').value,amplitude:Number(get('trial-amplitude').value),speed:Number(get('trial-speed').value),cycles:Number(get('trial-cycles').value),workspace_clear:get('trial-clear').checked},window.WujiPerformancePayload?.()||{});
      clearMotionConfirmation('trial-clear');
    }
    try{
      const result=await hardwarePost(body,request);
      // The user may already have stopped this request or selected another
      // session. A late response has no authority to send a cleanup command.
      if(!currentHardware(request))return;
      if(result.lease){
        if(typeof result.lease!=='string'||!/^[a-f0-9]{32}$/.test(result.lease))throw Error(tr('实机控制标识尚未核对。','The hardware control identity is unverified.'));
        const control=Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',new TextEncoder().encode(result.lease))),v=>v.toString(16).padStart(2,'0')).join('');
        if(!currentHardware(request)||state.hardware_control_id&&state.hardware_control_id!==control)return;
        ownedLease=result.lease;leaseOwner=request.owner;ownedControl=control;leaseDeadline=performance.now()+3000;leaseSeenActive=false;
        clearMotionConfirmation('probe-clear');clearMotionConfirmation('trial-clear');
        if(name==='hardware_trial'){
          const banner=get('service-error');
          // Another operation may have replaced the banner with the same text.
          if(trialStartError&&banner.firstChild===trialStartError){
            banner.textContent='';banner.hidden=true;
          }
          trialStartError=null;
        }
      }
      if(name==='hardware_stop')clearHardwareLease();
    }catch(e){
      if(currentHardware(request)){
        const banner=get('service-error');
        banner.textContent=e.message;banner.hidden=false;
        if(name==='hardware_trial')trialStartError=banner.firstChild;
      }
    }
    finally{if(currentHardware(request)){hardwareRequest=null;hardwarePending=false;renderHardware();}}
  }
  get('hardware-start').addEventListener('click',()=>hardwareAction('hardware_start'));
  get('probe-start').addEventListener('click',()=>hardwareAction('hardware_probe'));
  get('probe-clear').addEventListener('change',renderHardware);
  get('trial-start').addEventListener('click',()=>hardwareAction('hardware_trial'));
  get('trial-clear').addEventListener('change',renderHardware);
  get('trial-recovery').addEventListener('click',recoverTrial);
  get('trial-dismiss').addEventListener('click',dismissTrialFailure);
  get('hardware-pause').addEventListener('click',()=>hardwareAction(state?.hardware?.paused?'hardware_resume':'hardware_pause'));
  get('hardware-stop').addEventListener('click',()=>hardwareAction('hardware_stop'));
  globalStop.addEventListener('click',()=>hardwareAction('hardware_stop'));
  get('play-action').addEventListener('change',renderHardware);
  async function beat(){
    const lease=ownedLease,owner=leaseOwner;
    try{if(lease&&state)await hardwarePost({name:'hardware_keepalive',lease},{owner,token:state.csrf});}
    catch{if(ownedLease===lease&&leaseOwner===owner)clearHardwareLease();}
    finally{setTimeout(beat,200);}
  }
  beat();
  // Announce only transitions seen on this hand. A saved last frame,
  // a cancelled preview or a different device is not a new completion.
  let playingRun=null,noticeTimer;
  function clearPreviewNotice(){
    clearTimeout(noticeTimer);
    const message=get('demo-complete');
    if(message){message.hidden=true;message.textContent='';}
  }
  function resetFeedback(){
    playingRun=null;
    clearPreviewNotice();
    get('demo-problem')?.close();
  }
  let parentVisible=true;
  function feedbackVisible(){
    return parentVisible&&!document.hidden&&!document.body.classList.contains('wb-child-active')&&
      document.body.dataset.page==='library'&&get('mode-preview')?.getAttribute('aria-pressed')==='true';
  }
  function feedbackSessionChanged(){
    previewUIEpoch++;
    resetFeedback();
  }
  window.addEventListener('workbench-session-visibility',feedbackSessionChanged);
  window.addEventListener('message',event=>{
    if(window.parent===window||event.source!==window.parent||!document.referrer||
       event.origin!==new URL(document.referrer).origin||event.data?.type!=='wb-visibility'||
       typeof event.data.visible!=='boolean'||event.data.visible===parentVisible)return;
    parentVisible=event.data.visible;
    feedbackSessionChanged();
  });
  function previewProblem(message){
    if(!feedbackVisible())return;
    clearPreviewNotice();
    let box=get('demo-problem');
    if(!box){
      box=document.createElement('dialog');
      box.id='demo-problem';
      box.setAttribute('aria-labelledby','demo-problem-title');
      box.setAttribute('aria-describedby','demo-problem-message');
      box.innerHTML='<div><strong id="demo-problem-title"></strong><p id="demo-problem-message" role="alert"></p></div><button type="button" id="demo-problem-close"></button>';
      document.body.append(box);
      get('demo-problem-close').onclick=()=>box.close();
      box.addEventListener('keydown',event=>{if(event.key==='Escape')box.close();});
    }
    get('demo-problem-title').textContent=tr('预览操作未完成','Preview action failed');
    get('demo-problem-close').textContent=tr('关闭','Close');
    get('demo-problem-message').textContent=message;
    // Keep the global hardware stop accessible.
    if(!box.open)box.show();
  }
  function announcePreview(p,info){
    const visible=feedbackVisible();
    const id=visible&&info&&typeof p.run_id==='string'&&p.run_id?JSON.stringify([displayProfile(),p.run_id,p.action]):null;
    const ended=id&&playingRun===id&&info.finished;
    playingRun=id&&p.running?id:null;
    if(!id||p.running){
      if(get('demo-complete')?.hidden===false)clearPreviewNotice();
      return;
    }
    if(!ended||get('demo-problem')?.open)return;
    let message=get('demo-complete');
    if(!message){
      message=document.createElement('div');
      message.id='demo-complete';
      message.setAttribute('role','status');
      document.body.append(message);
    }
    clearTimeout(noticeTimer);
    message.hidden=false;
    message.textContent=tr('预览已完成','Preview complete');
    noticeTimer=setTimeout(clearPreviewNotice,2500);
  }
  for(const name of ['workspace-page','demonstration-mode','demonstration-profile','console-offline'])
    window.addEventListener(name,resetFeedback);
  document.addEventListener('visibilitychange',resetFeedback);
  function render(){
    const p=displayPlayback(),control=get('play-start'),next=String(pending),changed=control.dataset.pending!==next;
    control.dataset.pending=next;
    if(changed)window.dispatchEvent(new Event('demonstration-pending'));
    control.disabled=!state||pending||!get('play-action').value||window.WujiDemonstrationCatalog?.ready()!==true;
    get('play-pause').disabled=!p?.active||pending;
    get('play-stop').disabled=!p?.active||pending;
    get('play-stop').textContent=tr('停止预览','Stop preview');
    const info=window.WujiActionPicker?.previewInfo?.(p,tr);
    get('play-pause').textContent=info?.button||(p?.running?tr('暂停','Pause'):tr('继续','Resume'));
    const status=get('play-status');
    announcePreview(p,info);
    // Keep conflicting selections and missing state visible. The picker
    // already carries live progress for the selected action.
    const sameChoice=p.action===get('play-action').value&&
      (p.action!=='text_sequence'||p.text===window.WujiPerformancePayload?.().text);
    status.hidden=info ? sameChoice&&(info.finished||(p.running&&!state?.hardware?.active)) : !!state&&!p.active;
    if(!info){
      status.textContent=!state||p?.active?tr('等待预览状态','Waiting for preview status'):tr('尚未播放','Not playing');
      return;
    }
    const cycle=String(p.cycle)+(p.cycles?'/'+p.cycles:'');
    const elapsed=p.elapsed_s.toFixed(1);
    status.textContent=[sameChoice?'':info.label,info.phase,
      tr('第 '+cycle+' 轮','Cycle '+cycle),tr(elapsed+' 秒',elapsed+' s')].filter(Boolean).join(' · ');
  }
  async function send(body){
    if(!state||pending)return;
    const profile=displayProfile(),choice=window.WujiDemonstration?.revision?.(),intent=previewUIEpoch,entry=location.hash,scoped=['demo_pause','demo_resume','demo_stop'].includes(body.name),run=displayPlayback().run_id;
    if(body.name==='demo_start'&&window.WujiDemonstrationCatalog?.ready()!==true)return;body={...body,display_profile:profile};
    if(scoped){if(typeof run!=='string'||!run)return;body={...body,expected_run:run};}
    get('demo-problem')?.close();
    clearPreviewNotice();
    pending=true;render();let error='';
    try{const r=await fetch('/api/action',{method:'POST',headers:{'Content-Type':'application/json','X-Console-Token':state.csrf},body:JSON.stringify(body),signal:AbortSignal.timeout(4000)});const d=await r.json();if(!r.ok||!d.ok)throw Error(d.error||'播放操作失败');}
    catch(e){error=e.message;}
    finally{
      if(scoped||body.name==='demo_start'){
        try{
          // The shared serial poll barrier starts a read after this action.
          // An older in-flight poll cannot re-enable its previous button.
          const current=await window.WujiConnection.refresh();
          if(!current){state=null;throw Error(tr('播放状态暂时无法核对，请恢复连接后重试。','Preview status is unavailable. Reconnect and retry.'));}
          state=current;
          if(scoped&&!error&&profile===displayProfile()&&displayPlayback(current).run_id!==run)error=tr('预览已切换，请核对当前动作后重试。','The preview changed. Check the current routine and retry.');
        }catch(e){state=null;error=error||e.message;}
      }
      pending=false;
      render();
      if(error&&profile===displayProfile()&&choice===window.WujiDemonstration?.revision?.()&&
         intent===previewUIEpoch&&entry===location.hash)previewProblem(error);
    }
  }
  get('play-start').addEventListener('click',()=>send({name:'demo_start',action:get('play-action').value,speed:Number(get('play-speed').value),cycles:Number(get('play-cycles').value),...(window.WujiPerformancePayload?.()||{})}));
  get('play-pause').addEventListener('click',()=>send({name:displayPlayback().running?'demo_pause':'demo_resume'}));
  get('play-stop').addEventListener('click',()=>send({name:'demo_stop'}));
  window.addEventListener('console-state',e=>{
    const next=e.detail,owner=hardwareOwner(next);
    const ownerChanged=owner!==hardwareOwner();
    const disarm=ownerChanged||next.connection!=='connected'||next.stale!==false||
      next.hardware?.active!==false||next.recording?.active||consentScope(next)!==consentScope(state);
    if(hardwareRequest&&(hardwareRequest.owner!==owner||hardwareRequest.control&&next.hardware_control_id&&hardwareRequest.control!==next.hardware_control_id)||leaseOwner&&leaseOwner!==owner)retireHardware();
    state=next;
    if(ownedControl&&state.hardware_control_id&&state.hardware_control_id!==ownedControl)clearHardwareLease();
    if(state.hardware?.active)leaseSeenActive=true;
    else if(ownedLease&&state.hardware?.active===false&&state.hardware.stop_confirmed===true&&!state.hardware.start_pending&&(leaseSeenActive||performance.now()>leaseDeadline))clearHardwareLease();
    if(disarm||next.hardware?.probe_ready===false)clearMotionConfirmation('probe-clear');
    if(disarm||next.hardware?.trial_ready===false)clearMotionConfirmation('trial-clear');
    render();renderHardware();
  });
  window.addEventListener('console-offline',()=>{
    previewUIEpoch++;retireHardware();state=null;
    clearMotionConfirmation('probe-clear');clearMotionConfirmation('trial-clear');
    render();renderHardware();
  });
  window.addEventListener('hashchange',()=>{previewUIEpoch++;});
  window.addEventListener('demonstration-mode',()=>{previewUIEpoch++;});
  window.addEventListener('demonstration-profile',()=>{clearMotionConfirmation('trial-clear');clearMotionConfirmation('probe-clear');render();renderHardware();});
  window.addEventListener('demonstration-target',()=>{clearMotionConfirmation('trial-clear');clearMotionConfirmation('probe-clear');renderHardware();});
  window.addEventListener('demonstration-catalog',render);
  window.addEventListener('wuji-language',()=>{render();renderHardware();});
})();
