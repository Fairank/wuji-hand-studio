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
  const rounded=n=>Math.round(n*1000)/1000;
  const clamp=n=>Math.min(1,Math.max(0,n));
  // The displayed JPEG and screen points already share the same mirrored coordinates.
  function framePoint(rect,w,h,x,y,clip=false){
    const scale=Math.min(rect.width/w,rect.height/h);
    if(!(scale>0&&w>0&&h>0))return null;
    const u=(x-rect.left-rect.width/2)/(w*scale)+.5;
    const v=(y-rect.top-rect.height/2)/(h*scale)+.5;
    if(!Number.isFinite(u)||!Number.isFinite(v)||(!clip&&(u<0||u>1||v<0||v>1)))return null;
    return [rounded(clamp(u)),rounded(clamp(v))];
  }
  function regionFrom([x,y],[u,v]){
    if(rounded(Math.abs(x-u))<.2||rounded(Math.abs(y-v))<.2)return null;
    return [Math.min(x,u),Math.min(y,v),Math.max(x,u),Math.max(y,v)];
  }
  function stepRegion(region,key,resize){
    const i=['ArrowLeft','ArrowRight'].includes(key)?0:1;
    const delta=(key==='ArrowRight'||key==='ArrowDown') ? .05 : -.05;
    const next=region.slice();
    if(resize)next[i+2]=rounded(Math.max(next[i]+.2,clamp(next[i+2]+delta)));
    else{
      const shift=Math.min(1-next[i+2],Math.max(-next[i],delta));
      next[i]=rounded(next[i]+shift);
      next[i+2]=rounded(next[i+2]+shift);
    }
    return next;
  }
  function sameSettings(local,remote){
    return Object.entries(local).every(([k,n])=>k==='region'?
      JSON.stringify(n)===JSON.stringify(remote?.[k]):remote?.[k]===n);
  }
  function verified(v,wanted){
    return v.stats?.streak===5&&Array.isArray(v.stats.verified)&&v.stats.verified.length===wanted.length&&
      wanted.every(name=>v.stats.verified.includes(name));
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
    if(!verified(v,wanted)||typeof v.settings?.adaptive!=='boolean'||
       !['amplitude','sensitivity','smoothing','thumbScale','fingerScale'].every(k=>Number.isFinite(v.settings[k])))return null;
    const r=v.settings.region;
    if(r!==null&&(!Array.isArray(r)||r.length!==4||!r.every(n=>Number.isFinite(n)&&n>=0&&n<=1)||
       r[2]-r[0]<.2-1e-9||r[3]-r[1]<.2-1e-9))return null;
    if(!wanted.length||targets.length!==wanted.length||
       ['serial','workspace'].some(key=>new Set(targets.map(t=>t[key])).size!==wanted.length))return null;
    for(const side of wanted){
      const matches=v.hands.filter(h=>h?.side===side);
      if(matches.length!==1||!validFrame(matches[0]))return null;
      if(r&&!matches[0].landmarks.every(([x,y])=>x>=r[0]&&y>=r[1]&&x<=r[2]&&y<=r[3]))return null;
    }
    return {targets,key:JSON.stringify([v.run,v.revision,v.side,targets,v.settings])};
  }
  if(typeof window==='undefined'){
    module.exports={followPlan,current,validFrame,newRun,visibleSide,framePoint,regionFrom,stepRegion,sameSettings};return;
  }
  const params=new URLSearchParams(location.search);
  if(window.top!==window||params.get('embedded')==='1'||params.has('task_view'))return;
  const $=id=>document.getElementById(id);
  const page=$('page-glove');
  if(!page||!$('glove-mode-panel'))return;
  const t=(zh,en)=>window.WujiLocale?.lang==='en'?en:zh;
  const label=name=>name==='left'?t('左手','Left'):name==='right'?t('右手','Right'):t('双手','Both');
  const set=(id,value)=>{const el=$(id);if(el.textContent!==value)el.textContent=value;};
  const bars={amplitude:[.1,1,.5],sensitivity:[.5,1.5,1],smoothing:[0,.85,.4],thumbScale:[.85,1.15,1],fingerScale:[.85,1.15,1]};
  const slider=key=>{
    const [min,max,value]=bars[key];
    return `<div class="vision-tune">
      <label id="vision-${key}-label" for="vision-${key}"></label>
      <output id="vision-${key}-out" for="vision-${key}"></output>
      <input id="vision-${key}" type="range" min="${min}" max="${max}" value="${value}" step=".01">
    </div>`;
  };
  // Landmark order matches the tracking model. The guide has no pose, frame
  // or consent state and disappears as soon as a camera session starts.
  function palmGuide(name){
    const points=[[119,219],[80,190],[56,159],[31,143],[12,117],
      [76,118],[64,80],[57,54],[51,29],[111,107],[106,63],[104,32],[102,6],
      [144,111],[149,71],[153,44],[157,20],[173,125],[188,99],[197,79],[206,62]];
    const path=indices=>indices.map(i=>points[i].join(',')).join(' ');
    return `<svg class="vision-guide" data-hand="${name}" viewBox="0 0 218 232" fill="none" aria-hidden="true">
      <polygon points="${path([0,1,5,9,13,17])}" fill="currentColor" opacity=".055"/>
      <g stroke="currentColor" stroke-width="2.2" stroke-linejoin="round" opacity=".78">
        ${[[0,1,2,3,4],[5,6,7,8],[9,10,11,12],[13,14,15,16],[17,18,19,20],[1,5,9,13,17,0]].map(ids=>`<polyline points="${path(ids)}"/>`).join('')}
        <path d="M76 118 119 219 144 111 M111 107 119 219" opacity=".38" stroke-width="1.3"/>
      </g>
      ${points.map(([x,y],i)=>`<circle cx="${x}" cy="${y}" r="${i%4?3.7:5}" fill="${i%4?'var(--guide-paper)':'currentColor'}" stroke="currentColor" stroke-width="2"/>`).join('')}
    </svg>`;
  }
  const group=document.createElement('div');
  group.id='vision-source';group.setAttribute('role','group');
  group.innerHTML=`<button type="button" id="vision-source-glove" aria-controls="glove-mode-panel"></button>
    <button type="button" id="vision-source-camera" aria-controls="vision-panel"></button>`;
  page.querySelector('.page-heading').append(group);
  const pane=document.createElement('section');
  pane.id='vision-panel';pane.hidden=true;pane.setAttribute('aria-labelledby','vision-source-camera');
  pane.innerHTML=`
    <div class="vision-preview">
      <div class="vision-idle" hidden>
        <div class="vision-idle-state" id="vision-off"></div>
        <div class="vision-guides">${sides.map(palmGuide).join('')}</div>
        <div class="vision-local">
          <svg viewBox="0 0 24 24" aria-hidden="true"><rect x="5" y="10" width="14" height="11" rx="2.8"/><path d="M8 10V7a4 4 0 1 1 8 0v3m-4 4v3"/></svg>
          <span id="vision-local-label"></span>
        </div>
      </div>
      <div class="vision-toolbar">
        <div class="vision-devices">
          <label for="vision-index" id="vision-index-label"></label>
          <select id="vision-index" disabled></select>
          <button type="button" id="vision-refresh" disabled>
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M20 5v6h-6M4 19v-6h6M20 11a8 8 0 0 0-14-4M4 13a8 8 0 0 0 14 4"/></svg>
          </button>
        </div>
        <div class="vision-hand-field">
          <span id="vision-hand-label"></span>
          <div id="vision-side" role="group">${[...sides,'both'].map(s=>'<button type="button" id="vision-'+s+'"></button>').join('')}</div>
        </div>
        <button type="button" id="vision-adjust" aria-controls="vision-tuning" aria-expanded="false">
          <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 7h4m5 0h9M3 17h9m5 0h4"/><circle cx="9.5" cy="7" r="2.5"/><circle cx="14.5" cy="17" r="2.5"/></svg>
          <span id="vision-adjust-label"></span>
          <svg viewBox="0 0 24 24" aria-hidden="true"><path d="m6 9 6 6 6-6"/></svg>
        </button>
        <button type="button" id="vision-open" class="primary">
          <svg viewBox="0 0 24 24" aria-hidden="true"><rect x="2" y="5" width="14" height="14" rx="3"/><path d="m16 10 5-3q1-.5 1 1v8q0 1.5-1 1l-5-3"/></svg>
          <span id="vision-open-label"></span>
        </button>
      </div>
      <div class="vision-displays">
        <section class="vision-display" aria-labelledby="vision-video-label">
          <header><strong id="vision-video-label"></strong><span id="vision-rate"></span>
            <div class="vision-zone">
              <button type="button" id="vision-region" aria-controls="vision-frame" aria-pressed="false">
                <svg viewBox="0 0 18 18" aria-hidden="true"><path d="M6 2H2v4m10-4h4v4M2 12v4h4m10-4v4h-4"/><rect x="6" y="6" width="6" height="6" rx="1"/></svg>
                <span id="vision-region-label"></span>
              </button>
              <button type="button" id="vision-full" hidden></button>
            </div>
          </header>
          <div class="vision-video">
            <canvas id="vision-frame" hidden></canvas>
            <div id="vision-prompt">
              <svg viewBox="0 0 36 36" aria-hidden="true"><rect x="3" y="9" width="20" height="18" rx="4"/><path d="M23 15l8-5q2-1 2 1v14q0 2-2 1l-8-5"/></svg>
              <span id="vision-camera-note"></span>
            </div>
          </div>
        </section>
        <section class="vision-display" aria-labelledby="vision-retarget-label">
          <header><strong id="vision-retarget-label"></strong><span id="vision-stability"></span></header>
          <div class="vision-models">
            ${sides.map(name=>`<div class="vision-model" id="vision-model-${name}">
              <img id="vision-pose-${name}" alt="" draggable="false" hidden>
              <span class="vision-model-empty" id="vision-missing-${name}"></span>
              <span class="vision-score" id="vision-score-${name}"></span>
            </div>`).join('')}
          </div>
        </section>
      </div>
      <div id="vision-tuning" hidden>
      <div class="vision-tuning">
        ${['amplitude','sensitivity','smoothing'].map(slider).join('')}
        <button type="button" id="vision-more" aria-controls="vision-options" aria-expanded="false"><span id="vision-more-label"></span>
          <svg viewBox="0 0 14 14" aria-hidden="true"><path d="m3 5 4 4 4-4"/></svg>
        </button>
      </div>
      <div id="vision-options" hidden>
        ${slider('thumbScale')}${slider('fingerScale')}
        <label><input type="checkbox" id="vision-adaptive" checked><span id="vision-adaptive-label"></span></label>
        <button type="button" id="vision-defaults"></button>
        <p id="vision-option-note" hidden></p>
      </div>
      </div>
      <div class="vision-caption"><span id="vision-indicator" role="status"></span><span id="vision-quality"></span><span id="vision-privacy"></span></div>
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
  const idleGuide=pane.querySelector('.vision-idle'),guides=[...idleGuide.querySelectorAll('.vision-guide')];
  const box=$('vision-clear'),open=$('vision-open'),follow=$('vision-follow'),stop=$('vision-stop');
  const camera=$('vision-index'),frame=$('vision-frame'),ctx=frame.getContext('2d');
  const adaptive=$('vision-adaptive'),regionButton=$('vision-region'),full=$('vision-full');
  let region=null,draft=null,drag=null,tooSmall=false;
  const config=()=>({...Object.fromEntries(Object.keys(bars).map(k=>[k,Number($('vision-'+k).value)])),adaptive:adaptive.checked,region});
  const settingsMatch=v=>sameSettings(config(),v?.settings);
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
    return !draft&&!action&&owner&&isOwner(owner)&&v?.side===side&&settingsMatch(v)&&fresh()&&!blocked?followPlan(v):null;
  }
  function outputs(){
    for(const k of Object.keys(bars)){
      const n=Number($('vision-'+k).value);
      const value=k==='sensitivity'?n.toFixed(2)+'×':Math.round(n*100)+'%';
      $('vision-'+k).style.setProperty('--level',100*(n-bars[k][0])/(bars[k][1]-bars[k][0])+'%');
      set('vision-'+k+'-out',value);$('vision-'+k).setAttribute('aria-valuetext',value);
    }
  }
  const refresh=$('vision-refresh');
  let devices=[],choice='',listing=false,inventory=0,refreshTimer,inventoryError='';
  let readingDevices=false,refreshQueued=false;
  // Only the host knows the ordering used by DirectShow. Never substitute
  // a browser device ID or open a stream just to obtain friendly names.
  function showDevices(){
    const rows=[];
    const automatic=listing?t('正在查找…','Searching…'):devices.length?t('自动选择','Automatic'):t('未发现摄像头','No cameras found');
    rows.push(new Option(automatic,''));
    const names=devices.map(row=>row.name);
    for(const row of devices){
      const duplicate=names.indexOf(row.name)!==names.lastIndexOf(row.name);
      rows.push(new Option(duplicate?row.name+' · '+(row.index+1):row.name,row.id));
    }
    if(devices.length&&choice&&!devices.some(row=>row.id===choice)){
      const missing=new Option(t('请重新选择摄像头','Reselect camera'),choice);
      missing.disabled=true;rows.unshift(missing);
    }
    camera.replaceChildren(...rows);
    camera.value=devices.length?choice:'';
    camera.title=camera.selectedOptions[0]?.textContent||'';
  }
  function invalidateDevices(){
    inventory++;listing=false;refreshQueued=false;clearTimeout(refreshTimer);
  }
  function canList(){
    return cameraMode&&activePage()&&token&&!blocked&&!owner&&!snapshot?.run&&!action;
  }
  async function listCameras(){
    if(!canList())return;
    // The host has one enumerator. A hot-plug during a slow scan replaces
    // its result and queues one fresh scan after the worker has exited.
    clearTimeout(refreshTimer);
    if(readingDevices){
      inventory++;refreshQueued=true;listing=true;render();return;
    }
    readingDevices=true;
    const req=++inventory;
    listing=true;inventoryError='';showDevices();render();
    try{
      const result=await send(token,{name:'cameras'});
      if(req!==inventory||!canList())return;
      const ids=new Set(),indices=new Set();
      if(!Array.isArray(result.cameras)||result.cameras.length>48)throw Error(t('无法核对相机列表','Invalid camera list'));
      for(const row of result.cameras){
        if(!row||typeof row.id!=='string'||!/^[a-f0-9]{64}$/.test(row.id)||ids.has(row.id)||
           !Number.isInteger(row.index)||row.index<0||row.index>255||indices.has(row.index)||
           typeof row.name!=='string'||!row.name.trim()||row.name.length>160)
          throw Error(t('相机信息已变化，请刷新','Camera details changed. Refresh the list.'));
        ids.add(row.id);indices.add(row.index);
      }
      devices=result.cameras;
      if(choice&&!ids.has(choice))choice='missing';
    }catch(e){
      if(req!==inventory)return;
      devices=[];inventoryError=e.message;
    }finally{
      readingDevices=false;
      if(refreshQueued){
        refreshQueued=false;
        if(canList())void listCameras();
        else{listing=false;render();}
      }else if(req===inventory){listing=false;showDevices();render();}
    }
  }
  refresh.onclick=()=>{if(!refresh.disabled)void listCameras();};
  camera.onchange=()=>{
    if(camera.disabled)return;
    choice=camera.value;camera.title=camera.selectedOptions[0]?.textContent||'';
    region=null;message='';forget();render();
  };
  navigator.mediaDevices?.addEventListener?.('devicechange',()=>{
    if(!canList())return;
    invalidateDevices();listing=true;render();
    refreshTimer=setTimeout(listCameras,350);
  });
  function translate(){
    group.setAttribute('aria-label',t('跟随方式','Input source'));
    $('vision-side').setAttribute('aria-label',t('跟随侧别','Tracked hands'));
    const copy={
      'source-glove':['手套跟随','Glove tracking'],'source-camera':['相机跟随','Camera tracking'],
      'local-label':['本机识别','Processed locally'],
      'hand-label':['跟随侧别','Tracked hands'],'adjust-label':['动作调节','Motion settings'],
      'index-label':['摄像头','Camera'],'video-label':['镜像画面','Mirrored video'],'retarget-label':['映射预览','Target preview'],
      'amplitude-label':['动作幅度','Range'],'sensitivity-label':['灵敏度','Sensitivity'],'smoothing-label':['平滑度','Smoothing'],
      'more-label':['高级调节','Advanced'],'thumbScale-label':['拇指比例','Thumb scale'],'fingerScale-label':['其余四指比例','Finger scale'],
      'adaptive-label':['自适应平滑','Adaptive smoothing'],defaults:['恢复默认','Reset tuning'],
      'option-note':['先张手，再握拳、对指，微调比例并核对预览。自适应平滑在快速动作时减少延迟。','Check an open hand, fist and pinch before adjusting proportions. Adaptive smoothing reduces lag during quick movements.'],
      full:['清除','Clear'],
      'real-title':['实机跟随','Physical follow'],'privacy':['本机识别 · 视频不上传','On-device processing · No video upload'],
      confirm:['已核对本人手势、设备及安全空间','My pose, devices and workspace are verified'],follow:['开始实机跟随','Start following'],stop:['停止跟随','Stop following']
    };
    full.setAttribute('aria-label',t('清除识别区域，恢复全画面','Clear tracking area and use full frame'));
    regionButton.title=t('框选操作区域，避开机械手和显示器。方向键移动，Shift 加方向键调整大小，回车确认，Esc 取消。','Exclude robots and screens. Arrows move the box. Shift + arrows resize. Enter saves, Esc cancels.');
    $('vision-rate').title=t('识别帧率和处理耗时，不含实机响应','Tracking rate and processing time, excluding hardware response');
    for(const name of sides)$('vision-score-'+name).title=t('左右手分类置信度','Handedness confidence');
    for(const [key,values] of Object.entries(copy))set('vision-'+key,t(...values));
    for(const key of [...sides,'both'])set('vision-'+key,label(key));
    $('vision-adaptive').parentElement.title=$('vision-option-note').textContent;
    refresh.title=t('刷新摄像头列表','Refresh cameras');
    refresh.setAttribute('aria-label',refresh.title);
    showDevices();
    outputs();render();
  }
  function guidance(stats){
    const unverified=selected(side).filter(s=>!Array.isArray(stats?.verified)||!stats.verified.includes(s));
    const which=unverified.length===1?label(unverified[0]):label(side);
    const hints={
      missing:['请将手掌完整放入画面','Keep the whole hand in frame'],
      side:['请核对左右手和跟随侧别','Check the selected side'],
      ambiguous:['请移开其他人的手或手形物体','Keep other hands and hand-shaped objects out of view'],
      low_score:['左右手不明确，请展开手掌','Open your palm to clarify the hand side'],
      edge:['请把指尖和手腕移回画面','Bring fingertips and wrist back into frame'],
      outside:['请把手移入识别区域，或重新框选','Move inside the tracking area or redraw it'],
      overlap:['请分开双手，避免重叠','Separate your hands to avoid overlap'],
      jump:['位置突变，请重新核对手掌','Position changed abruptly. Check your hands'],
      stale:['画面延迟过高，请检查相机','Video delayed. Check the camera'],
      invalid:['手部关键点不完整，请重新入镜','Hand landmarks incomplete. Move back into view'],
      mapping:['无法映射，请调整手势','Pose unavailable. Adjust your hand'],
      small:['请将手靠近摄像头','Move closer to the camera'],
      verify:['请将'+which+'向左或右平移一小段，核验后保持稳定',
        'Move '+(which==='Both'?'both hands':'your '+which.toLowerCase()+' hand')+' sideways a little, then hold steady']
    };
    const hint=hints[stats?.reason];
    return hint?t(...hint):t('请将所选手掌完整置于画面中。','Keep the selected hand or hands fully in frame.');
  }
  function qualityNote(q){
    if(!q)return '';
    const notes=[];
    if(q.enhanced&&Number.isFinite(q.gain)&&q.gain>=1.05)notes.push(t('自动增亮 ','Brightened ')+q.gain.toFixed(1)+'×');
    if(q.light<45)notes.push(t('建议补光','Add light'));
    if(q.blurred)notes.push(t('画面模糊，请放慢','Blur detected. Slow down'));
    return notes.join(' · ')||t('画面正常','Video clear');
  }
  function areaHint(){
    if(tooSmall)return t('区域太小，宽和高需各占画面至少 20%','Select at least 20% of the image width and height');
    return t('在画面内拖出识别区域，避开机械手和屏幕。回车确认，Esc 取消。','Drag to select an area away from robots and screens. Enter saves, Esc cancels.');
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
    const stats=held&&fresh()&&v?.side===side&&settingsMatch(v)?v.stats:null;
    const ready=!!stats&&v.ready===true&&verified(v,selected(side));
    open.disabled=!token||state==='stopping'||['close','status'].includes(action)||(!known&&!held&&(blocked||listing||!devices.length||choice==='missing'));
    open.classList.toggle('primary',!known&&!held);
    const idle=!held&&!known&&!!token&&['idle','checking'].includes(state);
    idleGuide.hidden=!idle;
    if(idle)set('vision-off',state==='checking'||!snapshot?t('核对相机状态','Checking camera'):t('相机已关闭','Camera off'));
    for(const guide of guides)guide.toggleAttribute('hidden',!visibleSide(side,guide.dataset.hand));
    set('vision-open-label',action==='close'||state==='stopping'?t('正在关闭…','Closing…'):held?t('关闭相机','Close camera'):known?t('释放相机','Release camera'):t('打开相机','Open camera'));
    refresh.disabled=!canList()||listing;
    camera.disabled=refresh.disabled||!devices.length;
    const fixed=!!draft||pending||known&&!held;
    for(const key of [...sides,'both']){
      const b=$('vision-'+key);b.disabled=fixed;b.setAttribute('aria-pressed',String(side===key));
    }
    for(const key of Object.keys(bars))$('vision-'+key).disabled=fixed;
    adaptive.disabled=$('vision-defaults').disabled=fixed;
    regionButton.disabled=!held||!fresh()||pending||state!=='preview';
    regionButton.setAttribute('aria-pressed',String(!!draft));
    regionButton.hidden=!held;
    set('vision-region-label',draft?t('取消','Cancel'):region?t('重新框选','Redraw'):t('框选区域','Set area'));
    full.hidden=!held||!region||!!draft;
    full.disabled=fixed;
    frame.classList.toggle('selecting',!!draft);
    const p=plan();
    if(consent!==p?.key)forget();
    box.disabled=!p;follow.disabled=!p||!box.checked||consent!==p.key;
    stop.hidden=!(held&&locked);stop.disabled=!held||action==='stop'||action==='close';
    follow.hidden=!stop.hidden;
    const statuses={
      checking:t('正在核对相机状态','Checking camera'),idle:t('打开相机即可预览，无需连接设备。','Open the camera to preview without hardware.'),
      starting:t('正在启动相机和本地识别…','Starting camera and local tracking…'),
      preview:draft?areaHint():ready&&stats.reason!=='small'?t('识别稳定 · 仅预览','Tracking · Preview only'):guidance(stats),
      following:t('已请求跟随，请核对设备反馈 · 丢失追踪将停止','Follow requested. Check hand feedback. Stops on tracking loss.'),
      stopping:t('正在核对实机停止状态…','Verifying hardware stop…'),closing:t('正在释放相机…','Releasing camera…'),
      error:t('相机跟随不可用','Camera tracking unavailable')
    };
    const orphan=known&&!held&&!action;
    const status=!token?t('工作台服务未连接','Workbench offline'):orphan&&state==='stopping'?statuses.closing:orphan?t('相机已被占用，可释放后重试。','Camera in use. Release it before retrying.'):
      action==='follow'?t('正在核对实机启动状态…','Verifying hardware start…'):action==='stop'?statuses.stopping:statuses[state];
    set('vision-indicator',status||statuses.error);
    $('vision-indicator').dataset.state=locked?'active':ready&&!draft?'ready':'idle';
    const fps=stats?.fps>0?Math.round(stats.fps):rate;
    const timing=[fresh()&&fps?fps+' fps':'',Number.isFinite(stats?.latency)?Math.round(stats.latency)+' ms':''].filter(Boolean);
    set('vision-rate',timing.join(' · '));
    const checked=selected(side).filter(s=>Array.isArray(stats?.verified)&&stats.verified.includes(s)).length;
    set('vision-stability',stats?t('已核验 ','Verified ')+checked+'/'+selected(side).length+t(' · 稳定 ',' · Stable ')+stats.streak+'/5':'WUJI Hand 2');
    set('vision-quality',draft?'':qualityNote(stats?.quality));
    $('vision-privacy').hidden=!!stats?.quality||!!draft;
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
      '';
    set('vision-targets',detail+(targets.length&&targets.length<selected(side).length?t('\n请接入另一侧 Hand 2。','\nConnect the other Hand 2.'):''));
    const problem=inventoryError||message||(state==='following'&&held?'':snapshot?.message)||'';
    set('vision-problem',window.WujiLocale?.notice?.(problem)||problem);
    $('vision-problem').hidden=!problem;
  }
  function clearModel(name){
    const img=$('vision-pose-'+name);img.hidden=true;img.removeAttribute('src');
    $('vision-missing-'+name).hidden=false;
  }
  function cancelArea(){
    const pointer=drag?.id;
    draft=drag=null;tooSmall=false;
    if(pointer!==undefined&&frame.hasPointerCapture(pointer))frame.releasePointerCapture(pointer);
  }
  function clearVideo(){
    cancelArea();
    imageId++;frame.hidden=true;ctx.clearRect(0,0,frame.width,frame.height);
    $('vision-prompt').hidden=false;
    for(const name of sides)clearModel(name);
    sample=drawn=rate=rateStart=rateFrames=0;
    forget();
  }
  function shadeArea(){
    const box=draft||region;
    if(!box)return;
    const [x,y,u,v]=box.map((n,i)=>n*(i%2?frame.height:frame.width));
    ctx.save();
    ctx.beginPath();
    ctx.rect(0,0,frame.width,frame.height);ctx.rect(x,y,u-x,v-y);
    ctx.fillStyle='rgba(5,10,16,.53)';ctx.fill('evenodd');
    ctx.strokeStyle=draft?'#fff':'#79e8ca';
    ctx.lineWidth=Math.max(2,frame.width/260);
    if(draft)ctx.setLineDash([ctx.lineWidth*3,ctx.lineWidth*2]);
    ctx.strokeRect(x,y,u-x,v-y);ctx.restore();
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
      if(img.width!==frame.width||img.height!==frame.height){cancelArea();frame.width=img.width;frame.height=img.height;}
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
      shadeArea();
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
    finally{if(own===epoch){action='';render();if(canList())void listCameras();}}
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
    invalidateDevices();
    const currentEpoch=++epoch;owner=null;action=o?'close':'';
    snapshot=null;message=reason;region=null;clearVideo();render();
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
    }finally{if(currentEpoch===epoch){action='';render();if(canList())void listCameras();}}
  }
  function update(o,v){
    if(v.run!==o.run)throw Error(v.message||t('相机会话已更换，请重新打开。','Camera session changed. Open again.'));
    if(!current(o.run,facts(),v))return;
    if(v.revision!==facts()?.revision){
      // A hand leaving the picture during a drag must not discard the draft
      // for the same camera. Keep only that edit, never consent or a pose.
      if(draft&&v.status==='preview'&&v.active===false&&v.side===side&&settingsMatch(v)&&v.image){
        imageId++;forget();
        for(const name of sides)clearModel(name);
      }else clearVideo();
    }
    snapshot=v;
    if(v.status==='error'||v.status==='stopping'){
      owner=null;action='';region=null;clearVideo();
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
    if(listing||!devices.length||snapshot?.run)return;
    const item=devices.find(row=>row.id===choice);
    if(choice&&!item)return;
    const selector=item?{id:item.id,index:item.index}:null;
    invalidateDevices();
    const o={token,run:newRun()};
    owner=o;epoch++;action='open';snapshot=null;message='';clearVideo();render();
    try{
      const v=await send(o.token,{name:'open',run:o.run,camera:selector,side,settings:config()});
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
    if(action||busy()||draft)return;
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
    invalidateDevices();devices=[];inventoryError='';showDevices();
    epoch++;owner=null;token=next;snapshot=null;action='';message='';region=null;
    if(prior){
      clearTimeout(prior.timer);
      void release(prior).catch(()=>{});
    }
    clearVideo();render();
  }
  $('vision-source-camera').onclick=()=>changeMode(true);
  $('vision-source-glove').onclick=()=>changeMode(false);
  $('vision-adjust').onclick=()=>{
    const tuning=$('vision-tuning');
    tuning.hidden=!tuning.hidden;
    $('vision-adjust').setAttribute('aria-expanded',String(!tuning.hidden));
    if(!tuning.hidden)tuning.scrollIntoView({block:'nearest'});
  };
  $('vision-more').onclick=()=>{
    const options=$('vision-options');
    options.hidden=!options.hidden;
    $('vision-more').setAttribute('aria-expanded',String(!options.hidden));
  };
  $('vision-defaults').onclick=()=>{
    if($('vision-defaults').disabled)return;
    for(const [k,values] of Object.entries(bars))$('vision-'+k).value=String(values[2]);
    adaptive.checked=true;outputs();configure();
  };
  adaptive.onchange=configure;
  const canSelect=()=>owner&&isOwner(owner)&&!action&&!busy()&&facts()?.status==='preview'&&settingsMatch(facts());
  function applyArea(value){
    if(!canSelect()||(value&&!fresh()))return;
    region=value;cancelArea();configure();
  }
  regionButton.onclick=()=>{
    if(draft)cancelArea();
    else if(canSelect()&&fresh()){forget();draft=region?.slice()||[.1,.1,.9,.9];}
    render();
  };
  full.onclick=()=>{if(!full.hidden&&!full.disabled)applyArea(null);};
  document.addEventListener('keydown',e=>{
    if(!draft)return;
    if(e.key==='Escape'){e.preventDefault();cancelArea();render();return;}
    if(drag||e.target!==regionButton)return;
    if(e.key==='Enter'){e.preventDefault();if(!tooSmall)applyArea(draft);}
    if(['ArrowLeft','ArrowUp','ArrowRight','ArrowDown'].includes(e.key)){
      e.preventDefault();tooSmall=false;draft=stepRegion(draft,e.key,e.shiftKey);render();
    }
  });
  const position=(e,clip=false)=>framePoint(frame.getBoundingClientRect(),frame.width,frame.height,e.clientX,e.clientY,clip);
  frame.onpointerdown=e=>{
    if(!draft||drag||e.button!==0||!canSelect())return;
    const start=position(e);
    if(!start)return;
    e.preventDefault();frame.setPointerCapture(e.pointerId);
    drag={id:e.pointerId,start};tooSmall=false;
  };
  frame.onpointermove=e=>{
    if(e.pointerId!==drag?.id)return;
    const end=position(e,true);
    if(!end)return;
    const [x,y]=drag.start,[u,v]=end;
    draft=[Math.min(x,u),Math.min(y,v),Math.max(x,u),Math.max(y,v)];
  };
  frame.onpointerup=e=>{
    if(e.pointerId!==drag?.id)return;
    const point=position(e,true),value=point&&regionFrom(drag.start,point);
    drag=null;
    if(!canSelect()){cancelArea();render();return;}
    if(!value){tooSmall=true;draft=region?.slice()||[.1,.1,.9,.9];render();return;}
    applyArea(value);
  };
  frame.onlostpointercapture=frame.onpointercancel=e=>{
    if(e.pointerId===drag?.id){cancelArea();render();}
  };
  for(const key of [...sides,'both']){
    $('vision-'+key).onclick=()=>{if(key!==side&&!action&&!busy()&&!draft){side=key;configure();}};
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
