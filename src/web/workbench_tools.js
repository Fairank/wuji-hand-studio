// Main-window tools. Virtual inputs never enter discovery, selection or control.
(() => {
 'use strict';
 const $=id=>document.getElementById(id),inv=window.WujiDeviceInventory,Sheet=window.HandWorkbenchSheet;
 if(window.parent!==window||!Sheet||!inv||!$('settings-devices')||!$('home-device-history')||$('offline-tools'))return;
 const t=(zh,en)=>window.WujiLocale?.lang==='en'?en:zh;
 function el(parent,tag,id,value){
  const node=document.createElement(tag);if(id)node.id=id;if(value)node.textContent=value;
  if(tag==='button')node.type='button';parent.append(node);return node;
 }
 const area=el($('settings-devices'),'section','offline-tools');area.className='wb-card';
 const title=el(area,'h3'),copy=el(area,'p'),buttons=el(area,'div');
 buttons.className='lab-actions';
 const open=el(buttons,'button','offline-open'),live=el(buttons,'button','physics-open'),reason=el(area,'p');
 const dock=el($('home-device-history'),'div','wt-entry');
 const check=el(dock,'button','health-open');
 const health=Sheet.create({id:'health-sheet',title:'Diagnostics'});
 const lab=Sheet.create({id:'offline-sheet',title:'Offline'});
 const physics=Sheet.create({id:'physics-sheet',title:'MuJoCo'});
 let stream=null;
 const bar=el(health.body,'div','health-bar'),again=el(bar,'button','health-refresh'),stamp=el(bar,'span');
 stamp.setAttribute('role','status');
 const summary=el(health.body,'div','health-summary'),actions=el(health.body,'div','health-actions');
 const network=el(actions,'button'),doctor=el(actions,'button'),find=el(actions,'button');
 let state=null,epoch=0,job=null,held=false,reads=0,view=0;
 function idle(){
  const v=state?.official_viz,g=state?.glove,c=state?.calibration,sw=state?.connection_switch;
  if(window.WujiConnectionSwitch?.busy()||window.WujiDeviceUse?.snapshot()?.pending||
    !sw||sw.busy!==false||sw.current_owner||sw.cleanup_error||sw.owner_error||
    state.unconfirmed_devices?.length||state.official_studio?.active||state.official_studio?.reserved||state.official_studio?.busy||
    c?.running||c?.run?.cleanup_required||v?.session_id||['starting','running','stopping'].includes(v?.phase))return false;
  return !!state?.csrf&&state.connection==='disconnected'&&!g?.busy&&!['connecting','receiving'].includes(g?.connection)&&
   !v?.active&&!v?.reserved&&!v?.cleanup_required&&!c?.run?.running&&!c?.cleanup_required&&
   !inv.snapshot()?.devices?.some(d=>d.in_use);
 }
 function availability(){
  if(!lab.element.open&&!physics.element.open&&$('page-settings')?.hidden)return;
  const allowed=idle();live.disabled=open.disabled=!allowed||held;
  reason.hidden=allowed;
  reason.textContent=allowed?'':t('服务就绪且实物会话结束后可用。','Available when the service is ready and physical sessions have ended.');
  if(!allowed){lab.close();physics.close()}
 }
 function labels(){
  title.textContent=t('离线实验室','Offline lab');
  copy.textContent=t('模拟连接与恢复、回放 20 轴动作、对比反馈记录，或在 MuJoCo 中测试按键动作。','Simulate connections, replay 20 axes, compare logs or test a key press in MuJoCo.');
  open.textContent=t('连接与轨迹回放','Connection and replay');
  live.textContent=t('实时仿真','Live simulation');
  check.textContent=t('一键诊断','Quick check');again.textContent=t('重新诊断','Refresh');
  network.textContent=t('检查网卡','Network');doctor.textContent=t('官方诊断','Official diagnostics');find.textContent=t('继续查找','Find more');
  const closeLabel=t('关闭','Close');
  health.setLabels({title:t('连接诊断','Connection diagnostics'),description:t('只读检查当前连接条件和上次固件记录。','Read-only checks of connectivity and last firmware records.'),closeLabel});
  physics.setLabels({title:t('MuJoCo · 实时仿真','MuJoCo · Live simulation'),description:t('Hand 2 beta2 · 用食指按压弹簧键，仅在本机仿真。','Hand 2 beta2 · Simulate an index finger pressing a spring key locally.'),closeLabel});
  lab.setLabels({title:title.textContent,description:t('仅模拟，不连接或控制实物。关闭后清空本次数据。','Simulation only. No device control. Closing clears this session.'),closeLabel});
  availability();
 }
 function release(){
  if(lab.element.open||physics.element.open)return;
  stream?.destroy();stream=null;
  physics.body.replaceChildren();
  lab.body.replaceChildren();
  if(held){held=false;inv.resumeDiscovery('offline-lab');availability()}
 }
 lab.element.addEventListener('close',release);
 physics.element.addEventListener('close',release);
 live.onclick=()=>enter(true);
 open.onclick=()=>enter(false);
 async function enter(simulate){
  if(!idle()||lab.element.open||physics.element.open||held)return;
  const controller=state.csrf,networkId=state.official_viz?.network_revision,before=reads,at=view;
  inv.pauseDiscovery('offline-lab');held=true;live.disabled=open.disabled=true;
  try{
   await inv.refresh();
   if(at!==view||!idle()||state.csrf!==controller||state.official_viz?.network_revision!==networkId||
      $('page-settings')?.hidden){release();return;}
   if(before===reads||inv.snapshot()?.workspace_errors?.length){
    release();reason.hidden=false;reason.textContent=t('暂时无法核对设备任务，请重新尝试。','Cannot verify active tasks. Try again.');return;
   }

   if(simulate){
    physics.open();
    stream=window.WujiPhysicsBridge.start(physics.body,controller);
    return;
   }
   const frame=document.createElement('iframe');
   frame.title=title.textContent;frame.setAttribute('sandbox','allow-scripts allow-downloads');
   frame.src='/offline_lab.html?lang='+t('zh','en')+'&theme='+(document.documentElement.dataset.theme==='dark'?'dark':'light');
   lab.body.replaceChildren(frame);lab.open();
  }catch{physics.close();release();reason.hidden=false;reason.textContent=t('实验室未能打开，请重新尝试。','Unable to open. Try again.')}
 }
 function cancel(){
  epoch++;job?.abort();job=null;again.disabled=false;summary.replaceChildren();
  stamp.textContent=t('状态已变化，请重新诊断。','State changed. Refresh to check again.');
 }
 function line(name,value){
  const row=el(summary,'div');el(row,'strong',null,name);el(row,'span',null,value);return row;
 }
 const read=async(path,signal)=>{
  const r=await fetch('/api/'+path,{cache:'no-store',signal});
  if(!r.ok)throw Error();return r.json();
 };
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
  job=null;again.disabled=false;
  const now=Date.now(),view=WujiHealth.read(info,fw,now),unknown=t('未核对','Unverified');
  stamp.textContent=t('检查时间 ','Checked ')+new Date(now).toLocaleTimeString();
  const netLabels={subnet_ready:t('设备子网已就绪','Subnet ready'),usb_device:t('USB 设备','USB device'),
   subnet_mismatch:t('网卡与设备子网不同','Subnet mismatch'),route_conflict:t('路由冲突','Route conflict'),
   route_required:t('需要选择网卡','Select an adapter')};
  line(t('设备网络','Network'),netLabels[net?.code]||net?.code||unknown);
  line(t('控制组件','Components'),'CLI '+(cli?.current?.version||unknown)+' · SDK '+(sdk?.proof?.version||unknown));
  line(t('设备目录','Inventory'),!info?unknown:view.issue||(view.scanning?t('正在查找','Scanning'):
   t('近期发现 ','Recently found ')+view.rows.filter(r=>r.fresh).length+' / '+view.rows.length));
  for(const row of view.rows){
   const text=row.conflict?t('身份或地址冲突，请检查网卡及序列号。','Identity or address conflict. Check network and serial.'):
    !row.fresh?t('已失效，请重新查找。','Stale. Find again.'):
    row.selectable?t('可选择','Selectable'):t('检查设备占用及任务状态','Review owner and task status');
   const version=row.version?t('上次固件 ','Last firmware ')+row.version+' · '+new Date(row.when).toLocaleString():t('固件未核对','Firmware unverified');
   const node=line(row.serial,text+' · '+version);
   if(row.selectable){
    const pick=el(node,'button',null,t('定位设备','Locate'));
    pick.onclick=()=>{
     if(own!==epoch||!health.element.open)return;
     const current=inv.snapshot(),found=WujiHealth.read(current,null,Date.now()).rows.find(d=>d.serial===row.serial);
     if(!found?.selectable||['kind','generation','side','revision'].some(key=>found[key]!==row[key])||!inv.select(row.serial)){cancel();return}
     health.close();$('device-inventory')?.scrollIntoView({block:'nearest'});
    };
   }
  }
  if(view.rows.some(r=>r.revision==='1.3'||r.revision==='2.3'))line(t('新型号要求','Compatibility'),t('SDK 和 CLI 至少 2026.12.7。请核对机身型号。','Requires SDK and CLI 2026.12.7+. Verify hardware.'));
  line(t('固件检查','Firmware'),t('在设备页选中序列号后，可在固件更新中检查最新版本。','Choose the serial in Devices, then check for firmware updates.'));
 }
 check.onclick=()=>{if(!health.element.open)health.open();network.hidden=!window.WujiNetwork?.available?.();diagnose()};
 again.onclick=diagnose;
 health.element.addEventListener('close',()=>{if(!health.element.open)cancel()});
 network.onclick=()=>{health.close();window.WujiNetwork?.inspect().catch(()=>{})};
 doctor.onclick=()=>{health.close();location.hash='#doctor';window.WujiWorkspace.showPage()};
 find.onclick=()=>{health.close();inv.findMore()};
 window.addEventListener('console-state',e=>{
  const next=e.detail;
  if(next?.csrf!==state?.csrf||next?.official_viz?.network_revision!==state?.official_viz?.network_revision){cancel();physics.close();lab.close()}
  state=next;availability();
 });
 window.addEventListener('console-offline',()=>{state=null;cancel();availability()});
 window.addEventListener('device-inventory-update',()=>{reads++;availability()});
 for(const name of ['connection-switch-update','device-use-update'])window.addEventListener(name,availability);
 window.addEventListener('wuji-language',()=>{labels();if(health.element.open){cancel();diagnose()}});
 window.addEventListener('workspace-page',e=>{view++;if(e.detail==='settings'){if(inv.snapshot()?.devices?.some(d=>d.in_use))void inv.refresh();availability()}if(e.detail!=='settings'){lab.close();physics.close()}if(e.detail!=='home'&&health.element.open)health.close()});
 labels();
})();
