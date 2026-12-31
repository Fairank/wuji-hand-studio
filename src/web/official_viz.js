/* One unmodified official Viewer. Device/process ownership remains in the backend. */
(()=>{
 'use strict';
 let mounted=null;
 const text=(value,max=2000)=>typeof value==='string'?value.slice(0,max):'';
 function mount(host,options={}){
  if(mounted){if(mounted.host===host)return mounted.api;throw Error('Official visualization is already mounted');}
  if(!host||host.nodeType!==1)throw TypeError('Official visualization requires a host element');
  const root=document.createElement('section');root.className='ov-root';root.setAttribute('aria-labelledby','ov-title');
  root.innerHTML='<header class="ov-heading"><div><h3 id="ov-title"></h3><p id="ov-description"></p></div><span id="ov-state" role="status"></span></header><div class="ov-toolbar"><label class="ov-device-field"><span id="ov-device-label"></span><select id="ov-device"></select></label><button id="ov-scan" type="button"></button><div class="ov-task-choice rt-segments" role="group"><button id="ov-task-view" type="button" aria-pressed="true"></button><button id="ov-task-calibration" type="button" aria-pressed="false"></button></div><button id="ov-start" class="primary" type="button"></button><button id="ov-stop" type="button"></button><div class="ov-display-actions"><button id="ov-reload" type="button"></button><button id="ov-focus" type="button" aria-pressed="false"></button></div></div><p id="ov-start-note" class="ov-note"></p><div class="ov-session"><span id="ov-identity"></span><span id="ov-version"></span></div><p id="ov-message" role="status" aria-live="polite"></p><p id="ov-error" role="alert"></p><div id="ov-shared-stage" class="ov-stage" data-task="view"><div id="ov-view-stage"><div id="ov-empty"><strong id="ov-empty-title"></strong><p id="ov-empty-message"></p></div></div></div><span id="ov-frame-status" role="status"></span><details class="ov-logs"><summary id="ov-logs-label"></summary><pre id="ov-logs"></pre></details>';
  host.append(root);const $=id=>root.querySelector('#'+id),stage=root.querySelector('.ov-stage'),viewStage=$('ov-view-stage'),logs=root.querySelector('details');
  const modes=document.createElement('div');modes.className='ov-source-actions';
  modes.innerHTML='<button id="ov-mode-device" type="button" hidden></button><button id="ov-mode-offline" type="button"></button>';
  root.querySelector('.ov-heading').after(modes);
  const deviceControls=root.querySelector('.ov-toolbar'),displayActions=root.querySelector('.ov-display-actions');deviceControls.after(displayActions);displayActions.prepend($('ov-stop'));
  const teleoperation=document.createElement('button');teleoperation.type='button';teleoperation.id='ov-teleoperation';teleoperation.hidden=true;displayActions.prepend(teleoperation);
  const calibrate=document.createElement('button');calibrate.type='button';calibrate.id='ov-calibrate';calibrate.className='primary';deviceControls.append(calibrate);calibrate.onclick=()=>{if(!calibrate.disabled)options.onCalibrate?.({start:true});};
  const sourceInfo=document.createElement('div');sourceInfo.className='ov-source-info';
  const connectDevice=document.createElement('button');connectDevice.type='button';connectDevice.id='ov-connect-device';connectDevice.className='primary';
  sourceInfo.append($('ov-message'),connectDevice);displayActions.after(sourceInfo);
  displayActions.prepend(root.querySelector('.ov-session'));root.querySelector('.ov-session').append($('ov-state'));
  const t=(zh,en)=>window.WujiLocale?.lang==='en'?en:zh;
  const noticeText=value=>window.WujiLocale?.notice?.(value)??value??'';
  let state=null,fresh=false,loading=null,pending='',sequence=0,readEpoch=0,transportError='',actionError='',viewerError='',frame=null,frameUrl='',frameLoaded=false,focus=false,destroyed=false,lastVisible=null,optionKey='',savedScroll=0;
  let viewMode='device',task='view',calibrationLayer=null,calibrationMeta={},offline=null,offlineError='',offlineLoading=null,frameReady=false,consoleState=null,wantedSerial='',calibrationRunning=false,calibrationBusy=false,calibrationVerified=true,previewErrorOwner=null;
  const previewOnly=s=>s?.connection==='disconnected'&&s?.hardware?.active===false&&s?.glove?.busy===true&&!s.glove.feedback?.device_id&&s.glove.hardware?.active!==true&&s.glove.hardware?.active!==null&&!(s.unconfirmed_devices||[]).length;
  const previewIntent=s=>typeof s?.csrf==='string'&&s.csrf&&Number.isSafeInteger(s.glove?.session_id)&&s.glove.session_id>0&&Number.isSafeInteger(s.glove.action_revision)&&s.glove.action_revision>=0?{csrf:s.csrf,session:s.glove.session_id,revision:s.glove.action_revision}:null;
  const samePreviewIntent=(owner,s,closed=false)=>!!owner&&owner.csrf===s?.csrf&&owner.session===s?.glove?.session_id&&Number.isSafeInteger(s.glove?.action_revision)&&s.glove.action_revision>=owner.revision&&s.glove.action_revision<=owner.revision+(closed?1:0);
  const theme=()=>document.documentElement.dataset.theme==='dark'?'dark':'light';
  const visible=()=>!document.hidden&&host.getClientRects().length>0&&getComputedStyle(host).visibility!=='hidden';
  let warmSerial='',warmTimer=null,frameSession='',offlineService=false;
  const serialOf=row=>row?.sn||row?.serial||'';
  const native=v=>['windows_native','macos_native'].includes(v?.backend);
  function viewerSession(v){
   const serial=serialOf(v?.reported_device);
   return v?.active===true&&v.phase==='running'&&!v.busy&&!v.error&&v.supported===true&&
    native(v)&&/^[a-f0-9]{32}$/.test(v.session_id||'')&&
    serial&&serial===serialOf(v.device)?v.backend+'|'+v.session_id+'|'+serial:'';
  }
  function verifiedSession(s){
   const v=s?.official_viz,owner=s?.connection_switch?.current_owner;
   return typeof s?.csrf==='string'&&s.csrf&&owner?.mode==='official'&&owner.session===v?.session_id&&owner.serial===serialOf(v?.reported_device)
    &&!s.connection_switch.owner_error?viewerSession(v):'';
  }
  // Keep exactly one live renderer briefly in the main Devices page. A
  // hidden document, task frame or unrelated page must never start a viewer.
  const home=()=>window.parent===window&&!document.hidden&&document.body.dataset.page==='home';
  function clearWarm(){if(warmTimer!==null)clearTimeout(warmTimer);warmTimer=null;warmSerial='';}
  function warm(serial){
   clearWarm();if(!serial||!home())return;
   warmSerial=serial;
   warmTimer=setTimeout(()=>{clearWarm();if(!visible())detach();},20000);
  }
  function canWarm(){
   return !!warmSerial&&home()&&warmSerial===serialOf(consoleState?.official_viz?.reported_device)&&
    !!verifiedSession(consoleState)&&viewMode==='device'&&task==='view'&&!calibrationRunning&&!calibrationBusy;
  }
  // Preparation only compiles the local renderer. A starting session has no
  // authority to open a stream. Promotion below still requires both live reads.
  let preparing=null,opening=null,attempted='';
  function prepareContext(sn){
   return !destroyed&&!offlineService&&window.parent===window&&!document.hidden&&
    viewMode==='device'&&task==='view'&&!calibrationRunning&&!calibrationBusy&&pending!=='official_viz_stop'&&
    (home()?warmSerial===sn:document.body.dataset.page==='connection'&&visible()&&(!wantedSerial||wantedSerial===sn));
  }
  function starting(v){
   const sn=v?.device?.sn;
   return v?.backend==='windows_native'&&v.supported===true&&v.active===false&&v.phase==='starting'&&v.busy===true&&
    !v.error&&!v.reported_device&&v.device?.device_type==='wuji_glove'&&['left','right'].includes(v.device.handedness)&&
    typeof sn==='string'&&/^WG1[A-Za-z0-9_-]{1,77}$/.test(sn)&&
    typeof v.session_id==='string'&&/^[a-f0-9]{32}$/.test(v.session_id)?v.backend+'|'+v.session_id+'|'+sn:'';
  }
  function prepareIntent(){
   const v=consoleState?.official_viz,key=starting(v);
   return key&&typeof consoleState.csrf==='string'&&consoleState.csrf&&prepareContext(v.device.sn)?key:'';
  }
  function matchingGlove(p){
   const current=consoleState?.official_viz,transition=consoleState?.connection_switch;
   if(!fresh||p.service!==consoleState?.csrf||p.request!==transition?.request_id||p.attempt!==transition?.attempt_id||
      !prepareContext(p.sn)||current?.active&&transition?.current_owner?.kind!=='glove'||
      p.key!==(starting(current)||verifiedSession(consoleState))||p.key!==(starting(state)||viewerSession(state)))return false;
   for(const row of [current.device,current.reported_device,state.device,state.reported_device]){
    if(!row)continue;
    if(row.sn!==p.sn||row.device_type&&row.device_type!=='wuji_glove'||row.kind&&row.kind!=='glove'||row.side_conflict)return false;
    for(const value of [row.handedness,row.side]){
     if(!value)continue;
     const side=text(value).toLowerCase().replace(/^handedness\./,'');
     if(!['left','right'].includes(side)||p.side&&side!==p.side)return false;
     p.side=side;
    }
   }
   return true;
  }
  function discardPreparation(){
   if(!preparing)return;
   clearTimeout(preparing.timer);preparing.node.remove();preparing=null;
  }
  function failPreparation(p){
   if(preparing===p)discardPreparation();
   else if(opening===p){detach();syncFrame();}
  }
  function prepareRenderer(){
   const key=prepareIntent(),address=state?.renderer_prepare_url;
   if(preparing&&(!matchingGlove(preparing)||starting(state)&&address!==preparing.address))discardPreparation();
   if(!key||key!==starting(state)||!fresh||frame||preparing||attempted===key||
      typeof address!=='string'||!/^http:\/\/127\.0\.0\.1:[1-9]\d{3,4}\/prepare\/[a-f0-9]{32}$/.test(address))return;
   let source;try{source=new URL(address);}catch{return;}
   if(source.href!==address||Number(source.port)<1024||source.port===new URL(location.origin).port)return;
   const p={key,sn:state.device.sn,service:consoleState.csrf,origin:source.origin,address,ready:false,
    request:consoleState.connection_switch?.request_id,attempt:consoleState.connection_switch?.attempt_id};
   if(!matchingGlove(p))return;
   const node=document.createElement('iframe');p.node=node;preparing=p;attempted=key;
   node.hidden=true;node.referrerPolicy='no-referrer';node.allow='fullscreen';
   node.setAttribute('sandbox','allow-scripts allow-same-origin');
   node.addEventListener('error',()=>failPreparation(p));
   p.timer=setTimeout(()=>{if(preparing===p)discardPreparation();},10000);
   node.src=address;viewStage.append(node);
  }
  function setText(id,value){if($(id).textContent!==value)$(id).textContent=value;}
  function setFocus(value){const next=!!value,changed=next!==focus,area=host.closest('.page-area');if(changed&&next)savedScroll=area?.scrollTop||0;focus=next;document.body.dataset.officialVizFocus=String(focus);root.dataset.focus=String(focus);if(changed&&area)area.scrollTop=focus?0:savedScroll;$('ov-focus').setAttribute('aria-pressed',String(focus));setText('ov-focus',focus?t('恢复布局','Restore layout'):t('专注查看','Focus view'));}
  function detach(){if(opening){clearTimeout(opening.timer);opening=null;}if(frame){frame.removeAttribute('src');frame.remove();frame=null;}frameSession=frameUrl='';frameLoaded=false;frameReady=false;root.dataset.rendererReady='false';}
  function checkedUrl(value){
   if(typeof value!=='string'||!value.trim())return '';
   const u=new URL(value,location.origin),loopback=['127.0.0.1','localhost','[::1]'].includes(u.hostname);
   if(u.username||u.password||u.protocol!=='http:'||!loopback&&u.origin!==location.origin)throw Error(t('可视化地址无效，请重新读取状态。','Invalid Viewer address. Reload the status.'));
   return u.href;
  }
  function syncFrame(){
   if(destroyed)return;
   const blank=viewMode==='offline',shown=visible(),session=viewerSession(state),verified=verifiedSession(consoleState);
   if(!home()||blank||task!=='view'||calibrationRunning||calibrationBusy||pending==='official_viz_stop')clearWarm();
   prepareRenderer();
   const live=!offlineService&&fresh&&state?.active===true&&state.phase==='running'&&pending!=='official_viz_stop'&&
    (!native(state)&&!native(consoleState?.official_viz)||!!session&&session===verified);
   const show=task==='view'&&!calibrationRunning&&!calibrationBusy&&
    (blank?shown&&offline?.available===true:live&&(shown||canWarm()&&session===verified));let url='';
   if(show)try{url=checkedUrl(blank?offline.url+'?hide_welcome_screen&persist=0&notebook=0&theme='+theme():state.viewer_url);}catch(error){viewerError=error.message;}
   if(opening&&!matchingGlove(opening))detach();
   if(!show||!url){if(show)discardPreparation();detach();$('ov-empty').hidden=false;$('ov-frame-status').hidden=true;return;}
   if(frame&&frameUrl===url&&frameSession===(blank?'':session))return;
   const p=!blank&&preparing?.ready&&preparing.key===session&&session===verified?preparing:null;
   if(p){clearTimeout(p.timer);preparing=null;}else discardPreparation();
   detach();viewerError='';frameUrl=url;frameSession=blank?'':session;frame=p?p.node:document.createElement('iframe');frame.id='ov-frame';frame.title=t('Wuji CLI 原版可视化','Original Wuji CLI visualization');frame.referrerPolicy='no-referrer';frame.allow='fullscreen';
   if(p){
    // Moving or re-appending an iframe destroys its compiled module.
    opening=p;frame.hidden=false;$('ov-empty').hidden=true;renderFrameStatus();
    p.timer=setTimeout(()=>failPreparation(p),2800);
    try{frame.contentWindow.postMessage({type:'OPEN',theme:theme(),session:state.session_id},p.origin);}
    catch{failPreparation(p);}
    return;
   }
   const current=frame;frame.addEventListener('load',()=>{if(frame!==current)return;frameLoaded=true;renderFrameStatus();});
   frame.addEventListener('error',()=>{if(frame!==current)return;viewerError=t('画面载入失败，可重新载入；CLI 会话仍需单独停止。','Viewer loading failed. Reload the view; stop the CLI session separately.');render();});
   frame.src=url;viewStage.append(frame);$('ov-empty').hidden=true;renderFrameStatus();
  }
  function renderFrameStatus(){root.dataset.rendererReady=String(frameReady);setText('ov-frame-status',(viewMode==='offline'?frameReady:frameLoaded)?(viewMode==='offline'?t('查看器已打开 · 未接入设备数据，不用于标定','Viewer open · No device data; not a calibration session'):t('页面已载入；CLI 未报告数据新鲜度','Page loaded; data freshness is not reported by the CLI')):t('正在载入原版画面…','Loading the original Viewer…'));$('ov-frame-status').hidden=task==='calibration'||!frame||root.dataset.liveOwned==='true'&&frameLoaded&&!viewerError;}
  function renderLogs(){if(logs.open){const detail=[$('ov-version').textContent,viewMode==='device'&&frameLoaded?t('页面已载入；CLI 未报告数据新鲜度。','Page loaded; data freshness is not reported by the CLI.'):null,...(Array.isArray(state?.logs)?state.logs.slice(-74):[]),state?.blocked_reason,state?.error,transportError,actionError,viewerError,offlineError];setText('ov-logs',detail.filter(line=>typeof line==='string'&&line).map(line=>line.slice(0,2000)).join('\n')||t('暂无日志','No log messages'));}}
  function devicesForTask(){
   const s=state||{},devices=(Array.isArray(s.devices)?s.devices:[]).filter(d=>d&&typeof(d.sn||d.serial)==='string'&&(d.sn||d.serial)).map(d=>({...d,sn:d.sn||d.serial}));
   const side=value=>{const v=typeof value==='string'?value.toLowerCase().replace(/^handedness\./,''):'';return ['left','right'].includes(v)?v:'';};
   const mergeSide=(index,row)=>{const prior=devices[index],a=side(prior.side),b=side(prior.handedness),reported=side(row.handedness)||side(row.side);if(a&&b&&a!==b||reported&&(a&&a!==reported||b&&b!==reported)){devices[index]={...prior,side_conflict:true};return;}if(reported)devices[index]={...prior,side:a||reported,handedness:b||reported,side_source:prior.side_source||row.side_source||'device'};};
   const owned=s.reported_device||s.device,ownedSN=s.active===true&&s.phase==='running'&&typeof(owned?.sn||owned?.serial)==='string'?(owned.sn||owned.serial):'';
   if(ownedSN){const index=devices.findIndex(d=>d.sn===ownedSN);if(index<0)devices.push({...owned,sn:ownedSN});else if(fresh&&/^[a-f0-9]{32}$/.test(s.session_id||''))mergeSide(index,owned);}
   const sdk=consoleState?.glove||{},sdkSN=sdk.glove_serial,profile=consoleState?.device_profile?.id;
   if(sdk.busy===true&&sdk.connection==='receiving'&&typeof sdkSN==='string'&&/^[A-Za-z0-9][A-Za-z0-9_-]{0,79}$/.test(sdkSN)&&Number.isSafeInteger(sdk.session_id)&&sdk.session_id>0&&typeof sdk.user?.user_id==='string'&&sdk.profile===profile&&/^hand[12]_(left|right)$/.test(profile||'')){
    const row=window.WujiDeviceInventory?.snapshot()?.devices?.find(d=>(d.sn||d.serial)===sdkSN);let index=devices.findIndex(d=>d.sn===sdkSN);
    if(index<0){index=devices.length;devices.push({sn:sdkSN,kind:'glove',device_type:'wuji_glove',model:row?.model||'Wuji Glove'});}
    // Session identity survives a stale pose frame; no freshness flag is promoted.
    if(row?.kind==='glove'&&row.identity_verified===true&&row.identity_source==='glove_session_identity'&&row.conflict!==true){const reported=side(row.handedness)||side(row.side);if(reported&&reported!==profile.split('_')[1])devices[index]={...devices[index],side_conflict:true};else mergeSide(index,row);}
   }
   return devices;
  }
  function viewerGloveOwner(){
   const owner=window.WujiDeviceUse?.current?.(),row=state?.reported_device||state?.device;
   return owner?.mode==='official'&&owner.kind==='glove'&&owner.serial===(row?.sn||row?.serial)&&
    /^[a-f0-9]{32}$/.test(owner.session||'')&&owner.session===state?.session_id?owner:null;
  }
  function render(){
   if(destroyed)return;const s=state||{},busy=!!pending||!!s.busy,active=s.active===true,phase=s.phase,scanCleanup=s.scan_cleanup_required===true&&!active;
   setText('ov-title',t('官方 CLI','Official CLI'));setText('ov-description','');
   const calibrating=task==='calibration';root.dataset.task=task;root.dataset.guided=String(calibrationMeta.guided===true);stage.dataset.task=task;viewStage.hidden=calibrating;if(calibrationLayer)calibrationLayer.hidden=!calibrating;
   setText('ov-task-view',t('查看','View'));setText('ov-task-calibration',t('标定','Calibrate'));root.querySelector('.ov-task-choice').setAttribute('aria-label',t('官方任务','Official task'));$('ov-task-view').setAttribute('aria-pressed',String(!calibrating));$('ov-task-calibration').setAttribute('aria-pressed',String(calibrating));
   $('ov-start').hidden=calibrating;calibrate.hidden=!calibrating;modes.hidden=calibrating;logs.hidden=calibrating;$('ov-start-note').hidden=calibrating;$('ov-reload').hidden=calibrating;$('ov-frame-status').hidden=calibrating;
   const blank=viewMode==='offline';root.dataset.viewMode=viewMode;setText('ov-mode-offline',blank?t('返回实时设备','Return to live device'):t('无设备查看器','Viewer without a device'));setText('ov-mode-device',t('实时设备','Live device'));
   $('ov-mode-offline').setAttribute('aria-pressed',String(blank));
   deviceControls.hidden=false;root.querySelector('.ov-session').hidden=blank;
   const phases={idle:['尚未打开','Not open'],starting:['CLI 正在启动','CLI starting'],running:['CLI 运行中','CLI running'],stopping:['CLI 正在停止','CLI stopping'],error:['CLI 需要处理','CLI needs attention'],exited:['CLI 已退出','CLI exited']};
   setText('ov-state',blank?(offline?.available?t('无设备查看器','Viewer only'):t('正在准备界面','Preparing Viewer')):!fresh?t('状态未核对','Status unverified'):s.scanning?t('正在查找设备','Finding devices'):phases[phase]?t(...phases[phase]):t('状态未知','Status unknown'));root.dataset.phase=fresh?text(phase,40):'unknown';
   setText('ov-device-label',t('本次使用的设备','Device for this task'));setText('ov-scan',s.scanning?t('正在查找…','Finding…'):previewOnly(consoleState)?t('关闭手套预览并查找','Close glove preview and find'):t('查找设备','Find devices'));setText('ov-start',pending==='official_viz_start'?t('正在打开…','Opening…'):t('查看画面','View device'));setText('ov-calibrate',t('准备标定','Prepare calibration'));setText('ov-stop',pending==='official_viz_stop'?t('正在停止…','Stopping…'):t('停止画面会话','Stop Viewer session'));setText('ov-reload',t('重新载入画面','Reload view'));setFocus(focus);
   const devices=devicesForTask(),ownedDevice=s.reported_device||s.device,ownedSN=active&&phase==='running'&&typeof(ownedDevice?.sn||ownedDevice?.serial)==='string'?(ownedDevice.sn||ownedDevice.serial):'';
   const key=JSON.stringify([devices,ownedSN,window.WujiLocale?.lang]);
   if(key!==optionKey){optionKey=key;const selected=wantedSerial||ownedSN||$('ov-device').value;$('ov-device').replaceChildren(new Option(t('选择设备','Select a device'),''),...devices.map(d=>{const option=new Option([text(d.model||d.device_type,100),d.sn,d.side_conflict?t('身份报告冲突','Identity conflict'):(d.handedness||d.side)==='left'?t('左','Left'):(d.handedness||d.side)==='right'?t('右','Right'):''].filter(Boolean).join(' · '),d.sn);option.disabled=d.side_conflict===true;return option;}));if(devices.some(d=>d.sn===selected))$('ov-device').value=selected;}
   // Reduce routine chrome only for the exact, verified session we own.
   // Unknown state, another owner and every reported error keep their context.
   const liveOwned=fresh&&s.supported===true&&calibrationVerified&&!blank&&!calibrating&&active&&phase==='running'&&ownedSN===$('ov-device').value&&!!ownedSN&&/^[a-f0-9]{32}$/.test(s.session_id||'')&&!busy&&!calibrationRunning&&!calibrationBusy&&!s.blocked_reason&&!s.error&&!transportError&&!actionError&&!viewerError;
   root.dataset.liveOwned=String(liveOwned);
   $('ov-device').closest('.ov-device-field').hidden=true;$('ov-scan').hidden=true;$('ov-start').hidden=true;
   const switchReady=consoleState?.connection_switch?.can_switch===true&&!window.WujiConnectionSwitch?.busy(),newDevice=active&&!!$('ov-device').value&&$('ov-device').value!==ownedSN;
   $('ov-device').disabled=busy||s.scan_cleanup_required===true||!!s.scanning||calibrationRunning||calibrationBusy;$('ov-scan').disabled=!fresh||busy||s.scan_cleanup_required===true||active||!!s.reserved||!!s.scanning||s.supported!==true||calibrationRunning||calibrationBusy;
   $('ov-start').disabled=!fresh||busy||s.scan_cleanup_required===true||active&&!newDevice||!!s.scanning||s.supported!==true||s.can_start!==true&&!switchReady||!$('ov-device').value||calibrationRunning||calibrationBusy||!calibrationVerified;
   calibrate.disabled=!!pending||s.scan_cleanup_required===true||calibrationBusy||calibrationMeta.ready!==true;calibrate.setAttribute('aria-controls','ov-shared-stage');setText('ov-calibrate',calibrationBusy?t('正在准备…','Preparing…'):calibrationMeta.actionLabel||t('开始标定','Start calibration'));setText('ov-start',pending==='connection_switch'?t('正在切换…','Switching…'):newDevice?t('切换设备','Switch device'):t('接入并查看','Connect and view'));setText('ov-stop',pending==='official_viz_stop'?t('正在断开…','Disconnecting…'):t('断开设备画面','Disconnect device view'));
   const gloveOwned=ownedSN&&[s.reported_device,s.device].some(row=>(row?.sn||row?.serial)===ownedSN&&/glove/i.test([row.kind,row.type,row.device_type,row.model].join(' ')));
   teleoperation.hidden=!active||!gloveOwned||calibrating||blank;teleoperation.disabled=!fresh||busy||s.scan_cleanup_required===true||!viewerGloveOwner()||window.WujiConnectionSwitch?.busy?.()===true||calibrationRunning||calibrationBusy;teleoperation.textContent=t('前往遥操作','Go to teleoperation');
   if(scanCleanup)setText('ov-stop',pending==='official_viz_stop'?t('正在结束查找…','Ending discovery…'):t('结束设备查找','Finish device discovery'));
   $('ov-stop').disabled=pending==='official_viz_stop'||!scanCleanup&&!active&&!s.reserved&&!['starting','running','stopping'].includes(phase);
   $('ov-focus').disabled=!frame;$('ov-reload').disabled=blank?!!offlineLoading:!fresh||!active||phase!=='running';$('ov-stop').hidden=!scanCleanup&&!active&&!s.reserved&&!['starting','running','stopping'].includes(phase);
   $('ov-start-note').hidden=true;$('ov-message').hidden=false;connectDevice.hidden=!blank||calibrating;connectDevice.textContent=t('选择设备','Choose device');
   const d=s.device||{},identity=d.sn?[text(d.model,100),text(d.sn,160),d.handedness==='left'?t('左手','Left'):d.handedness==='right'?t('右手','Right'):''].filter(Boolean).join(' · '):'';
   const platform=s.backend==='macos_native'?t(' · Mac 原生',' · Native Mac'):s.backend==='windows_native'?t(' · Windows 原生',' · Native Windows'):'';
   setText('ov-identity',identity?(liveOwned?'':active?t('启动报告：','Startup report: '):t('上次启动：','Previous startup: '))+identity:'');setText('ov-version','CLI '+(text(s.cli_version,80)||t('版本未核对','version unverified'))+platform);
   setText('ov-message',calibrationRunning?t('完成或取消标定后，可以打开设备画面。','Finish or cancel calibration to open the live view.'):!calibrationVerified&&!active?t('请刷新官方状态，核对标定会话。','Refresh the official status to verify the calibration session.'):!fresh?'':noticeText(text(s.blocked_reason))||(active&&!liveOwned?t('请核对当前会话和设备反馈。','Verify the current session and device feedback.'):''));
   if(blank){
    setText('ov-message',active||s.reserved?t('设备会话仍在运行，切回实时设备可查看或停止。','The device session is still running. Return to Live device to view or stop it.'):'');
   }
   const fault=blank?offlineError||viewerError:transportError||actionError||text(s.error)||viewerError;
   const releasedError=fresh&&!blank&&!calibrating&&!active&&!s.reserved&&phase==='error'?noticeText(text(s.viewer_error)):'';
   const localized=noticeText(fault);
   const actionHint=blank?t('重载查看器，或在详细日志中核对原因。','Reload the Viewer or check the detailed log.'):!fresh?t('请刷新状态后再查看。','Refresh the status to continue.'):viewerError?t('请重新载入画面。','Reload the view.'):t('请查看详细日志后重试。','Review the detailed log and try again.');
   setText('ov-error',fault?(localized!==fault?localized:actionHint):releasedError);
   setText('ov-empty-title',!fresh?t('设备状态待核对','Device status unverified'):s.supported===false?t('当前环境无法打开设备画面','Live view unavailable in this environment'):active?t('等待设备画面','Waiting for live view'):t('设备画面','Live view'));
   setText('ov-empty-message',fault||releasedError?'':active?t('可在上方停止画面会话。','Use the controls above to stop the Viewer session.'):fresh&&s.supported!==false?t('在设备页选择设备，再打开画面。','Select a device on Devices, then open its view.'):'');
   if(blank){setText('ov-empty-title',offlineError?t('查看器暂不可用','Viewer unavailable'):t('正在打开查看器','Opening the Viewer'));setText('ov-empty-message','');}
   if(calibrating){setText('ov-state',text(calibrationMeta.status));setText('ov-message',noticeText(calibrationMeta.reason));setText('ov-version',text(calibrationMeta.runtime,200));root.querySelector('.ov-session').hidden=!calibrationRunning&&!calibrationBusy;setText('ov-identity','');}
   if(liveOwned)setText('ov-message','');sourceInfo.hidden=!$('ov-message').textContent&&connectDevice.hidden;
   setText('ov-logs-label',t('详细日志','Detailed log'));renderLogs();syncFrame();renderFrameStatus();$('ov-focus').disabled=calibrating?calibrationMeta.terminal!==true:!frame;
  }
  async function refresh(){
   if(destroyed||loading)return loading;
   const epoch=readEpoch;loading=(async()=>{try{const r=await fetch('/api/official-viz?theme='+theme(),{cache:'no-store',signal:AbortSignal.timeout(6000)});if(!r.ok)throw Error(t('无法读取可视化状态，请重试。','Visualization status is unavailable. Retry.'));const next=await r.json();if(!next||typeof next.active!=='boolean'||typeof next.supported!=='boolean'||typeof next.phase!=='string')throw Error(t('可视化状态不完整。','Incomplete visualization state.'));if(epoch!==readEpoch)return;state=next;fresh=true;transportError='';}
    catch(error){if(epoch===readEpoch){fresh=false;transportError=error.message;}}
    finally{loading=null;if(!destroyed){render();window.dispatchEvent(new CustomEvent('official-viz-update',{detail:{state,fresh}}));if(epoch!==readEpoch&&!offlineService&&(visible()||state?.active||canWarm()||prepareIntent()))queueMicrotask(refresh);}}})();return loading;
  }
  async function loadOffline(){
   if(offlineLoading)return offlineLoading;
   offlineLoading=(async()=>{try{const r=await fetch('/api/official-viewer',{cache:'no-store',signal:AbortSignal.timeout(15000)});if(!r.ok)throw Error(t('无法打开本地 Viewer','Local Viewer unavailable'));const value=await r.json();if(!value.available||!value.url)throw Error(value.error||t('原版 Viewer 资源未安装，请更新工作台。','Original Viewer resources are missing. Update the workbench.'));offline=value;offlineError='';}
   catch(error){offlineError=error.message;}finally{offlineLoading=null;if(!destroyed)render();}})();return offlineLoading;
  }
  async function act(name,extra={},endPreview=false){
   if(pending&&name!=='official_viz_stop')return;const endingPreview=endPreview&&name==='official_viz_scan'?previewIntent(consoleState):null;if(endPreview&&name==='official_viz_scan'&&!endingPreview)return;readEpoch++;const own=++sequence;pending=name;actionError='';previewErrorOwner=null;render();window.dispatchEvent(new CustomEvent('official-viz-update'));
   try{const sr=await fetch('/api/state',{cache:'no-store',signal:AbortSignal.timeout(5000)});if(!sr.ok)throw Error(t('工作台服务未就绪','Workbench service is not ready'));let s=await sr.json();if(!s.csrf)throw Error(t('请重新读取工作台状态','Reload the workbench state'));
    if(endPreview&&name==='official_viz_scan'&&s.glove?.busy){
     if(!previewOnly(s)||!samePreviewIntent(endingPreview,s)||!samePreviewIntent(endingPreview,consoleState))throw Error(t('设备会话已改变，请先在原工作区结束。','The device session changed. End it in its owning workspace.'));
     const close=await fetch('/api/action',{method:'POST',headers:{'Content-Type':'application/json','X-Console-Token':s.csrf},body:JSON.stringify({name:'glove_disconnect',expected_session:s.glove.session_id,expected_revision:s.glove.action_revision}),signal:AbortSignal.timeout(15000)}),closed=await close.json();if(!close.ok||closed.ok===false)throw Error(closed.error||t('手套预览未关闭','Glove preview did not close'));
     for(let i=0;i<40&&s.glove?.busy;i++){await new Promise(resolve=>setTimeout(resolve,250));const poll=await fetch('/api/state',{cache:'no-store',signal:AbortSignal.timeout(5000)});if(!poll.ok)throw Error(t('无法确认预览退出','Cannot confirm preview exit'));s=await poll.json();if(!samePreviewIntent(endingPreview,s,true)||!samePreviewIntent(endingPreview,consoleState,true))return;}
     if(s.glove?.busy)throw Error(t('手套预览仍在退出，请稍后重试。','Glove preview is still closing. Retry shortly.'));
    }
    if(endingPreview&&(!samePreviewIntent(endingPreview,s,true)||!samePreviewIntent(endingPreview,consoleState,true)))return;const r=await fetch('/api/action',{method:'POST',headers:{'Content-Type':'application/json','X-Console-Token':s.csrf},body:JSON.stringify({name,...extra}),signal:AbortSignal.timeout(name==='official_viz_stop'?45000:15000)}),body=await r.json();if(!r.ok||body.ok===false)throw Error(body.error||t('操作未完成','Operation did not complete'));await refresh();if(name==='official_viz_scan')options.onDiscovery?.();}
   catch(error){if(own===sequence&&(!endingPreview||samePreviewIntent(endingPreview,consoleState,true))){actionError=error.message;previewErrorOwner=endingPreview;}}
   finally{if(own===sequence)pending='';if(!destroyed){render();window.dispatchEvent(new CustomEvent('official-viz-update'));}}
  }
  function syncVisibility(){
   if(destroyed)return;
   const now=visible();
   if(!now){
    setFocus(false);
    if(lastVisible&&frameSession&&frameSession===verifiedSession(consoleState))warm(serialOf(state.reported_device));
   }
   if(now!==lastVisible){
    lastVisible=now;
    if(now){
     // Once discarded, a prior session's port is not authority to reopen it.
     if(!frame&&native(state)&&state.active){fresh=false;if(loading)readEpoch++;}
     refresh();if(viewMode==='offline'&&!offline&&!offlineError)loadOffline();
    }
   }
   syncFrame();
  }
  async function switchTo(target){
   if(pending)return;readEpoch++;const own=++sequence;pending='connection_switch';actionError='';render();
   try{if(!window.WujiConnectionSwitch)throw Error(t('切换入口尚未就绪，请稍后重试。','Connection switching is not ready. Retry shortly.'));const result=await window.WujiConnectionSwitch.run(target);if(result.routed)return;await refresh();}
   catch(error){if(own===sequence)actionError=error.message;}
   finally{if(own===sequence)pending='';if(!destroyed){render();window.dispatchEvent(new CustomEvent('official-viz-update'));}}
  }
  $('ov-scan').onclick=()=>act('official_viz_scan',{},previewOnly(consoleState));$('ov-start').onclick=()=>{if($('ov-start').disabled)return;selectMode('device');switchTo({mode:'official',serial:$('ov-device').value,theme:theme()});};
  teleoperation.onclick=()=>{
   const owner=viewerGloveOwner();
   if(teleoperation.disabled||teleoperation.hidden||!owner)return;
   window.WujiDeviceUse.open('teleoperation',{kind:'glove',serial:owner.serial},{viewOwner:{...owner}}).catch(()=>{});
  };
  $('ov-stop').onclick=()=>act('official_viz_stop');$('ov-device').onchange=()=>{wantedSerial=$('ov-device').value;window.WujiDeviceInventory?.select(wantedSerial);options.onDeviceChange?.(wantedSerial,selection().device);render();};
  function selectMode(value){viewMode=value;setFocus(false);render();if(value==='offline'&&!offline)loadOffline();}
  function setTask(value){const next=value==='calibration'?'calibration':'view',changed=next!==task;task=next;if(changed)setFocus(false);render();if(changed)options.onTaskChange?.(task);}
  function showDeviceMode(){setTask('view');selectMode('device');$('ov-task-view').focus({preventScroll:true});}
  $('ov-task-view').onclick=()=>{setTask('view');if(window.WujiDeviceUse)window.WujiDeviceUse.open('official').catch(()=>{});};$('ov-task-calibration').onclick=()=>setTask('calibration');
  root.querySelector('.ov-task-choice').addEventListener('keydown',event=>{if(!['ArrowLeft','ArrowRight','Home','End'].includes(event.key))return;event.preventDefault();setTask(event.key==='Home'?'view':event.key==='End'?'calibration':task==='view'?'calibration':'view');$(task==='view'?'ov-task-view':'ov-task-calibration').focus();});
  connectDevice.onclick=()=>window.WujiDeviceUse?.choose('all');
  $('ov-mode-offline').onclick=()=>selectMode(viewMode==='offline'?'device':'offline');$('ov-mode-device').onclick=()=>selectMode('device');
  $('ov-focus').onclick=()=>setFocus(!focus);$('ov-reload').onclick=()=>{detach();viewerError='';if(viewMode==='offline'&&!offline)loadOffline();else syncFrame();render();};logs.addEventListener('toggle',renderLogs);
  const onEscape=e=>{if(e.key==='Escape'&&focus){setFocus(false);$('ov-focus').focus();}},onLanguage=()=>render(),onTheme=()=>{render();if(visible()||state?.active)refresh();};
  const onReady=event=>{
   const p=preparing||opening;
   if(p&&event.source&&event.source===p.node.contentWindow&&event.origin===p.origin){
    if(event.data==='WASM_FAILED'||!matchingGlove(p)){failPreparation(p);return;}
    if(p===preparing&&event.data==='WASM_READY')p.ready=true;
    if(p===opening&&event.data==='READY'){clearTimeout(p.timer);opening=null;frameLoaded=frameReady=true;renderFrameStatus();}
    return;
   }
   if(!opening&&frame&&frameUrl&&event.source===frame.contentWindow&&event.origin===new URL(frameUrl).origin&&event.data==='READY'){frameReady=true;renderFrameStatus();}
  };
  window.addEventListener('message',onReady);
  function invalidateViewer(){
   readEpoch++;clearWarm();discardPreparation();state=null;fresh=false;
   if(viewMode==='device')detach();
  }
  function onOffline(){offlineService=true;consoleState=null;invalidateViewer();render();}
  function onConsole(event){
   const before=verifiedSession(consoleState),priorIntent=prepareIntent(),next=event.detail,after=verifiedSession(next);
   const changed=offlineService||consoleState?.csrf&&consoleState.csrf!==next?.csrf;
   if(changed||before&&before!==after)invalidateViewer();
   consoleState=next;offlineService=false;
   if(previewErrorOwner&&!samePreviewIntent(previewErrorOwner,consoleState,true)){actionError='';previewErrorOwner=null;}
   // A state transition wakes the authoritative, themed Viewer read. Never
   // mount a URL from the notification or let a previous GET replace it.
   const intent=prepareIntent();
   if(((after!==before||changed)&&(visible()||canWarm()))||(intent&&intent!==priorIntent)){
    if(loading)readEpoch++;
    void refresh();
   }
   render();
  }
  function onUse(event){
   const {mode,device}=event.detail||{};
   if(mode==='official'&&device?.kind==='glove'&&home()&&(!verifiedSession(consoleState)||frameSession))warm(serialOf(device));
   else clearWarm();
   if(mode!=='official'||serialOf(device)!==preparing?.sn)discardPreparation();
   if(prepareIntent())void refresh();
   syncFrame();
  }
  window.addEventListener('console-state',onConsole);window.addEventListener('console-offline',onOffline);
  window.addEventListener('device-inventory-use',onUse);
  window.addEventListener('connection-switch-update',render);
  document.addEventListener('keydown',onEscape);document.addEventListener('visibilitychange',syncVisibility);window.addEventListener('workspace-page',syncVisibility);window.addEventListener('hashchange',syncVisibility);window.addEventListener('wuji-language',onLanguage);
  const observer=new MutationObserver(syncVisibility);for(let node=host;node;node=node.parentElement)observer.observe(node,{attributes:true,attributeFilter:['hidden','class','style','data-page','data-hub-tab']});
  const themeObserver=new MutationObserver(onTheme);themeObserver.observe(document.documentElement,{attributes:true,attributeFilter:['data-theme']});
  const sizeObserver=new ResizeObserver(syncVisibility);sizeObserver.observe(host);const timer=setInterval(()=>{syncVisibility();if(visible()||state?.active)refresh();},1000);
  function selection(){const serial=$('ov-device').value,device=devicesForTask().find(d=>d.sn===serial)||null;return device?.side_conflict?{serial:'',device:null,conflict:true}:{serial,device};}
  function selectDevice(serial){wantedSerial=serial||'';optionKey='';render();options.onDeviceChange?.(wantedSerial,selection().device);}
  function setCalibrationState(value){const running=value?.running===true,busy=value?.busy===true,verified=value?.verified===true,meta={ready:value?.ready===true,human:value?.human===true,reason:text(value?.reason),runtime:text(value?.runtime,200),status:text(value?.status,100),terminal:value?.terminal===true,actionLabel:text(value?.actionLabel,80),guided:value?.guided===true};if(running===calibrationRunning&&busy===calibrationBusy&&verified===calibrationVerified&&JSON.stringify(meta)===JSON.stringify(calibrationMeta))return;if(running!==calibrationRunning||busy!==calibrationBusy)readEpoch++;calibrationRunning=running;calibrationBusy=busy;calibrationVerified=verified;calibrationMeta=meta;render();}
  const onSelection=event=>{const serial=serialOf(event.detail?.device);if(serial!==warmSerial)clearWarm();selectDevice(serial);};
  window.addEventListener('device-inventory-selection',onSelection);
  const api={refresh,syncVisibility,showDeviceMode,selectDevice,selection,setFocus,setTask,attachCalibration(node){calibrationLayer=node;stage.append(node);render();},setCalibrationState,snapshot:()=>({state,fresh,pending,task}),destroy(){destroyed=true;clearWarm();discardPreparation();window.removeEventListener('console-offline',onOffline);window.removeEventListener('device-inventory-use',onUse);clearInterval(timer);observer.disconnect();themeObserver.disconnect();sizeObserver.disconnect();document.removeEventListener('keydown',onEscape);document.removeEventListener('visibilitychange',syncVisibility);window.removeEventListener('workspace-page',syncVisibility);window.removeEventListener('hashchange',syncVisibility);window.removeEventListener('wuji-language',onLanguage);window.removeEventListener('message',onReady);window.removeEventListener('console-state',onConsole);window.removeEventListener('device-inventory-selection',onSelection);window.removeEventListener('connection-switch-update',render);setFocus(false);detach();root.remove();mounted=null;}};
  mounted={host,api};render();syncVisibility();return api;
 }
 window.WujiOfficialViz={mount,showDeviceMode(){mounted?.api.showDeviceMode();},async selectDevice(serial){await mounted?.api.refresh();mounted?.api.selectDevice(serial);}};
})();
