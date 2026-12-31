/* Actual per-session MuJoCo images. Display only: no motion or target synthesis. */
(()=>{
 'use strict';
 // Diagnostics share the existing feedback stream. Reject replayed frames
 // even when they came from a still-open, but no longer updating, renderer.
 window.HandVoltage=Object.freeze({read(meta,member,elapsedMs){
  const f=meta?.feedback,v=f?.metrics?.bus_voltage,s=member?.serial;
  if(!s||!member.connected||!['hand2_left','hand2_right'].includes(member.profile)
    ||meta?.device_profile!==member.profile||meta.ready!==true||meta.mode!=='live'
    ||meta.device_id!==s||f?.device_id!==s||v?.device_id!==s||f.stale!==false
    ||meta.active_joints!==20||!Number.isSafeInteger(meta.source_seq)||meta.source_seq<0||meta.source_seq!==f.latest?.seq||!Array.isArray(v.samples)||v.samples.length!==20)return null;
  if(!Number.isFinite(v.age_ms)||v.age_ms<0||!Number.isFinite(elapsedMs)||elapsedMs<0
    ||!Number.isSafeInteger(v.sampled_at_ms)||v.sampled_at_ms>Date.now())return null;
  const ttl=2000-Math.max(v.age_ms+elapsedMs,Date.now()-v.sampled_at_ms);
  if(ttl<=0||!v.samples.every((j,i)=>j?.nid===i+1+Math.floor(i/4)&&Number.isFinite(j.vbus_V)&&j.vbus_V>0))return null;
  return {samples:v.samples,ttl};
 }});
 window.HandGroupView={mount(root,{onCamera,onOpenHand}){
  const rows=new Map();let language='zh',dead=false,timer=null;
  const text=(zh,en)=>language==='en'?en:zh;
  const host=document.createElement('div');host.className='hgv-grid';root.append(host);
  // Only the visible slots request images. The coordinator and task frames
  // own all commands and keepalives independently of these display choices.
  const bar=document.createElement('div');bar.className='hgv-bar';
  bar.innerHTML='<div class="hgv-tabs"></div><div class="hgv-layout"><button type="button"></button><button type="button"></button></div>';
  const tabs=bar.querySelector('.hgv-tabs'),layouts=[...bar.querySelectorAll('button')];
  const size=document.createElement('label');size.className='hgv-size';
  size.innerHTML='<span></span><input type="range" min="160" max="600" step="10" value="280"><button type="button"></button>';
  const slider=size.querySelector('input');
  slider.oninput=()=>host.style.setProperty('--view-height',slider.value+'px');
  size.querySelector('button').onclick=()=>{host.style.removeProperty('--view-height');for(const row of rows.values())move(row,0,0);measure();};
  root.prepend(bar);root.append(size);
  let order=[],slots=[],split=false,manual=false,roles=null,workspace=null,previousMembers='';
  let pane='stage',placing=false,snapshot=null,drag=null;
  const pages=['stage','voltage','report'];
  const nav=document.createElement('div');nav.className='hgv-nav';
  nav.innerHTML='<div class="hgv-layout"><button type="button"></button><button type="button"></button><button type="button"></button></div><button type="button" class="hgv-expand"></button>';
  const expand=nav.querySelector('.hgv-expand'),modes=[...nav.querySelectorAll('.hgv-layout button')];
  const info=document.createElement('div');info.className='hgv-info';info.hidden=true;
  const place=document.createElement('button');place.type='button';place.className='hgv-place';
  size.append(place);root.prepend(nav);host.after(info);
  function move(row,x,y){
   row.x=Math.min(18,Math.max(-18,x));row.y=Math.min(20,Math.max(-20,y));
   row.img.style.left=(50+row.x)+'%';row.img.style.top=(50+row.y)+'%';
  }
  function updateTabs(){
   modes.forEach((b,i)=>{
    b.textContent=[text('效果','View'),text('电压','Voltage'),text('报告','Report')][i];
    b.setAttribute('aria-pressed',String(pages[i]===pane));
   });
   const big=root.dataset.expanded==='true';
   expand.textContent=big?text('收起','Collapse'):text('展开','Expand');
   expand.setAttribute('aria-expanded',String(big));
   host.hidden=size.hidden=pane!=='stage';info.hidden=!host.hidden;
   host.dataset.placing=String(placing);
   place.textContent=placing?text('完成摆放','Done'):text('摆放','Arrange');
   place.setAttribute('aria-pressed',String(placing));
   place.title=text('拖动模型或用方向键移动，仅调整画面。自动可复位。','Drag a model or use the arrow keys. Auto resets the view.');
   slider.setAttribute('aria-label',text('画面高度','View height'));
   for(const row of rows.values()){
    row.img.tabIndex=placing?0:-1;
    row.img.title=placing?place.title:text('拖动后松开调整视角','Drag and release to rotate the view');
   }
   if(host.hidden)details();else {info.replaceChildren();delete info.dataset.content;}
  }
  expand.onclick=()=>{root.dataset.expanded=String(root.dataset.expanded!=='true');updateTabs();window.dispatchEvent(new Event('workbench-hand-view'));};
  place.onclick=()=>{placing=!placing;drag=null;updateTabs();};
  modes.forEach((b,i)=>b.onclick=()=>{
   if(pane===pages[i])return;
   pane=pages[i];placing=false;drag=null;
   for(const row of rows.values())release(row);
   updateTabs();clearTimeout(timer);tick();
  });
  function details(){
   if(pane==='stage')return;
   const lines=[],run=snapshot?.run||{};
   for(const id of slots){
    const row=rows.get(id);if(!row)continue;
    const member=row.member,body=[];
    const title=row.tab.textContent;
    if(pane==='voltage'){
     const values=!snapshot?.stale&&row.volts;
     if(values){
      const raw=values.map(j=>j.vbus_V);
      body.push([text('母线电压','Bus voltage'),Math.min(...raw).toFixed(2)+' – '+Math.max(...raw).toFixed(2)+' V']);
      for(const j of values)body.push(['NID '+j.nid,j.vbus_V.toFixed(2)+' V']);
     }else body.push([text('母线电压','Bus voltage'),'—'],['',text('暂无实时电压','No recent measured voltage')]);
    }else{
     const match=run.members?.find?.(item=>item.id===id);
     body.push([text('设备','Device'),member.label],[text('序列号','Serial'),member.serial||'—'],
      [text('连接','Connection'),snapshot?.stale?'—':member.connected?text('已连接','Connected'):text('未连接','Disconnected')],
      [text('本次任务','Last run'),!match||snapshot?.stale?'—':run.mode==='preview'?text('仿真预览','Preview'):run.mode==='hardware'?text('实机','Hardware'):'—'],
      [text('状态','Status'),snapshot?.stale?text('等待刷新','Pending'):!match?text('未参与','Not included'):match.phase||run.phase||'—'],
      [text('任务时长','Duration'),!snapshot?.stale&&match&&Number.isFinite(run.elapsed_s)?run.elapsed_s.toFixed(1)+' s':'—']);
     if(match&&typeof run.reason==='string'&&run.reason&&!snapshot?.stale)body.push([text('说明','Details'),run.reason]);
    }
    lines.push({title,body});
   }
   const key=JSON.stringify(lines);
   if(key===info.dataset.content)return;
   info.dataset.content=key;
   const blocks=lines.map(({title,body})=>{
    const block=document.createElement('section'),heading=document.createElement('strong');
    heading.textContent=title;block.append(heading);
    for(const [label,value]of body){
     const line=document.createElement('div'),key=document.createElement('span'),val=document.createElement('span');
     key.textContent=label;val.textContent=value;line.append(key,val);block.append(line);
    }
    return block;
   });
   info.replaceChildren(...blocks);
  }
  function voltage(row,data){
   clearTimeout(row.expiry);row.volts=data?.samples||null;
   if(data)row.expiry=setTimeout(()=>voltage(row,null),data.ttl);
   if(pane==='voltage')details();
  }
  // Images share one backdrop. Only the on-screen position is editable.
  // A press in the overlap belongs to the nearest visible hand.
  host.addEventListener('pointerdown',e=>{
   if(e.button!==0||drag||!e.target.closest('.hgv-picture'))return;
   let dist=Infinity;
   for(const id of slots){
    const row=rows.get(id);
    if(!row||row.img.hidden||(!placing&&!row.camera))continue;
    const r=row.img.getBoundingClientRect(),d=Math.abs(r.left+r.width/2-e.clientX);
    if(d>=dist||d>r.width/2)continue;
    dist=d;drag={row,revision:row.revision,id:e.pointerId,x:e.clientX,y:e.clientY,
     startX:row.x,startY:row.y,camera:structuredClone(row.camera)};
   }
   if(drag)host.setPointerCapture(e.pointerId);
  });
  function pointer(e,done){
   if(!drag||drag.id!==e.pointerId)return;
   const p=drag,{row}=p,dx=e.clientX-p.x,dy=e.clientY-p.y;
   if(done)drag=null;
   if(row.revision!==p.revision)return;
   if(placing){
    const r=row.img.parentElement.getBoundingClientRect();
    if(r.width&&r.height)move(row,p.startX+100*dx/r.width,p.startY+100*dy/r.height);
   }else if(done&&p.camera&&(dx||dy)){
    setCamera(row,{...p.camera,azimuth:p.camera.azimuth-dx*.45,elevation:p.camera.elevation+dy*.35});
   }
  }
  host.addEventListener('pointermove',e=>pointer(e,false));
  host.addEventListener('pointerup',e=>pointer(e,true));
  host.addEventListener('lostpointercapture',()=>{drag=null;});
  function measure(){
   const box=host.querySelector('.hgv-card:not([hidden]) .hgv-picture');
   if(box?.clientHeight&&!host.style.getPropertyValue('--view-height'))slider.value=String(box.clientHeight);
  }
  const resize=new ResizeObserver(measure);resize.observe(host);
  function release(row){
   row.revision++;voltage(row,null);row.request?.abort();row.camera=null;row.img.hidden=true;row.img.removeAttribute('src');
   row.status.hidden=true;row.status.textContent='';row.notice.hidden=false;
   row.notice.textContent=text('正在准备画面','Preparing view');row.card.dataset.source='unavailable';
   row.cameraError=row.frameError='';showDiagnostics(row);
  }
  function arrange(){
   const preferred=order.filter(id=>roles?.has(String(id)));
   const count=split&&preferred.length>=2?2:1;
   bar.querySelector('.hgv-layout').hidden=preferred.length<2;
   slots=[...new Set([...(manual?slots:preferred),...order])].filter(id=>rows.has(id)).slice(0,count);
   host.dataset.count=String(slots.length);
   layouts.forEach((button,i)=>{
    button.disabled=i===1&&preferred.length<2;
    button.setAttribute('aria-pressed',String(i+1===slots.length));
    button.textContent=i?text('合看两手','Compare'):text('单手','Single');
   });
   size.querySelector('span').textContent=text('画面高度','View height');
   size.querySelector('button').textContent=text('自动','Auto');
   for(const id of order){
    const row=rows.get(id),visible=slots.includes(id),selected=roles?.has(String(id));
    row.tab.setAttribute('aria-pressed',String(visible));
    row.card.dataset.role=!roles?'unknown':selected?'group':'other';
    const side=row.member.side==='left'?text('左手','Left'):row.member.side==='right'?text('右手','Right'):text('待核对','Unverified');
    const role=!roles?text('待核对','Unverified'):!roles.size?side:selected?text('本组','Group'):text('组外','Other');
    row.open.hidden=!onOpenHand||!row.member.connected||!row.member.serial||row.member.busy||!roles;
    row.open.textContent=text('单手设置','Hand settings');
    row.card.querySelector('strong').textContent=role+' · '+(slots.length===2&&row.member.serial?row.tab.textContent:row.member.label);
    if(!visible&&!row.card.hidden)release(row);
    row.card.dataset.slot=String(slots.indexOf(id));row.card.hidden=!visible;
   }
   updateTabs();
  }
  layouts.forEach((button,i)=>button.onclick=()=>{split=i===1;manual=!split;arrange();});
  const memberScope=m=>JSON.stringify([m.id,m.profile??null,m.generation??null,m.side??null,m.serial??null,m.device_id??null,m.session_id??null,m.glove_serial??null,m.connected??null,m.connection==='disconnected']);
  function add(member){
   const card=document.createElement('article');card.className='hgv-card';
   card.innerHTML='<header><strong></strong><button type="button"></button></header><div class="hgv-picture"><img draggable="false" hidden><span class="hgv-unavailable"></span></div><p class="hgv-source" hidden></p><p class="hgv-camera-status" role="status" hidden></p><details class="hgv-diagnostics" hidden><summary></summary><pre></pre></details>';
   const row={card,img:card.querySelector('img'),status:card.querySelector('.hgv-source'),notice:card.querySelector('.hgv-unavailable'),cameraStatus:card.querySelector('.hgv-camera-status'),diagnostics:card.querySelector('.hgv-diagnostics'),button:card.querySelector('button'),member,scope:memberScope(member),revision:0,busy:false,cameraBusy:false,camera:null,cameraError:'',frameError:'',request:null};
   row.notice.textContent=text('正在准备画面','Preparing view');
   row.open=document.createElement('button');row.open.type='button';row.open.className='hgv-open';
   row.button.before(row.open);
   row.open.onclick=()=>{if(!row.open.hidden)onOpenHand?.(row.member);};
   row.button.addEventListener('click',()=>setCamera(row,{azimuth:row.member.side==='left'?270:90,elevation:-5,distance:.38,lookat:[0,0,.115]}));
   move(row,0,0);
   row.img.addEventListener('keydown',e=>{
    if(!placing||!['ArrowUp','ArrowDown','ArrowLeft','ArrowRight'].includes(e.key))return;
    e.preventDefault();move(row,row.x+(e.key==='ArrowRight'?2:e.key==='ArrowLeft'?-2:0),row.y+(e.key==='ArrowDown'?2:e.key==='ArrowUp'?-2:0));
   });
   const tab=document.createElement('button');tab.type='button';row.tab=tab;
   tab.onclick=()=>{
    split=false;manual=true;
    slots=[member.id,...slots.filter(id=>id!==member.id)];
    arrange();
   };
   tabs.append(tab);host.append(card);return row;
  }
  function showDiagnostics(row){
   const detail=[row.frameError,row.cameraError].filter(Boolean).join('\n');
   row.cameraStatus.hidden=!row.cameraError||!row.notice.hidden;
   row.cameraStatus.textContent=row.cameraError?text('视角未能更新。可点击正面视角重试。','The camera did not update. Try Front view again.'):'';
   row.diagnostics.hidden=!detail;
   row.diagnostics.querySelector('summary').textContent=text('查看错误详情','View error details');
   row.diagnostics.querySelector('pre').textContent=detail;
   if(!detail)row.diagnostics.open=false;
  }
  async function setCamera(row,camera){
   if(row.cameraBusy)return;
   const revision=row.revision;
   row.cameraBusy=true;row.button.disabled=true;
   let failure='';
   try{await onCamera(row.member.id,camera);}
   catch(error){failure=String(error.message||error);}
   finally{row.cameraBusy=false;row.button.disabled=false;}
   if(revision===row.revision&&row.card.isConnected){row.cameraError=failure;showDiagnostics(row);}
  }
  async function frame(row){
   if(row.busy)return;row.busy=true;const revision=row.revision,controller=new AbortController();row.request=controller;
   const start=performance.now(),timeout=setTimeout(()=>controller.abort(),1800);
   try{
    const reply=await fetch('/api/workspace-view?member='+encodeURIComponent(row.member.id),{cache:'no-store',signal:controller.signal});
    if(!reply.ok)throw new Error('HTTP '+reply.status);
    const result=await reply.json();if(dead||!row.card.isConnected||revision!==row.revision)return;
    const m=result.meta||{},constrained=['glove_constrained','glove_constrained_unavailable'].includes(m.mode),preview=constrained||m.mode==='demo'||m.mode==='glove_preview';
    const measured=!preview&&m.feedback?.stale===false&&m.active_joints>0;
    row.camera=m.camera||null;
    // A stale/unknown source is explicitly covered, never presented as current feedback.
    const profile=typeof row.member.profile==='string'?row.member.profile:row.member.generation&&row.member.side?row.member.generation+'_'+row.member.side:null;
    const valid=m.ready===true&&typeof result.image==='string'&&result.image.startsWith('data:image/jpeg;base64,')
      &&(!profile||m.device_profile==null||m.device_profile===profile)
      &&!(m.mode==='live'&&(row.member.connection==='disconnected'||(row.member.serial&&(m.device_id!==row.member.serial||m.feedback?.device_id!==row.member.serial))))
      &&!(m.mode==='glove_live'&&(m.feedback?.connection==='disconnected'||m.feedback?.stale!==false||m.source_seq==null||!(m.active_joints>0)));
    if(pane==='voltage'){
     voltage(row,valid?window.HandVoltage.read(m,row.member,performance.now()-start):null);return;
    }
    if(valid)row.img.src=result.image;
    row.img.hidden=!valid;row.notice.hidden=valid;row.status.hidden=!valid;row.frameError='';
    row.notice.textContent=text('画面暂不可用','View unavailable');
    const source=constrained?text('映射预览 · 碰撞约束','Mapping preview · Collision constrained'):m.mode==='glove_preview'?text('映射预览','Mapping preview'):preview?text('动作预览 · 未驱动实机','Action preview · no physical motion'):measured?text('实测关节反馈','Measured joint feedback'):text('模型参考姿态 · 无实时反馈','Reference pose · no live feedback');
    row.status.title=constrained?text('显示姿态经过官方模型的几何约束；SDK 原始目标与实机指令未修改，不代表实物避碰。','The displayed pose uses geometry constraints from the official model. Original SDK targets and hardware commands are unchanged; this does not establish collision avoidance on hardware.') : '';
    row.status.textContent=valid?source+(Number.isFinite(m.render_hz)&&m.render_hz>0?' · '+Math.round(m.render_hz)+' fps':''):'';
    row.card.dataset.source=valid?(preview?'preview':measured?'measured':'reference'):'unavailable';showDiagnostics(row);
   }catch(e){if(!dead&&row.card.isConnected&&revision===row.revision){
    voltage(row,null);row.img.hidden=true;row.notice.hidden=false;row.notice.textContent=text('画面连接中断','View connection interrupted');
    row.status.hidden=true;row.status.textContent='';row.card.dataset.source='unavailable';row.frameError=String(e.message||e);showDiagnostics(row);
   }}
   finally{clearTimeout(timeout);row.busy=false;row.request=null;}
  }
  function tick(){
   if(dead)return;
   const visible=!document.hidden&&root.getClientRects().length&&inView;
   if(visible&&pane!=='report')for(const id of slots){
    const row=rows.get(id);
    if(row&&!row.card.hidden&&(pane==='stage'||(row.member.connected&&!snapshot?.stale)))frame(row);
   }
   timer=setTimeout(tick,visible&&pane==='stage'?100:650); // at most one outstanding request per session
  }
  let inView=false;
  const observer=new IntersectionObserver(entries=>{
   inView=entries[entries.length-1].isIntersecting;
   if(!inView)for(const row of rows.values())release(row);
   clearTimeout(timer);tick();
  });
  observer.observe(root);
  function render(next,lang){
   snapshot=next;
   if(snapshot.stale)for(const row of rows.values())voltage(row,null);
   if(pane==='report')details();
   if(workspace!==snapshot.workspace?.id){
    workspace=snapshot.workspace?.id;manual=false;split=false;slots=[];roles=null;
    for(const row of rows.values())release(row);
   }
   const signature=JSON.stringify([snapshot.workspace?.id,lang,snapshot.members]);
   if(signature===previousMembers)return;
   previousMembers=signature;
   language=lang;const members=[...(snapshot.members||[])];
   // Native front cameras: right hand at viewer left, left hand at viewer right.
   members.sort((a,b)=>(a.side==='right'?0:1)-(b.side==='right'?0:1));
   order=members.map(m=>m.id);const ids=new Set(order);
   for(const [id,row]of rows)if(!ids.has(id)){release(row);row.card.remove();row.tab.remove();rows.delete(id);}
   members.forEach((m,i)=>{
    let row=rows.get(m.id);if(!row){row=add(m);rows.set(m.id,row);}
    const scope=memberScope(m);if(scope!==row.scope){row.scope=scope;release(row);move(row,0,0);}
    row.member=m;
    const side=m.side==='left'?text('左手','Left'):m.side==='right'?text('右手','Right'):text('待核对','Unknown');
    const suffix=m.serial?String(m.serial).slice(-4):m.label;
    const duplicate=members.some(o=>o.id!==m.id&&o.side===m.side&&(o.serial?String(o.serial).slice(-4):o.label)===suffix);
    row.tab.textContent=side+' · '+(duplicate?(m.serial||m.label)+' · '+(i+1):suffix);
    row.tab.title=[side,m.label,m.serial].filter(Boolean).join(' · ');
    row.card.querySelector('strong').title=row.tab.title;
    if(tabs.children[i]!==row.tab)tabs.insertBefore(row.tab,tabs.children[i]||null);
    row.img.alt=row.tab.textContent+' · '+text('原生 MuJoCo 手部姿态','Native MuJoCo hand pose');row.img.title=text('拖动后松开调整视角','Drag and release to rotate the view');row.button.textContent=text('正面视角','Front view');
    if(host.children[i]!==row.card)host.insertBefore(row.card,host.children[i]||null);
   });
   if(root.hidden!==!members.length||!root.dataset.ready){root.hidden=!members.length;root.dataset.ready='1';root.id='wb-group-view';window.dispatchEvent(new Event('workbench-hand-view'));}
   arrange();
  }
  tick();return {render,setParticipation(ids){
    if(ids&&roles&&ids.size===roles.size&&[...ids].every(id=>roles.has(id)))return;
    const changed=ids&&(!roles||ids.size!==roles.size||[...ids].some(id=>!roles.has(id)));
    roles=ids?new Set(ids):null;
    if(changed){manual=false;split=ids.size===2;}
    arrange();
   },
   destroy(){dead=true;observer.disconnect();resize.disconnect();clearTimeout(timer);
    for(const r of rows.values()){clearTimeout(r.expiry);r.request?.abort();}
    info.remove();nav.remove();
    host.remove();bar.remove();size.remove();rows.clear();}};
 }};
})();

/* The top-level window owns a single inspector. On the demonstration pages
   the existing renderer itself is docked, preserving its camera and source. */
(()=>{
 'use strict';
 if(typeof document==='undefined')return;
 function install(){
  const app=document.querySelector('body > .app'),top=app?.querySelector(':scope > .top'),tools=top?.querySelector('.top-actions');
  if(!tools||window.self!==window.top||document.documentElement.dataset.embedded==='true')return;
  const button=document.createElement('button');
  button.id='wb-inspect';button.type='button';
  button.innerHTML='<svg viewBox="0 0 24 24" width="19" height="19" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true"><rect x="2.75" y="4" width="18.5" height="16" rx="4"/><path d="M16 4v16"/></svg>';
  tools.append(button);
  let open=false,scheduled=false;
  const en=()=>document.documentElement.lang==='en';
  const label=()=>open?(en()?'Close side panel':'收起侧栏'):(en()?'Open side panel · View, voltage, report':'打开侧栏 · 效果、电压、报告');
  // A single drag surface resizes the existing view, never the stream.
  const area=app.querySelector(':scope > .page-area');
  function installSplitter(){
   if(!area?.getBoundingClientRect||!document.body.append)return ()=>{};
   const bar=document.createElement('div');
   bar.id='wb-inspector-splitter';bar.tabIndex=0;bar.hidden=true;
   bar.setAttribute('role','separator');bar.setAttribute('aria-orientation','vertical');
   document.body.append(bar);
   const widths=new Map();
   let key='',drag=null,lo=0,hi=0,width=0;
   function set(value){
    width=Math.max(lo,Math.min(hi,Math.round(value)));
    document.body.style.setProperty('--inspect-width',width+'px');
    bar.setAttribute('aria-valuenow',String(innerWidth-width));
    bar.setAttribute('aria-valuetext',en()?width+' px right panel':'右栏 '+width+' 像素');
   }
   function remember(value){
    const storage='wuji-inspector-width-'+key;
    widths.set(key,value);
    try{if(value===null)localStorage.removeItem(storage);else localStorage.setItem(storage,String(value));}catch{}
   }
   function update(){
    const mode=document.body.dataset.inspector;
    if(drag){const id=drag.id;drag=null;bar.releasePointerCapture(id);}
    bar.hidden=innerWidth<=900||mode==='closed';
    document.body.style.removeProperty('--inspect-width');
    if(bar.hidden)return;
    const big=mode==='group'&&!!document.querySelector('#page-devices .wsx-views[data-expanded=true]');
    key=big?'expanded':mode;
    const available=area.getBoundingClientRect().width;
    const minimum=innerWidth>1260&&en()?534:innerWidth>1120?458:innerWidth>977?395:356;
    lo=Math.min(334,Math.round(innerWidth*.39));
    hi=Math.max(lo,Math.floor(available-minimum-26));
    const initial=big?Math.min(innerWidth*.56,innerWidth-520):Math.min(innerWidth*.4,760);
    if(!widths.has(key)){
     let stored;
     try{stored=Number(localStorage.getItem('wuji-inspector-width-'+key));}catch{}
     widths.set(key,Number.isFinite(stored)&&stored>=300?stored:null);
    }
    bar.title=en()?'Drag to resize · Double-click to reset':'拖动调节宽度 · 双击复位';
    bar.setAttribute('aria-label',en()?'Preview panel width':'预览栏宽度');
    bar.setAttribute('aria-controls',mode==='group'?'wb-group-view':'pose-console');
    bar.setAttribute('aria-valuemin',String(innerWidth-hi));
    bar.setAttribute('aria-valuemax',String(innerWidth-lo));
    set(widths.get(key)??initial);
   }
   function reset(){remember(null);update();}
   bar.addEventListener('dblclick',reset);
   bar.addEventListener('keydown',e=>{
    if(e.key==='Enter'){e.preventDefault();reset();return;}
    const step=e.shiftKey?40:12;
    const targets={ArrowLeft:width+step,ArrowRight:width-step,Home:hi,End:lo};
    if(!Object.hasOwn(targets,e.key))return;
    e.preventDefault();set(targets[e.key]);remember(width);
   });
   bar.addEventListener('pointerdown',e=>{
    if(e.button!==0||drag||bar.hidden)return;
    bar.setPointerCapture(e.pointerId);
    drag={id:e.pointerId,x:e.clientX,width};
   });
   bar.addEventListener('pointermove',e=>{
    if(e.pointerId===drag?.id)set(drag.width+drag.x-e.clientX);
   });
   bar.addEventListener('pointerup',e=>{
    if(e.pointerId!==drag?.id)return;
    if(drag.width!==width)remember(width);
    drag=null;
   });
   bar.addEventListener('lostpointercapture',e=>{
    if(e.pointerId===drag?.id){set(drag.width);drag=null;}
   });
   window.addEventListener('resize',update);
   return update;
  }
  const updateSplitter=installSplitter();
  function render(){
   scheduled=false;
   const page=document.body.dataset.page;
   const group=page==='devices'&&!!document.querySelector('#page-devices .wsx-views:not([hidden]) .hgv-card');
   const single=page==='library'&&!!document.querySelector('#page-library .viewer-dock #pose-console:not([data-floating=true])');
   button.hidden=!single&&!group;
   document.body.dataset.inspector=open&&!button.hidden?(single?'single':'group'):'closed';
   button.title=label();button.setAttribute('aria-label',button.title);
   button.setAttribute('aria-expanded',String(open));
   button.setAttribute('aria-controls',single?'pose-console':'wb-group-view');
   updateSplitter();
   window.dispatchEvent(new Event('workbench-inspector'));
  }
  function schedule(){if(!scheduled){scheduled=true;queueMicrotask(render);}}
  function bounds(){
   document.body.style.setProperty('--inspect-top',Math.max(0,top.getBoundingClientRect().bottom)+'px');
  }
  new ResizeObserver(bounds).observe(top);bounds();
  window.addEventListener('resize',bounds);
  let previousPage=document.body.dataset.page;
  window.addEventListener('workspace-page',()=>{
   const page=document.body.dataset.page,demo=p=>p==='library'||p==='devices';
   if(previousPage!==page&&(!demo(page)||!demo(previousPage)))open=false;
   previousPage=page;schedule();
  });
  window.addEventListener('wuji-language',schedule);
  window.addEventListener('workbench-hand-view',schedule);
  const dock=document.querySelector('#page-library .viewer-dock');
  if(dock)new MutationObserver(schedule).observe(dock,{childList:true});
  button.onclick=()=>{
   open=!open;bounds();render();
   if(open&&window.innerWidth<=900)requestAnimationFrame(()=>{
    const el=document.querySelector('#page-library:not([hidden]) .viewer-dock, #page-devices:not([hidden]) .wsx-views:not([hidden])');
    if(el&&el.getBoundingClientRect().top>=innerHeight-140)el.scrollIntoView({block:'nearest'});
   });
  };
  render();
 }
 if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',install,{once:true});else install();
})();
