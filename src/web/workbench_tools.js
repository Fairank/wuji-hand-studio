// Main-window tools. Virtual inputs never enter discovery, selection or control.
(() => {
 'use strict';
 const $=id=>document.getElementById(id),inv=window.WujiDeviceInventory,Sheet=window.HandWorkbenchSheet;
 if(window.parent!==window||!Sheet||!inv||!$('page-records')||!$('di-scan')||$('offline-tools'))return;
 const t=(zh,en)=>window.WujiLocale?.lang==='en'?en:zh;
 function el(parent,tag,id,value){
  const node=document.createElement(tag);if(id)node.id=id;if(value)node.textContent=value;
  if(tag==='button')node.type='button';parent.append(node);return node;
 }
 const records=$('page-records').querySelector('.page-body');
 const area=document.createElement('section');area.id='offline-tools';records.prepend(area);
 const title=el(area,'h3','offline-title'),copy=el(area,'p'),open=el(area,'button','offline-open'),reason=el(area,'p','offline-reason');
 area.setAttribute('aria-labelledby',title.id);open.setAttribute('aria-describedby',reason.id);
 reason.setAttribute('role','status');
 const scan=$('di-scan');
 const check=el(scan.parentElement,'button','health-open');
 scan.before(check);
 const health=Sheet.create({id:'health-sheet',title:'Diagnostics'});
 const lab=Sheet.create({id:'offline-sheet',title:'Offline'});
 const bar=el(health.body,'div','health-bar'),again=el(bar,'button','health-refresh'),stamp=el(bar,'span');
 stamp.setAttribute('role','status');
 const summary=el(health.body,'div','health-summary'),actions=el(health.body,'div','health-actions');
 const network=el(actions,'button'),doctor=el(actions,'button'),find=el(actions,'button');
 let state=null,epoch=0,job=null,held=false,reads=0,view=0;
 let nextReview=0;
 function controllerIdle(){
  const v=state?.official_viz,g=state?.glove,c=state?.calibration,sw=state?.connection_switch;
  if(window.WujiConnectionSwitch?.busy()||window.WujiDeviceUse?.snapshot()?.pending||
    !sw||sw.busy!==false||sw.current_owner||sw.cleanup_error||sw.owner_error||
    state.unconfirmed_devices?.length||state.official_studio?.active||state.official_studio?.reserved||state.official_studio?.busy||
    c?.running||c?.run?.cleanup_required||v?.session_id||['starting','running','stopping'].includes(v?.phase))return false;
  return !!state?.csrf&&state.connection==='disconnected'&&!state.recording?.active&&!state.group?.active&&!state.program?.active&&
   state.hardware?.active!==true&&state.hardware?.active!==null&&!g?.busy&&!['connecting','receiving'].includes(g?.connection)&&
   !v?.active&&!v?.reserved&&!v?.cleanup_required&&!c?.run?.running&&!c?.cleanup_required;
 }
 const occupied=()=>inv.snapshot()?.devices?.some(d=>d.in_use);
 const idle=()=>controllerIdle()&&!occupied();
 function checkOccupancy(){
  if(!held&&!document.hidden&&!$('page-records').hidden&&controllerIdle()&&occupied()&&Date.now()>=nextReview){
   nextReview=Date.now()+5000;
   void inv.refresh();
  }
 }
 function availability(){
  if(!lab.element.open&&$('page-records').hidden)return;
  const allowed=idle();open.disabled=!allowed||held;
  window.dispatchEvent?.(new Event('offline-replay-availability'));
  reason.hidden=allowed;
  reason.textContent=allowed?'':t('服务就绪且实物会话结束后可用。','Available when the service is ready and physical sessions have ended.');
  if(lab.element.open&&(!allowed||inv.snapshot()?.workspace_errors?.length))lab.close();
 }
 function labels(){
  title.textContent=t('离线轨迹回放','Offline replay');
  copy.textContent=t('导入 MCAP 或 JSONL，逐帧查看关节角度和电流或力矩。','Open MCAP or JSONL to review joint angles, current or torque frame by frame.');
  open.textContent=t('打开回放','Open replay');
  check.textContent=t('一键诊断','Quick check');again.textContent=t('重新诊断','Refresh');
  network.textContent=t('检查网卡','Network');doctor.textContent=t('官方诊断','Official diagnostics');find.textContent=t('继续查找','Find more');
  const closeLabel=t('关闭','Close');
  health.setLabels({title:t('连接诊断','Connection diagnostics'),description:t('只读检查当前连接条件和上次固件记录。','Read-only checks of connectivity and last firmware records.'),closeLabel});
  lab.setLabels({title:title.textContent,description:t('只在本机读取，不连接设备。关闭后清空本次回放。','Local viewing only. No device control. Closing clears this replay.'),closeLabel});
  availability();
 }
 let closeReader=null,previousFocus=null;
 function recordingSheet(saved){
  const controller=state.csrf,network=state.official_viz?.network_revision;
  const bar=document.createElement('div');bar.className='mcap-tools';
  const label=el(bar,'label',null,t('选择记录文件','Choose recording')),file=el(label,'input','mcap-file');
  file.type='file';file.accept='.mcap,.jsonl';file.setAttribute('aria-describedby','mcap-status');
  const serial=el(bar,'select','mcap-serial'),retry=el(bar,'button','mcap-retry'),cancel=el(bar,'button','mcap-cancel',t('取消','Cancel'));
  serial.setAttribute('aria-label',t('录制设备','Recorded device'));
  const hint='MCAP ≤ 128 MiB  ·  JSONL ≤ 32 MiB';
  const note=el(bar,'p','mcap-status',hint);note.setAttribute('role','status');
  serial.hidden=retry.hidden=cancel.hidden=true;
  let request=null,source=saved,frame=null;
  const current=()=>closeReader===dispose&&state?.csrf===controller&&state?.official_viz?.network_revision===network&&
   idle()&&lab.element.open&&!$('page-records').hidden;
  function retire(){
   if(request){request.abort();request=null;}
   frame=null;source=null;file.value='';serial.hidden=retry.hidden=cancel.hidden=true;
  }
  function dispose(){retire();closeReader=null;}
  function mount(payload,stillCurrent){
   // The child retains its opaque origin and connect-src 'none'. Only the
   // fresh iframe receives parsed MCAP or a path-free JSONL blob.
   const child=document.createElement('iframe');frame=child;
   child.title=title.textContent;child.setAttribute('sandbox','allow-scripts allow-downloads');
   if(payload)child.addEventListener('load',()=>{
    if(!current()||frame!==child)return;
    if(stillCurrent?.()===false){note.textContent=t('记录已更换，请重新选择。','Recording changed. Select it again.');return;}
    child.focus?.({preventScroll:true});
    child.contentWindow.postMessage(payload,'*');
   },{once:true});
   child.src='/offline_lab.html?lang='+t('zh','en')+'&theme='+(document.documentElement.dataset.theme==='dark'?'dark':'light');
   lab.body.replaceChildren(bar,child);
  }
  async function parse(selected=''){
   if(!current()||request||!source)return;
   const owner=request=new AbortController(),valid=()=>current()&&request===owner;
   const timer=setTimeout(()=>owner.abort(),90000);
   frame=null;lab.body.replaceChildren(bar);retry.hidden=serial.hidden=true;cancel.hidden=false;
   note.textContent=t('正在读取本地录制…','Reading local recording…');
   try{
    const bytes=await source.read(owner.signal);
    if(!valid())return;
    if(!bytes.byteLength||bytes.byteLength>128*1024*1024)throw Error(hint);
    const response=await fetch('/api/offline-recording'+(selected?'?serial='+encodeURIComponent(selected):''),{
     method:'POST',headers:{'Content-Type':'application/octet-stream','X-Console-Token':controller},
     body:bytes,redirect:'error',cache:'no-store',signal:owner.signal});
    if(!valid())return;
    const data=await response.json();
    if(!valid())return;
    if(response.status===409&&!source.serial&&Array.isArray(data.serials)&&data.serials.length&&data.serials.every(n=>typeof n==='string'&&n)){
     serial.replaceChildren(...data.serials.map(n=>new Option(n,n)));serial.hidden=retry.hidden=false;
     retry.textContent=t('读取所选设备','Read selected device');note.textContent=t('录制含多台设备，请选择。','Multiple devices recorded. Choose one.');serial.focus?.();return;
    }
    if(!response.ok)throw Error(typeof data.error==='string'?data.error:'HTTP '+response.status);
    if(!data.serial||selected&&data.serial!==selected||!data.frames?.length||!data.nids?.length||source.current?.()===false)
     throw Error(t('设备或记录不匹配。','Recording or device mismatch.'));
    note.textContent=hint;
    mount({type:'wuji-recording.v1',recording:data},source.current);source=null;cancel.hidden=true;
   }catch(error){
    if(valid()){
     note.textContent=t('MCAP 读取失败。','Could not read MCAP. ')+(error.message||'');
     retry.textContent=t('重试','Retry');retry.hidden=false;retry.focus?.();
    }
   }finally{clearTimeout(timer);if(request===owner)request=null;}
  }
  file.onchange=()=>{
   const chosen=file.files[0];if(!chosen||!current())return;
   retire();
   const jsonl=/\.jsonl$/i.test(chosen.name);
   if(!/\.(mcap|jsonl)$/i.test(chosen.name)||!chosen.size||chosen.size>(jsonl?32:128)*1024*1024){
    note.textContent=t('请检查文件格式和大小。','Check file format and size. ')+hint;mount();file.focus?.();return;
   }
   if(jsonl){
    // JSONL parsing stays entirely in the sandbox. Do not send it to HTTP.
    note.textContent=hint;mount({type:'wuji-jsonl.v1',blob:chosen.slice()});return;
   }
   source={read:()=>chosen.arrayBuffer()};return parse();
  };
  retry.onclick=()=>parse(serial.hidden?source?.serial:serial.value);
  cancel.onclick=()=>{if(current()){retire();note.textContent=hint;mount();file.focus?.();}};
  closeReader=dispose;
  lab.body.replaceChildren(bar);lab.open();
  if(saved)void parse(saved.serial);else{mount();file.focus?.();}
 }
 function release(){
  if(lab.element.open)return;
  closeReader?.();
  lab.body.replaceChildren();
  if(held){held=false;inv.resumeDiscovery('offline-lab');availability()}
 }
 lab.element.addEventListener('close',()=>{
  release();
  // The opener was disabled during the session, so native focus restoration can miss it.
  if(!lab.element.open&&!$('page-records').hidden&&!open.disabled&&document.body&&
     (document.activeElement===document.body||lab.element.contains(document.activeElement))){
   const target=previousFocus?.isConnected&&!previousFocus.disabled?previousFocus:open;
   target.focus({preventScroll:true});
  }
  previousFocus=null;
 });
 async function openLab(saved){
  if($('page-records').hidden||!idle()||lab.element.open||held)return;
  previousFocus=records.contains?.(document.activeElement)?document.activeElement:open;
  const controller=state.csrf,networkId=state.official_viz?.network_revision,before=reads,at=view;
  inv.pauseDiscovery('offline-lab');held=true;open.disabled=true;
  try{
   await inv.refresh();
   if(at!==view||!idle()||state.csrf!==controller||state.official_viz?.network_revision!==networkId||
      $('page-records').hidden){release();return;}
   if(before===reads||inv.snapshot()?.workspace_errors?.length){
    release();reason.hidden=false;reason.textContent=t('暂时无法核对设备任务，请重新尝试。','Cannot verify active tasks. Try again.');return;
   }

   recordingSheet(saved);
  }catch{release();reason.hidden=false;reason.textContent=t('回放窗口未能打开，请重新尝试。','Unable to open. Try again.')}
 }
 open.onclick=()=>openLab();
 window.WujiOfflineLab=Object.freeze({available:()=>idle()&&!held,open:openLab});
 function cancel(){
  epoch++;job?.abort();job=null;again.disabled=false;summary.replaceChildren();
  stamp.textContent=t('状态已变化，请重新诊断。','State changed. Refresh to check again.');
 }
 function canLocate(row){
  return row?.selectable===true&&state?.connection_switch?.busy===false&&!window.WujiDeviceUse?.snapshot()?.pending&&inv.canLocate(row.serial);
 }
 function line(name,value){
  const row=el(summary,'div');el(row,'strong',null,name);el(row,'span',null,value);return row;
 }
 const read=async(path,signal)=>{
  const r=await fetch('/api/'+path,{cache:'no-store',signal});
  if(!r.ok)throw Error();return r.json();
 };
 async function hostCheck(own,token,version,signal){
  try{
   const r=await fetch('/api/action',{method:'POST',headers:{'Content-Type':'application/json','X-Console-Token':token},
    body:JSON.stringify({name:'official_system_check'}),signal});
   if(!r.ok)return;
   const result=(await r.json()).host_check;
   if(!result||result.version!==version||signal.aborted||own!==epoch||state?.csrf!==token||!health.element.open)return;
   const labels={pass:t('通过','Pass'),warn:t('有警告','Warning'),skip:t('跳过','Skipped'),fail:t('失败','Failed')};
   const host=result.platform==='macos'?t('Mac 主机检查','Mac host check'):t('Windows 主机检查','Windows host check');
   if(Object.hasOwn(labels,result.verdict))line(host,labels[result.verdict]+' · wuji system check');
  }catch{/* The existing inventory and connection checks are independent of the host CLI. */}
 }
 async function diagnose(){
  if(job||!health.element.open)return;
  cancel();if(!state?.csrf)return;
  const own=epoch,token=state.csrf;job=new AbortController();
  const signal=AbortSignal.any([job.signal,AbortSignal.timeout(16000)]);
  again.disabled=true;stamp.textContent=t('正在核对…','Checking…');
  const [info,fw,cli,sdk,net]=await Promise.all([
   ...['device-inventory','device-maintenance','official-cli','sdk-maintenance'].map(k=>read(k,signal).catch(()=>null)),
   Promise.resolve().then(()=>window.WujiNetwork?.diagnose?.()).catch(()=>null)
  ]);
  if(own!==epoch||state?.csrf!==token||!health.element.open)return;
  const now=Date.now(),view=WujiHealth.read(info,fw,now),unknown=t('未核对','Unverified');
  stamp.textContent=t('检查时间 ','Checked ')+new Date(now).toLocaleTimeString();
  const netLabels={subnet_ready:t('设备子网已就绪','Subnet ready'),usb_device:t('USB 设备','USB device'),
   subnet_mismatch:t('网卡与设备子网不同','Subnet mismatch'),route_conflict:t('路由冲突','Route conflict'),
   route_required:t('需要选择网卡','Select an adapter')};
  line(t('设备网络','Network'),netLabels[net?.code]||net?.code||unknown);
  const checked=WujiHealth.components(cli,sdk);
  line(t('控制组件','Components'),'CLI '+(checked.cli||unknown)+' · SDK '+(checked.sdk||unknown));
  const notices={
   archived:t('Hand 2.1 使用独立的归档版本。','Hand 2.1 uses archived releases.'),
   components_unknown:t('在设置的更新页核对 CLI 与 SDK。','Check CLI and SDK in Settings → Updates.'),
   components_old:t('部分新功能需要 CLI 和 SDK 2026.12.21 或更新版本。','Some features require CLI and SDK 2026.12.21 or later.'),
   firmware_unknown:t('须按序列号检查固件才能比较版本。','Check firmware by serial number to compare versions.'),
   hand_older:t('上次固件低于 3.3.0，部分新功能受限。','Last firmware below 3.3.0. Some features are limited.'),
   glove_older:t('上次固件低于 1.2.0，无法确认温度告警支持。','Last firmware below 1.2.0. Temperature alerts unconfirmed.'),
   baseline:t('版本记录达到 12.21 功能基线，动作还需核对控制模式。','Versions meet the Dec 21 baseline. Check the control mode before motion.')
  };
  line(t('设备目录','Inventory'),!info?unknown:view.issue||(view.scanning?t('正在查找','Scanning'):
   t('近期发现 ','Recently found ')+view.rows.filter(r=>r.fresh).length+' / '+view.rows.length));
  for(const row of view.rows){
   const text=row.conflict?t('身份或地址冲突，请检查网卡及序列号。','Identity or address conflict. Check network and serial.'):
    !row.fresh?t('已失效，请重新查找。','Stale. Find again.'):
    view.scanning&&!info.discovery_interruptible?t('正在查找，请稍候再诊断。','Scanning. Refresh when complete.'):
    canLocate(row)?t('可选择','Selectable'):t('检查设备占用及任务状态','Review owner and task status');
   const version=row.version?t('上次固件 ','Last firmware ')+row.version+' · '+new Date(row.when).toLocaleString():t('固件未核对','Firmware unverified');
   const notice=notices[WujiHealth.compatibility(row,cli,sdk)];
   const node=line(row.serial,[text,version,notice].filter(Boolean).join(' · '));
   if(canLocate(row)){
    const pick=el(node,'button',null,t('定位设备','Locate'));
    pick.onclick=()=>{
     if(own!==epoch||!health.element.open)return;
     const current=inv.snapshot(),found=WujiHealth.read(current,null,Date.now()).rows.find(d=>d.serial===row.serial);
     if(!canLocate(found)||['kind','generation','side','revision'].some(key=>found[key]!==row[key])||!inv.select(row.serial)){
      pick.disabled=true;
      stamp.textContent=t('设备状态已变化，查找结束后请重新诊断。','Device status changed. Refresh after scanning.');
      return;
     }
     health.close();
     requestAnimationFrame(()=>{
      if(health.element.open||$('page-home').hidden)return;
      const radio=$('di-devices')?.querySelector('input:checked');
      if(radio?.value===row.serial){
       radio.focus({preventScroll:true});radio.closest('.di-device').scrollIntoView({block:'nearest'});
      }
     });
    };
   }
  }
  if(view.rows.some(r=>r.fresh&&r.kind==='hand'&&r.revision==='2.3'))
   line(t('Hand 2.3 提示','Hand 2.3 note'),t('请核对机身型号与当前模式。MIT_V2 使用独立的力矩参数，旧版 MIT 使用电流参数。','Verify the model and mode. MIT_V2 uses independent torque settings. Legacy MIT uses current settings.'));
  line(t('固件检查','Firmware'),cli?.update?.update_method==='bundled_macos'
   ?t('Mac 版固件升级请使用官方 CLI。','Use the official CLI for firmware updates on Mac.')
   :t('在设备页选中序列号后，可在固件更新中检查最新版本。','Choose the serial in Devices, then check for firmware updates.'));
  if(['managed_native','bundled_macos'].includes(cli?.update?.update_method)&&!cli.busy&&cli.current?.version){
   await hostCheck(own,token,cli.current.version,signal);
  }
  if(own===epoch){job=null;again.disabled=false;}
 }
 check.onclick=()=>{if(!health.element.open){cancel();health.open()}network.hidden=!window.WujiNetwork?.available?.();diagnose()};
 again.onclick=diagnose;
 health.element.addEventListener('close',()=>{if(!health.element.open)cancel()});
 network.onclick=()=>{health.close();window.WujiNetwork?.inspect().catch(()=>{})};
 doctor.onclick=()=>{health.close();location.hash='#doctor';window.WujiWorkspace.showPage()};
 find.onclick=()=>{health.close();inv.findMore()};
 window.addEventListener('console-state',e=>{
  const next=e.detail;
  if(next?.csrf!==state?.csrf||next?.official_viz?.network_revision!==state?.official_viz?.network_revision){
   view++;cancel();if(lab.element.open)lab.close();
  }
  state=next;availability();checkOccupancy();
 });
 window.addEventListener('console-offline',()=>{view++;state=null;cancel();availability()});
 window.addEventListener('device-inventory-update',()=>{reads++;availability()});
 for(const name of ['connection-switch-update','device-use-update'])window.addEventListener(name,availability);
 window.addEventListener('wuji-language',()=>{labels();if(health.element.open){cancel();diagnose()}});
 window.addEventListener('workspace-page',e=>{view++;if(e.detail==='records'){availability();checkOccupancy()}if(e.detail!=='records'&&lab.element.open)lab.close();if(e.detail!=='home'&&health.element.open)health.close()});
 labels();
})();
