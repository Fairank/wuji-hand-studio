(()=>{
 'use strict';
 const $=id=>document.getElementById(id),ws=window.WujiWorkspace;
 const t=(zh,en)=>window.WujiLocale?.lang==='en'?en:zh;
 const noticeText=value=>window.WujiLocale?.notice?.(value)??value??'';
 const body=$('page-connection')?.querySelector('.page-body');
 if(!body)return;
 const readingCanvas=document.querySelector('.page-area'),footer=readingCanvas?.querySelector(':scope > footer');
 if(footer)readingCanvas.append(footer);
 const old=[...body.children];
 const tabs=document.createElement('div');tabs.className='hub-tabs';tabs.setAttribute('role','tablist');tabs.setAttribute('aria-label',t('连接与校准分区','Connection sections'));
 const sections={};
 const definitions=[['device','设备连接','Devices'],['official','CLI 与标定','CLI & calibration'],['retarget','映射调校','Mapping']];
 const visibleDefinitions=definitions.filter(([key])=>key!=='device');
 for(const [key,zh,en] of definitions){
  const button=document.createElement('button');button.type='button';button.id='hub-tab-'+key;button.dataset.hubTab=key;button.setAttribute('role','tab');button.setAttribute('aria-controls','hub-'+key);button.textContent=t(zh,en);if(key==='device'){button.hidden=true;button.setAttribute('aria-hidden','true');button.tabIndex=-1;}tabs.append(button);
  const section=document.createElement('section');section.className='hub-section';section.id='hub-'+key;section.setAttribute('role','tabpanel');section.setAttribute('aria-labelledby',button.id);section.hidden=true;sections[key]=section;
 }
 body.replaceChildren(tabs,...Object.values(sections));
 const officialViz=window.WujiOfficialViz?.mount(sections.official,{onCalibrate:()=>startCalibration(),onTaskChange:task=>{if(task==='calibration')refresh(true);},onDeviceChange:selectSharedDevice,onDiscovery:()=>refresh(true)});
 sections.device.append(...old);
 const retarget=$('wb-retarget-title')?.closest('.wb-card');if(retarget)sections.retarget.append(retarget);
 const oldGloveNav=document.querySelector('.directory [data-page="glove"]');if(oldGloveNav)oldGloveNav.hidden=false;
 const mappingLink=$('wb-glove-settings-link');if(mappingLink)mappingLink.href='#connection';
 if(mappingLink)$('page-glove')?.querySelector('.page-heading')?.append(mappingLink);
 mappingLink?.addEventListener('click',()=>select('retarget'));

 const intro=document.createElement('div');intro.className='hub-intro';
 intro.innerHTML='<p id="hub-intro-note"></p><div class="hub-badges"><span id="hub-hand-badge"></span><span id="hub-glove-badge"></span></div>';
 sections.device.prepend(intro);
 const calib=document.createElement('div');calib.className='hub-calibration wb-card';
 calib.innerHTML=`<header class="hub-calibration-heading"><div><h3 id="hub-calib-title"></h3><p id="hub-calib-description"></p><span id="hub-calib-runtime"></span></div><div class="hub-calibration-tools"><span id="hub-calib-cli" class="hub-calib-availability"></span><button type="button" id="hub-calib-refresh"></button><a href="https://docs.wuji.tech/docs/en/wuji-cli/latest/hand-model-calibration/" target="_blank" rel="noopener" id="hub-calib-doc"></a></div></header>
 <div class="hub-calibration-workspace"><div class="hub-calibration-preparation">
 <div class="hub-calibration-setup"><div class="hub-calib-setup-caption"><strong id="hub-calib-setup-label"></strong><span id="hub-calib-setup-summary"></span></div><div class="hub-calibration-form">
 <section class="hub-calib-field hub-calib-device-field"><div class="hub-calib-field-heading"><label for="hub-calib-device"><span class="hub-calib-number" aria-hidden="true">1</span><span id="hub-glove-label"></span></label><button type="button" id="hub-calib-scan"></button></div><select id="hub-calib-device" aria-describedby="hub-calib-device-note"></select><p id="hub-calib-device-note" class="hub-field-note"></p></section>
 <section class="hub-calib-field hub-calib-profile-field"><div class="hub-calib-field-heading"><label for="hub-profile"><span class="hub-calib-number" aria-hidden="true">2</span><span id="hub-profile-label"></span></label><button type="button" id="hub-profile-new"></button></div><div class="hub-profile-current"><select id="hub-profile" aria-describedby="hub-current-profile"></select><button type="button" id="hub-profile-switch"></button></div><p id="hub-current-profile" class="hub-field-note"></p>
 <div class="hub-profile-create"><p id="hub-new-profile-title"></p><div class="hub-profile-current"><label><span id="hub-new-profile-label" class="hub-sr-only"></span><input id="hub-new-profile" maxlength="32" autocomplete="off" aria-describedby="hub-profile-name-hint"></label><button type="button" id="hub-profile-create"></button></div><p id="hub-profile-name-hint" class="hub-field-note"></p></div></section>
 <section class="hub-calib-field hub-calib-side-field"><label for="hub-side" class="hub-calib-field-heading"><span class="hub-calib-number" aria-hidden="true">3</span><span id="hub-side-label"></span></label><div class="hub-calib-side-row"><select id="hub-side" aria-describedby="hub-calib-models"><option value=""></option><option value="left"></option><option value="right"></option></select><p id="hub-calib-models" class="hub-field-note"></p></div><label class="hub-replace"><input type="checkbox" id="hub-replace"><span id="hub-replace-label"></span></label></section>
 </div></div>
 <div class="hub-calib-readiness" role="status" aria-live="polite"><div><strong id="hub-calib-ready-title"></strong><p id="hub-calib-ready-note"></p></div><button type="button" id="hub-calib-next"></button></div>
 <div class="wb-actions hub-calibration-actions"><button type="button" id="hub-calib-start" class="primary" aria-describedby="hub-calib-ready-note"></button><button type="button" id="hub-calib-cancel"></button></div>
 </div><div class="hub-calibration-session"><div id="hub-calibration-guide"></div></div></div>`;
 const calibrationPanel=document.createElement('section');calibrationPanel.id='hub-calibration';calibrationPanel.className='hub-cli-calibration';calibrationPanel.setAttribute('aria-label',t('官方标定工作区','Official calibration workspace'));
 const calibrationSummary=document.createElement('div');calibrationSummary.hidden=true;calibrationSummary.innerHTML='<span id="hub-cli-calibration-label"></span><span id="hub-cli-calibration-state"></span>';
 calibrationPanel.append(calibrationSummary,calib);officialViz?.attachCalibration(calibrationPanel);
 const deviceField=calib.querySelector('.hub-calib-device-field');deviceField.classList.add('hub-cli-device-context');
 const deviceSummary=document.createElement('strong');deviceSummary.id='hub-calib-selected-device';deviceField.querySelector('select').before(deviceSummary);
 $('hub-calib-device').hidden=true;$('hub-calib-device').tabIndex=-1;$('hub-calib-scan').hidden=true;
 const calibrationSession=calib.querySelector('.hub-calibration-session');calibrationSession.prepend(calib.querySelector('.hub-calib-readiness'),calib.querySelector('.hub-calibration-actions'));
 // The original CLI terminal needs its full width; preparation keeps its compact layout.
 calib.append($('hub-calibration-guide'));
 const endPreview=document.createElement('button');endPreview.id='hub-calib-end-preview';endPreview.type='button';endPreview.hidden=true;calib.querySelector('.hub-calibration-actions').append(endPreview);
 // Both tasks share the same toolbar and stage. Hidden legacy callbacks retain IDs.
 const sharedActions=sections.official.querySelector('.ov-display-actions');sharedActions?.prepend($('hub-calib-cancel'),$('hub-calib-refresh'),$('hub-calib-doc'));
 $('hub-calib-start').hidden=true;
 const previewOnly=s=>s?.glove?.busy===true&&s?.connection==='disconnected'&&s?.hardware?.active===false&&!s.glove.feedback?.device_id&&s.glove.hardware?.active!==true&&s.glove.hardware?.active!==null&&!(s.unconfirmed_devices||[]).length;
 const previewIntent=s=>typeof s?.csrf==='string'&&s.csrf&&Number.isSafeInteger(s.glove?.session_id)&&s.glove.session_id>0&&Number.isSafeInteger(s.glove.action_revision)&&s.glove.action_revision>=0?{csrf:s.csrf,session:s.glove.session_id,revision:s.glove.action_revision}:null;
 const samePreviewIntent=(owner,s)=>!!owner&&owner.csrf===s?.csrf&&owner.session===s?.glove?.session_id&&owner.revision===s?.glove?.action_revision;
 const guideHost=$('hub-calibration-guide');
 const guide=window.OfficialCalibration?.mount(guideHost,{language:()=>window.WujiLocale?.lang||'zh',scope:()=>serviceToken,onRestore:record=>action('calibration_backup_restore',record)});
 const advanced=document.createElement('details');advanced.id='hub-calib-advanced';advanced.innerHTML='<summary id="hub-calib-advanced-label"></summary><label for="hub-calib-interface" id="hub-calib-interface-label"></label><select id="hub-calib-interface"><option value="guided"></option><option value="terminal"></option></select><p id="hub-calib-interface-note" class="hub-field-note"></p>';
 calib.querySelector('.hub-calibration-preparation').append(advanced);
 const previous=document.createElement('details');previous.id='hub-calib-previous';previous.hidden=true;previous.innerHTML='<summary id="hub-calib-previous-label"></summary>';calib.append(previous);
 window.WujiConnectionHub={
  show(key){if(key==='visual'||key==='glove'){location.hash='#glove';ws.showPage();return;}location.hash='#connection';ws.showPage();select(key);},
  // For the setup header only. This is not a selectable directory row.
  calibrationSerial(){return consoleState&&calibrationVisible()&&officialViz.selection()?.serial===wantedGlove?wantedGlove:'';}
 };
 let active='official',calibration=null,calibrationFresh=false,consoleState=null,busy=false,calibrationStartPending=false,cancelStartPending=false,startCancelRequested=false,refreshPending=false,scanPending=false,calibrationReadAt=0,actionError='',refreshError='',wantedGlove='',newProfileOpen=false,nextAction=null,lastActiveProfile='',replacementContext='',lastStartedRunId='',lastStartedContext=null,previousResultRunId='',calibrationEpoch=0,previewEndPending=false,previewErrorOwner=null;
 // Service lifetime and each pending slot have independent owners.
 let serviceEpoch=0,serviceToken=null,publishedRunId=null,selectionEpoch=0,requestSequence=0,actionOwner=null,startOwner=null,cancelOwner=null,refreshOwner=null,scanOwner=null,previewOwner=null;
 const owner=()=>({service:serviceEpoch,token:serviceToken,id:++requestSequence,view:calibrationEpoch,selection:selectionEpoch});
 const sameService=value=>!!value&&value.service===serviceEpoch&&value.token===serviceToken;
 function retireService(token=null){
  serviceEpoch++;serviceToken=token;calibrationEpoch++;selectionEpoch++;
  actionOwner=startOwner=cancelOwner=refreshOwner=scanOwner=previewOwner=null;
  busy=calibrationStartPending=cancelStartPending=startCancelRequested=refreshPending=scanPending=previewEndPending=false;
  calibrationFresh=false;calibrationReadAt=0;actionError=refreshError='';previewErrorOwner=null;nextAction=null;lastStartedRunId=previousResultRunId='';lastStartedContext=null;publishedRunId=null;replacementContext='';
  $('hub-replace').checked=false;
 }
 function requestId(){
  const bytes=new Uint8Array(16);window.crypto.getRandomValues(bytes);
  return Array.from(bytes,value=>value.toString(16).padStart(2,'0')).join('');
 }
 function calibrationRunId(value){const run=object(value?.run)?value.run:value;return typeof run?.id==='string'&&/^[a-f0-9]{32}$/.test(run.id)?run.id:null;}
 function observePublicRun(value){
  const id=calibrationRunId(value);if(!id||id===publishedRunId)return;publishedRunId=id;
  const local=calibrationRunId(calibration);
  // A delayed pre-start poll cannot undo this page's accepted start receipt.
  if(id===local||lastStartedContext&&lastStartedContext.runId===local&&id===lastStartedContext.publicRun)return;
  calibrationEpoch++;refreshOwner=null;refreshPending=false;calibrationFresh=false;
 }
 function selectSharedDevice(serial,row){if(serial!==wantedGlove){calibrationEpoch++;selectionEpoch++;$('hub-side').value=sideOf(row);}wantedGlove=serial||'';renderCalibration();}
 window.addEventListener('device-inventory-selection',event=>{const row=event.detail?.device;if(row)selectSharedDevice(row.sn||row.serial,row);});
 window.addEventListener('device-inventory-update',()=>{renderCalibration();});
 window.addEventListener('official-viz-update',()=>renderCalibration());
 function calibrationVisible(){return active==='official'&&officialViz?.snapshot()?.task==='calibration';}
 function openCalibration(locate=false){officialViz?.setTask('calibration');window.WujiDeviceInventory?.refresh();refresh(true);if(locate)requestAnimationFrame(()=>{$('ov-device')?.scrollIntoView({block:'nearest',behavior:'instant'});$('ov-task-calibration')?.focus({preventScroll:true});});}
 function select(key){if(key==='device'){location.hash='#home';ws.showPage();return;}if(key==='visual'||key==='glove'){location.hash='#glove';ws.showPage();return;}const prepare=key==='calibration';if(prepare)key='official';if(!sections[key])key='official';const changed=active!==key;active=key;for(const [name,section] of Object.entries(sections)){
   section.hidden=name!==key;const button=$('hub-tab-'+name);button.setAttribute('aria-selected',String(name===key));button.tabIndex=name===key?0:-1;
  }
  if(window.wujiFloating?.isFloating()!==true)ws.viewerHome()?.append($('pose-console'));
  if(key==='official'){
   window.WujiDeviceInventory?.refresh();
   if(prepare||calibrationVisible())refresh(true);
   else readCalibration(false,true);
  }
  document.body.dataset.hubTab=key;
  officialViz?.syncVisibility();
  // A different task opens at its first step. Polling and same-tab refreshes
  // leave scroll, focus and unfinished form values alone.
  if(changed&&location.hash==='#connection'){
   readingCanvas?.scrollTo({top:0,behavior:'instant'});
   if(window.innerWidth<=900)tabs.scrollIntoView({block:'start',behavior:'instant'});
  }
  if(prepare)openCalibration(true);
 }
 tabs.addEventListener('click',event=>{const key=event.target.closest('[data-hub-tab]')?.dataset.hubTab;if(key)select(key)});
 tabs.addEventListener('keydown',event=>{if(!['ArrowRight','ArrowLeft','Home','End'].includes(event.key))return;const index=visibleDefinitions.findIndex(x=>x[0]===active),next=event.key==='Home'?0:event.key==='End'?visibleDefinitions.length-1:(index+(event.key==='ArrowRight'?1:-1)+visibleDefinitions.length)%visibleDefinitions.length;event.preventDefault();const key=visibleDefinitions[next][0];select(key);$('hub-tab-'+key).focus()});
 window.addEventListener('workspace-page',event=>{if(event.detail==='connection')select(active)});

 function renderStatus(){const hand=consoleState?.connection,glove=consoleState?.glove?.connection;
  $('hub-hand-badge').textContent=hand==='connected'?(consoleState?.stale?t('反馈过期','Stale feedback'):t('已连接','Connected')):hand==='connecting'?t('连接中','Connecting'):hand==='disconnected'?t('未连接','Not connected'):hand==='error'?t('连接未完成','Connection incomplete'):t('状态未知','Unknown');
  $('hub-glove-badge').textContent=glove==='receiving'?t('接收中','Receiving'):glove==='ready'?t('已发现','Discovered'):glove==='connecting'?t('连接中','Connecting'):glove==='disconnected'?t('未连接','Not connected'):t('状态未知','Unknown');
  $('hub-hand-badge').dataset.state=hand==='connected'&&!consoleState?.stale?'ready':hand==='connecting'?'pending':hand==='error'?'error':'idle';
  $('hub-glove-badge').dataset.state=glove==='receiving'?'ready':glove==='connecting'?'pending':'idle';
 }
 const object=value=>!!value&&typeof value==='object'&&!Array.isArray(value);
 const write=(id,value)=>{const element=$(id);if(element.textContent!==value)element.textContent=value;};
 function options(element,items,value){const signature=JSON.stringify(items);if(element.dataset.options!==signature){element.replaceChildren(...items.map(([label,key,disabled])=>{const option=new Option(label,key);option.disabled=disabled===true;return option;}));element.dataset.options=signature;}element.value=items.some(item=>item[1]===value)?value:'';}
 const milliseconds=value=>{if(typeof value==='number'&&Number.isFinite(value))return value<1e12?value*1000:value;if(typeof value==='string'){const parsed=Date.parse(value);return Number.isFinite(parsed)?parsed:0;}return 0;};
 function gloveFresh(row,c,strict=false){const now=Date.now(),expires=milliseconds(row?.expires_at),seen=milliseconds(row?.last_seen||row?.observed_at)||(!strict&&(milliseconds(c.metadata_checked_at)||calibrationReadAt));return !!row&&row.stale!==true&&row.selectable!==false&&seen>0&&seen<=now&&now-seen<30000&&(!expires||now<expires);}
 const sideOf=row=>{const side=String(row?.handedness||row?.side||'').toLowerCase().replace(/^handedness\./,'');return ['left','right'].includes(side)?side:'';};
 function calibrationSdkOwner(serial){
  const s=consoleState,g=s?.glove||{},c=s?.connection_switch||{},cleanup=g.session_cleanup||{},hw=g.hardware||{},feedback=g.feedback||{};
  // GloveBridge's never-paired preview has an empty hardware object; its
  // snapshot only adds a boolean stale flag to the empty feedback object.
   // A paired hand needs a stop acknowledgement or exact read-only ownership.
  const noHand=object(g.hardware)&&!Object.keys(hw).length&&object(g.feedback)&&Object.keys(feedback).every(key=>key==='stale'&&typeof feedback[key]==='boolean');
   const identity=feedback.identified_device,readonly=g.feedback_release_allowed===true&&hw.enable_attempted===false&&!!feedback.device_id&&identity?.source==='sdk_identity'&&identity.serial===feedback.device_id&&identity.profile===g.profile;
   return !!serial&&g.busy===true&&g.connection==='receiving'&&g.glove_serial===serial&&Number.isInteger(g.session_id)&&typeof g.user?.user_id==='string'&&g.profile===s.device_profile?.id&&/^hand[12]_(left|right)$/.test(g.profile||'')&&c.can_switch===true&&/^[a-f0-9]{64}$/.test(c.expected_owner||'')&&!c.busy&&!c.cleanup_error&&!c.user_catalog?.busy&&!cleanup.error&&!g.follow_pending&&!g.follow_unconfirmed&&!g.hand_unpairing&&(noHand||hw.active===false&&(hw.stop_confirmed===true||readonly));
 }
 // Only calibration_begin has the controller-side discovery_priority and
 // fresh serial/side verification. Other callers still need an idle CLI.
 function calibrationDiscovery(v,inventory){
  return v?.scanning===true&&v.busy===true&&v.phase==='idle'&&v.active===false&&v.reserved===false&&
   !v.session_id&&v.scan_cleanup_required===false&&!v.error&&inventory?.scanning===true&&
   inventory.discovery_interruptible===true&&!inventory.error&&!inventory.workspace_errors?.length;
 }
 function calibrationRecheck(serial,device,v,inventory){
  // Expiry does not erase an explicit selection. Keep only the intent, never
  // promote stale data to a connection. Begin must discover this glove again.
  if(!serial||serial!==wantedGlove||!sideOf(device)||device.selectable===false||device.conflict||device.stale||
     v.active!==false||v.reserved!==false||v.phase!=='idle'||v.session_id||v.error||v.scan_cleanup_required||
     inventory?.error||inventory?.workspace_errors?.length||inventory?.backend!=='windows_native')return false;
  const matches=rows=>Array.isArray(rows)?rows.filter(d=>(d?.sn||d?.serial)===serial):[];
  const rows=matches(inventory.devices),row=rows[0],seen=milliseconds(device.last_seen||device.observed_at||v.scanned_at);
  return seen>0&&Date.now()-seen>=30000&&matches(v.devices).length===1&&rows.length===1&&
   row.kind==='glove'&&row.conflict===false&&!row.in_use&&sideOf(row)===sideOf(device)&&
   (row.selectable===true||row.stale===true)&&milliseconds(row.last_seen||row.observed_at)>0;
 }
 function sessionBlock(ownViewer='',ownGlove=''){
  if(!consoleState)return t('工作台服务离线，恢复后再操作。','Workbench service is offline. Wait for reconnection.');
  if((consoleState.unconfirmed_devices||[]).length)return t('有设备的停用结果尚未确认，请先在设备页面核对。','A device stop is unconfirmed. Review its session in Devices.');
  const viewer=officialViz?.snapshot();if(!viewer?.fresh)return t('官方画面会话状态尚未核对，请刷新官方状态后继续。','The official Viewer session state is unverified. Refresh it before continuing.');
  const transfer=consoleState.connection_switch;
  if(viewer.state?.native_release==='unconfirmed'||transfer?.cleanup_error||consoleState.glove?.session_cleanup?.error)return t('上次连接尚未确认退出，请先在设备页核对。','The previous session has not confirmed its exit. Review it in Devices.');
  if(transfer?.busy||transfer?.user_catalog?.busy)return t('正在切换设备或读取佩戴者资料，完成后将自动更新。','Switching devices or reading wearers. This page will update automatically.');
  if(viewer.state?.scan_cleanup_required)return t('查找尚未正常结束，请先结束设备查找。','Discovery cleanup is unconfirmed. Finish device discovery first.');
  if(viewer.pending||viewer.state?.busy&&!viewer.state.scanning)return t('官方任务正在处理，请等待本次操作完成后再标定。','An official task is in progress. Wait for it to finish before calibration.');
  if(viewer.state?.scanning&&(!ownGlove||!calibrationDiscovery(viewer.state,window.WujiDeviceInventory?.snapshot?.())))return t('正在查找设备，结束后会自动核对手套。','Finding devices. The glove will be checked when discovery finishes.');
  if((viewer.state?.active||viewer.state?.reserved||['starting','running','stopping'].includes(viewer.state?.phase))&&(!ownViewer||viewer.state.session_id!==ownViewer))return t('官方画面会话仍在使用设备。请先明确停止画面，再开始标定。','The official Viewer session still owns the device. Stop that view explicitly before calibration.');
  if(consoleState.connection!=='disconnected')return t('灵巧手反馈仍在连接，请先在原会话中断开。','Hand feedback is connected. Disconnect it in its owning session first.');
  if(consoleState.hardware?.active!==false)return t('灵巧手电机状态尚未确认，暂不能标定。','The hand motor state is unconfirmed. Calibration is unavailable.');
  if(consoleState.glove?.busy&&!calibrationSdkOwner(ownGlove))return t('手套预览或遥操作正在使用设备，请先结束原会话。','Glove preview or teleoperation is using the device. End that session first.');
  if(consoleState.program?.active||consoleState.group?.active||consoleState.recording?.active||consoleState.parameter_sync?.busy)return t('当前工作区仍有任务运行，请先结束后再标定。','A workspace task is still running. Finish it before calibration.');
  return '';
 }
 async function refresh(force=false){
  return readCalibration(force,false);
 }
 async function readCalibration(force,viewer){
  // Viewer entry still verifies live run and cleanup state. Only the server's
  // short-lived user directory can be reused. Never satisfy a calibration
  // request with an in-flight Viewer read.
  if(busy||!consoleState?.csrf||(!viewer&&!force&&!calibrationVisible()))return;
  if(refreshPending){if(force&&refreshOwner?.viewer)refreshOwner.forceNext=true;return;}
  const ticket=owner();ticket.viewer=viewer;refreshOwner=ticket;refreshPending=true;renderCalibration();
  const current=()=>sameService(ticket)&&refreshOwner===ticket;
  try{
   const response=await fetch('/api/calibration'+(force?'?refresh=1':''),{cache:'no-store',signal:AbortSignal.timeout(8000)});
   if(!current())return;
   if(!response.ok)throw Error(t('无法读取官方校准状态','Calibration status unavailable'));
   const next=await response.json();if(!current())return;
   if(!object(next)||typeof next.available!=='boolean'||!Array.isArray(next.users)||!Array.isArray(next.devices)||next.current!==null&&!object(next.current)||!object(next.run)||typeof next.run.running!=='boolean')throw Error(t('官方标定信息不完整，请刷新后重试。','Official calibration data is incomplete. Refresh and retry.'));
   if(ticket.view!==calibrationEpoch||ticket.forceNext)return;
   calibration=next;calibrationReadAt=Date.now();calibrationFresh=true;refreshError='';
  }catch(error){if(current()&&ticket.view===calibrationEpoch){calibrationFresh=false;refreshError=error.message;}}
  finally{if(current()){
   refreshOwner=null;refreshPending=false;
   if(ticket.forceNext&&!busy&&consoleState){refresh(true);}
   else{renderCalibration();if(ticket.view!==calibrationEpoch&&!busy&&consoleState&&calibrationVisible())queueMicrotask(()=>refresh(true));}
  }}
 }
 async function action(name,extra={}){
  if(!consoleState?.csrf||consoleState.csrf!==serviceToken)return;
  const restoring=name==='calibration_backup_restore',backup=calibration?.run?.backup;
  if(restoring&&(!calibrationFresh||calibration?.run?.running||calibration?.cleanup_required||backup?.verified!==true||backup.id!==extra.backup_id||backup.sha256!==extra.expected_sha256))return;
  const endingPreview=name==='glove_disconnect'?previewIntent(consoleState):null;
  if(name==='glove_disconnect'&&(!endingPreview||endingPreview.session!==extra.expected_session||endingPreview.revision!==extra.expected_revision))return;
  const cancelStarting=name==='calibration_cancel'&&calibrationStartPending&&sameService(startOwner);
  if((busy||cancelStartPending)&&!cancelStarting||cancelStarting&&cancelStartPending)return;
  let payload={name,...extra};
  if(name==='calibration_cancel'){
   if(cancelStarting)payload={name,request_id:startOwner.requestId};
   else{const run=calibration?.run;if(!calibrationFresh||!run||!/^[a-f0-9]{32}$/.test(run.id||''))return;payload={name,expected_run:run.id};}
  }
  if(name==='calibration_begin')payload.request_id=requestId();
  calibrationEpoch++;const ticket=owner();ticket.publicRun=calibrationRunId(consoleState?.calibration);
  if(name==='calibration_begin'){
   const before=officialViz?.snapshot(),viewer=before?.state||{},device=viewer.reported_device||viewer.device||{};
   ticket.viewerSession=before?.fresh===true&&viewer.active===true&&viewer.phase==='running'&&(device.sn||device.serial)===payload.serial&&typeof viewer.session_id==='string'&&viewer.session_id?viewer.session_id:null;
  }
  if(cancelStarting){cancelOwner=ticket;cancelStartPending=true;startCancelRequested=true;startOwner.cancelled=true;}
  else{actionOwner=ticket;busy=true;if(name==='calibration_begin'){startOwner=ticket;ticket.requestId=payload.request_id;calibrationStartPending=true;startCancelRequested=false;}}
  actionError='';previewErrorOwner=null;
  const current=()=>sameService(ticket)&&(cancelStarting?cancelOwner===ticket:actionOwner===ticket);
  const runCurrent=()=>{
   if(!payload.expected_run)return true;
   const local=calibration?.run?.id,published=consoleState?.calibration?.run?.id||consoleState?.calibration?.id;
   return (!local||local===payload.expected_run)&&(!published||published===ticket.publicRun||published===payload.expected_run);
  };
  const acceptable=()=>current()&&ticket.selection===selectionEpoch&&!ticket.cancelled&&runCurrent();
  renderCalibration();
  try{
   const response=await fetch('/api/action',{method:'POST',headers:{'Content-Type':'application/json','X-Console-Token':ticket.token},body:JSON.stringify(payload),...(restoring?{signal:AbortSignal.timeout(15000)}:{})});
   if(!current())return;const data=await response.json();if(!current())return;
   if(!response.ok||data.ok===false)throw Error(data.error||'Action failed');
   if(!acceptable())return;
   if(cancelStarting&&data.cancelled_request_id===payload.request_id&&startOwner?.requestId===payload.request_id){
    if(actionOwner===startOwner){actionOwner=null;busy=false;}
    startOwner=null;calibrationStartPending=false;
   }
   if(object(data.calibration)){
    if(publishedRunId&&publishedRunId!==ticket.publicRun&&calibrationRunId(data.calibration)!==publishedRunId)return;
    calibrationEpoch++;
    const complete=typeof data.calibration.available==='boolean'&&Array.isArray(data.calibration.users)&&Array.isArray(data.calibration.devices);
    calibration=complete?data.calibration:{...calibration,...data.calibration};
    calibrationFresh=complete;if(complete)calibrationReadAt=Date.now();
   }
   if(name==='calibration_start')$('hub-replace').checked=false;
   if(['calibration_handover','calibration_begin','calibration_backup_restore'].includes(name)&&object(data.calibration?.run)){lastStartedRunId=data.calibration.run.id||'';lastStartedContext=name==='calibration_begin'&&calibrationRunId(data.calibration)?{runId:lastStartedRunId,viewerSession:ticket.viewerSession,publicRun:ticket.publicRun}:null;$('hub-replace').checked=false;}
   if(name==='calibration_profile_create'||name==='calibration_profile_switch')$('hub-profile').value='';
   if(name==='calibration_profile_create'){newProfileOpen=false;$('hub-new-profile').value='';}
  }catch(error){if(acceptable()&&(!endingPreview||samePreviewIntent(endingPreview,consoleState))){actionError=error.message;previewErrorOwner=endingPreview;}}
  finally{
   if(current()){
    if(cancelStarting){cancelOwner=null;cancelStartPending=false;}
    else{actionOwner=null;busy=false;if(startOwner===ticket){startOwner=null;calibrationStartPending=false;}}
    renderCalibration();refresh(true);
   }
  }
 }
 async function scanGloves(){
  if(scanPending||busy||calibration?.run?.running||!consoleState?.csrf)return;const ticket=owner();scanOwner=ticket;const current=()=>sameService(ticket)&&scanOwner===ticket;scanPending=true;actionError='';renderCalibration();
  try{
   const inventory=window.WujiDeviceInventory;if(!inventory)throw Error(t('设备发现尚未就绪，请稍后重试。','Device discovery is not ready. Retry shortly.'));
   await inventory.refresh();if(!current())return;const before=inventory.snapshot();if(before?.scan_allowed!==true)throw Error(before?.blocked_reason||t('当前会话暂不能扫描，请先结束设备任务。','Discovery is unavailable. Finish active device sessions first.'));
   const scanned=await inventory.scan();if(!current())return;await inventory.refresh();if(!current())return;let after=inventory.snapshot();
   if(!scanned)throw Error(after?.error||after?.blocked_reason||t('手套扫描尚未完成，请重试。','Glove discovery did not complete. Retry.'));
   const deadline=Date.now()+20000;
   while(after?.scanning===true){
    if(!current()||document.hidden||active!=='official'||location.hash!=='#connection')return;
    if(Date.now()>=deadline)throw Error(t('扫描尚未结束，请稍后重新查找。','Discovery is still running. Try again shortly.'));
    await new Promise(resolve=>setTimeout(resolve,300));
    if(!current()||document.hidden||active!=='official'||location.hash!=='#connection')return;
    await inventory.refresh();if(!current())return;after=inventory.snapshot();
   }
   if(after?.error)throw Error(after.error);
  }catch(error){if(current())actionError=error.message}finally{if(current()){scanOwner=null;scanPending=false;if(!document.hidden&&active==='official'&&location.hash==='#connection')await refresh(true);if(sameService(ticket))renderCalibration()}}
 }
 function renderGuidedCalibration(c){
  const run=object(c.run)?c.run:{},running=run.running===true,cleanup=c.cleanup_required===true,view=officialViz?.snapshot(),v=view?.state||{},selection=officialViz?.selection(),serial=selection?.serial||'',reported=v.reported_device||v.device||{},connectedSerial=reported.sn||reported.serial||'',device=view?.fresh===true&&v.active===true&&v.phase==='running'&&connectedSerial===serial?reported:selection?.device||{},reportedSide=sideOf(device),side=reportedSide||$('hub-side').value,terminal=$('hub-calib-interface').value==='terminal';
  const connected=view?.fresh===true&&v.active===true&&v.phase==='running'&&typeof v.session_id==='string'&&!!v.session_id&&connectedSerial===serial&&!!serial,sdkOwned=calibrationSdkOwner(serial);
  calibrationPanel.dataset.guidedNative='true';calibrationPanel.dataset.humanTty='false';calibrationPanel.dataset.running=String(running);calibrationPanel.dataset.sessionStage=running?'active':connected?'prepare':'disconnected';calib.dataset.running=String(running);advanced.hidden=false;
  calib.querySelector('.hub-calibration-heading').hidden=true;calib.querySelector('.hub-calibration-preparation').hidden=running||cleanup;calib.querySelector('.hub-calib-side-field').hidden=!!reportedSide;calib.querySelector('.hub-calib-device-field').hidden=true;
  if(reportedSide)$('hub-side').value=reportedSide;
  const users=Array.isArray(c.users)?c.users.filter(u=>object(u)&&typeof u.name==='string'&&u.name.toLowerCase()!=='default'&&u.is_default!==true):[],current=object(c.current)?c.current:{},old=$('hub-profile').value;
  const chosen=users.some(u=>u.name===old)||old==='__new__'?old:users.some(u=>u.name===current.name)?current.name:users.length?'':'__new__';
  options($('hub-profile'),[[t('选择佩戴者','Choose wearer'),''],...users.map(u=>[u.name,u.name]),[t('新建佩戴者…','New wearer…'),'__new__']],chosen);
  const newUser=$('hub-profile').value==='__new__',profile=newUser?$('hub-new-profile').value.trim():$('hub-profile').value,nameValid=/^[A-Za-z0-9_][A-Za-z0-9_-]{0,31}$/.test(profile)&&profile.toLowerCase()!=='default',exists=users.some(u=>u.name===profile);
  write('hub-profile-label',t('佩戴者','Wearer'));write('hub-new-profile-title',t('保存这位佩戴者的手型','Save this wearer’s hand model'));write('hub-profile-name-hint',t('使用 1–32 个字母、数字、_ 或 -','Use 1–32 letters, digits, _ or -'));$('hub-new-profile').placeholder=t('例如 Alex','E.g. Alex');
  calib.querySelector('.hub-calib-profile-field').hidden=terminal;calib.querySelector('.hub-profile-current').hidden=false;calib.querySelector('.hub-profile-create').hidden=!newUser;$('hub-profile-switch').hidden=true;$('hub-profile-new').hidden=true;$('hub-profile-create').hidden=true;
  write('hub-current-profile',terminal?'':reportedSide?t((side==='left'?'左手':'右手')+'手套 · 手型保存在所选佩戴者名下。',(side==='left'?'Left':'Right')+' glove · Saved to the selected wearer.'):t('手型将保存在所选佩戴者名下，开始时会核对左右手。','The model is saved for this wearer. The hand side is verified at start.'));
  // Models are known only for the profile the backend actually returned.
  const profileInfo=profile===current.name?current:users.find(u=>u.name===profile),model=object(profileInfo?.[side+'_hand'])?profileInfo[side+'_hand']:null,modelKnown=newUser||typeof model?.calibrated==='boolean',hasModel=!newUser&&model?.calibrated===true;
  const consentKey=JSON.stringify([profile,side,serial,v.session_id,terminal,hasModel]);if(replacementContext!==consentKey||!hasModel)$('hub-replace').checked=false;replacementContext=consentKey;
  const replaceLabel=$('hub-replace').closest('label');calib.querySelector('.hub-calib-profile-field').append(replaceLabel);replaceLabel.hidden=terminal||!hasModel;write('hub-replace-label',t('替换这位佩戴者此侧已有的手型','Replace this wearer’s existing model for this hand'));
  write('hub-calib-advanced-label',t('高级','Advanced'));write('hub-calib-interface-label',t('标定方式','Calibration interface'));$('hub-calib-interface').options[0].textContent=t('引导界面（推荐）','Guided interface (recommended)');$('hub-calib-interface').options[1].textContent=t('原版终端','Original terminal');write('hub-calib-interface-note',terminal?t('点击“开始标定”后打开官方完整菜单与图示。','Start calibration to open the complete official menus and illustrations.'):t('使用官方采集与求解，只显示当前动作和结果。','Official capture and solver, showing the current step and result.'));
  const restoring=run.interface==='restore'&&['official_user_import_tty','official_user_import_copy'].includes(run.source);
  const mutating=busy||cancelStartPending||running||cleanup;for(const id of ['hub-profile','hub-new-profile','hub-side','hub-replace','hub-calib-interface'])$(id).disabled=mutating;
  $('hub-calib-refresh').hidden=!calibrationVisible();$('hub-calib-doc').hidden=!calibrationVisible();$('hub-calib-refresh').disabled=busy||cancelStartPending||refreshPending||running;$('hub-calib-start').hidden=true;$('hub-calib-cancel').hidden=!running&&!cleanup&&!calibrationStartPending;$('hub-calib-cancel').disabled=cancelStartPending||!calibrationFresh&&!calibrationStartPending||calibrationStartPending&&startCancelRequested||!calibrationStartPending&&(busy||!running&&!cleanup);
  write('hub-calib-cancel',calibrationStartPending?cancelStartPending?t('正在取消开始…','Cancelling start…'):t('取消开始','Cancel start'):cleanup?t('结束并核对会话','End and verify session'):restoring?t('结束恢复','End restore'):terminal||run.source==='official_tty'?t('结束标定','End calibration'):t('取消标定','Cancel calibration'));
  const selectionExpired=!connected&&!sdkOwned&&!!serial&&!gloveFresh({...device,observed_at:device.observed_at||v.scanned_at},c,true);
  const inventory=serial?window.WujiDeviceInventory?.snapshot?.():null;
  const matching=Array.isArray(inventory?.devices)?inventory.devices.filter(d=>(d?.sn||d?.serial)===serial):[];
  // Fusion removes conflicting observations from devices and reports them
  // separately. A cached Viewer row or an existing session cannot overrule it.
  const conflict=Array.isArray(inventory?.conflicts)&&inventory.conflicts.some(d=>(d?.serial||d?.sn)===serial)||
   matching.length>1||matching.some(d=>d.conflict||d.kind!=='glove'||sideOf(d)&&reportedSide&&sideOf(d)!==reportedSide);
  const recheck=selectionExpired&&view?.fresh===true&&calibrationRecheck(serial,device,v,inventory);
  let reason='',next=null,nextLabel='';
  if(cleanup)reason=c.cleanup_error||t('上次会话尚未完整退出，请结束并核对。','The previous session has not fully exited. End and verify it.');
  else if(!consoleState)reason=t('软件服务离线，恢复后继续。','Service offline. Continue after reconnection.');
  else if(!calibrationFresh)reason=refreshError||t('暂时无法读取标定状态，请重试。','Calibration status is temporarily unavailable. Retry.');
  else if(running)reason='';
  else if(c.available!==true||c.calibration_supported!==true)reason=c.error||t('标定组件暂不可用，请在设置中检查更新。','Calibration is unavailable. Check updates in Settings.');
  else if(selection?.conflict===true||conflict)reason=t('设备身份报告不一致，请重新核对。','Device identity reports conflict. Verify the device again.');
  else if(!serial)reason=t('请先选择本次标定的手套。','Choose the glove to calibrate.');
  else if(!connected&&!sdkOwned&&(selectionExpired&&!recheck||device.selectable===false||device.conflict===true)){
   reason=t('所选手套信息已过期，请重新查找设备。','The selected glove information is stale. Find devices again.');
   if(window.WujiDeviceUse?.choose&&!actionError){
    nextLabel=t('返回设备列表','Back to devices');
    next=()=>window.WujiDeviceUse.choose('glove');
   }
  }
  else if(!/glove/i.test([device.model,device.type,device.device_type,device.kind].join(' '))&&!/^WG/i.test(serial))reason=t('当前接入的是灵巧手，请选择手套进行手型标定。','The connected device is a hand. Choose a glove for hand-model calibration.');
  else if(!['left','right'].includes(side))reason=t('请选择左手或右手。','Choose left or right.');
  else if(sessionBlock(connected?v.session_id:'',serial))reason=sessionBlock(connected?v.session_id:'',serial);
  else if(!terminal&&c.metadata_current!==true)reason=c.metadata_error||t('佩戴者资料暂不可用，请刷新。','Wearer information is unavailable. Refresh.');
  else if(!terminal&&!profile)reason=t('请选择佩戴者，或创建一个新名称。','Choose a wearer or enter a new name.');
  else if(!terminal&&(!nameValid||newUser&&exists))reason=newUser&&exists?t('此名称已存在，请从上方选择。','This name exists. Choose it above.'):t('填写有效的佩戴者名称后继续。','Enter a valid wearer name to continue.');
  else if(!terminal&&!modelKnown)reason=t('此佩戴者的手型状态尚未读取，请刷新后再试。','This wearer’s model status is unavailable. Refresh and retry.');
  else if(!terminal&&hasModel&&!$('hub-replace').checked)reason=t('此侧已有手型。确认替换后再开始。','A model already exists for this hand. Confirm replacement before starting.');
  const ready=!reason&&!busy&&!cancelStartPending&&!running&&!cleanup,phaseLabels={starting:['正在启动标定','Starting calibration'],collecting:['标定中','Calibrating'],solving:['正在生成手型','Creating hand model'],cancelling:['正在结束标定','Ending calibration'],terminal:['原版标定中','Official calibration running']},status=running?(restoring?t('正在恢复档案','Restoring profile'):phaseLabels[run.status]?t(...phaseLabels[run.status]):t('标定中','Calibrating')):cleanup?t('待结束确认','Awaiting session end'):'';
  const runtime=typeof c.runtime==='string'?c.runtime:object(c.runtime)?[c.runtime.label,c.runtime.version].filter(Boolean).join(' · '):'';
  const continuation=consoleState?.calibrated_teleoperation;
  const continuationCurrent=object(continuation)&&typeof run.id==='string'&&!!run.id&&continuation.run_id===run.id&&(continuation.can_continue===true||continuation.busy===true||continuation.connected===true||typeof continuation.error==='string'&&!!continuation.error);
  // The pre-start Viewer may still be cached when the new run completes.
  const successorViewer=connected&&!(lastStartedContext&&lastStartedContext.runId===run.id&&lastStartedContext.viewerSession===v.session_id);
  if(successorViewer&&!running&&!cleanup&&typeof run.id==='string'&&run.id&&run.serial===serial)previousResultRunId=run.id;
  const ownResult=!running&&!successorViewer&&typeof run.id==='string'&&!!run.id&&run.id!==previousResultRunId&&run.serial===serial&&run.user===profile&&run.side===side&&(run.id===lastStartedRunId||continuationCurrent);
  calib.dataset.currentResult=String(ownResult);
  const waitingForSelection=!!window.WujiDeviceUse&&!serial&&!cleanup&&!running&&!calibrationStartPending;
  const prepared=ready&&!ownResult&&!actionError&&(recheck||v.scanning)?
   t('点击“开始标定”后，会重新核对所选手套的序列号和左右手。','Start calibration will first verify the selected glove’s serial number and side.'):
   ready&&!terminal&&!ownResult&&!actionError?
   t('已选择 '+profile+' 的'+(side==='left'?'左手':'右手')+'。核对后点击“开始标定”。',profile+' · '+(side==='left'?'Left':'Right')+' hand. Check the details, then choose Start calibration.'):'';
  const message=waitingForSelection?'':prepared||noticeText(cleanup||!consoleState||!calibrationFresh?reason:running?'':actionError||(ownResult?'':reason));
  calib.querySelector('.hub-calib-readiness').dataset.state=running?'running':ready?'ready':'blocked';write('hub-calib-ready-title','');write('hub-calib-ready-note',message);
  nextAction=ownResult?null:next;$('hub-calib-next').hidden=running||ownResult||!nextLabel;$('hub-calib-next').disabled=busy;write('hub-calib-next',nextLabel);$('hub-calib-start').disabled=!ready;
  officialViz?.setCalibrationState({running,busy:busy||cancelStartPending||cleanup,verified:calibrationFresh,ready,human:terminal,runtime,status,terminal:(run.source==='official_tty'||restoring)&&!!run.id,actionLabel:t('开始标定','Start calibration'),guided:true});
  const hasRecord=typeof run.id==='string'&&!!run.id,showCurrent=running||cleanup||ownResult;
  calibrationPanel.dataset.waitingForSelection=String(waitingForSelection&&!hasRecord&&!run.result&&!run.event&&!busy&&!cancelStartPending&&v.active!==true&&v.reserved!==true&&consoleState?.glove?.busy!==true);
  previous.hidden=showCurrent||!hasRecord;write('hub-calib-previous-label',t('上次标定记录','Previous calibration record'));if(showCurrent){if(guideHost.parentElement!==calib)calib.append(guideHost);}else if(hasRecord){if(guideHost.parentElement!==previous)previous.append(guideHost);}guideHost.hidden=!showCurrent&&!hasRecord;
  guide?.render(c,{fresh:calibrationFresh,busy:busy||cancelStartPending,error:!consoleState?reason:actionError||refreshError,details:[actionError,refreshError,c.error,c.devices_error,c.metadata_error].filter(Boolean),previous:!showCurrent});
 }
 function renderCalibration(){
  if(calibration?.guided_native===true)return renderGuidedCalibration(calibration);
  calibrationPanel.dataset.guidedNative='false';advanced.hidden=true;previous.hidden=true;calib.querySelector('.hub-calib-side-field').hidden=false;calib.querySelector('.hub-calib-profile-field').hidden=false;$('hub-profile-create').hidden=false;if(guideHost.parentElement!==calib)calib.append(guideHost);
  const c=object(calibration)?calibration:{},run=object(c.run)?c.run:{},human=c.human_tty===true,cleanup=c.cleanup_required===true,metadataFresh=calibrationFresh&&c.metadata_current===true,available=(human?calibrationFresh:metadataFresh)&&c.available===true;
  calibrationPanel.dataset.humanTty=String(human);calib.querySelector('.hub-calibration-preparation').hidden=c.human_tty!==false;calib.querySelector('.hub-calibration-heading').hidden=true;
  const users=Array.isArray(c.users)?c.users.filter(u=>object(u)&&typeof u.name==='string'):[],devices=Array.isArray(c.devices)?c.devices.filter(d=>object(d)&&typeof(d.sn||d.serial)==='string'):[];
  const current=object(c.current)?c.current:{},profile=typeof current.name==='string'?current.name:'',old=$('hub-profile').value;
  const defaultUser=!profile||profile.toLowerCase()==='default'||current.is_default===true||users.some(u=>u.name===profile&&u.is_default===true);
  options($('hub-profile'),[[t('选择标定用户','Choose calibration user'),''],...users.map(u=>[u.name+(u.is_default&&u.name.toLowerCase()!=='default'?t(' · 默认',' · Default'):''),u.name])],old&&old!==lastActiveProfile&&users.some(u=>u.name===old)?old:profile);
  lastActiveProfile=profile;
  const chosenProfile=$('hub-profile').value,pendingProfile=!!chosenProfile&&chosenProfile!==profile;
  $('hub-profile').closest('.hub-profile-current').hidden=defaultUser&&users.length===1&&!pendingProfile;calib.querySelector('.hub-calib-profile-field').dataset.default=String(defaultUser);
  const serial=officialViz?.selection()?.serial||'';
  options($('hub-calib-device'),[[devices.length?t('选择手套','Choose a glove'):t('尚未发现手套','No glove found'), ''],...devices.map(d=>{const side=sideOf(d);return[(d.sn||d.serial)+(side?' · '+t(side==='left'?'左手':'右手',side==='left'?'Left':'Right'):t(' · 左右待核对',' · Side unverified'))+(gloveFresh(d,c)?'':t(' · 已过期',' · Stale')),d.sn||d.serial,!gloveFresh(d,c)];})],serial);
  const shared=officialViz?.selection(),sharedGlove=shared?.device&&/glove/i.test([shared.device.kind,shared.device.device_type,shared.device.model].filter(Boolean).join(' '))?shared.device:null;
  const selected=devices.find(d=>(d.sn||d.serial)===serial)||(human?sharedGlove:null),side=$('hub-side').value,reportedSide=sideOf(selected),sideMismatch=!!reportedSide&&!!side&&reportedSide!==side;
  write('hub-calib-selected-device',selected?[serial,reportedSide?t(reportedSide==='left'?'左手':'右手',reportedSide==='left'?'Left':'Right'):t('左右待核对','Side unverified')].join(' · '):shared?.serial?shared.serial:t('尚未选择手套','No glove selected'));
  const model=object(current[side+'_hand'])?current[side+'_hand']:{},modelKnown=typeof model.calibrated==='boolean',hasModel=model.calibrated===true;
  const replacementKey=JSON.stringify([profile,chosenProfile,side,$('hub-calib-device').value,hasModel]);
  if(replacementContext!==replacementKey||!hasModel)$('hub-replace').checked=false;replacementContext=replacementKey;
  const inventory=window.WujiDeviceInventory?.snapshot(),block=sessionBlock(),inventoryBlock=inventory?.scan_allowed===false?(inventory.blocked_reason||t('设备会话暂不可用，请先核对连接状态。','Device sessions are unavailable. Review connection status.')):'';
  const mutating=busy||refreshPending||scanPending||run.running===true||cleanup;
  write('hub-calib-cli',refreshPending?t('正在核对…','Checking…'):!metadataFresh?t('信息待刷新','Refresh required'):c.available?c.calibration_supported?t('官方 CLI 已就绪','Official CLI ready'):t('仅可查看状态','Status only'):t('CLI 未就绪','CLI unavailable'));
  $('hub-calib-cli').dataset.state=available&&c.calibration_supported?'ready':'unknown';
  const runtime=typeof c.runtime==='string'?c.runtime:object(c.runtime)?[c.runtime.label||c.runtime.name,c.runtime.version].filter(x=>typeof x==='string').join(' · '):typeof c.backend==='string'?c.backend:'';
  write('hub-calib-runtime',runtime);$('hub-calib-runtime').hidden=!runtime;
  write('hub-calib-setup-summary',run.running?(run.user||profile||'')+' · '+(run.serial||''):t('设备、用户与侧别确认后开始','Confirm glove, user and hand side'));
  write('hub-current-profile',run.running&&run.source==='official_tty'?t('启动时档案：'+(run.user||profile||'—')+'。官方终端可切换用户，以终端内显示为准。','Profile at launch: '+(run.user||profile||'—')+'. The official terminal can switch users; its display is authoritative.'):!metadataFresh?t('用户信息尚未核对，请刷新。','User information is unverified. Refresh first.'):pendingProfile?t('已选择 '+chosenProfile+'，点击“使用此用户”后生效。','Selected '+chosenProfile+'. Choose Use this user to make it active.'):defaultUser?t('Default 无法保存个人标定，请先创建命名用户。','Default cannot save personal calibration. Create a named user first.'):t('标定将保存到 '+profile+' 的个人档案。','Calibration will be saved to '+profile+"’s profile."));
  const userName=$('hub-new-profile').value.trim(),nameValid=/^[A-Za-z0-9_][A-Za-z0-9_-]{0,31}$/.test(userName),nameExists=users.some(u=>u.name===userName);
  calib.querySelector('.hub-profile-create').hidden=!(defaultUser||newProfileOpen);
  $('hub-profile-new').hidden=defaultUser;$('hub-profile-new').disabled=mutating||!available||!!block||!!inventoryBlock;
  write('hub-profile-name-hint',userName&&!nameValid?t('名称限 1–32 个字母、数字、_ 或 -，不能以 - 开头。','Use 1–32 letters, digits, _ or -. Do not start with -.'):nameExists?t('此用户已存在，请在上方选择并使用。','This user exists. Select and use it above.'):t('1–32 个字母、数字、_ 或 -','1–32 letters, digits, _ or -'));
  $('hub-new-profile').setAttribute('aria-invalid',String(!!userName&&(!nameValid||nameExists)));
  write('hub-calib-device-note',selected&&!c.devices_error?reportedSide?t(reportedSide==='left'?'左手套':'右手套',reportedSide==='left'?'Left glove':'Right glove'):t('请确认这只手套的左右。','Confirm which hand this glove fits.'):'');
  write('hub-calib-models',!side?t('左右手分别保存标定','Left and right models are saved separately'):!metadataFresh||!modelKnown?t('已有标定尚未核对','Existing calibration is unverified'):hasModel?t('此侧已有个人标定','A personal model exists for this side'):t('此侧尚未标定','This side is not calibrated'));
  $('hub-replace').closest('label').hidden=!hasModel;
  for(const id of ['hub-profile','hub-new-profile','hub-calib-device','hub-side','hub-replace'])$(id).disabled=mutating;
  $('hub-profile-switch').hidden=!pendingProfile;$('hub-profile-switch').disabled=mutating||!available||!pendingProfile||!!block||!!inventoryBlock;
  $('hub-profile-create').disabled=mutating||!available||!nameValid||nameExists||!!block||!!inventoryBlock;
  $('hub-calib-refresh').disabled=busy||refreshPending||scanPending||run.running===true;
  $('hub-calib-scan').disabled=mutating||!!block||inventory?.scanning===true||inventory?.scan_allowed===false;
  write('hub-calib-scan',scanPending||inventory?.scanning?t('扫描中…','Scanning…'):t('扫描手套','Scan gloves'));
  $('hub-calib-scan').title=noticeText(block||inventoryBlock);
  endPreview.hidden=!previewOnly(consoleState);endPreview.disabled=busy||previewEndPending||!previewIntent(consoleState)||refreshPending||scanPending||run.running===true;write('hub-calib-end-preview',t('结束预览，准备标定','End preview to prepare calibration'));
  let reason='',nextLabel='',next=null;
  if(cleanup){reason=c.cleanup_error||t('上次官方终端的退出尚未核对。请先结束并核对该会话。','The previous official terminal exit is unverified. End and verify that session first.');nextLabel=t('核对会话','Review session');next=()=>$('hub-calib-cancel').focus();}
  else if(refreshPending||scanPending){reason=scanPending?t('正在查找设备，完成后重新核对准备状态。','Finding devices; preparation is checked again when discovery finishes.'):t('正在核对官方用户与标定信息。','Checking official user and calibration data.');}
  else if(!calibrationFresh||!human&&!metadataFresh||!c.available){reason=refreshError||(!human&&c.metadata_error)||c.error||t('官方标定信息尚未核对，请刷新后继续。','Official calibration state is unverified. Refresh to continue.');nextLabel=t('刷新状态','Refresh status');next=()=>refresh(true);}
  else if(c.calibration_supported!==true){reason=c.error||t('当前 CLI 环境无法启动标定，请检查连接设置或更新官方工具。','This CLI environment cannot start calibration. Review connection settings or update the official tools.');nextLabel=t('连接设置','Connection settings');next=()=>{window.WujiDeviceInventory?.show('glove');window.WujiDeviceInventory?.showSettings('glove');};}
  else if(block){reason=block;if(!officialViz?.snapshot()?.fresh){nextLabel=t('刷新官方状态','Refresh official status');next=async()=>{await officialViz?.refresh();await refresh(true);};}else if(officialViz?.snapshot()?.state?.active||officialViz?.snapshot()?.state?.reserved){nextLabel=t('查看画面会话','Review Viewer session');next=()=>$('ov-stop')?.focus();}else if(previewOnly(consoleState)){nextLabel=t('查看预览交接','Review preview handover');next=()=>endPreview.focus();}else{nextLabel=t('查看设备','Review devices');next=()=>window.WujiDeviceInventory?.show('all');}}
  else if(inventoryBlock){reason=inventoryBlock;nextLabel=t('刷新状态','Refresh status');next=async()=>{await window.WujiDeviceInventory?.refresh();await refresh(true);};}
  else if(!human&&pendingProfile){reason=t('所选用户尚未启用，请先点击“使用此用户”。','The selected user is not active. Choose Use this user first.');nextLabel=t('使用此用户','Use this user');next=()=>$('hub-profile-switch').click();}
  else if(!human&&defaultUser){reason=t('先创建一个命名用户，标定结果才能保存到你的档案。','Create a named user so calibration can be saved to your profile.');nextLabel=t('填写用户名称','Enter a user name');next=()=>$('hub-new-profile').focus();}
  else if(c.devices_error){reason=c.devices_error;nextLabel=t('重新扫描','Scan again');next=scanGloves;}
  else if(!selected){reason=shared?.serial?t('当前所选设备不是可标定的手套，或发现记录尚未核对。请在上方选择手套。','The selected device is not a calibration-ready glove, or its discovery is unverified. Choose a glove above.'):devices.length?t('请在上方选择本次要标定的手套。','Choose the glove to calibrate above.'):t('尚未发现可用手套。接好设备后扫描，列表会显示序列号和左右信息。','No usable glove was found. Connect it and scan to see its serial number and hand side.');nextLabel=devices.length||shared?.serial?t('选择手套','Choose a glove'):t('扫描手套','Scan gloves');next=devices.length||shared?.serial?()=>$('ov-device').focus():scanGloves;}
  else if(!gloveFresh(selected,c,human)){reason=t('所选手套的发现记录已过期或时间未核对，请重新扫描后再开始。','Discovery for this glove is stale or its time is unverified. Scan again before starting.');nextLabel=t('重新扫描','Scan again');next=scanGloves;}
  else if(!human&&!['left','right'].includes(side)){reason=t('请选择这只手套的左手或右手，开始时会再次核对。','Choose left or right for this glove. Its identity is checked again on start.');nextLabel=t('选择左右手','Choose hand side');next=()=>$('hub-side').focus();}
  else if(!human&&sideMismatch){reason=t('所选手套报告为'+(reportedSide==='left'?'左手':'右手')+'，与标定侧不一致。','The glove reports '+(reportedSide==='left'?'left':'right')+', which does not match the selected side.');nextLabel=t('检查标定侧','Review hand side');next=()=>$('hub-side').focus();}
  else if(!human&&!modelKnown){reason=t('此侧已有模型的状态未知，请刷新核对后再开始。','The existing model status for this side is unknown. Refresh before starting.');nextLabel=t('刷新状态','Refresh status');next=()=>refresh(true);}
  else if(!human&&hasModel&&!$('hub-replace').checked){reason=t('此侧已有个人标定。重新标定前，请确认覆盖。','A personal model exists for this side. Confirm replacement to recalibrate.');nextLabel=t('确认覆盖','Review replacement');next=()=>$('hub-replace').focus();}
  const ready=!reason&&!busy&&run.running!==true;
  calib.querySelector('.hub-calib-readiness').dataset.state=run.running?'running':ready?'ready':'blocked';
  const waitingForSelection=!!window.WujiDeviceUse&&!shared?.serial&&!cleanup&&run.running!==true;
  const viewer=officialViz?.snapshot()?.state;
  calibrationPanel.dataset.waitingForSelection=String(waitingForSelection&&!run.id&&!run.result&&!run.event&&!busy&&!scanPending&&!calibrationStartPending&&!cancelStartPending&&viewer?.active!==true&&viewer?.reserved!==true&&consoleState?.glove?.busy!==true);
  write('hub-calib-ready-title',cleanup?t('会话结束待核对','Session end unverified'):'');
  write('hub-calib-ready-note',waitingForSelection||run.running&&!cleanup?'':noticeText(reason));
  nextAction=next;$('hub-calib-next').hidden=waitingForSelection||run.running===true||!nextLabel;write('hub-calib-next',nextLabel);$('hub-calib-next').disabled=mutating;
  $('hub-calib-start').disabled=!ready;$('hub-calib-cancel').disabled=busy||run.running!==true&&!cleanup;$('hub-calib-cancel').hidden=run.running!==true&&!cleanup;
  $('hub-calib-refresh').hidden=!calibrationVisible();$('hub-calib-doc').hidden=!calibrationVisible();
  write('hub-calib-start',t('开始标定','Start calibration'));write('hub-calib-cancel',cleanup||run.source==='official_tty'?t('结束并核对会话','End and verify session'):t('取消标定','Cancel calibration'));
  calib.dataset.running=String(run.running===true);calibrationPanel.dataset.running=String(run.running===true);
  write('hub-cli-calibration-state',cleanup?t('等待核对','Verification required'):run.running?t('进行中','In progress'):ready?t('已就绪','Ready'):t('准备设备与用户','Prepare device and user'));
  const status=cleanup?t('等待核对','Verification required'):run.running?run.status==='starting'?t('正在核对身份','Verifying identity'):run.status==='cancelling'?t('正在结束会话','Ending session'):t('官方会话运行中','Official session running'):run.id&&run.status==='session_ended'?t('官方会话已结束','Official session ended'):run.id&&run.status==='stopped'?t('会话已停止','Session stopped'):ready?t('标定已就绪','Ready to calibrate'):t('标定待就绪','Calibration unavailable');
  officialViz?.setCalibrationState({running:run.running===true,busy:busy||scanPending||cleanup,verified:calibrationFresh&&typeof run.running==='boolean',ready,human,runtime,status,terminal:run.source==='official_tty'&&!!run.id});
  guide?.render(c,{fresh:calibrationFresh,busy:busy||cancelStartPending,error:!consoleState?block:actionError||refreshError||c.error,details:[actionError,refreshError,c.error,c.devices_error,c.metadata_error].filter(Boolean)});
 }
 $('hub-calib-refresh').onclick=()=>Promise.all([officialViz?.refresh(),window.WujiDeviceInventory?.refresh(),refresh(true)]);
 $('hub-calib-scan').onclick=scanGloves;$('hub-calib-next').onclick=()=>nextAction?.();
 $('hub-profile-new').onclick=()=>{newProfileOpen=!newProfileOpen;renderCalibration();if(newProfileOpen)$('hub-new-profile').focus();};
 $('hub-profile-switch').onclick=()=>action('calibration_profile_switch',{profile:$('hub-profile').value});$('hub-profile-create').onclick=()=>action('calibration_profile_create',{profile:$('hub-new-profile').value.trim()});
 function startCalibration(){renderCalibration();if($('hub-calib-start').disabled)return;const serial=officialViz?.selection()?.serial||'';
  if(calibration?.guided_native===true){const view=officialViz?.snapshot()?.state||{},reported=view.reported_device||view.device||{},selected=view.active===true&&view.phase==='running'&&(reported.sn||reported.serial)===serial?reported:officialViz?.selection()?.device,side=sideOf(selected)||$('hub-side').value,isNew=$('hub-profile').value==='__new__',profile=isNew?$('hub-new-profile').value.trim():$('hub-profile').value,record=profile===calibration.current?.name?calibration.current:calibration.users?.find(u=>u.name===profile),guided=$('hub-calib-interface').value!=='terminal';action('calibration_begin',{serial,interface:guided?'guided':'terminal',profile:guided?profile:null,side,replace:guided&&record?.[side+'_hand']?.calibrated===true&&$('hub-replace').checked,create_profile:guided&&isNew});return;}
  action('calibration_start',calibration?.human_tty===true?{serial}:{side:$('hub-side').value,serial,replace:calibration?.current?.[$('hub-side').value+'_hand']?.calibrated===true&&$('hub-replace').checked});}
 $('hub-calib-start').onclick=startCalibration;$('hub-calib-cancel').onclick=()=>action('calibration_cancel');
 endPreview.onclick=async()=>{const owner=previewIntent(consoleState);if(previewEndPending||busy||!owner)return;const ticket={service:serviceEpoch,token:serviceToken};previewOwner=ticket;previewEndPending=true;renderCalibration();try{const response=await fetch('/api/state',{cache:'no-store',signal:AbortSignal.timeout(5000)});if(!response.ok)throw Error(t('无法核对设备状态','Cannot verify device state'));const state=await response.json();if(!sameService(ticket)||previewOwner!==ticket||!samePreviewIntent(owner,consoleState))return;if(!previewOnly(state)||!samePreviewIntent(owner,state))throw Error(t('设备会话已改变，请在原工作区结束。','The device session changed. End it in its owning workspace.'));consoleState=state;await action('glove_disconnect',{expected_session:state.glove.session_id,expected_revision:state.glove.action_revision});}catch(error){if(sameService(ticket)&&previewOwner===ticket&&samePreviewIntent(owner,consoleState)){actionError=error.message;previewErrorOwner=owner;}}finally{if(sameService(ticket)&&previewOwner===ticket){previewOwner=null;previewEndPending=false;renderCalibration();}}};
 $('hub-calib-device').addEventListener('input',()=>{wantedGlove=$('hub-calib-device').value;const row=(Array.isArray(calibration?.devices)?calibration.devices:[]).find(d=>(d.sn||d.serial)===wantedGlove);$('hub-side').value=sideOf(row);window.WujiDeviceInventory?.select(wantedGlove);});
 for(const id of ['hub-new-profile','hub-side','hub-replace','hub-profile','hub-calib-device'])$(id).addEventListener('input',renderCalibration);
 $('hub-calib-interface').onchange=renderCalibration;
 window.addEventListener('console-state',event=>{
  const next=event.detail,token=typeof next?.csrf==='string'&&next.csrf?next.csrf:null;
  if(serviceToken!==null&&token!==serviceToken)retireService(token);else serviceToken=token;
  consoleState=next;observePublicRun(next?.calibration);if(previewErrorOwner&&!samePreviewIntent(previewErrorOwner,consoleState)){actionError='';previewErrorOwner=null;}
  renderStatus();renderCalibration();if(token&&!calibrationFresh&&!busy&&calibrationVisible())queueMicrotask(()=>refresh(true));
 });
 window.addEventListener('console-offline',event=>{
  if(event.detail?.task_scope===true){calibrationEpoch++;refreshOwner=null;refreshPending=false;calibrationFresh=false;actionError='';}
  else retireService();
  consoleState=null;renderStatus();renderCalibration();
 });
 function labels(){for(const [key,zh,en] of definitions)$('hub-tab-'+key).textContent=t(zh,en);
  $('hub-intro-note').textContent=t('灵巧手与手套独立连接，也可以只使用其中一种。','Connect a hand, a glove, or both. Each connection is independent.');
  $('hub-calib-title').textContent=t('手型标定','Hand-model calibration');
  $('hub-calib-setup-label').textContent=t('准备标定','Calibration setup');
  $('hub-calib-description').textContent=t('选择手套与个人档案，跟随官方流程完成采集。','Choose a glove and personal profile, then follow official capture.');
  $('hub-profile-label').textContent=t('标定用户','Calibration user');$('hub-profile-new').textContent=t('新建用户','New user');$('hub-new-profile-title').textContent=t('创建你的个人标定档案','Create your personal calibration profile');$('hub-new-profile-label').textContent=t('用户名称','User name');$('hub-new-profile').placeholder=t('填写名称，例如 Alex','Name, e.g. Alex');$('hub-profile-switch').textContent=t('使用此用户','Use this user');$('hub-profile-create').textContent=t('创建并使用','Create and use');$('hub-calib-refresh').textContent=t('刷新','Refresh');$('hub-calib-refresh').setAttribute('aria-label',t('刷新官方标定状态','Refresh official calibration status'));
  $('hub-cli-calibration-label').textContent=t('手套标定','Glove calibration');$('hub-glove-label').textContent=t('本次使用的手套','Glove for this task');$('hub-side-label').textContent=t('确认左右手','Confirm hand side');$('hub-side').options[0].textContent=t('选择左右手','Choose hand side');$('hub-side').options[1].textContent=t('左手','Left');$('hub-side').options[2].textContent=t('右手','Right');$('hub-replace-label').textContent=t('覆盖这一侧已有标定','Replace existing model for this side');$('hub-calib-start').textContent=t('开始标定','Start calibration');$('hub-calib-cancel').textContent=t('取消标定','Cancel calibration');$('hub-calib-doc').textContent=t('说明 ↗','Guide ↗');$('hub-calib-doc').setAttribute('aria-label',t('官方手型标定说明（新窗口）','Official hand-model calibration guide (opens in a new window)'));$('hub-calib-doc').href='https://docs.wuji.tech/docs/'+(window.WujiLocale?.lang==='en'?'en':'zh')+'/wuji-cli/latest/hand-model-calibration/';
  renderStatus();renderCalibration();
 }
 window.addEventListener('wuji-language',labels);labels();select(active);setInterval(()=>{if(active==='official'&&calibration?.run?.running)refresh(false)},500);
})();
