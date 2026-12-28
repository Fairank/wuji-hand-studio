(() => {
  'use strict';
  const english=()=>window.WujiLocale?window.WujiLocale.lang==='en':document.documentElement.lang==='en';
  const text=(zh,en)=>english()?en:zh;
  const fingers = ['拇指','食指','中指','无名指','小指'];
  const host = document.createElement('section');
  host.id = 'pose-console';
  host.innerHTML = `<div class="pose-heading"><div><h2>MuJoCo · 姿态同步</h2><p id="pose-message">正在载入原生手部模型</p></div><span id="render-rate">画面刷新 —</span></div>
    <div class="pose-screen" data-view-empty="true"><img id="pose-image" hidden alt="原生手部 MuJoCo 模型预览"><div id="pose-unavailable" role="status">正在载入原生手部模型</div><span id="pose-frame">正在准备画面</span></div>
    <div class="joint-legend"><strong>20个关节 · 点击定位</strong><span>灰：无反馈　橙：角度预览待核对　青：已核对同步</span></div>
    <div id="joint-grid"></div>
    <p id="pose-rate-note" class="rate-note"></p>
    <details id="joint-detail" open><summary>每关节反馈与完整性</summary><p class="rate-note"><strong id="joint-mode"></strong> 缺项：收到整帧却没有该关节；序号缺口：包括传输中缺失的整帧。统计窗口为最近1秒。</p><div class="joint-table-scroll"><table><thead><tr><th>设备关节</th><th>收到 Hz</th><th>时间戳 Hz</th><th>新鲜度 ms</th><th>缺项 / 缺口</th><th>位置 rad</th><th>速度 rad/s</th><th id="joint-effort-label">关节反馈</th></tr></thead><tbody id="joint-detail-body"></tbody></table></div></details>
    <details id="mapping-editor"><summary>核对三维关节对应 · 只影响画面</summary><p>首次连接后，逐个核对设备编号对应哪个模型关节、运动方向和零位，再勾选保存。橙色为尚待核对的角度预览，灰色为缺少对应或反馈。此设置不向灵巧手发送动作。</p><p id="mapping-device">连接设备后可配置，映射按设备分别保存。</p><div class="joint-table-scroll"><table><thead><tr><th>模型关节</th><th>设备编号</th><th>方向</th><th>偏移 rad</th><th>已核对</th></tr></thead><tbody id="mapping-rows"></tbody></table></div><button id="save-mapping" type="button" disabled>保存显示映射</button><p id="mapping-notice" role="status"></p></details>`;
  const slot = document.getElementById('visual-slot') || document.querySelector('main') || document.body;
  slot.append(host);
  const byId = id => document.getElementById(id);
  let state = null, selected = null, mappingKey = '', mappingPending = false, mappingFormContext = null, decodedImage = null,serviceOffline=false;
  let hasImage=false,lastImageMode=null,lastImageScope=null,sourceScope=null,viewStatus={kind:'loading',message:'正在载入原生手部模型'};
  const sourceKind=mode=>mode==='glove_constrained_unavailable'?'glove_constrained':mode;
  const virtualTeleoperation=()=>location.hash==='#virtual-glove';
  const demonstrationProfile=()=>document.body.dataset.page==='library'?window.WujiDemonstration?.profile()||null:null;
  const demonstrationMode=()=>document.getElementById('mode-preview')?.getAttribute('aria-pressed')==='true'?'preview':'feedback';
  function stateScope(value){
    if(!value)return null;const g=value.glove||{},feedback=g.feedback||{};
    const effortScope=frame=>[frame?.control_mode,frame?.effort_verified,!!frame?.effort_sample];
    const handScope=[value.session_generation,value.connection,value.stale,effortScope(value.latest)];
    const desired=demonstrationProfile();if(desired){const mode=demonstrationMode(),run=value.demonstration_playback?.[desired];return JSON.stringify(['demonstration',desired,mode,run?.run_id,mode==='feedback'?[window.WujiDemonstration?.selectedHand?.(),value.device_id,value.device_profile?.id,handScope]:null]);}
    return JSON.stringify([virtualTeleoperation(),virtualTeleoperation()&&idleGlove(g),value.view_source||'feedback',value.teleoperation_view_mode||'automatic',value.device_profile?.id||null,
      value.device_id||null,g.profile||null,g.session_id??null,g.glove_serial||null,g.user?.user_id??null,
      feedback.device_id||null,feedback.connection==='disconnected',g.model_provenance?.model_sha256||null,
      value.view_source==='glove'?[g.connection==='disconnected',!virtualTeleoperation()&&[feedback.stale,effortScope(feedback.latest)]]:value.view_source!=='preview'&&handScope]);
  }
  function payloadMatches(meta){
    if(!state)return false;const g=state.glove||{},target=meta.target_frame,proof=target||meta.collision_preview||{},kind=sourceKind(meta.mode);
    if(kind==='glove_preview'&&meta.ready===true||target!=null){
      if(!target||typeof target!=='object'||Array.isArray(target)||kind!=='glove_preview'
          ||target.source!=='official_sdk'||meta.view_source!=='glove'||meta.device_profile!==g.profile||target.profile!==g.profile
          ||g.profile!==state.device_profile?.id||g.connection!=='receiving'||g.busy!==true
          ||!Number.isSafeInteger(g.session_id)||g.session_id<=0||target.bridge_session_id!==g.session_id
          ||typeof g.glove_serial!=='string'||!g.glove_serial||target.glove_serial!==g.glove_serial
          ||typeof g.user?.user_id!=='string'||target.sdk_user_id!==g.user.user_id
          ||!Number.isSafeInteger(target.source_seq)||target.source_seq<0||meta.glove_seq!==target.source_seq
          ||typeof target.source_target_sha256!=='string'||!/^[0-9a-f]{64}$/.test(target.source_target_sha256)
          ||typeof target.source_context_sha256!=='string'||!/^[0-9a-f]{64}$/.test(target.source_context_sha256))return false;
    }
    const desired=demonstrationProfile();if(desired){
      if(meta.ready===true&&meta.device_profile!==desired||meta.device_profile!=null&&meta.device_profile!==desired||kind?.startsWith('glove_')||kind==='virtual_idle')return false;
      const mode=demonstrationMode();if(meta.ready===true&&(meta.view_source!==mode||meta.demonstration_profile!==desired||meta.demonstration_display!==mode))return false;
      const selected=window.WujiDemonstration?.selectedHand?.();
      if(kind==='live'&&(mode!=='feedback'||state.connection!=='connected'||state.stale!==false||state.device_profile?.id!==desired||selected!==state.device_id||meta.device_id!==selected||meta.feedback?.device_id!==selected||meta.feedback?.stale!==false))return false;
      if(kind==='demo'){const run=state.demonstration_playback?.[desired];if(mode!=='preview'||run?.active!==true||typeof run.run_id!=='string'||!run.run_id||meta.playback?.run_id!==run.run_id||meta.playback?.display_profile!==desired||meta.playback?.active!==true||typeof run.running!=='boolean'||meta.playback?.running!==run.running)return false;}
      return mode!=='feedback'||kind!=='demo';
    }
    if(virtualTeleoperation()&&['glove_live','live','demo'].includes(kind))return false;
    if(kind==='virtual_idle'&&(!virtualTeleoperation()||!idleGlove(g)||meta.view_source!=='glove'||meta.device_profile!==state.device_profile?.id))return false;
    if(kind?.startsWith('glove_')&&g.connection==='disconnected')return false;
    if(kind==='glove_live'&&(g.feedback?.connection==='disconnected'||meta.feedback?.connection==='disconnected'))return false;
    if(kind==='live'&&state.connection==='disconnected')return false;
    const matches=(value,current)=>value==null||value===current;
    return matches(meta.device_profile,state.device_profile?.id)&&matches(meta.view_source,virtualTeleoperation()?'glove':state.view_source)
      &&matches(proof.profile,g.profile)&&matches(proof.bridge_session_id,g.session_id)&&matches(proof.glove_serial,g.glove_serial)
      &&matches(meta.feedback?.device_id,kind==='glove_live'?g.feedback?.device_id:state.device_id);
  }
  // Match VirtualPoseSource even when a stopped session retains its identity.
  function idleGlove(g){return !g.busy&&(g.connection==null||g.connection==='disconnected'||g.connection==='error');}
  function imageScope(meta){
    const proof=meta?.target_frame||meta?.collision_preview||{};
    return JSON.stringify([sourceScope,sourceKind(meta?.mode),meta?.device_profile??null,meta?.view_source??null,
      proof.profile??null,proof.bridge_session_id??null,proof.glove_serial??null,proof.sdk_user_id??null,
      proof.source_context_sha256??null,meta?.feedback?.device_id??null]);
  }
  // A finite demo can finish between the state read, render and image decode.
  // Keep only the already painted preview while the two readers catch up.
  function waitingForFinalPose(meta){
    const shown=viewStatus.meta;
    if(!hasImage||viewStatus.kind!=='ready'||shown?.mode!=='demo'||
       !Number.isFinite(viewStatus.paintedAt)||performance.now()-viewStatus.paintedAt>=750)return false;
    const profile=demonstrationProfile();
    if(!profile||demonstrationMode()!=='preview'||lastImageScope!==imageScope(shown)||
       meta.device_profile!==profile||meta.demonstration_profile!==profile||
       meta.demonstration_display!=='preview'||meta.view_source!=='preview'||meta.device_id!=null)return false;
    const last=shown.playback,run=state.demonstration_playback?.[profile],frame=meta.playback;
    if(last?.running!==true||!last.run_id||!last.action||!Number.isSafeInteger(last.cycles)||last.cycles<1||
       !Number.isFinite(last.duration_s)||last.duration_s<=0)return false;
    const end=last.duration_s*last.cycles;
    const same=p=>p?.active===true&&p.hardware_motion===false&&p.display_profile===profile&&
      p.run_id===last.run_id&&p.action===last.action&&p.cycles===last.cycles&&p.duration_s===last.duration_s&&
      Number.isFinite(p.elapsed_s)&&p.elapsed_s>=0&&(p.running===true?p.elapsed_s<end:p.running===false&&p.elapsed_s===end);
    if(!same(last)||!same(run)||!same(frame))return false;
    const pending=meta.mode==='loading'&&meta.ready===false&&meta.demo_final_pending===true&&frame.running;
    const outOfStep=meta.mode==='demo'&&meta.ready===true&&frame.running!==run.running;
    if(!pending&&!outOfStep)return false;
    if(run.running&&!viewStatus.refreshRequested){
      viewStatus.refreshRequested=true;
      window.WujiConnection?.refresh?.().catch(()=>{});
    }
    return true;
  }
  function discardImage(){hasImage=false;lastImageMode=null;lastImageScope=null;byId('pose-image').removeAttribute('src');}
  function syncSource(next){
    const key=stateScope(next),sameService=!serviceOffline&&state?.csrf===next?.csrf;
    // A selection is local to its model and reader. A late display-only
    // acknowledgement must not highlight the same index on another hand.
    const identity=JSON.stringify([next?.session_generation,next?.device_id,next?.device_profile?.id,
      next?.connection,next?.view_source,next?.glove?.session_id]);
    const mapping=JSON.stringify([next?.mapping_device_id,next?.mapping?.map(m=>[m.index,m.nid,m.verified,m.sign,m.offset])]);
    const ownerChanged=!sameService||identity!==selectionOwner;
    // The server labels a model index. A new mapping or transient loss of
    // feedback retires measured data, but the current reader keeps that index.
    const mappingChanged=mapping!==displayMapping;
    if(ownerChanged||mappingChanged||next?.stale!==state?.stale)selectionRequest=null;
    if(ownerChanged)selectJoint(null);
    selectionOwner=identity;displayMapping=mapping;
    state=next;serviceOffline=false;if(key===sourceScope&&!ownerChanged&&!mappingChanged)return;
    sourceScope=key;viewRevision++;viewRequest?.abort();if(decodedImage)decodedImage.src='';
    discardImage();clearJoints();viewStatus={kind:'loading',message:text('正在准备画面','Preparing view'),meta:null};renderStatus();
    // An in-flight read wakes its replacement in finally. An idle lane can start now.
    if(viewVisible)scheduleView();
  }
  const cells = [];
  let selectionOwner=null,selectionRequest=null,displayMapping=null;
  function selectJoint(index){
    selected=index;
    cells.forEach((c,i)=>{
      c.button.classList.toggle('selected',i===index);
      c.button.setAttribute('aria-pressed',String(i===index));
    });
    window.WujiPoseWorkspace?.select(index);
  }
  for (let f=0;f<5;f++) {
    const column = document.createElement('div'); column.className='finger-column';
    const h=document.createElement('h3');h.textContent=fingers[f];column.append(h);
    for(let j=0;j<4;j++) {
      const index=f*4+j, button=document.createElement('button');button.type='button';button.className='joint-tile';
      const name=document.createElement('span');name.textContent=`${index+1} · J${j}`;
      const value=document.createElement('strong');value.textContent='—';
      const status=document.createElement('small');status.textContent='待核对';
      const bar=document.createElement('progress');bar.max=1100;bar.hidden=true;
      button.append(name,value,status,bar);button.setAttribute('aria-label',`${fingers[f]} 模型关节 J${j} 定位`);
      button.addEventListener('click',async()=>{
        if(serviceOffline||!state?.csrf)return;
        const request=selectionRequest={};
        try{
          await action({name:'display_selected',index});
          if(selectionRequest===request&&!serviceOffline)selectJoint(index);
        }catch(e){
          if(selectionRequest===request&&!serviceOffline)byId('mapping-notice').textContent=e.message;
        }
      });
      cells.push({button,value,status,bar});column.append(button);
    }
    byId('joint-grid').append(column);
  }
  async function action(body) {
    if(serviceOffline||!state?.csrf)throw new Error('本机控制服务未连接');
    const response=await fetch('/api/action',{method:'POST',headers:{'Content-Type':'application/json','X-Console-Token':state.csrf},body:JSON.stringify(body),signal:AbortSignal.timeout(4000)});
    const result=await response.json();if(!response.ok||!result.ok)throw new Error(result.error||'操作未完成');
  }
  const fmt=(v,d=0)=>typeof v==='number'&&Number.isFinite(v)?v.toFixed(d):'—';
  function messageText(message){
    const raw=String(message||''),value=window.WujiLocale?.notice?.(raw)??raw;if(!english())return value;
    const known={'正在载入原生手部模型':'Loading the native hand model','正在载入原生左手模型':'Loading the native left-hand model','正在载入原生右手模型':'Loading the native right-hand model',
      '三维画面暂不可用':'3D view unavailable','画面尚未就绪':'Waiting for a rendered frame','本机服务连接中断':'Local service disconnected',
      '画面请求超时，请检查本机控制服务':'View request timed out; check the local service','画面连接中断，请检查本机控制服务':'View connection interrupted; check the local service',
      '三维渲染已中断，画面不再代表当前姿态':'Rendering stopped; the image no longer represents the current pose',
      '模型预览 · 等待连接与关节对应核对':'Model preview · Waiting for connection and joint mapping',
      '实机同步 · 等待真实关节反馈':'Hand feedback · Waiting for measured joints','动作预览 · 请先选择并播放动作':'Action preview · Choose an action to play',
      '手套遥操作 · 实际灵巧手反馈':'Hand feedback','手套映射目标 · 非实测反馈':'Preview','手套遥操作 · 等待新鲜数据':'Waiting for fresh data','实机反馈已过期':'Hand feedback is stale'};
    if(known[value])return known[value];
    return value.replace(/^三维模型加载失败[：:]/,'Model loading failed: ')
      .replace(/^(\d+)\/20关节由实测反馈驱动$/,'$1/20 joints driven by measured feedback')
      .replace(/^(\d+)\/20实机角度预览 · 关节对应待核对$/,'$1/20 measured angle previews · Joint mapping unverified')
      .replace(/^仿真动作预览 · /,'Action preview · ').replace(/ · 播放中$/,' · Playing').replace(/ · 已暂停或完成$/,' · Paused or finished');
  }
  function renderStatus(){
    const meta=viewStatus.meta,image=byId('pose-image'),notice=byId('pose-unavailable'),screen=host.querySelector('.pose-screen');
    const ready=viewStatus.kind==='ready';image.hidden=!hasImage;image.classList.toggle('view-stale',hasImage&&!ready);
    screen.dataset.viewEmpty=String(!hasImage);screen.dataset.viewStatus=viewStatus.kind;
    const message=messageText(ready?meta.message:viewStatus.message);
    byId('pose-message').textContent=message;
    notice.hidden=ready;notice.textContent=message||(!ready?text('等待手部画面','Waiting for the hand view'):'');
    byId('render-rate').textContent=ready?(english()?`MuJoCo rendering ${fmt(meta.render_hz,1)} fps`:`MuJoCo 渲染 ${fmt(meta.render_hz,1)} 帧/秒`):text('画面刷新 —','Rendering —');
    const source=meta?.mode||lastImageMode,constrained=source==='glove_constrained'||source==='glove_constrained_unavailable',glove=constrained||source==='glove_preview'||source==='glove_live';
    byId('pose-frame').title=constrained?text('显示姿态经过官方模型的几何约束；SDK 原始目标与实机指令未修改，不代表实物避碰。','The displayed pose uses geometry constraints from the official model. Original SDK targets and hardware commands are unchanged; this does not establish collision avoidance on hardware.') : '';
    byId('pose-frame').textContent=glove?(source==='glove_live'?text('实机反馈','Hand feedback'):constrained?text('映射预览 · 碰撞约束','Mapping preview · Collision constrained'):text('映射预览','Mapping preview'))+(ready?'':hasImage?text(' · 已过期',' · Stale'):viewStatus.kind==='loading'?text(' · 正在载入',' · Loading'):text(' · 暂不可用',' · Unavailable')):
      !ready?(hasImage?text('画面过期 · 不代表当前姿态','Stale image · Not the current pose'):viewStatus.kind==='loading'?text('正在准备画面','Preparing view'):text('尚无画面','No image received')):
      meta.mode==='demo'?text('动作预览 · 非实测反馈','Action preview · Not measured feedback'):meta.source_seq==null?text('模型预览 · 未接收实机姿态','Model preview · No measured hand pose'):
      english()?`Hand feedback frame ${meta.source_seq} · Chart and pose use the same frame`:`实机反馈帧 ${meta.source_seq} · 图表与姿态使用同一帧`;
    if(virtualTeleoperation()&&state?.glove?.stream?.fresh!==true)byId('pose-frame').textContent=text('虚拟手 · 未收到手套数据','Virtual hand · No glove data received');
  }
  function clearVisual(message,kind='error',meta=null) {
    // Stale frames belong to an exact source scope, never just a display mode.
    const nextMeta=meta||viewStatus.meta;
    if(!nextMeta||!payloadMatches(nextMeta)||lastImageScope!==imageScope(nextMeta))discardImage();
    viewStatus={kind,message,meta:nextMeta};renderStatus();
    clearJoints();
  }
  function clearJoints(){
    for(const c of cells){c.value.textContent='—';c.status.textContent=text('无新反馈','No fresh feedback');c.bar.hidden=true;c.button.title='';c.button.classList.remove('live','provisional');}
    byId('joint-detail-body').replaceChildren();
    detailRows.clear();
    window.WujiPoseWorkspace?.clear();
    labelEffort(null);
  }
  // Presentation only. The controller owns mode readback, motion gates and limits.
  window.WujiJointFeedback=Object.freeze({describe:describeEffort,control:describeControl,read:readEffort});
  function frameDeadline(meta,started,deadline){
    if(!Object.hasOwn(meta,'frame_age_ms')&&!Object.hasOwn(meta,'frame_timeout_ms'))return deadline;
    const age=meta.frame_age_ms,timeout=meta.frame_timeout_ms;
    if(typeof age!=='number'||!Number.isFinite(age)||age<0||typeof timeout!=='number'||!Number.isFinite(timeout)||timeout<=0)throw Error(text('画面时间信息无效，等待新画面','Invalid frame timing; waiting for a fresh view'));
    return Math.min(deadline,started+timeout-age);
  }
  function frameExpired(){return Object.assign(Error(text('画面已过期，等待新画面','Frame expired; waiting for a fresh view')),{name:'TimeoutError'});}
  function describeEffort(frame,profile){
    const empty={mode:'',blocked:'',unit:'',field:null,label:text('关节反馈','Joint feedback')};
    if(!frame||!['hand2_left','hand2_right'].includes(profile))return empty;
    const mode=frame.control_mode;
    if(mode==='mit'||mode==='Mit'||mode==='legacy'){
      return {mode:mode==='legacy'?text('旧版 SDK','Legacy SDK'):'MIT',blocked:'',field:'effort_A',unit:'A',label:text('电流 A','Current A')};
    }
    if(mode==='mit_v2'||mode==='MitV2'){
      return {mode:'MIT_V2',blocked:'',field:'effort_Nm',unit:'N·m',label:text('力矩 N·m','Torque N·m')};
    }
    const torque=mode==='position'||mode==='Position';
    const name=torque?'Position':mode==='off'?'Off':
      mode==='unavailable'?'Unavailable (255)':text('模式未知','Unknown mode');
    const reason=torque?text('位置模式仅支持反馈','Position mode supports feedback only'):
      text('控制模式未确认','Control mode is unverified');
    return {mode:name,field:torque?'effort_Nm':'effort_raw',unit:torque?'N·m':'',
      label:torque?text('力矩 N·m','Torque N·m'):text('原始值（单位未知）','Raw (unit unknown)'),
      blocked:name+' · '+reason+text('，实机试动、播放和跟随不可用。',' · Hardware tests, playback and following unavailable.')};
  }
  function describeControl(frame,profile,hardware){
    const r=describeEffort(frame,profile);
    if(!['hand2_left','hand2_right'].includes(profile)||r.blocked)return r;
    const mode=hardware?.control_mode,unit=hardware?.effort_unit;
    const config=hardware?.commissioning_policy;
    if(r.mode==='MIT_V2'){
      const limit=config?.torque_limit_Nm;
      const valid=['MitV2','mit_v2'].includes(mode)&&['N·m','N*m'].includes(unit)&&
        Number.isFinite(limit)&&limit>0&&hardware.torque_limit_Nm===limit&&
        Number.isFinite(config.kp)&&config.kp>0&&Number.isFinite(config.kd)&&config.kd>=0;
      return {...r,blocked:valid?'':text('MIT_V2 控制模式或力矩参数未核实，实机动作不可用。','MIT_V2 mode or torque settings unverified. Hardware motion unavailable.')};
    }
    if(!frame||mode!=null&&!['mit','Mit','legacy','Legacy'].includes(mode)||unit!=null&&unit!=='A'){
      return {...r,blocked:text('控制模式与反馈未匹配，实机动作不可用。','Control mode and feedback do not match. Hardware motion unavailable.')};
    }
    return r;
  }
  function readEffort(frame,profile,owner=frame){
    const r=describeEffort(frame,profile),live=frame?.joints||[];
    if(!r.unit||frame?.effort_verified!==false&&owner?.effort_verified!==false)return {...r,joints:live};
    const sample=frame?.effort_sample,raw={...r,joints:live,field:'effort_raw',unit:'',
      label:text('原始值（单位未知）','Raw (unit unknown)')};
    if(!sample||sample.control_mode!==frame.control_mode||!Number.isSafeInteger(sample.seq)||sample.seq<0||
      !Number.isSafeInteger(frame.seq)||sample.seq>=frame.seq||!Number.isFinite(sample.host_s)||sample.host_s<0||
      !Number.isFinite(frame.host_s)||frame.host_s<sample.host_s||frame.host_s-sample.host_s>.25||
      owner?.effort_verified===false&&(!owner.effort_sample||!Number.isFinite(owner.host_s)||owner.host_s-sample.host_s>.25)||
      !Array.isArray(sample.joints)||sample.joints.length!==live.length||!live.length)return raw;
    const required=new Set(live.map(j=>j.nid));
    for(const j of sample.joints){
      if(!Number.isInteger(j?.nid)||!required.delete(j.nid)||!Number.isFinite(j[r.field])||
        j.effort_raw!=null||(r.unit==='A'?j.effort_Nm:j.effort_A)!=null)return raw;
    }
    // This older sample supplies effort only. Position and velocity remain live.
    return {...r,joints:sample.joints,delay:Math.round((frame.host_s-sample.host_s)*1000)};
  }
  function labelEffort(frame,profile,owner){
    const readout=readEffort(frame,profile,owner);
    byId('joint-effort-label').textContent=readout.label;
    const message=(readout.blocked||readout.mode)+(readout.delay==null?'':text(' · 已核验值早 ',' · Verified reading precedes frame by ')+readout.delay+' ms');
    byId('joint-mode').textContent=message?message+' · ':'';
    return readout;
  }
  function decodeFrame(image,signal,deadline){
    return new Promise((resolve,reject)=>{
      let timer,settled=false;
      const finish=(fn,value)=>{if(settled)return;settled=true;clearTimeout(timer);signal?.removeEventListener('abort',abort);fn(value);};
      const abort=()=>finish(reject,Object.assign(Error(text('画面请求已结束','View request ended')),{name:'AbortError'}));
      const remaining=deadline-performance.now();
      if(signal?.aborted){abort();return;}if(remaining<=0){finish(reject,frameExpired());return;}
      signal?.addEventListener('abort',abort,{once:true});timer=setTimeout(()=>finish(reject,frameExpired()),remaining);
      Promise.resolve().then(()=>image.decode()).then(()=>finish(resolve),error=>finish(reject,error));
    }).catch(error=>{image.src='';throw error;});
  }
  // Keep the same row nodes for keyboard focus and scroll anchoring. A
  // change of source clears this cache before any new frame can paint.
  const detailRows=new Map();
  async function showFrame(payload, current, started=performance.now(), deadline=started+2500, signal=null) {
    if(!current())return;
    const meta=payload?.meta||{},service=typeof state?.csrf==='string'&&state.csrf?state.csrf:null;
    const trusted=service&&payload?.service_token===service,matched=trusted&&payloadMatches(meta);
    if(trusted&&(!matched||meta.demo_final_pending===true)&&waitingForFinalPose(meta))return;
    if(!matched){discardImage();clearVisual(text('设备已切换，等待新画面','Device changed; waiting for a new view'),'unavailable',meta);return;}
    const scope=imageScope(meta);
    if(hasImage&&lastImageScope!==scope){discardImage();viewStatus={kind:'loading',message:text('正在准备画面','Preparing view'),meta};renderStatus();}
    if(meta.mode==='glove_live'&&(meta.feedback?.stale!==false||meta.source_seq==null)){clearVisual(meta.message||'实机反馈已过期','stale',meta);return;}
    if(meta.ready!==true||typeof payload.image!=='string'||!payload.image){clearVisual(meta.message||'画面尚未就绪',meta.mode==='loading'?'loading':meta.mode==='error'?'error':meta.mode==='stale'?'stale':'unavailable',meta);return;}
    const expires=frameDeadline(meta,started,deadline);if(performance.now()>=expires)throw frameExpired();
    const image=byId('pose-image');
    // Only skip pixel work. A new camera angle can change the JPEG even at rest.
    const reuse=virtualTeleoperation()&&meta.mode==='virtual_idle'&&hasImage&&lastImageScope===scope&&
      viewStatus.kind==='ready'&&image.complete&&image.naturalWidth>0&&image.getAttribute('src')===payload.image;
    if(!reuse){
      const decoded=new Image();decodedImage=decoded;decoded.src=payload.image;
      try{await decodeFrame(decoded,signal,expires);}catch(error){if(['AbortError','TimeoutError'].includes(error.name))throw error;throw new Error(text('画面图像无法解码：','View image could not be decoded: ')+String(error.message||error));}finally{if(decodedImage===decoded)decodedImage=null;}
    }
    if(!current())return;
    const inScope=state?.csrf===service&&scope===imageScope(meta);
    if(!inScope||!payloadMatches(meta)){
      if(inScope&&waitingForFinalPose(meta))return;
      discardImage();clearVisual(text('设备已切换，等待新画面','Device changed; waiting for a new view'),'unavailable',meta);return;
    }
    if(performance.now()>=expires)throw frameExpired();
    if(!reuse)image.src=payload.image;
    hasImage=true;lastImageMode=meta.mode;lastImageScope=scope;viewStatus={kind:'ready',meta};
    if(meta.mode==='demo')viewStatus.paintedAt=performance.now();
    renderStatus();
    // The dock hides both diagnostics. A floating panel still needs them.
    if(virtualTeleoperation()&&byId('joint-grid').closest?.('#page-glove'))return;
    const rates=new Map((meta.feedback?.joint_rates||[]).map(r=>[r.nid,r]));
    const owner=meta.mode==='glove_live'?state.glove?.feedback:state;
    const latest=owner?.connection==='connected'&&owner.stale===false&&meta.feedback?.stale===false&&
      owner.device_id&&meta.feedback.device_id===owner.device_id&&meta.feedback.latest?.control_mode===owner.latest?.control_mode?
      meta.feedback.latest:null;
    const effort=labelEffort(latest,meta.device_profile,owner?.latest);
    const effortByNid=new Map(effort.joints.map(j=>[j.nid,j]));
    const readings=new Map((latest?.joints||[]).map(r=>[r.nid,r]));
    const showPosition=window.WujiPoseWorkspace?.positionMode();
    for(const j of meta.joints||[]) {
      const c=cells[j.index],live=['live','provisional'].includes(j.status);
      const rate=live&&Number.isFinite(j.hz)?`${fmt(j.hz)} Hz`:'—';
      if(!showPosition&&c.value.textContent!==rate)c.value.textContent=rate;
      c.status.textContent=live?(english()?`ID ${j.nid}${j.status==='provisional'?' · Unverified':''}`:`编号 ${j.nid}${j.status==='provisional'?' · 待核对':''}`):({demo:text('编排姿态','Preview pose'),unmapped:text('待核对','Unverified'),stale:text('无新反馈','No fresh feedback'),out_of_range:text('角度超出模型范围','Angle outside model range')}[j.status]||text('待核对','Unverified'));
      c.button.classList.toggle('provisional',j.status==='provisional');
      c.button.classList.toggle('live',live);c.bar.hidden=!live||j.hz==null;if(!c.bar.hidden)c.bar.value=j.hz;
      if(!showPosition)c.button.title=english()?`${c.button.getAttribute('aria-label')}, ${c.status.textContent}, received ${rate}`:`${j.label}，${c.status.textContent}，回报率 ${rate}`;
    }
    const rows=[];
    for(const r of rates.values()) {
      const q=readings.get(r.nid),tr=detailRows.get(r.nid)||document.createElement('tr');
      detailRows.set(r.nid,tr);
      const values=[String(r.nid),fmt(r.host_hz),fmt(r.device_hz),fmt(r.age_ms,1),`${r.missing_in_received_frames??'—'} / ${r.missing_stream_slots??'—'}`,fmt(q?.position_rad,3),fmt(q?.velocity_rad_s,3),fmt(effort.field&&effortByNid.get(r.nid)?.[effort.field],3)];
      values.forEach((value,i)=>{
        let td=tr.children[i];
        if(!td){td=document.createElement('td');tr.append(td);}
        if(td.textContent!==value)td.textContent=value;
      });
      rows.push(tr);
    }
    for(const nid of detailRows.keys())if(!rates.has(nid))detailRows.delete(nid);
    if(!rows.length){const tr=document.createElement('tr'),td=document.createElement('td');td.colSpan=8;td.textContent=text('尚无实机数据','No measured hand data');tr.append(td);rows.push(tr);}
    const body=byId('joint-detail-body');
    if(rows.length!==body.children.length||rows.some((tr,i)=>tr!==body.children[i]))body.replaceChildren(...rows);
    window.WujiPoseWorkspace?.frame({meta,latest,readings,rates,effort,effortByNid,selected,detailRows});
  }
  function mappingContext(value){
    if(value?.connection!=='connected'||typeof value.csrf!=='string'||!value.csrf
        ||!Number.isSafeInteger(value.session_generation)||value.session_generation<=0
        ||typeof value.device_id!=='string'||!value.device_id
        ||typeof value.device_profile?.id!=='string'||!/^hand[12]_(left|right)$/.test(value.device_profile.id))return null;
    return {service_token:value.csrf,session_generation:value.session_generation,device_id:value.device_id,profile:value.device_profile.id};
  }
  function currentMappingSave(ticket){return mappingPending===ticket&&!serviceOffline&&mappingKey===ticket.key&&JSON.stringify(mappingContext(state))===JSON.stringify(ticket.context);}
  function mappingForm(next) {
    const nids=(next.joint_rates||[]).map(r=>r.nid).sort((a,b)=>a-b);
    const context=mappingContext(next),key=JSON.stringify([context,nids]),sameForm=key===mappingKey;
    if(!sameForm){mappingKey=key;mappingFormContext=context;mappingPending=false;byId('mapping-notice').textContent='';}
    byId('save-mapping').disabled=serviceOffline||!context||next.stale||!!mappingPending;
    if(sameForm)return;
    byId('mapping-device').textContent=next.device_id?`已连接设备 · ${nids.length}个已观测关节`:'连接设备后可配置，映射按设备分别保存。';
    const same=next.mapping_device_id===next.device_id;
    const saved=new Map((same?next.mapping:[]).map(e=>[e.index,e]));
    const rows=[];
    for(let index=0;index<20;index++) {
      const tr=document.createElement('tr'),label=document.createElement('td');label.textContent=`${index+1} · ${fingers[Math.floor(index/4)]} J${index%4}`;tr.append(label);
      const select=document.createElement('select');select.dataset.field='nid';select.setAttribute('aria-label',label.textContent+' 设备编号');
      select.add(new Option('待核对',''));for(const nid of nids)select.add(new Option(String(nid),String(nid)));
      const sign=document.createElement('select');sign.dataset.field='sign';sign.setAttribute('aria-label',label.textContent+' 方向');sign.add(new Option('正向','1'));sign.add(new Option('反向','-1'));
      const offset=document.createElement('input');offset.type='number';offset.step='.01';offset.min='-7';offset.max='7';offset.value='0';offset.dataset.field='offset';offset.setAttribute('aria-label',label.textContent+' 偏移');
      const check=document.createElement('input');check.type='checkbox';check.dataset.field='verified';check.setAttribute('aria-label',label.textContent+' 已核对');
      const e=saved.get(index);if(e){select.value=String(e.nid);sign.value=String(e.sign);offset.value=String(e.offset);check.checked=e.verified===true;}
      for(const control of [select,sign,offset,check]){const td=document.createElement('td');td.append(control);tr.append(td);}rows.push(tr);
    }
    byId('mapping-rows').replaceChildren(...rows);
  }
  byId('save-mapping').addEventListener('click',async()=>{
    if(mappingPending||serviceOffline||!mappingFormContext)return;
    const ticket={key:mappingKey,context:{...mappingFormContext}};
    mappingPending=ticket;byId('save-mapping').disabled=true;
    try {
      const entries=[];
      [...byId('mapping-rows').rows].forEach((row,index)=>{
        const get=field=>row.querySelector(`[data-field="${field}"]`);
        if(!get('verified').checked)return;
        if(get('nid').value==='')throw new Error(`第${index+1}个模型关节尚未选择设备编号`);
        entries.push({index,nid:Number(get('nid').value),sign:Number(get('sign').value),offset:Number(get('offset').value),verified:true});
      });
      await action({name:'display_mapping',entries,expected_context:ticket.context});if(currentMappingSave(ticket))byId('mapping-notice').textContent=`已保存${entries.length}个显示对应，没有发送灵巧手动作。`;
    }catch(e){if(currentMappingSave(ticket))byId('mapping-notice').textContent=e.message;}
    finally{if(mappingPending===ticket){mappingPending=false;if(state)mappingForm(state);else byId('save-mapping').disabled=true;}}
  });
  window.addEventListener('console-state',event=>{syncSource(event.detail);mappingForm(state);});
  window.addEventListener('console-offline',()=>{serviceOffline=true;mappingPending=false;byId('mapping-notice').textContent='';viewRevision++;viewRequest?.abort();if(decodedImage)decodedImage.src='';byId('save-mapping').disabled=true;clearVisual('本机服务连接中断');});
  function updateLabels(){
    byId('pose-rate-note').textContent=text('回报率按每个关节实际收到的数据统计。虚拟手套映射预览目标为每秒 25 帧，其他画面为每秒 20 帧。',
      'Joint rates reflect received data. Rendering targets 25 fps for virtual glove mapping and 20 fps for other views.');
    renderStatus();
  }
  window.addEventListener('wuji-language',updateLabels);
  updateLabels();
  // Display work only. Device feedback and all control keepalives use separate lanes.
  const embedded=new URLSearchParams(location.search).get('embedded')==='1';
  let parentVisible=true,viewVisible=false,viewTimer=0,viewRequest=null,viewPolling=false,viewRevision=0;
  function visible(){return parentVisible&&!document.hidden&&host.getClientRects().length>0&&getComputedStyle(host).visibility!=='hidden';}
  function scheduleView(delay=0){clearTimeout(viewTimer);if(!viewPolling&&visible())viewTimer=setTimeout(pollView,delay);}
  function syncView(){
    const next=visible();if(next===viewVisible)return;
    viewVisible=next;viewRevision++;clearTimeout(viewTimer);
    if(!next){viewRequest?.abort();if(decodedImage)decodedImage.src='';}
    else scheduleView();
  }
  async function pollView(){
    if(viewPolling||!visible()){syncView();return;}
    const started=performance.now();viewPolling=true;const revision=viewRevision,scope=sourceScope,controller=new AbortController();viewRequest=controller;
    const timeout=setTimeout(()=>controller.abort(),2500),current=()=>!serviceOffline&&revision===viewRevision&&scope===sourceScope&&visible();
    try{const desired=demonstrationProfile(),url=desired?'/api/view?profile='+encodeURIComponent(desired)+'&display='+demonstrationMode():virtualTeleoperation()?'/api/view?teleoperation=preview':'/api/view';const r=await fetch(url,{cache:'no-store',signal:controller.signal});if(!r.ok){let detail='';try{detail=(await r.json()).error||'';}catch{}throw Error('HTTP '+r.status+(detail?' · '+detail:''));}const payload=await r.json();if(current())await showFrame(payload,current,started,started+2500,controller.signal);}
    catch(error){if(current())clearVisual(error.name==='AbortError'?'画面请求超时，请检查本机控制服务':String(error.message||'画面连接中断，请检查本机控制服务'),error.name==='TimeoutError'?'stale':'error');}
    finally{
      clearTimeout(timeout);if(viewRequest===controller)viewRequest=null;viewPolling=false;
      const budget=virtualTeleoperation()&&viewStatus.kind==='ready'&&viewStatus.meta?.mode==='glove_preview'?40:50;
      if(visible())scheduleView(revision===viewRevision?Math.max(0,budget-(performance.now()-started)):0);
      else syncView();
    }
  }
  const updateVisibility=()=>queueMicrotask(()=>{if(!serviceOffline)syncSource(state);syncView();});
  window.addEventListener('workspace-page',updateVisibility);window.addEventListener('workbench-session-visibility',updateVisibility);
  for(const event of ['demonstration-profile','demonstration-target','demonstration-mode'])window.addEventListener(event,updateVisibility);
  window.addEventListener('hashchange',updateVisibility);window.addEventListener('resize',updateVisibility);document.addEventListener('visibilitychange',syncView);
  new ResizeObserver(updateVisibility).observe(host);
  window.addEventListener('message',event=>{
    if(!embedded||event.source!==window.parent||!document.referrer||event.origin!==new URL(document.referrer).origin||event.data?.type!=='wb-visibility'||typeof event.data.visible!=='boolean')return;
    parentVisible=event.data.visible;syncView();
  });
  updateVisibility();
})();
