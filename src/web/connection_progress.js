/* Read-only UI observations. Never open a second transport to measure a connection. */
(()=>{
 'use strict';
 const directory=window.WujiDeviceInventory;if(!directory)return;
 const t=(zh,en)=>window.WujiLocale?.lang==='en'?en:zh;
 const serial=row=>row?.sn||row?.serial||'';
 const positive=n=>Number.isSafeInteger(n)&&n>0;
 const nonnegative=n=>Number.isFinite(n)&&n>=0;
 const id=value=>typeof value==='string'&&/^[a-f0-9]{32}$/.test(value);
 const same=(a,b)=>a&&b&&a.serial===b.serial&&a.mode===b.mode;
 const elapsed=ms=>!nonnegative(ms)?'—':ms<1000?Math.round(ms)+' ms':(ms/1000).toFixed(1)+' s';
 const time=stamp=>stamp?new Date(stamp).toTimeString().slice(0,8):'—';
 const discoverySources=new Set(['official_cli','controller_discovery','glove_discovery','glove_hand_discovery']);
 let state=null,inventory=directory.snapshot(),request=null,current=null,samples=[];
 function discovered(sn,kind){
  if(!Array.isArray(inventory?.devices))return null;
  const row=inventory.devices.find(r=>serial(r)===sn&&(!kind||r.kind===kind));
  if(!row||row.stale||row.conflict||row.pending_review)return null;
  const ttl=inventory.ttl_s,limit=Math.min(positive(ttl)?ttl:30,30)*1000,now=Date.now();
  let latest=null;
  for(const item of Array.isArray(row.observations)?row.observations:[row]){
   if(serial(item)!==sn||item.kind!==row.kind||item.stale||!discoverySources.has(item.source))continue;
   const stamp=item.last_seen??item.observed_at;
   if(nonnegative(stamp)&&stamp*1000<=now&&now-stamp*1000<limit)latest=Math.max(latest,stamp*1000);
  }
  return latest;
 }
 // Display only the canonical owner with the matching local runtime. A retryable
 // cleanup record can have an owner even after the SDK has stopped receiving.
 function observe(s){
  const sw=s.connection_switch,o=sw?.current_owner,p=s.device_profile?.id;
  if(!o||sw.owner_error||typeof o.serial!=='string'||!o.serial)return null;
  let fresh=null,age=null;
  if(o.mode==='official'){
   const v=s.official_viz;
   if(!o.session||typeof o.session!=='string'||!['hand','glove'].includes(o.kind)||v?.active!==true||
      v.phase!=='running'||v.session_id!==o.session||v.reported_device?.sn!==o.serial)return null;
  }else{
   if(!positive(o.session)||!/^hand[12]_(left|right)$/.test(p))return null;
   if(o.mode==='hand'&&o.kind==='hand'){
    const device=s.identified_device,frame=s.latest;
    if(s.connection!=='connected'||o.session!==s.session_generation||o.serial!==s.device_id||
       device?.source!=='sdk_identity'||device.serial!==o.serial||device.profile!==p)return null;
    age=s.metrics?.age_ms;
    if(s.stale===true)fresh=false;
    else if(s.stale===false&&nonnegative(age)&&age<=500&&Number.isSafeInteger(frame?.seq)&&frame.seq>=0&&
      Array.isArray(frame.joints)&&frame.joints.length&&
      frame.joints.every(j=>Number.isFinite(j?.position_rad)))fresh=true;
   }else if(o.mode==='teleoperation'&&o.kind==='glove'){
    const g=s.glove,f=g?.stream;
    if(g?.busy!==true||g.connection!=='receiving'||g.session_id!==o.session||g.glove_serial!==o.serial||
       typeof o.user_id!=='string'||o.user_id!==g.user?.user_id||o.profile!==p||g.profile!==p)return null;
    age=f?.age_ms;
    if(nonnegative(age)&&Number.isInteger(f.timeout_ms)&&f.timeout_ms>=100&&f.timeout_ms<=2000){
     if(f.fresh===false||age>f.timeout_ms)fresh=false;
     else if(f.fresh===true&&positive(f.frames)&&Number.isSafeInteger(f.seq)&&f.seq>=0&&
      Array.isArray(f.q)&&f.q.length===20&&f.q.every(Number.isFinite))fresh=true;
    }
   }else return null;
  }
  const key=JSON.stringify([o.mode,o.kind,o.serial,o.session,o.user_id,o.mode==='official'?null:p]);
  return {owner:o,key,fresh,age};
 }
 function begin({requestId,mode,serial:sn}){
  if(document.hidden||!state||!id(requestId)||typeof sn!=='string'||!sn||!['hand','official','teleoperation'].includes(mode))return;
  const kind=mode==='hand'?'hand':mode==='teleoperation'?'glove':null;
  request={requestId,mode,serial:sn,kind,start:performance.now(),seen:discovered(sn,kind),
   previous:state.connection_switch?.request_id,priorOwner:current?.key};
  render();
 }
 function track(r,sw){
  const now=performance.now();
  // An in-flight poll from before submission may still be delivered first.
  if(sw?.request_id!==r.requestId)return !r.attempt&&sw?.request_id===r.previous&&
   now-r.start<90000&&(r.finished==null||now-r.finished<2000);
  if(!id(sw.attempt_id)||r.attempt&&sw.attempt_id!==r.attempt||sw.unchanged||sw.cancel_requested||
     sw.error||sw.cleanup_error||sw.phase==='failed'||sw.target&&!same(r,sw.target))return false;
  r.attempt=sw.attempt_id;
  const proof=sw.receipt,o=current?.owner;
  const matches=target=>same(target,o)&&
   (o.mode==='official'||target.profile===state.device_profile.id)&&
   (o.mode!=='teleoperation'||target.user_id===o.user_id);
  // A paired glove can already have data while the switch is waiting on the
  // hand. Stage these observations privately until a matching receipt arrives.
  if(r.early&&(r.early.key!==current?.key||!matches(sw.target)))return false;
  if(sw.busy===true){
   if(r.key)return false;
   if(sw.phase==='connecting'&&matches(sw.target)&&current.key!==r.priorOwner){
    r.early??={key:current.key,open:now-r.start};
    if(current.fresh===true)r.early.first??=now-r.start;
   }
   return true;
  }
  if(sw.busy!==false||sw.phase!=='connected'||proof?.version!==1||proof.request_id!==r.requestId||
     proof.attempt_id!==r.attempt||!same(r,o)||!matches(proof.target)||!matches(sw.target)||
     r.priorOwner===current.key||r.key&&r.key!==current.key)return false;
  if(r.mode==='teleoperation'&&proof.sdk_session!==o.session)return false;
  r.key=current.key;
  r.open??=r.early?.open??now-r.start;
  r.first??=r.early?.first;
  if(current.fresh===true)r.first??=now-r.start;
  return true;
 }
 function clear(){
  state=inventory=request=current=null;samples=[];
  render();
 }
 function accept(s){
  if(document.hidden||!s?.csrf){clear();return;}
  if(s===state)return;
  if(state&&(state.csrf!==s.csrf||state.official_viz?.network_revision!==s.official_viz?.network_revision))clear();
  const previous=current;
  state=s;current=observe(s);
  if(request&&!track(request,s.connection_switch))request=null;
  if(previous?.key!==current?.key)samples=[];
  if(current?.owner.mode==='teleoperation'){
   samples.push(current.fresh);
   if(samples.length>20)samples.shift();
  }
  render();
 }
 function node(tag,cls,parent){
  const el=document.createElement(tag);el.className=cls;parent.append(el);return el;
 }
 function panel(host,mode){
  if(!host)return null;
  const root=node('section','cp-track',host),heading=node('div','cp-heading',root);
  const name=node('span','cp-name',heading),status=node('span','cp-status',heading);
  const steps=node('dl','cp-steps',root);
  const cells=Array.from({length:3},()=>{
   const step=node('div','cp-step',steps);
   return [node('dt','cp-label',step),node('dd','cp-value',step)];
  });
  const detail=node('div','cp-note',root);
  root.hidden=true;
  return {root,mode,name,status,cells,detail};
 }
 const panels=[panel(document.getElementById('device-inventory')),
  panel(document.querySelector('#page-glove .glove-controls'),'teleoperation'),
  panel(document.querySelector('.feedback-panel'),'hand')].filter(Boolean);
 function write(el,text){if(el.textContent!==text)el.textContent=text;}
 function pending(){
  const phase=request.attempt&&state.connection_switch?.phase;
  const label=phase==='stopping'?t('结束原连接','Closing previous session'):
   phase==='connecting'?t('接入中','Opening'):t('核对中','Verifying');
  return label+' · '+elapsed(performance.now()-request.start);
 }
 function render(){
  const selected=state&&directory.selection(),target=request||current?.owner||selected;
  const sn=serial(target),mode=target?.mode,live=!!current&&(!request||request.key===current.key);
  const waiting=request&&!live,viewer=mode==='official',glove=mode==='teleoperation';
  const seen=request?request.seen:discovered(sn,target?.kind);
  for(const {root,mode:scope,name,status,cells,detail} of panels){
   root.hidden=!sn||!!scope&&scope!==mode;
   if(root.hidden)continue;
   const feedback=live&&current.fresh===true;
   const label=waiting?pending():!live?t('已选择','Selected'):viewer?t('画面已打开','Viewer open'):
    feedback?t('正在接收','Receiving'):current.fresh===false?t('反馈过期','Stale feedback'):t('等待反馈','Awaiting feedback');
   const source=viewer?t('官方画面','Viewer'):glove||target.kind==='glove'?t('手套','Glove'):t('灵巧手','Hand');
   write(name,source+' · '+sn);write(status,label);name.title=sn;
   root.dataset.state=feedback?'fresh':live&&current.fresh===false?'stale':waiting?'pending':'idle';
   root.dataset.selectionOnly=String(!live&&!request);
   root.dataset.sameDevice=String(live&&!!selected&&serial(selected)===sn);
   root.dataset.showTiming=String(!!request);
   const title=t('接入与首帧均由界面从本次连接请求起计时。未观测到的时间显示为 —。','Open and first frame are observed from request submission. Unobserved times are shown as —.');
   root.setAttribute('aria-label',t('连接进度','Connection progress')+' · '+sn);
   root.title=title;
   const labels=[t('发现时间','Discovered'),t('接入确认','Open confirmed'),t('首帧观测','First frame')];
   const values=[time(seen),elapsed(request?.open),viewer?t('未上报','Not reported'):elapsed(request?.first)];
   cells.forEach(([dt,dd],i)=>{write(dt,labels[i]);write(dd,values[i]);});
   let note='';
   if(glove&&live){
    const known=samples.filter(x=>x!==null),count=known.length?samples.filter(Boolean).length+'/'+known.length:'—';
    note=t('手套状态采样 · 新鲜 ','Glove snapshots · fresh ')+count+
     t(' · 帧龄 ',' · Frame age ')+elapsed(current.age);
    if(known.length<samples.length)note+=t(' · 未知 ',' · Unknown ')+(samples.length-known.length);
    root.title+=' '+t('仅统计最近 20 次界面状态采样，未知样本不计入分母。','Last 20 UI snapshots. Unknown samples are excluded from the ratio.');
   }
   if(!scope&&selected&&serial(selected)!==sn){
    note+=(note?' · ':'')+t('另选设备 ','Selected separately ')+serial(selected)+t('，操作前请核对编号。','. Check the serial before continuing.');
   }
   detail.hidden=!note;write(detail,note);
  }
 }
 window.addEventListener('console-state',event=>accept(event.detail));
 window.addEventListener('console-offline',clear);
 window.addEventListener('connection-progress-start',event=>begin(event.detail||{}));
 window.addEventListener('connection-switch-update',event=>{
  if(request&&!request.attempt&&event.detail?.pending===false)request.finished=performance.now();
 });
 window.addEventListener('device-inventory-update',event=>{inventory=event.detail;render();});
 window.addEventListener('device-inventory-selection',render);
 window.addEventListener('device-inventory-availability',render);
 window.addEventListener('wuji-language',render);
 document.addEventListener('visibilitychange',()=>{if(document.hidden)clear();});
 const initial=window.WujiConnection?.state();if(initial)accept(initial);
})();
