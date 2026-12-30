/* The camera, SDK and control leases live on the host. The browser sends only
 * choices and exact owner receipts. No image or joint target is sent upstream. */
(()=>{
  'use strict';
  const sides=['left','right'];
  const selected=side=>side==='both'?sides:sides.filter(s=>s===side);
  const visibleSide=(side,name)=>selected(side).includes(name);
  const idOK=id=>typeof id==='string'&&/^[a-f0-9]{32}$/.test(id);
  const count=n=>Number.isSafeInteger(n)&&n>=0;
  const newRun=()=>Array.from(crypto.getRandomValues(new Uint8Array(16)),v=>v.toString(16).padStart(2,'0')).join('');
  function current(run,prev,v){
    return idOK(run)&&v?.run===run&&count(v.revision)&&count(v.seq)&&
      (!prev||(v.revision>=prev.revision&&v.seq>=prev.seq));
  }
  function validFrame(h){
    return !!h&&Number.isFinite(h.score)&&h.score>=.8&&h.score<=1&&
      Array.isArray(h.landmarks)&&h.landmarks.length===21&&h.landmarks.every(p=>Array.isArray(p)&&p.length===2&&
        p.every(n=>Number.isFinite(n)&&n>=.005&&n<=.995))&&
      Array.isArray(h.q)&&h.q.length===20&&h.q.every(Number.isFinite);
  }
  function targetsFor(v,side){
    if(!Array.isArray(v?.targets))return [];
    const found=[];
    for(const name of selected(side)){
      const matches=v.targets.filter(row=>row?.side===name);
      if(matches.length!==1)continue;
      const target=matches[0];
      if(target.profile==='hand2_'+name&&count(target.generation)&&['Mit','MitV2'].includes(target.mode)&&
         ['serial','mode','workspace','service'].every(key=>typeof target[key]==='string'&&target[key].trim()))found.push(target);
    }
    return found;
  }
  function followPlan(v){
    if(!v||!current(v.run,null,v)||!v.seq||v.status!=='preview'||v.active!==false||v.ready!==true||!Array.isArray(v.hands))return null;
    const wanted=selected(v.side),targets=targetsFor(v,v.side);
    if(!wanted.length||targets.length!==wanted.length||
       ['serial','workspace'].some(key=>new Set(targets.map(t=>t[key])).size!==wanted.length))return null;
    for(const side of wanted){
      const matches=v.hands.filter(h=>h?.side===side);
      if(matches.length!==1||!validFrame(matches[0]))return null;
    }
    return {targets,key:JSON.stringify([v.run,v.revision,v.side,targets])};
  }
  if(typeof window==='undefined'){
    module.exports={followPlan,current,validFrame,newRun,visibleSide};return;
  }
  const params=new URLSearchParams(location.search);
  if(window.top!==window||params.get('embedded')==='1'||params.has('task_view'))return;
  const $=id=>document.getElementById(id);
  const page=$('page-glove');
  if(!page||!$('glove-mode-panel'))return;
  const t=(zh,en)=>window.WujiLocale?.lang==='en'?en:zh;
  const label=name=>name==='left'?t('左手','Left'):name==='right'?t('右手','Right'):t('双手','Both');
  const set=(id,value)=>{const el=$(id);if(el.textContent!==value)el.textContent=value;};
  const bars={amplitude:[.1,1,.5],sensitivity:[.5,1.5,1],smoothing:[0,.85,.4]};
  const group=document.createElement('div');
  group.id='vision-source';group.setAttribute('role','group');
  group.innerHTML=`<button type="button" id="vision-source-glove" aria-controls="glove-mode-panel"></button>
    <button type="button" id="vision-source-camera" aria-controls="vision-panel"></button>`;
  page.querySelector('.page-heading').append(group);
  const pane=document.createElement('section');
  pane.id='vision-panel';pane.hidden=true;pane.setAttribute('aria-labelledby','vision-source-camera');
  pane.innerHTML=`
    <div class="vision-preview">
      <div class="vision-toolbar">
        <label for="vision-index" id="vision-index-label"></label>
        <select id="vision-index"><option value=""></option>${Array.from({length:10},(_,n)=>'<option value="'+n+'"></option>').join('')}</select>
        <div id="vision-side" role="group">${[...sides,'both'].map(s=>'<button type="button" id="vision-'+s+'"></button>').join('')}</div>
        <button type="button" id="vision-open" class="primary"></button>
      </div>
      <div class="vision-displays">
        <section class="vision-display" aria-labelledby="vision-video-label">
          <header><strong id="vision-video-label"></strong><span id="vision-rate"></span></header>
          <div class="vision-video">
            <canvas id="vision-frame" hidden></canvas>
            <div id="vision-prompt">
              <svg viewBox="0 0 36 36" aria-hidden="true"><rect x="3" y="9" width="20" height="18" rx="4"/><path d="M23 15l8-5q2-1 2 1v14q0 2-2 1l-8-5"/></svg>
              <span id="vision-camera-note"></span>
            </div>
          </div>
        </section>
        <section class="vision-display" aria-labelledby="vision-retarget-label">
          <header><strong id="vision-retarget-label"></strong><span>WUJI Hand 2</span></header>
          <div class="vision-models">
            ${sides.map(name=>`<div class="vision-model" id="vision-model-${name}">
              <img id="vision-pose-${name}" alt="" draggable="false" hidden>
              <span class="vision-model-empty" id="vision-missing-${name}"></span>
              <span class="vision-score" id="vision-score-${name}"></span>
            </div>`).join('')}
          </div>
        </section>
      </div>
      <div class="vision-tuning">${Object.entries(bars).map(([key,[min,max,value]])=>`
        <div class="vision-tune">
          <label id="vision-${key}-label" for="vision-${key}"></label>
          <output id="vision-${key}-out" for="vision-${key}"></output>
          <input id="vision-${key}" type="range" min="${min}" max="${max}" value="${value}" step=".01">
        </div>`).join('')}</div>
      <div class="vision-caption"><span id="vision-indicator" role="status"></span><span id="vision-privacy"></span></div>
    </div>
    <div class="vision-real">
      <div class="vision-target"><h3 id="vision-real-title"></h3><div id="vision-targets"></div></div>
      <div class="vision-actions">
        <label><input type="checkbox" id="vision-clear"><span id="vision-confirm"></span></label>
        <button type="button" class="primary" id="vision-follow"></button>
        <button type="button" id="vision-stop" class="danger" hidden></button>
      </div>
    </div>
    <p id="vision-problem" role="alert" hidden></p>`;
  page.append(pane);
  const box=$('vision-clear'),open=$('vision-open'),follow=$('vision-follow'),stop=$('vision-stop');
  const camera=$('vision-index'),frame=$('vision-frame'),ctx=frame.getContext('2d');
  const config=()=>Object.fromEntries(Object.keys(bars).map(k=>[k,Number($('vision-'+k).value)]));
  const settingsMatch=v=>Object.entries(config()).every(([k,n])=>v?.settings?.[k]===n);
  const activePage=()=>document.body.dataset.page==='glove'&&!page.hidden&&!document.hidden;
  let cameraMode=false,token='',blocked=false,side='right',consent='',message='',route='';
  let owner=null,snapshot=null,action='',epoch=0,sample=0,drawn=0,imageId=0,rate=0,rateStart=0,rateFrames=0;
  const isOwner=o=>o===owner&&o?.token===token&&cameraMode&&activePage();
  const facts=()=>snapshot?.run===owner?.run&&owner?snapshot:null;
  const busy=()=>snapshot?.active===true||snapshot?.status==='stopping'||action==='follow'||action==='stop';
  const fresh=()=>drawn>0&&performance.now()-sample<340;
  function forget(){box.checked=false;consent='';}
  function plan(){
    const v=facts();
    if(!selected(side).every(name=>{
      const model=$('vision-pose-'+name);
      return !model.hidden&&model.naturalWidth>0;
    }))return null;
    return !action&&owner&&isOwner(owner)&&v?.side===side&&settingsMatch(v)&&fresh()&&!blocked?followPlan(v):null;
  }
  function outputs(){
    for(const [k,n] of Object.entries(config())){
      const value=k==='sensitivity'?n.toFixed(2)+'×':Math.round(n*100)+'%';
      set('vision-'+k+'-out',value);$('vision-'+k).setAttribute('aria-valuetext',value);
    }
  }
  function translate(){
    group.setAttribute('aria-label',t('跟随方式','Input source'));
    $('vision-side').setAttribute('aria-label',t('跟随侧别','Tracked hands'));
    const copy={
      'source-glove':['手套跟随','Glove tracking'],'source-camera':['相机跟随','Camera tracking'],
      'index-label':['摄像头','Camera'],'video-label':['镜像画面','Mirrored video'],'retarget-label':['映射预览','Target preview'],
      'amplitude-label':['动作幅度','Range'],'sensitivity-label':['灵敏度','Sensitivity'],'smoothing-label':['平滑度','Smoothing'],
      'real-title':['实机跟随','Physical follow'],'privacy':['本机识别 · 视频不上传','On-device processing · No video upload'],
      confirm:['已核对目标，周围已清空','Targets verified and workspace clear'],follow:['开始实机跟随','Start following'],stop:['停止跟随','Stop following']
    };
    for(const [key,values] of Object.entries(copy))set('vision-'+key,t(...values));
    for(const key of [...sides,'both'])set('vision-'+key,label(key));
    for(const opt of camera.options)opt.textContent=opt.value?t('摄像头 ','Camera ')+opt.value:t('自动选择','Automatic');
    outputs();render();
  }
  function render(){
    page.dataset.teleopSource=cameraMode?'camera':'glove';
    $('vision-source-glove').setAttribute('aria-pressed',String(!cameraMode));
    $('vision-source-camera').setAttribute('aria-pressed',String(cameraMode));
    $('vision-source-camera').disabled=blocked&&!cameraMode;
    $('vision-source-camera').title=blocked?t('请先停止手套跟随并断开手套。','Stop and disconnect the glove first.'):'';
    pane.hidden=!cameraMode;
    if(!cameraMode)return;
    const v=facts(),held=!!owner,known=!!snapshot?.run,locked=busy(),pending=action!==''||locked;
    const state=action==='open'?'starting':action==='close'?'closing':action==='status'?'checking':snapshot?.status||'idle';
    const ready=held&&fresh()&&v?.ready===true;
    open.disabled=!token||state==='stopping'||['close','status'].includes(action)||(!known&&!held&&blocked);
    open.classList.toggle('primary',!known&&!held);
    set('vision-open',action==='close'||state==='stopping'?t('正在关闭…','Closing…'):held?t('关闭相机','Close camera'):known?t('释放相机','Release camera'):t('打开相机','Open camera'));
    camera.disabled=known||held||!!action;
    for(const key of [...sides,'both']){
      const b=$('vision-'+key);b.disabled=pending||known&&!held;b.setAttribute('aria-pressed',String(side===key));
    }
    for(const key of Object.keys(bars))$('vision-'+key).disabled=pending||known&&!held;
    const p=plan();
    if(consent!==p?.key)forget();
    box.disabled=!p;follow.disabled=!p||!box.checked||consent!==p.key;
    stop.hidden=!(held&&locked);stop.disabled=!held||action==='stop'||action==='close';
    follow.hidden=!stop.hidden;
    const statuses={
      checking:t('正在核对相机状态','Checking camera'),idle:t('打开相机即可预览，无需连接设备。','Open the camera to preview without hardware.'),
      starting:t('正在启动相机和本地识别…','Starting camera and local tracking…'),
      preview:ready?t('识别稳定 · 仅预览','Tracking · Preview only'):t('请将所选手掌完整置于画面中。','Keep the selected hand or hands fully in frame.'),
      following:t('已请求跟随，请核对设备反馈 · 丢失追踪将停止','Follow requested. Check hand feedback. Stops on tracking loss.'),
      stopping:t('正在核对实机停止状态…','Verifying hardware stop…'),closing:t('正在释放相机…','Releasing camera…'),
      error:t('相机跟随不可用','Camera tracking unavailable')
    };
    const orphan=known&&!held&&!action;
    const status=!token?t('工作台服务未连接','Workbench offline'):orphan&&state==='stopping'?statuses.closing:orphan?t('相机已被占用，可释放后重试。','Camera in use. Release it before retrying.'):
      action==='follow'?t('正在核对实机启动状态…','Verifying hardware start…'):action==='stop'?statuses.stopping:statuses[state];
    set('vision-indicator',status||statuses.error);
    $('vision-indicator').dataset.state=locked?'active':ready?'ready':'idle';
    set('vision-rate',fresh()&&rate?rate+' fps':'');
    set('vision-camera-note',state==='starting'?t('等待相机画面','Waiting for video'):held||known||action||!token?t('暂无实时画面','No live video'):t('相机已关闭','Camera off'));
    for(const name of sides){
      $('vision-model-'+name).hidden=!visibleSide(side,name);
      const hand=fresh()?v?.hands?.find(h=>h.side===name):null;
      set('vision-score-'+name,label(name)+(Number.isFinite(hand?.score)?' · '+Math.round(hand.score*100)+'%':''));
      set('vision-missing-'+name,!hand?t('等待手掌进入画面','Waiting for a hand'):!hand.q?t('正在识别','Tracking'):t('等待三维预览','Waiting for 3D preview'));
    }
    const targets=targetsFor(snapshot,side);
    const detail=targets.length?targets.map(row=>label(row.side)+'  ·  '+row.serial+'  ·  '+row.mode).join('\n'):
      held?t('请在设备页接入对应的 Hand 2，等待 MIT 或 MIT_V2 模式就绪。','Connect the matching Hand 2 on Devices and wait for MIT or MIT_V2.'):
      t('打开相机后核对已接入的 Hand 2。','Open the camera to check connected Hand 2 devices.');
    set('vision-targets',detail+(targets.length&&targets.length<selected(side).length?t('\n请接入另一侧 Hand 2。','\nConnect the other Hand 2.'):''));
    const problem=message||(state==='following'&&held?'':snapshot?.message)||'';
    set('vision-problem',window.WujiLocale?.notice?.(problem)||problem);
    $('vision-problem').hidden=!problem;
  }
  function clearModel(name){
    const img=$('vision-pose-'+name);img.hidden=true;img.removeAttribute('src');
    $('vision-missing-'+name).hidden=false;
  }
  function clearVideo(){
    imageId++;frame.hidden=true;ctx.clearRect(0,0,frame.width,frame.height);
    $('vision-prompt').hidden=false;
    for(const name of sides)clearModel(name);
    sample=drawn=rate=rateStart=rateFrames=0;
    forget();
  }
  function skeleton(h){
    const w=frame.width,H=frame.height;
    const pts=h.landmarks.map(([x,y])=>[x*w,y*H]),r=Math.max(2,w/210);
    ctx.beginPath();
    for(const chain of [[0,1,2,3,4],[0,5,6,7,8],[5,9,10,11,12],[9,13,14,15,16],[13,17,18,19,20],[17,0]]){
      ctx.moveTo(...pts[chain[0]]);
      for(const i of chain.slice(1))ctx.lineTo(...pts[i]);
    }
    ctx.strokeStyle='#101923aa';ctx.lineWidth=1.45*r;ctx.stroke();
    ctx.strokeStyle=h.side==='left'?'#6be6c7':'#88ccff';ctx.lineWidth=.9*r;ctx.stroke();
    ctx.fillStyle='white';
    for(const p of pts){ctx.beginPath();ctx.arc(...p,r,0,2*Math.PI);ctx.fill();}
  }
  function draw(o,v){
    if(!v.image||!v.seq||v.seq<=drawn)return;
    const ticket=++imageId,img=new Image(),received=performance.now();
    img.onload=()=>{
      if(ticket!==imageId||!isOwner(o)||v.side!==side||!settingsMatch(v)||facts()?.revision!==v.revision||performance.now()-received>280)return;
      if(img.width!==frame.width||img.height!==frame.height){frame.width=img.width;frame.height=img.height;}
      ctx.drawImage(img,0,0);
      for(const name of sides){
        const h=v.hands?.find(item=>item.side===name);
        if(!h||!visibleSide(side,name)){clearModel(name);continue;}
        if(validFrame(h))skeleton(h);
        if(validFrame(h)&&h.preview){
          const model=$('vision-pose-'+name);
          model.src='data:image/jpeg;base64,'+h.preview;
          model.hidden=false;$('vision-missing-'+name).hidden=true;
        }else clearModel(name);
      }
      frame.hidden=false;$('vision-prompt').hidden=true;
      drawn=v.seq;sample=received;
      if(!rateStart)rateStart=received;
      rateFrames++;
      if(received-rateStart>900){rate=Math.round(rateFrames*1000/(received-rateStart));rateFrames=0;rateStart=received;}
      render();
    };
    img.onerror=()=>{if(ticket===imageId&&isOwner(o)){clearVideo();render();}};
    img.src='data:image/jpeg;base64,'+v.image;
  }
  async function send(csrf,body){
    if(!csrf)throw Error(t('服务未连接','Service offline'));
    const releasing=body.name==='close';
    const response=await fetch('/api/vision',{method:'POST',cache:'no-store',credentials:'same-origin',keepalive:releasing,
      headers:{'Content-Type':'application/json','X-Console-Token':csrf},body:JSON.stringify(body),
      signal:AbortSignal.timeout(body.name==='read'?1250:12000)});
    const data=await response.json();
    if(!response.ok||data?.ok!==true||!data.vision)throw Error(data?.error||t('相机操作未完成','Camera operation failed'));
    return data.vision;
  }
  async function status(){
    if(owner||action||!cameraMode||!token||!activePage())return;
    const own=++epoch;
    action='status';render();
    try{
      const v=await send(token,{name:'status'});
      if(own===epoch){
        snapshot=v;
        if(v.status==='stopping')watchClose(v.run,own);
      }
    }catch(e){if(own===epoch)message=e.message;}
    finally{if(own===epoch){action='';render();}}
  }
  function release(o){
    return send(o.token,{name:'close',run:o.run});
  }
  function watchClose(run,own){
    // A close acknowledges a stop request. Only a subsequent status can
    // confirm disposal of the old detector and SDK subprocesses.
    setTimeout(()=>{
      if(own===epoch&&snapshot?.run===run&&!owner)void status();
    },240);
  }
  async function closeCamera(reason='',explicit=false){
    const o=owner||(explicit&&idOK(snapshot?.run)?{run:snapshot.run,token}:null);
    const currentEpoch=++epoch;owner=null;action=o?'close':'';
    snapshot=null;message=reason;clearVideo();render();
    if(!o)return;
    clearTimeout(o.timer);
    try{
      const v=await release(o);
      if(currentEpoch===epoch){
        snapshot=v;
        if(v.status==='stopping')watchClose(v.run,currentEpoch);
      }
    }catch(e){
      if(currentEpoch===epoch){
        message=t('关闭状态未确认，请核对相机与实机。','Close unconfirmed. Check camera and hand. ')+e.message;
        snapshot={run:o.run,status:'error'};
      }
    }finally{if(currentEpoch===epoch){action='';render();}}
  }
  function update(o,v){
    if(v.run!==o.run)throw Error(v.message||t('相机会话已更换，请重新打开。','Camera session changed. Open again.'));
    if(!current(o.run,facts(),v))return;
    if(v.revision!==facts()?.revision)clearVideo();
    snapshot=v;
    if(v.status==='error'||v.status==='stopping'){
      owner=null;action='';clearVideo();
      if(v.status==='stopping')watchClose(o.run,epoch);
    }
    else if(v.side===side&&settingsMatch(v))draw(o,v);
    render();
  }
  async function read(o){
    if(!isOwner(o))return;
    try{
      const v=await send(o.token,{name:'read',run:o.run,after:drawn});
      if(!isOwner(o))return;
      update(o,v);
      if(o===owner)o.timer=setTimeout(()=>read(o),42);
    }catch(e){
      if(o===owner)void closeCamera(e.message);
    }
  }
  async function openCamera(){
    if(!token||!activePage()||!cameraMode||owner||action||blocked)return;
    const o={token,run:newRun()};
    owner=o;epoch++;action='open';snapshot=null;message='';clearVideo();render();
    try{
      const v=await send(o.token,{name:'open',run:o.run,camera:camera.value===''?null:Number(camera.value),side,settings:config()});
      if(!isOwner(o)){
        // A close can reach the host before the in-flight open. Retire
        // only the exact run this view created, even after navigation.
        await release(o).catch(()=>{});return;
      }
      if(!current(o.run,null,v))throw Error(t('相机启动状态未核对','Camera start unverified'));
      action='';update(o,v);void read(o);
    }catch(e){
      if(o===owner)void closeCamera(e.message);
      else await release(o).catch(()=>{});
    }
  }
  async function mutate(name,payload={}){
    const o=owner,v=facts();
    if(!o||!isOwner(o)||!v||action)return;
    action=name;message='';forget();render();
    try{
      const result=await send(o.token,{name,run:o.run,revision:v.revision,...payload});
      if(isOwner(o))update(o,result);
    }catch(e){
      if(o!==owner)return;
      // A missing reply is not proof that an action was rejected.
      void closeCamera(e.message);
    }finally{if(o===owner){action='';render();}}
  }
  function stopFollow(){
    if(!owner||!busy())return;
    if(action==='follow')void closeCamera();
    else if(!action)void mutate('stop');
  }
  function configure(){
    if(action||busy())return;
    forget();clearVideo();render();
    if(owner)void mutate('configure',{side,settings:config()});
  }
  function changeMode(enabled){
    if(cameraMode===enabled||enabled&&(blocked||!activePage()))return;
    cameraMode=enabled;route=location.hash;
    if(enabled){render();void status();}
    else void closeCamera();
  }
  function resetService(next){
    // A service change invalidates every read, close and open receipt. A late
    // close must not publish old ownership under the replacement token.
    const prior=owner;
    epoch++;owner=null;token=next;snapshot=null;action='';message='';
    if(prior){
      clearTimeout(prior.timer);
      void release(prior).catch(()=>{});
    }
    clearVideo();render();
  }
  $('vision-source-camera').onclick=()=>changeMode(true);
  $('vision-source-glove').onclick=()=>changeMode(false);
  for(const key of [...sides,'both']){
    $('vision-'+key).onclick=()=>{if(key!==side&&!action&&!busy()){side=key;configure();}};
  }
  for(const key of Object.keys(bars)){
    const input=$('vision-'+key);
    input.oninput=()=>{forget();outputs();render();};
    input.onchange=configure;
  }
  for(const name of sides)$('vision-pose-'+name).onerror=()=>clearModel(name);
  open.onclick=()=>{if(!open.disabled){if(owner||snapshot?.run)void closeCamera('',true);else void openCamera();}};
  box.onchange=()=>{consent=box.checked?plan()?.key||'':'';render();};
  follow.onclick=()=>{
    const p=plan();
    if(!follow.disabled&&p&&box.checked&&p.key===consent)void mutate('follow',{targets:p.targets,workspace_clear:true});
    else {forget();render();}
  };
  stop.onclick=stopFollow;
  $('global-motion-stop')?.addEventListener('click',stopFollow,true);
  window.addEventListener('wuji-language',translate);
  window.addEventListener('console-state',event=>{
    const state=event.detail;
    const next=typeof state?.csrf==='string'?state.csrf:'';
    const changed=token!==next;
    if(changed)resetService(next);
    const nextBlocked=!!(state?.glove?.busy||state?.glove?.follow_unconfirmed||state?.glove?.hardware?.active);
    if(nextBlocked&&cameraMode)changeMode(false);
    if(changed||nextBlocked!==blocked){blocked=nextBlocked;render();if(changed)void status();}
  });
  window.addEventListener('console-offline',()=>resetService(''));
  window.addEventListener('workspace-page',()=>{
    if(cameraMode&&(!activePage()||route!==location.hash))changeMode(false);
  });
  document.addEventListener('visibilitychange',()=>{
    if(!cameraMode)return;
    if(document.hidden)void closeCamera();
    else void status();
  });
  window.addEventListener('pagehide',()=>{if(cameraMode)void closeCamera();});
  window.addEventListener('pageshow',()=>{if(cameraMode)void status();});
  setInterval(()=>{if(owner&&drawn&&!fresh()){clearVideo();render();}},100);
  translate();
})();
