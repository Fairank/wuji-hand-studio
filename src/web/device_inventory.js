/* Shared discovery surface. Discovery never starts a device stream or motion. */
(()=>{
 'use strict';
 const host=document.getElementById('hub-device');if(!host)return;
 const t=(zh,en)=>window.WujiLocale?.lang==='en'?en:zh;
 const noticeText=value=>window.WujiLocale?.notice?.(value)??value??'';
 const make=(tag,cls,parent)=>{const element=document.createElement(tag);if(cls)element.className=cls;if(parent)parent.append(element);return element;};
 const anchor=document.createComment('shared-device-inventory');host.prepend(anchor);
 const root=make('section','di-root');root.id='device-inventory';root.setAttribute('aria-labelledby','di-title');anchor.after(root);
 const heading=make('header','di-heading',root),headingCopy=make('div','',heading),title=make('h3','',headingCopy);title.id='di-title';
 const description=make('p','di-description',headingCopy),scanControls=make('div','di-scan-controls',heading),discoveryState=make('span','di-discovery-state',scanControls),scanButton=make('button','di-refresh',scanControls);discoveryState.id='di-discovery-state';discoveryState.setAttribute('role','status');discoveryState.setAttribute('aria-live','polite');scanButton.id='di-scan';scanButton.type='button';
 const scanIcon=make('span','di-refresh-icon',scanButton);scanIcon.setAttribute('aria-hidden','true');scanIcon.innerHTML='<svg viewBox="0 0 20 20" fill="none" aria-hidden="true"><path d="M15.9 6.9A6.25 6.25 0 1 0 16.1 12M15.9 6.9V2.8M15.9 6.9h-4.1" stroke="currentColor" stroke-width="1.55" stroke-linecap="round" stroke-linejoin="round"/></svg>';const scanText=make('span','di-refresh-text',scanButton);
 const stats=make('dl','di-stats',root),statRows=[['hand','left'],['hand','right'],['glove','left'],['glove','right']].map(([kind,side])=>{const row=make('div','',stats),value=make('dd','',row),label=make('dt','',row);return{kind,side,value,label};});
 const toolbar=make('div','di-list-toolbar',root),filters=make('div','di-filters',toolbar);filters.setAttribute('role','group');
 const filterButtons=['all','hand','glove'].map(kind=>{const button=make('button','',filters);button.type='button';button.dataset.filter=kind;button.onclick=()=>setFilter(kind);return button;});
 const networkCheck=make('button','di-network-check',scanControls);networkCheck.id='di-network-check';networkCheck.type='button';networkCheck.hidden=true;networkCheck.onclick=()=>{if(!scanning&&inventory?.scanning!==true)window.WujiNetwork?.inspect().catch(()=>{});};
 const list=make('div','di-list',root);list.id='di-devices';list.setAttribute('role','radiogroup');
 const empty=make('div','di-empty',root),emptyTitle=make('strong','',empty),emptyNote=make('p','',empty);
 const notice=make('p','di-notice',root);notice.id='di-notice';notice.setAttribute('role','status');notice.setAttribute('aria-live','polite');
 const selectedArea=make('section','di-selected',root),selectionCopy=make('div','di-selection-copy',selectedArea),selectionTitle=make('strong','',selectionCopy),selectionNote=make('span','',selectionCopy),actions=make('div','di-actions',selectedArea);
 actions.id='di-maintenance-actions';
 const selectionHelp=make('span','cg-selection-help',selectionCopy);
 const buttons={};for(const mode of ['hand','official','preview','calibration']){const button=make('button',mode==='official'?'primary':'',actions);button.type='button';button.dataset.use=mode;button.onclick=event=>{if(event?.detail>1)return;use(mode);};buttons[mode]=button;}
 const handDisconnect=make('button','',actions);handDisconnect.id='di-hand-disconnect';handDisconnect.type='button';handDisconnect.hidden=true;handDisconnect.onclick=()=>disconnectHand();
 const useStatus=make('p','di-use-status',selectedArea);useStatus.setAttribute('role','status');useStatus.setAttribute('aria-live','polite');
 const advanced=make('details','di-advanced'),advancedSummary=make('summary','',advanced),advancedLabel=make('strong','',advancedSummary),advancedNote=make('span','',advancedSummary),advancedBody=make('div','di-advanced-body',advanced);
 advanced.id='di-workspace-settings';
 for(const element of [...host.children])if(element.matches('.cr-device-grid,.cr-next'))advancedBody.append(element);
 document.getElementById('settings-devices')?.append(advanced);const oldIntro=host.querySelector(':scope > .hub-intro');if(oldIntro)oldIntro.hidden=true;
 let inventory=null,previousDisplayRows=[],scanFocus='',online=false,loading=null,scanning=false,using=false,pendingMode='',filter='all',activeSerial='',useHandler=null,timer=0,lastRead=0,backoffUntil=0,lastErrorKey='',localError='',consumerError='',consoleState=null,destroyed=false,discoveryWanted=true,sessionBaseline=new Set(),sessionCount=0,pausedForSession=false,serviceRevision=0,ending=null;
 let networkReadRevision=0,manualScan=false,lastScanError='',selectionAvailable=false;
 consoleState=window.WujiConnection?.state?.()||null;
 const selectedByKind=new Map(),cards=new Map(),discoveryHolds=new Set();
 const getTime=value=>{if(typeof value==='number'&&Number.isFinite(value))return value<1e12?value*1000:value;if(typeof value==='string'){const parsed=Date.parse(value);return Number.isFinite(parsed)?parsed:0;}return 0;};
 const completedAt=()=>getTime(Object.hasOwn(inventory||{},'scan_completed_at')?inventory.scan_completed_at:inventory?.scanned_at);
 const sessionOwner=(state=consoleState||{},ready=online,owner=window.WujiDeviceUse?.current())=>{
  const g=state.glove||{},v=state.official_viz||{};if(!ready||!owner)return null;
  if(owner.kind!=='glove')return owner;
  if(owner.mode==='teleoperation')return g.busy===true&&g.connection==='receiving'&&g.glove_serial===owner.serial&&Number.isSafeInteger(g.session_id)&&g.session_id>0&&g.session_id===owner.session&&typeof g.user?.user_id==='string'&&g.user.user_id===owner.user_id&&g.profile===owner.profile&&g.profile===state.device_profile?.id&&/^hand[12]_(left|right)$/.test(g.profile||'')?owner:null;
  const reported=v.reported_device||v.device;return owner.mode==='official'&&v.active===true&&v.phase==='running'&&/^[a-f0-9]{32}$/.test(owner.session||'')&&v.session_id===owner.session&&(reported?.sn||reported?.serial)===owner.serial?owner:null;
 };
 const isOwned=row=>{const owner=sessionOwner();return !!owner&&owner.serial===(row?.sn||row?.serial)&&owner.kind===row?.kind;};
 function calibrationOwner(state=consoleState,ready=online){
  const calibration=state?.calibration||{},run=calibration.run||calibration;
  if(run.interface==='restore'||String(run.source||'').startsWith('official_user_import'))return null;
  return ready&&typeof run.id==='string'&&/^[a-f0-9]{32}$/.test(run.id)&&typeof run.serial==='string'&&!!run.serial&&(run.running===true||run.cleanup_required===true||calibration.cleanup_required===true)?run:null;
 }
 const rows=()=>{
  const current=Array.isArray(inventory?.devices)?inventory.devices.filter(d=>d&&typeof(d.sn||d.serial)==='string'):[],owner=sessionOwner(),calibration=calibrationOwner(),retained=retainedHand();
  const observed=current.length?current:online&&inventory?.scanning===true&&!inventory?.error&&!localError?previousDisplayRows.filter(row=>recentDiscovery(row)).map(row=>({...row,pending_review:true,selectable:false,official_available:false})):[];
  const sessionOnly=row=>row.in_use===true&&['glove_session_identity','sdk_identity','official_viewer_session'].includes(row.identity_source||row.source);
  const visible=observed.filter(row=>(fresh(row)&&(!sessionOnly(row)||owner&&(row.sn||row.serial)===owner.serial))||owner&&(row.sn||row.serial)===owner.serial||calibration&&(row.sn||row.serial)===calibration.serial&&row.in_use===true);
  // Teleoperation owns the glove. Its paired feedback hand is visible only
  // while both live identity and the directory agree, never a second opener.
  if(owner?.mode==='teleoperation'&&owner.kind==='glove'){
   const feedback=consoleState.glove.feedback,identity=feedback?.identified_device;
   if(feedback?.connection==='connected'&&identity?.source==='sdk_identity'&&identity.serial&&
      identity.serial===feedback.device_id&&identity.profile===owner.profile&&identity.serial!==owner.serial){
    const paired=current.find(row=>sn(row)===identity.serial&&row.kind==='hand'&&row.in_use===true&&
     row.identity_verified===true&&(row.identity_source||row.source)==='sdk_identity'&&
     row.generation+'_'+row.side===identity.profile);
    if(paired)visible.push({...paired,view_only:true,selectable:false,official_available:false});
   }
  }
  if(owner){let index=visible.findIndex(row=>(row.sn||row.serial)===owner.serial);const prior=index>=0?visible[index]:current.find(row=>(row.sn||row.serial)===owner.serial),g=consoleState?.glove||{},v=consoleState?.official_viz||{},reported=v.reported_device||v.device||{},normalize=value=>{const side=typeof value==='string'?value.toLowerCase().replace(/^handedness\./,''):'';return ['left','right'].includes(side)?side:null;};
   const side=owner.kind==='hand'&&/^hand[12]_(left|right)$/.test(owner.profile||'')?owner.profile.split('_')[1]:owner.mode==='teleoperation'?g.profile.split('_')[1]:normalize(reported.handedness)||normalize(reported.side),priorSide=normalize(prior?.side)||normalize(prior?.handedness),conflict=prior?.conflict===true||!!side&&!!priorSide&&side!==priorSide;
   const stale=!prior||!fresh(prior)||prior.pending_review===true||prior.selectable!==true,row={...(prior||{}),sn:owner.serial,serial:owner.serial,kind:owner.kind,in_use:true,pending_review:false,...!prior?{last_seen:null,stale:true,identity_verified:false}:{} ,...stale?{view_only:true,selectable:false}:{} ,...side&&!priorSide?{side,side_source:'device'}:{} ,...conflict?{conflict:true,view_only:true,selectable:false}:{} };
   if(index<0)visible.push(row);else visible[index]=row;
  }
  if(calibration){const index=visible.findIndex(row=>(row.sn||row.serial)===calibration.serial);if(index>=0)visible[index]={...visible[index],selectable:false,in_use:true};else visible.push({sn:calibration.serial,serial:calibration.serial,kind:'glove',side:null,last_seen:null,stale:true,in_use:true,selectable:false,identity_verified:false,source:'official_calibration_session'});}
  if(retained){const index=visible.findIndex(row=>(row.sn||row.serial)===retained.serial),prior=index>=0?visible[index]:{};const row={...prior,sn:retained.serial,serial:retained.serial,kind:'hand',side:null,last_seen:null,stale:true,in_use:true,selectable:false,view_only:true,cleanup_only:true,identity_verified:false,source:'owned_feedback_reader'};if(index>=0)visible[index]=row;else visible.push(row);}
  return visible;
 };
 const sn=row=>row?.sn||row?.serial||'';
 const fresh=row=>{const seen=getTime(row?.last_seen),ttl=Number(inventory?.ttl_s),age=Date.now()-seen;return online&&row?.stale!==true&&seen>0&&age>=0&&age<((Number.isFinite(ttl)&&ttl>0?ttl:30)*1000);};
 function recentDiscovery(row,ttl=inventory?.ttl_s){const seen=getTime(row?.last_seen),age=Date.now()-seen,limit=Math.min(Number.isFinite(Number(ttl))&&Number(ttl)>0?Number(ttl):30,Number.isFinite(row?.review_ttl_s)&&row.review_ttl_s>0?row.review_ttl_s:30,30)*1000;return row?.in_use!==true&&row?.stale!==true&&seen>0&&age>=0&&age<limit;}
 function rememberDiscovery(value){const found=Array.isArray(value.devices)?value.devices:[];if(value.error||!found.length&&value.scanning!==true){previousDisplayRows=[];return;}previousDisplayRows=(found.length?found:previousDisplayRows).filter(row=>row&&typeof(row.sn||row.serial)==='string'&&recentDiscovery(row,value.ttl_s)).map(row=>found.length?{...row,review_ttl_s:Math.min(Number.isFinite(Number(value.ttl_s))&&Number(value.ttl_s)>0?Number(value.ttl_s):30,30)}:row);}
 const validId=value=>typeof value==='string'&&/^[a-f0-9]{32}$/.test(value);
 const validSerial=value=>typeof value==='string'&&/^[A-Za-z0-9][A-Za-z0-9_-]{0,79}$/.test(value);
 // A fresh advertisement cannot authorize a second open during a handover.
 function openingGlove(state){
  if(!state?.csrf)return null;
  const sw=state.connection_switch||{},v=state.official_viz||{},prep=state.calibration_connection;
  const follow=state.calibrated_teleoperation,cal=state.calibration?.run||state.calibration;
  if(follow?.busy===true&&['exporting','connecting'].includes(follow.phase)&&!follow.error&&!follow.cleanup_error&&!follow.cancel_requested&&
     cal?.status==='completed'&&cal.running===false&&cal.cleanup_confirmed===true&&cal.interface!=='restore'&&
     validId(follow.run_id)&&follow.run_id===cal.id&&validId(follow.attempt_id)&&validSerial(follow.serial)&&follow.serial===cal.serial&&
     (follow.sdk_session==null||Number.isSafeInteger(follow.sdk_session)&&follow.sdk_session>0&&follow.sdk_session===state.glove?.session_id))
   return {serial:follow.serial,preparing:false};
  if(prep?.busy===true&&!prep.cancel_requested&&['validating','stopping','starting'].includes(prep.phase)&&prep.interface!=='restore'&&validId(prep.request_id)&&validSerial(prep.serial))
   return {serial:prep.serial,preparing:true};
  const target=sw.target;
  if(sw.busy===true&&!sw.cancel_requested&&validId(sw.request_id)&&validId(sw.attempt_id)&&
     ['connecting','stopping'].includes(sw.phase)&&['teleoperation','calibration'].includes(target?.mode)&&validSerial(target.serial))
   return {serial:target.serial,preparing:false};
  if(v.phase==='starting'&&validId(v.session_id)&&v.device?.device_type==='wuji_glove'&&validSerial(sn(v.device)))
   return {serial:sn(v.device),preparing:false};
  return null;
 }
 const usable=row=>(!scanning&&inventory?.scanning!==true||inventory?.discovery_interruptible===true)&&!!row&&!row.workspace_owners?.length&&!(row.kind==='glove'&&openingGlove(consoleState)?.serial===sn(row))&&row.pending_review!==true&&['hand','glove'].includes(row.kind)&&(row.conflict!==true&&row.selectable===true&&fresh(row)||row.view_only===true&&isOwned(row)||row.cleanup_only===true&&retainedHand()?.serial===(row.sn||row.serial));
 const visible=()=>!document.hidden&&!root.closest('[hidden]')&&root.getClientRects().length>0&&getComputedStyle(root).visibility!=='hidden';
 function identity(row){
  return {serial:sn(row),kind:row.kind,generation:row.generation||null,
   side:row.side_source!=='serial_hint'&&['left','right'].includes(row.side)?row.side:null};
 }
 function compatible(row,choice){
  if(!choice||sn(row)!==choice.serial||row.kind!==choice.kind)return false;
  const id=identity(row);
  return !(choice.generation&&id.generation&&choice.generation!==id.generation||
           choice.side&&id.side&&choice.side!==id.side);
 }
 const selected=()=>rows().find(row=>sn(row)===activeSerial&&compatible(row,selectedByKind.get(row.kind))&&(filter==='all'||filter===row.kind))||null;
 const clone=row=>row?JSON.parse(JSON.stringify(row)):null;
 const setText=(element,value)=>{if(element.textContent!==value)element.textContent=value;};
 const addressConflict=row=>Array.isArray(row?.address_conflicts)&&row.address_conflicts.length>0;
 const sideLabel=row=>row.conflict===true&&(!addressConflict(row)||row.conflicts?.length)?t('身份冲突','Identity conflict'):row.side==='left'?t('左','Left'):row.side==='right'?t('右','Right'):row.in_use===true||isOwned(row)?t('左右待确认','Side unknown'):t('连接后识别左右','Detected after connection');
 function deviceName(row){const kind=row.kind==='glove'?'Wuji Glove':row.kind==='hand'?'Wuji Hand':t('待识别设备','Unidentified device');const generation=row.generation==='hand2'?' 2':row.generation==='hand1'?' 1':row.generation==='glove1'?' 1':'';const revision=row.hardware_revision;
  const known=row.generation==='hand2'&&['2.1','2.2','2.3'].includes(revision)||row.generation==='glove1'&&revision==='1.3';
  if(!known||!['serial_hint','sdk_hw_version'].includes(row.hardware_revision_source))return kind+generation;
  return kind+' '+revision+(row.generation==='hand2'?' Beta':'')+(row.hardware_revision_source==='serial_hint'?t('（待核对）',' (unconfirmed)'):'');}
 function brief(row){return deviceName(row)+' · '+sideLabel(row);}
 function ownerLabel(row){
  if(!online||!row)return '';const owner=sessionOwner();if(owner?.serial===sn(row))return owner.purpose==='teleoperation'?t('遥操作','Teleoperation'):owner.purpose==='cli_view'?'CLI':t('灵巧手反馈','Hand feedback');const serial=sn(row),state=consoleState||{},run=calibrationOwner();
  if(serial&&run?.serial===serial)return run.running===true?run.status==='starting'?t('标定准备中','Preparing calibration'):run.status==='solving'?t('正在生成手型','Creating model'):run.status==='cancelling'?t('正在结束标定','Ending calibration'):t('标定中','Calibrating'):t('待结束确认','Awaiting session end');
  if(serial&&retainedHand()?.serial===serial)return t('反馈任务待结束','Feedback task awaiting close');
  const viewer=state.official_viz||{},device=viewer.reported_device||viewer.device;if(serial&&sn(device)===serial&&viewer.active===true&&viewer.phase==='running'&&viewer.session_id)return t('画面会话','Viewer session');
  return row.in_use===true?t('会话占用','Session in use'):'';
 }
 function informSelection(){const row=selected();window.dispatchEvent(new CustomEvent('device-inventory-selection',{detail:{device:clone(row),serial:sn(row),kind:row?.kind||null}}));}
 function setFilter(kind){
  filter=kind;
  // Keep the per-purpose choices, but never offer actions for a hidden serial.
  if(activeSerial&&filter!=='all'&&selected()?.kind!==filter){
   activeSerial='';consumerError='';render();informSelection();
  }else render();
 }
 // Quick search moves focus only. Explicit radio activation owns the selection.
 function locate(serial){
  if(!online||destroyed||!serial||typeof serial!=='string')return false;
  const item=rows().find(row=>sn(row)===serial);
  if(!item)return false;
  if(filter!=='all'&&filter!==item.kind)setFilter('all');
  if(location.hash!=='#home'){location.hash='#home';window.WujiWorkspace?.showPage?.();}
  const entry=cards.get(serial);if(!entry)return false;
  if(entry.radio.disabled)entry.card.tabIndex=-1;
  (entry.radio.disabled?entry.card:entry.radio).focus?.({preventScroll:true});
  entry.card.scrollIntoView?.({block:'nearest',inline:'nearest'});
  return true;
 }
 function select(serial){
  if(!serial){
   const changed=!!activeSerial;
   activeSerial='';selectedByKind.clear();consumerError='';render();
   if(changed)informSelection();
   return true;
  }
  const row=rows().find(d=>sn(d)===serial);
  if(!usable(row))return false;
  const changed=activeSerial!==serial;
  if(filter!=='all'&&filter!==row.kind)filter='all';
  activeSerial=serial;selectedByKind.set(row.kind,identity(row));consumerError='';render();
  if(changed)informSelection();
  return true;
 }
 async function use(mode){
  const row=selected();if(using||!usable(row)||buttons[mode]?.disabled)return false;
  const own=serviceRevision;
  consumerError='';using=true;pendingMode=mode==='hand'&&mainHand()?.serial===sn(row)?'hand-view':mode;render();
  try{
   if(typeof useHandler!=='function')throw Error(t('此工作区入口尚未就绪，请稍后重试。','This workspace entry is not ready. Retry shortly.'));
   window.dispatchEvent(new CustomEvent('device-inventory-use',{detail:{mode,device:clone(row)}}));
   if(own!==serviceRevision)return false;
   await useHandler(mode,clone(row));return own===serviceRevision;
  }catch(error){if(own===serviceRevision)consumerError=error.message||t('操作未完成','The operation did not complete');return false;}
  finally{if(own===serviceRevision){using=false;pendingMode='';render();}}
 }
 function retainedHand(){
  const state=consoleState||{},value=state.hand_feedback_session;
  return online&&state.connection==='error'&&value?.source==='owned_feedback_reader'&&typeof value.serial==='string'&&/^[A-Za-z0-9][A-Za-z0-9_-]{0,79}$/.test(value.serial)&&Number.isSafeInteger(value.session)&&value.session>0&&value.session===state.session_generation&&(!state.device_id||state.device_id===value.serial)&&typeof value.can_disconnect==='boolean'&&typeof value.exit_confirmed==='boolean'?value:null;
 }
 function mainHand(){
  const state=consoleState||{},owner=sessionOwner(),identity=state.identified_device||{},profile=state.device_profile?.id;
  const retained=retainedHand();if(retained&&typeof state.csrf==='string'&&state.csrf&&/^[a-f0-9]{64}$/.test(state.connection_switch?.expected_owner||''))return {serial:retained.serial,session:retained.session,profile:retained.profile,token:state.csrf,expected_owner:state.connection_switch.expected_owner,recovery:true,can_disconnect:retained.can_disconnect};
  if(!online||owner?.mode!=='hand'||owner.kind!=='hand'||state.connection!=='connected'||state.device_id!==owner.serial||!Number.isSafeInteger(owner.session)||owner.session<=0||state.session_generation!==owner.session||identity.source!=='sdk_identity'||identity.serial!==owner.serial||identity.profile!==profile||!/^hand[12]_(left|right)$/.test(profile||'')||typeof state.csrf!=='string'||!state.csrf||!/^[a-f0-9]{64}$/.test(state.connection_switch?.expected_owner||''))return null;
  return {serial:owner.serial,session:owner.session,profile,token:state.csrf,expected_owner:state.connection_switch.expected_owner};
 }
 function handDisconnectable(){const state=consoleState||{},current=mainHand(),reader=state.hand_feedback_session;
  const readonlyRelease=!!current&&reader?.source==='owned_feedback_reader'&&reader.serial===current.serial&&reader.session===current.session&&reader.profile===current.profile&&reader.can_disconnect===true;
  return !!current&&(!current.recovery||current.can_disconnect===true)&&state.hardware?.active===false&&(state.hardware?.stop_confirmed!==false||readonlyRelease)&&!state.hardware_control_id&&!state.recording?.active&&!state.program?.active&&!state.group?.active&&!state.glove?.busy&&!(state.unconfirmed_devices||[]).length;}
 async function disconnectHand(){
  const current=mainHand();if(ending||using||!current||sn(selected())!==current.serial||!handDisconnectable())return false;
  const own={...current,revision:serviceRevision};ending=own;using=true;pendingMode='disconnect';consumerError='';render();
  const owns=()=>ending===own&&serviceRevision===own.revision&&consoleState?.csrf===own.token;
  try{const response=await fetch('/api/action',{method:'POST',headers:{'Content-Type':'application/json','X-Console-Token':own.token},body:JSON.stringify({name:'hand_feedback_disconnect',expected_owner:own.expected_owner,serial:own.serial,expected_session:own.session}),signal:AbortSignal.timeout(20000)}),result=await response.json();if(!owns())return false;if(!response.ok||result.ok===false)throw Error(result.error||t('断开未完成，请核对设备状态。','Disconnect did not complete. Review device status.'));await window.WujiConnection?.refresh();if(owns())await refresh();return true;
  }catch(error){const current=mainHand();if(owns()&&current?.serial===own.serial&&current.session===own.session)consumerError=error.message;return false;}
  finally{if(owns()){ending=null;using=false;pendingMode='';render();}}
 }
 function openCalibrationSession(serial,event){
  event?.preventDefault();event?.stopPropagation();const owner=calibrationOwner();if(!owner||owner.serial!==serial)return;
  window.WujiConnectionHub?.show('calibration');
 }
 function createCard(serial){
  const card=make('label','di-device'),radio=make('input','',card);radio.type='radio';radio.name='inventory-device';radio.value=serial;radio.onchange=()=>{
   if(select(serial)&&!selectedArea.hidden&&activeSerial===serial)selectedArea.scrollIntoView?.({block:'nearest',inline:'nearest'});
  };
  const icon=make('span','di-device-icon',card);icon.setAttribute('aria-hidden','true');
  const copy=make('span','di-device-copy',card),name=make('strong','',copy),meta=make('span','di-device-meta',copy),identity=make('span','di-device-serial',copy),status=make('span','di-device-state',card);
  const calibrationLink=make('a','di-calibration-link',copy);calibrationLink.href='#connection';calibrationLink.hidden=true;calibrationLink.onclick=event=>openCalibrationSession(serial,event);
  const value={card,radio,icon,name,meta,identity,status,calibrationLink};cards.set(serial,value);return value;
 }
 // Ownership and fresh connection evidence are different. Stale feedback
 // keeps its owner; it must never silently resume discovery as a disconnect.
 function connectionSnapshot(){
  const owners=new Set(),success=new Set(),s=consoleState||{},g=s.glove||{},v=s.official_viz||{},identity=s.identified_device||{};
  const key=(serial,fallback)=>typeof serial==='string'&&serial?'device:'+serial:'session:'+fallback;
  const handSerial=s.device_id||identity.serial;
  if(s.connection&&s.connection!=='disconnected')owners.add(key(handSerial,'hand'));
  if(s.connection==='connected'&&s.stale===false&&identity.source==='sdk_identity'&&identity.serial&&identity.serial===s.device_id&&/^hand[12]_(left|right)$/.test(identity.profile||'')&&identity.profile===s.device_profile?.id)success.add(key(identity.serial,'hand'));
  if(g.busy===true||['connecting','receiving'].includes(g.connection))owners.add(key(g.glove_serial||g.device_id,'glove'));
  if(g.connection==='receiving'&&g.stream?.fresh===true&&typeof g.glove_serial==='string'&&g.glove_serial)success.add(key(g.glove_serial,'glove'));
  const officialSerial=sn(v.reported_device)||sn(v.device);
  const readOnlyScan=v.scanning===true&&v.active!==true&&v.reserved!==true&&!v.session_id&&!v.cleanup_required&&!v.error&&!['starting','running','stopping'].includes(v.phase);
  if(!readOnlyScan&&(v.active===true||v.reserved===true||v.busy===true||['starting','running','stopping'].includes(v.phase)))owners.add(key(officialSerial,'official'));
  if(v.active===true&&v.phase==='running'&&typeof officialSerial==='string'&&officialSerial)success.add(key(officialSerial,'official'));
  const calibration=s.calibration||{},run=calibration.run||calibration,calibrationOwned=run.running===true||run.cleanup_required===true||calibration.cleanup_required===true;
  if(calibrationOwned)owners.add(key(run.serial,'calibration'));
  // This is session ownership, never proof of streaming or a fresh sensor frame.
  if(run.running===true&&typeof run.id==='string'&&run.id&&typeof run.serial==='string'&&run.serial&&['collecting','solving','terminal'].includes(run.status))success.add(key(run.serial,'calibration'));
  if(online)for(const row of inventory?.devices||[]){
   const serial=sn(row);if(row?.in_use===true)owners.add(key(serial,'inventory'));
   if(!serial||!Array.isArray(row.observations))continue;
   if(row.observations.some(observation=>observation&&(observation.sn||observation.serial)===serial&&['sdk_identity','glove_session_identity'].includes(observation.source)&&observation.identity_verified===true&&observation.stale===false&&observation.in_use===true))success.add(key(serial,'inventory'));
  }
  for(const serial of success)owners.add(serial);
  return {owners,success,allGone:online&&!!consoleState&&!!inventory&&!scanning&&inventory.scanning!==true&&!inventory.error&&!(inventory.workspace_errors||[]).length&&s.connection==='disconnected'&&g.busy!==true&&v.active!==true&&!owners.size&&!(s.unconfirmed_devices||[]).length};
 }
 function syncDiscoveryIntent(){
  const sessions=connectionSnapshot();
  for(const serial of sessionBaseline)if(!sessions.owners.has(serial))sessionBaseline.delete(serial);
  if([...sessions.success].some(serial=>!sessionBaseline.has(serial))){discoveryWanted=false;pausedForSession=true;}
  for(const serial of sessions.success)sessionBaseline.add(serial);
  if(pausedForSession&&sessions.allGone){discoveryWanted=true;pausedForSession=false;sessionBaseline.clear();}
  sessionCount=sessions.owners.size;
 }
 async function findMore(){
  if(destroyed||scanning||using)return;
  const own=serviceRevision,network=networkReadRevision;
  // Existing sessions must not immediately pause the user's add-device intent.
  sessionBaseline=connectionSnapshot().owners;discoveryWanted=true;render();schedule(0);
  await refresh();if(destroyed||own!==serviceRevision||network!==networkReadRevision||!visible()||!discoveryWanted)return;
  await scan(true);
 }
 function emptyGuidance(){
  if(sessionCount)return t('当前会话可在设备任务中查看。','View current sessions in Device tasks.');
  if(!discoveryWanted)return t('选择“添加设备”继续查找。','Choose Add device to resume discovery.');
  if(inventory?.network_notice)return '';
  const link=window.WujiNetwork?.summary?.();
  if(link?.setup==='pending')return t('正在配置网口，完成后将继续查找。','Adapter setup is in progress. Discovery will resume when it finishes.');
  if(link?.setup==='failed')return t('网口配置未完成，请打开“检查连接”查看详情。','Open Check connection to review the adapter setup failure.');
  switch(link?.code){
   case 'no_ethernet':return t('未检测到有线网卡。请接好扩展坞，列表会自动刷新。','No Ethernet adapter detected. Plug in the dock. The list refreshes automatically.');
   case 'cable_unplugged':return t('网口未接通。请检查设备供电和扩展坞上的网线。','No Ethernet link. Check device power and the cable at the dock.');
   case 'usb_device':return t('一代灵巧手请接入 USB 数据线。','Connect Hand 1 with a USB data cable.');
   case 'multiple_adapters':case 'route_required':return t('打开“检查连接”，按编号核对接入设备的网卡。','Open Check connection and identify the adapter by its number.');
   case 'subnet_mismatch':case 'network_in_use':case 'route_conflict':return t('打开“检查连接”，核对设备所在网口和 IP 地址。','Open Check connection to review the device port and IP address.');
   case 'subnet_ready':return t('网段已匹配。请确认设备已通电，再点“重新查找”。','The subnet matches. Check device power, then choose Find devices.');
   default:return t('接通设备电源，检查网线或 USB 数据线。列表会自动刷新。','Power on the device and check Ethernet or USB. The list refreshes automatically.');
  }
 }
 // Task status belongs to the current service, independent of a directory
 // read. These hints are for rendering only. Never expose them via rows(),
 // selection(), the firmware queue, connection requests or discovery leases.
 function gloveTask(state){
  if(!state?.csrf)return null;
  const sw=state.connection_switch||{},v=state.official_viz||{};
  const run=calibrationOwner(state,true);
  if(run&&validSerial(run.serial))return {serial:run.serial,session:run.id,
   label:run.running?t('标定中','Calibrating'):t('待结束确认','Awaiting session end')};
  const owner=sessionOwner(state,true,sw.current_owner||null);
  if(!sw.owner_error&&owner?.kind==='glove'&&validSerial(owner.serial)){
   if(owner.mode==='teleoperation')return {serial:owner.serial,session:owner.session,label:t('遥操作','Teleoperation')};
   if(owner.mode==='official'&&sn(v.reported_device)===owner.serial)
    return {serial:owner.serial,session:owner.session,label:t('官方画面','Official view')};
  }
  const pending=openingGlove(state);
  if(pending)return {serial:pending.serial,label:pending.preparing?t('标定准备中','Preparing calibration'):t('接入中','Connecting')};
  return null;
 }
 // Allow at most one short rediscovery window on the Devices page. Do
 // not carry a hidden task across a long absence, even on the same adapter.
 const reviewWindow=15000,maxAbsence=30*60*1000;
 let review=null;
 function startReview(serial,baseline){
  const now=Date.now();
  review={serial,baseline,expires:now+maxAbsence,until:visible()?now+reviewWindow:0};
 }
 function trackGlove(previous,next){
  const before=gloveTask(previous),after=gloveTask(next),cal=next.calibration?.run||next.calibration;
  if(after||!next.csrf||next.connection_switch?.owner_error||cal?.interface==='restore'||next.connection_switch?.current_owner){
   review=null;return;
  }
  // Retain only a serial observed on this transition. No user, side, address
  // or claimed session is carried over. The next completed scan is final.
  if(!before?.session||!online||inventory?.error)return;
  const baseline=Math.max(completedAt(),getTime(next.official_viz?.scan_completed_at));
  startReview(before.serial,baseline);
  reviewDirectory(inventory);
 }
 function reviewDirectory(value,initial=false){
  // A UI reload can miss the end event. Only bridge the exact glove still
  // present in the last physical scan, never a historical calibration alone.
  if(initial&&!review&&!networkReadRevision&&!serviceRevision&&consoleState?.csrf&&!gloveTask(consoleState)){
   const run=consoleState.calibration?.run||consoleState.calibration;
   if(run?.status==='completed'&&run.running===false&&run.cleanup_confirmed===true&&run.interface==='guided'&&
      validId(run.id)&&validSerial(run.serial)&&!consoleState.connection_switch?.current_owner){
    const row=value.devices.find(item=>sn(item)===run.serial),baseline=completedAt(),seen=getTime(row?.last_seen);
    if(row?.kind==='glove'&&row.stale===true&&row.in_use===false&&['official_cli','controller_discovery'].includes(row.source)&&
       seen>0&&seen<=baseline&&baseline-seen<10000&&Date.now()-baseline<maxAbsence&&Date.now()>=baseline)
     startReview(run.serial,baseline);
   }
  }
  if(review&&(value.error||value.workspace_errors?.length||value.conflicts?.some(item=>item.serial===review.serial)||
     completedAt()>review.baseline||value.devices.some(item=>sn(item)===review.serial&&
       (item.kind!=='glove'||item.conflict||addressConflict(item)))))review=null;
 }
 function displayRows(current){
  const all=current.slice(),listed=new Set(current.map(sn));
  const add=(serial,label)=>{
   if(!validSerial(serial)||listed.has(serial))return;
   listed.add(serial);
   all.push({sn:serial,kind:'glove',stale:true,selectable:false,displayLabel:label});
  };
  const task=gloveTask(consoleState);
  if(task){
   const index=all.findIndex(row=>sn(row)===task.serial&&row.kind==='glove');
   if(index<0)add(task.serial,task.label);
   else if(!task.session&&!all[index].conflict&&!addressConflict(all[index]))all[index]={...all[index],displayLabel:task.label};
  }
  if(online&&!inventory?.workspace_errors?.length&&!inventory?.error){
   for(const row of inventory?.devices||[]){
    if(row?.kind==='glove'&&row.in_use===true&&row.workspace_owners?.some(item=>validSerial(item?.id)))
     add(sn(row),t('其他工作区占用','In another workspace'));
   }
  }
  if(review&&!task&&online){
   if(!review.until&&visible())review.until=Date.now()+reviewWindow;
   if((review.until&&Date.now()>=review.until)||Date.now()>=review.expires)review=null;
   else add(review.serial,scanning||inventory?.scanning?t('复查中','Checking again'):t('待复查','Awaiting rediscovery'));
  }
  return all;
 }
 function render(){
  syncDiscoveryIntent();
  const currentRows=rows(),all=displayRows(currentRows).sort((a,b)=>(a.kind||'').localeCompare(b.kind||'')||(a.side||'').localeCompare(b.side||'')||sn(a).localeCompare(sn(b)));
  // Fill missing details on a later report, but never rebind to a different
  // kind, generation or confirmed side just because a serial happens to match.
  for(const [kind,choice] of selectedByKind){
   const row=currentRows.find(item=>sn(item)===choice.serial);
   if(!row)continue;
   if(compatible(row,choice)){
    const id=identity(row);
    choice.generation??=id.generation;choice.side??=id.side;
   }else{
    selectedByKind.delete(kind);
    if(activeSerial===choice.serial){activeSerial='';consumerError='';informSelection();}
   }
  }
  const busy=scanning||inventory?.scanning===true,blockingDiscovery=busy&&inventory?.discovery_interruptible!==true,globalBusy=window.WujiConnectionSwitch?.busy()===true,hasSelection=!!selected(),row=selected(),canUse=usable(row)&&!using&&!blockingDiscovery&&!globalBusy,canConnect=canUse&&row?.view_only!==true&&row?.pending_review!==true&&fresh(row)&&row?.selectable===true;
  if(busy&&document.activeElement?.name==='inventory-device'&&!scanFocus)scanFocus=document.activeElement.value;
  const multiple=filter!=='glove'&&all.filter(item=>item.kind==='hand'&&fresh(item)&&item.pending_review!==true).length>1;
  setText(title,root.closest('#page-home')?t('当前设备','Current devices'):t('发现你的设备','Your devices'));
  description.dataset.multiple=String(multiple);
  setText(description,multiple?t('已发现多只灵巧手。请按机身序列号选择，连接后核对左右手。','Multiple hands found. Match the serial number on the hand and verify the side after connecting.'):t('选中设备后，选择要使用的功能。','Select a device, then choose how to use it.'));
  if(!online||!busy||discoveryHolds.size)manualScan=false;
  const waiting=!busy&&inventory?.scan_allowed!==true;
  const scanState=!online?'offline':discoveryHolds.size||!discoveryWanted?'paused':manualScan?'scanning':waiting?'waiting':'ready';
  let statusCopy=t('自动查找','Auto-discovery');
  if(!online)statusCopy=t('服务未连接','Service offline');
  else if(discoveryHolds.size)statusCopy=t('更新中，查找暂停','Paused for update');
  else if(!discoveryWanted)statusCopy=t('查找已暂停','Discovery paused');
  else if(manualScan)statusCopy=t('正在查找…','Finding devices…');
  else if(waiting)statusCopy=t('等待查找','Waiting to discover');
  setText(discoveryState,statusCopy);discoveryState.dataset.state=scanState;
  const retryRead=!online&&!!consoleState?.csrf&&!!localError;
  setText(scanText,retryRead?t('重新读取','Reload list'):!discoveryWanted?t('添加设备','Add device'):t('重新查找','Find devices'));
  scanButton.dataset.state=scanState;scanButton.setAttribute('aria-busy',String(manualScan));
  scanButton.setAttribute('aria-label',retryRead?t('重新读取设备列表','Reload device list'):!discoveryWanted?t('添加设备，恢复自动查找','Add device and resume automatic discovery'):t('重新查找设备','Find devices again'));
  scanButton.disabled=using||discoveryHolds.size>0||(!retryRead&&(!online||busy||discoveryWanted&&waiting));
  scanButton.title=retryRead?scanText.textContent:!online?t('正在读取设备状态','Reading device status'):!discoveryWanted?t('恢复自动查找','Resume automatic discovery'):waiting?(noticeText(inventory?.blocked_reason)||t('当前会话暂不允许查找','Discovery is unavailable during this session')):'';
  const completed=completedAt();
  discoveryState.title=completed?t('上次查找结束于 ','Last checked at ')+new Date(completed).toLocaleTimeString(window.WujiLocale?.lang==='en'?'en-US':'zh-CN'):'';
  for(const entry of statRows){setText(entry.value,String(all.filter(d=>d.kind===entry.kind&&d.side===entry.side).length));setText(entry.label,t((entry.side==='left'?'左':'右')+(entry.kind==='hand'?'灵巧手':'手套'),(entry.side==='left'?'Left ':'Right ')+(entry.kind==='hand'?'hand':'glove')));}
  filters.setAttribute('aria-label',t('筛选设备','Filter devices'));for(const button of filterButtons){setText(button,button.dataset.filter==='all'?t('全部','All'):button.dataset.filter==='hand'?t('灵巧手','Hands'):t('手套','Gloves'));button.setAttribute('aria-pressed',String(button.dataset.filter===filter));}
  for(const button of filterButtons){
   const kind=button.dataset.filter,count=String(kind==='all'?all.length:all.filter(item=>item.kind===kind).length);
   if(button.dataset.count!==count)button.dataset.count=count;
   button.setAttribute('aria-label',button.textContent+' '+count);
  }
  const blocked=!busy&&inventory?.scan_allowed===false?(inventory.blocked_reason||t('当前环境暂不能查找，请检查官方组件和控制环境。','Discovery is unavailable in the current environment. Check official components and the controller setup.')):'',error=localError||inventory?.error||(busy?lastScanError:'');
  const conflictingIp=all.some(item=>fresh(item)&&addressConflict(item));
  const ipNotice=conflictingIp?t('有设备使用相同 IP 地址。请为它们设置不同地址后重新查找。','Some devices share an IP address. Give them distinct addresses, then find devices again.'):'';
  setText(notice,noticeText(error||ipNotice||blocked||inventory?.network_notice));notice.hidden=!notice.textContent;notice.dataset.error=String(!!error||conflictingIp);notice.dataset.tone=error||conflictingIp?'warning':'info';
  setText(networkCheck,t('检查连接','Check connection'));networkCheck.hidden=!online||!window.WujiNetwork?.available();networkCheck.disabled=busy;networkCheck.setAttribute('aria-disabled',String(busy));
  const shown=all.filter(d=>filter==='all'||d.kind===filter);list.setAttribute('aria-label',t('已发现设备，按编号选择','Discovered devices; select by serial number'));
  const existing=new Set();for(let index=0;index<shown.length;index++){
   const item=shown[index],serial=sn(item),hint=item.workspace_owners?.length?t('其他工作区占用','In another workspace'):item.displayLabel;existing.add(serial);const itemCard=cards.get(serial)||createCard(serial),{card,radio,icon,name,meta,identity,status,calibrationLink}=itemCard;
   const enabled=!hint&&usable(item);radio.disabled=using||globalBusy||!enabled;radio.checked=!hint&&activeSerial===serial;card.dataset.selected=String(radio.checked);card.dataset.available=String(enabled);card.dataset.kind=item.kind||'unknown';
   icon.hidden=true;icon.replaceChildren();icon.dataset.kind=item.kind||'unknown';
   const owner=ownerLabel(item),ipConflict=fresh(item)&&addressConflict(item)?t('IP 地址冲突','IP address conflict'):'';
   setText(name,deviceName(item));setText(meta,hint?'':sideLabel(item)+(item.side_source==='serial_hint'?t(' · 待核对',' · Unverified'):'')+(owner&&ipConflict?' · '+ipConflict:'')+(owner&&!fresh(item)?t(' · 发现记录已过期',' · Discovery record expired'):''));setText(identity,serial);
   const unavailable=item.selectable!==true||item.conflict===true;
   setText(status,hint||owner||ipConflict||(item.pending_review===true?t('待复查','Awaiting rediscovery'):!fresh(item)?t('已过期','Stale'):item.kind==='unknown'?t('待识别','Unidentified'):unavailable?t('暂不可用','Unavailable'):t('已发现','Discovered')));status.dataset.state=owner?'busy':ipConflict||unavailable||item.pending_review===true||!fresh(item)||item.kind==='unknown'?'muted':'ready';
   const calibration=calibrationOwner();calibrationLink.hidden=calibration?.serial!==serial;setText(calibrationLink,t('查看标定','View calibration'));
   if(list.children[index]!==card)list.insertBefore(card,list.children[index]||null);
  }
  for(const [serial,value] of cards)if(!existing.has(serial)){value.card.remove();cards.delete(serial);}
  empty.hidden=shown.length>0;list.hidden=!shown.length;
  const initial=online&&!completed&&!error&&!blocked&&discoveryWanted&&!sessionCount;
  setText(emptyTitle,!online?t('设备状态待确认','Device status unavailable'):sessionCount?t('暂无新设备','No new devices'):blocked?t('查找暂不可用','Discovery unavailable'):error?t('查找未完成','Discovery incomplete'):initial?t('正在查找设备…','Finding devices…'):filter==='glove'?t('尚未发现手套','No gloves found'):filter==='hand'?t('尚未发现灵巧手','No hands found'):t('尚未发现设备','No devices found'));
  setText(emptyNote,!online||blocked||error||shown.length?'':emptyGuidance());emptyNote.hidden=!emptyNote.textContent;
  const selectedOwner=ownerLabel(row);setText(selectionTitle,hasSelection?brief(row):t('选择一个设备','Select a device'));setText(selectionNote,hasSelection?sn(row)+(selectedOwner?' · '+selectedOwner+(fresh(row)?'':t(' · 发现记录已过期，当前会话仍保留',' · Discovery record expired; current session retained')):fresh(row)?'':t(' · 已过期，请重新查找',' · Stale; find devices again'))+(row.generation==='hand1'?t(' · 官方画面支持 Hand 2 与 Glove；Hand 1 请使用灵巧手反馈。',' · Official view supports Hand 2 and Glove. Use hand feedback for Hand 1.'):''):t('设备身份、连接和动作是不同状态。发现设备后由你选择下一步。','Discovery, connection and motion are separate states. Choose the next step after finding a device.'));
  // A bare identifier is already visible in the selected row. Keep ownership,
  // expiry and generation-specific instructions next to the actions.
  selectionNote.hidden=hasSelection&&selectionNote.textContent===sn(row);
  if(hasSelection&&selectedOwner&&row.generation!=='hand1'){
   setText(selectionNote,fresh(row)?selectedOwner:t('发现记录已过期，当前会话仍保留','Discovery record expired; current session retained'));
  }
  const connectedOwner=sessionOwner(),gloveView=row?.kind==='glove'&&connectedOwner?.kind==='glove'&&['official','teleoperation'].includes(connectedOwner?.mode)&&connectedOwner.serial===sn(row),handView=row?.kind==='hand'&&connectedOwner?.mode==='hand'&&connectedOwner.serial===sn(row);
  setText(buttons.official,row?.kind==='glove'?(gloveView?t('查看','View'):t('官方画面','Official view')):t('原版画面','Official view'));
  setText(buttons.preview,gloveView?t('遥操作','Teleoperation'):t('接入遥操作','Connect for teleoperation'));
  buttons.preview.title=gloveView?t('保留当前连接，前往遥操作','Go to teleoperation and keep the current session'):t('仅连接手套进行预览，不启动跟随','Connect the glove for preview only. Following stays off.');
  setText(buttons.hand,handView?t('查看','View'):t('连接灵巧手','Connect hand'));setText(buttons.calibration,t('标定','Calibrate'));
  buttons.hand.classList.toggle('primary',row?.kind==='hand');
  buttons.official.classList.toggle('primary',gloveView);
  buttons.preview.classList.toggle('primary',row?.kind==='glove'&&!gloveView);
  buttons.official.hidden=!hasSelection||row.kind==='unknown'||row.generation==='hand1';
  buttons.official.disabled=gloveView?!canUse:!canConnect||row?.official_available!==true||row?.generation==='hand1';
  buttons.preview.hidden=!hasSelection||row.kind!=='glove';buttons.preview.disabled=gloveView?!canUse:!canConnect;
  buttons.hand.hidden=!hasSelection||row.kind!=='hand';buttons.hand.disabled=handView?!canUse:!canConnect;
  const currentHand=mainHand();setText(handDisconnect,currentHand?.recovery?t('结束反馈任务','Close feedback task'):t('断开','Disconnect'));handDisconnect.hidden=!currentHand||!hasSelection||row.kind!=='hand'||sn(row)!==currentHand.serial;handDisconnect.disabled=using||globalBusy||busy||!handDisconnectable();
  buttons.calibration.hidden=!hasSelection||row.kind!=='glove';
  buttons.calibration.disabled=gloveView?!canUse||row.conflict===true:!canConnect;
  selectedArea.hidden=!hasSelection;
  const help=hasSelection&&!using&&!consumerError&&!globalBusy&&window.WujiConnectionGuide?.selection({
   kind:row.kind,canConnect,owner:!!selectedOwner,firstGeneration:row.generation==='hand1',
   staleFeedback:handView&&consoleState?.connection==='connected'&&consoleState.device_id===sn(row)&&consoleState.stale!==false,
   interrupted:row.cleanup_only===true,canDisconnect:!handDisconnect.hidden&&!handDisconnect.disabled,
  });
  setText(selectionHelp,help||'');selectionHelp.hidden=!help;
  const preparing={official:['正在准备官方画面…','Preparing official view…'],preview:['正在打开遥操作…','Opening teleoperation…'],hand:['正在连接所选灵巧手反馈…','Connecting the selected hand feedback…'],'hand-view':['正在打开灵巧手展示…','Opening the hand demonstration…'],calibration:['正在打开所选手套的标定设置…','Opening calibration settings for the selected glove…'],disconnect:['正在断开所选灵巧手反馈…','Disconnecting the selected hand feedback…']};
  setText(useStatus,noticeText(consumerError)||(using&&preparing[pendingMode]?t(...preparing[pendingMode]):''));useStatus.hidden=!useStatus.textContent;useStatus.dataset.error=String(!!consumerError);
  setText(advancedLabel,t('高级连接设置','Advanced connection settings'));setText(advancedNote,t('手动地址与兼容选项','Manual addresses and compatibility options'));advanced.hidden=!advancedBody.children.length;
  if(!busy&&scanFocus){const previous=cards.get(scanFocus)?.radio;if(previous&&!previous.disabled&&document.activeElement===document.body)previous.focus({preventScroll:true});scanFocus='';}
  // A fast scan can publish its final inventory before the local POST settles.
  // Eligibility may then change without a new selection or another GET.
  const available=!!usable(row);
  if(available!==selectionAvailable){
   selectionAvailable=available;
   window.dispatchEvent(new CustomEvent('device-inventory-availability',{detail:{available}}));
  }
 }
 function activeScan(){return inventory?.scanning===true&&online&&discoveryWanted&&!discoveryHolds.size&&visible();}
 function schedule(delay=activeScan()?300:1000){
  clearTimeout(timer);if(destroyed)return;
  // Preserve five seconds of idle time, without rounding up to the next poll.
  if(delay&&online&&discoveryWanted&&!discoveryHolds.size&&inventory?.scan_allowed===true&&!inventory.scanning&&visible()){
   const remaining=completedAt()+5000-Date.now();
   if(remaining>0)delay=Math.min(delay,Math.ceil(remaining));
  }
  timer=setTimeout(tick,delay);
 }
 async function refresh(){
  if(destroyed||loading)return loading;
  const own=serviceRevision,network=networkReadRevision;
  const current=()=>!destroyed&&own===serviceRevision&&network===networkReadRevision;
  const request=(async()=>{
   try{const response=await fetch('/api/device-inventory',{cache:'no-store',signal:AbortSignal.timeout(6000)});if(!response.ok)throw Error(t('无法读取设备列表','Device list unavailable'));const value=await response.json();if(!current())return;if(!value||!Array.isArray(value.devices)||typeof value.scan_allowed!=='boolean')throw Error(t('设备列表不完整','Incomplete device list'));const initial=inventory===null;rememberDiscovery(value);inventory=value;online=true;reviewDirectory(value,initial);localError='';lastRead=Date.now();
    if(value.scanning!==true)lastScanError=value.error||'';
    const errorKey=JSON.stringify([value.error,value.scanned_at]);if(value.error&&errorKey!==lastErrorKey){backoffUntil=Date.now()+5000;lastErrorKey=errorKey;}
    window.dispatchEvent(new CustomEvent('device-inventory-update',{detail:JSON.parse(JSON.stringify(value))}));
   }catch(error){if(current()){online=false;review=null;previousDisplayRows=[];localError=error.message;backoffUntil=Math.max(backoffUntil,Date.now()+5000);lastRead=Date.now();}}
   finally{
    if(own===serviceRevision)loading=null;render();
    if(!destroyed&&visible()){
     if(own===serviceRevision&&network!==networkReadRevision)void refresh();
     else if(current()&&online)window.WujiNetwork?.observe(inventory).then(value=>{if(value&&current())render();}).catch(()=>{});
    }
   }
  })();loading=request;return request;
 }
 async function scan(manual=false){
  const own=serviceRevision,network=networkReadRevision;
  const current=()=>!destroyed&&own===serviceRevision&&network===networkReadRevision;
  if(manual&&loading&&!scanning&&inventory?.scanning!==true){
   await loading;if(!visible()||!current())return false;
  }
  if(destroyed||discoveryHolds.size||using||!online)return false;
  if(!manual&&(!discoveryWanted||!visible()||consoleState?.connection_switch?.busy===true||window.WujiConnectionSwitch?.busy()===true||
      [...connectionSnapshot().owners].some(owner=>!sessionBaseline.has(owner))))return false;
  if(scanning||inventory?.scanning===true){
   if(manual&&!manualScan){manualScan=true;render();}
   return false;
  }
  if(loading||inventory?.scan_allowed!==true||(!manual&&Date.now()<backoffUntil))return false;
  const token=consoleState?.csrf||window.WujiConnection?.state()?.csrf;if(!token)return false;
  scanning=true;manualScan=manual;render();
  try{const response=await fetch('/api/action',{method:'POST',headers:{'Content-Type':'application/json','X-Console-Token':token},body:JSON.stringify({name:'device_inventory_scan',...manual?{retry_network:true}:{}}),signal:AbortSignal.timeout(15000)}),value=await response.json();if(!current())return false;if(!response.ok||value.ok===false)throw Error(value.error||t('设备查找未完成','Discovery did not complete'));backoffUntil=0;await refresh();return true;}
  catch(error){if(current()){localError=error.message;backoffUntil=Date.now()+5000;}return false;}
  finally{if(own===serviceRevision&&!destroyed){if(!current())manualScan=false;scanning=false;render();schedule(current()?undefined:0);}}
 }
 async function tick(){
  if(destroyed)return;
  const own=serviceRevision,network=networkReadRevision;
  if(visible()){
   // Poll the in-progress directory read more often, without starting more
   // device searches. Background and paused pages keep their original cadence.
   const watching=activeScan();
   if(!inventory||Date.now()-lastRead>=(watching?300:inventory.scanning?1000:5000))await refresh();
   // Returning to Devices or changing docks can start a second, authoritative
   // read behind the old one. Don't wait another poll or act on the old list.
   if(own===serviceRevision&&network===networkReadRevision&&loading)await loading;
   if(own!==serviceRevision||network!==networkReadRevision)return;
   if(destroyed||!visible()){schedule();return;}
   const completed=completedAt(),elapsed=Date.now()-completed;
   if(!activeScan()&&discoveryWanted&&online&&(!completed||elapsed<0||elapsed>=5000))await scan(false);
   render();
  }
  if(own===serviceRevision&&network===networkReadRevision)schedule();
 }
 scanButton.onclick=()=>scanButton.disabled?false:!online?refresh():discoveryWanted?scan(true):findMore();
 function visibilityChanged(){if(visible()){schedule(0);window.WujiNetwork?.observe(inventory).catch(()=>{});}}
 const observer=new MutationObserver(visibilityChanged);for(let element=host;element;element=element.parentElement)observer.observe(element,{attributes:true,attributeFilter:['hidden','class','style','data-page','data-hub-tab']});
 let page=document.body?.dataset?.page;
 function recheckDirectory(homeOnly=false){
  // A GET already under way can still describe the previous scene.
  const own=serviceRevision,network=networkReadRevision;
  const read=()=>{
   if(destroyed||loading||own!==serviceRevision||network!==networkReadRevision||homeOnly&&page!=='home')return;
   lastRead=0;
   if(visible()){void refresh();schedule(0);}
  };
  if(loading)loading.then(read);else read();
 }
 function pageChanged(event){
  const returning=event.detail==='home'&&page&&page!=='home';
  page=event.detail;
  if(returning&&!destroyed){
   // A filter from the last visit may hide the only remaining session.
   filter='all';render();
   recheckDirectory(true);
  }
  visibilityChanged();
 }
 window.addEventListener('workspace-page',pageChanged);window.addEventListener('hashchange',visibilityChanged);document.addEventListener('visibilitychange',visibilityChanged);window.addEventListener('wuji-language',render);
 window.addEventListener('pywebviewready',()=>{render();visibilityChanged();});
 // A status frame is only a wake-up. Only the inventory API may publish rows.
 function wakeOnDiscoveryProgress(previous,next){
  const viz=next.official_viz,old=previous.official_viz;
  const advanced=(value,prior,read)=>getTime(value)>Math.max(getTime(prior),getTime(read));
  const newer=()=>advanced(viz?.scanned_at,old?.scanned_at,inventory.scanned_at)||
   advanced(viz?.scan_completed_at,old?.scan_completed_at,inventory.scan_completed_at)||
   advanced(next.glove?.hands_at,previous.glove?.hands_at,inventory.scanned_at);
  if(!newer())return;
  if(!loading){void refresh();return;}
  // A completion can overtake an older GET. Recheck ownership and the returned
  // timestamps before starting a single follow-up. Never send another scan.
  const own=serviceRevision,network=networkReadRevision;
  loading.then(()=>{
   if(!loading&&!destroyed&&online&&own===serviceRevision&&network===networkReadRevision&&
      inventory?.scanning===true&&visible()&&newer())void refresh();
  });
 }
 function retireInventory(){
  serviceRevision++;review=null;previousDisplayRows=[];inventory=null;online=false;lastScanError='';
  loading=ending=null;using=scanning=manualScan=false;backoffUntil=lastRead=0;
  pendingMode=scanFocus=lastErrorKey=localError=consumerError='';
  discoveryWanted=true;pausedForSession=false;sessionBaseline.clear();
  select('');
 }
 const sessionBusy=s=>s.connection_switch?.busy===true||s.glove?.busy===true||s.official_viz?.active===true||
  s.calibration?.run?.running===true||s.calibration?.running===true||!!s.connection&&s.connection!=='disconnected';
 window.addEventListener('console-state',event=>{
  const previous=consoleState,next=event.detail;
  if(!previous?.csrf&&next?.csrf&&!destroyed&&visible())schedule(0);
  if(previous?.csrf&&next?.csrf&&previous.csrf!==next.csrf){
   retireInventory();
   if(!destroyed&&visible())schedule(0);
  }
  else if(previous?.csrf&&previous.csrf===next?.csrf){
   const before=previous.official_viz?.network_revision,after=next.official_viz?.network_revision;
   if(Number.isInteger(before)&&Number.isInteger(after)&&before!==after){
    networkReadRevision++;review=null;previousDisplayRows=[];lastScanError='';lastRead=backoffUntil=0;
    // Retain verified session ownership, but never offer an old port's advertisement.
    if(inventory)inventory={...inventory,devices:inventory.devices.map(row=>({...row,stale:true,selectable:false})),network_notice:null};
    schedule(0);
   }else{
    trackGlove(previous,next);
    if(next.connection==='disconnected'&&sessionBusy(previous)&&!sessionBusy(next)&&!destroyed&&visible()){
     recheckDirectory();
    }else if(!destroyed&&online&&inventory?.scanning===true&&visible()){
     wakeOnDiscoveryProgress(previous,next);
    }
   }
  }
  consoleState=next;
  if(!previous?.csrf&&next?.csrf&&online&&inventory)reviewDirectory(inventory,true);
  const current=mainHand();if(ending&&(!current||current.token!==ending.token||current.serial!==ending.serial||current.session!==ending.session||current.expected_owner!==ending.expected_owner)){ending=null;using=false;pendingMode='';}
  render();
 });window.addEventListener('device-use-update',render);
 window.addEventListener('console-offline',()=>{consoleState=null;retireInventory();localError=t('工作台服务已离线，连接状态未核对。','Workbench service offline. Connection state is unverified.');render();});
 window.WujiDeviceInventory={
  selection(kind){
   const row=kind?rows().find(item=>item.kind===kind&&compatible(item,selectedByKind.get(kind))):selected();
   return usable(row)?clone(row):null;
  },
  mount(target){if(target){if(root.parentElement!==target)target.append(root);}else if(root.previousSibling!==anchor)anchor.after(root);render();visibilityChanged();},
  canLocate(serial){return !using&&!window.WujiConnectionSwitch?.busy()&&usable(rows().find(row=>sn(row)===serial));},
  select,locate,refresh,findMore,isFresh:fresh,scan:()=>scan(true),snapshot:()=>inventory?JSON.parse(JSON.stringify(inventory)):null,
  pauseDiscovery(reason){if(typeof reason!=='string'||!reason)return;const changed=!discoveryHolds.has(reason);discoveryHolds.add(reason);if(changed)render();},
  resumeDiscovery(reason){if(discoveryHolds.delete(reason)){render();schedule(0);}},
  show(kind='all'){location.hash='#home';window.WujiWorkspace.showPage();setFilter(['hand','glove'].includes(kind)?kind:'all');schedule(0);scanButton.focus();},
  setUseHandler(handler){if(typeof handler!=='function')throw TypeError('Device inventory requires a use handler');useHandler=handler;},
  showSettings(kind){location.hash='#settings';window.WujiWorkspace?.showPage();document.getElementById('settings-tab-devices')?.click();if(kind==='glove'){location.hash='#glove';window.WujiWorkspace?.showPage();document.getElementById('glove-device')?.focus({preventScroll:true});return;}advanced.open=true;advancedBody.querySelector('#connect')?.focus();advanced.scrollIntoView({block:'nearest'});},
  destroy(){destroyed=true;clearTimeout(timer);observer.disconnect();root.remove();}
 };
 render();visibilityChanged();
})();
