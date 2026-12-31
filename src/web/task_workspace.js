/* Device-task views. Layout never connects, stops, reloads or reparents a session. */
(()=>{
 'use strict';
 if(new URLSearchParams(location.search).get('embedded')==='1')return;
 const ws=window.WujiWorkspace;if(!ws||document.getElementById('task-workbench'))return;
 const t=(zh,en)=>window.WujiLocale?.lang==='en'?en:zh;
 const el=(tag,cls,text)=>{const node=document.createElement(tag);if(cls)node.className=cls;if(text)node.textContent=text;return node;};
 const button=(cls,text)=>{const node=el('button',cls,text);node.type='button';return node;};
 const text=(node,value)=>{if(node.textContent!==value)node.textContent=value;};
 const object=v=>v&&typeof v==='object'&&!Array.isArray(v);
 const idOK=id=>typeof id==='string'&&/^[A-Za-z0-9_-]{1,80}$/.test(id);
 let windowKey=new URLSearchParams(location.search).get('task_window'),lastSnapshot=null,intentRevision=0;
 const detached=new Set(),opening=new Set(),popups=new Map(),popupOwners=new Map(),rebindWaiters=new Map(),switching=new Set();let registryTasks=[];
 if(windowKey&&!idOK(windowKey))return;
 if(windowKey)document.documentElement.dataset.taskWindow='true';
 const entries=new Map(),pending=new Map(),taskErrors=new Map(),aliases=new Map(),aliasEndpoints=new Map();let tasks=[],candidates=[],revision=-1,selected='',secondary='',layout='single',serviceFresh=false,lastError='',reading=false,again=false,destroyed=false,requestVersion=0,actionVersion=0,geometryPending=false;
 let closed=new Set(),order=[];
 try{const saved=JSON.parse(localStorage.getItem('wuji-task-layout-v1')||'{}');layout=saved.layout==='split'?'split':'single';closed=new Set(Array.isArray(saved.closed)?saved.closed.filter(idOK):[]);order=Array.isArray(saved.order)?saved.order.filter(idOK):[];}catch{}
 const page=el('section','workspace-page');page.id='page-tasks';page.hidden=true;const placeholder=el('div','tw-placeholder');page.append(placeholder);document.querySelector('.page-area').append(page);ws.views.tasks=placeholder;
 const nav=el('a','tw-nav');nav.href='#tasks';nav.dataset.page='tasks';nav.hidden=true;const navIcon=el('span','tw-nav-icon','▤'),navLabel=el('span');nav.append(navIcon,navLabel);const directory=document.querySelector('.directory');directory.insertBefore(nav,directory.querySelector('.nav-advanced')||null);
 const root=el('section','tw-workbench');root.id='task-workbench';root.hidden=true;root.setAttribute('aria-label',t('设备任务','Device tasks'));
 const tabbar=el('div','tw-tabbar'),tabs=el('div','tw-tabs');tabs.id='task-tabs';tabs.setAttribute('role','tablist');tabs.setAttribute('aria-label',t('设备任务','Device tasks'));
 const indicator=el('span','tw-tab-indicator');indicator.setAttribute('aria-hidden','true');tabs.append(indicator);let indicatorKey='',indicatorMotion=null,indicatorPending=false;
 const add=button('tw-add'),list=button('tw-list-button');add.id='tw-add-task';list.id='tw-session-list';tabbar.append(tabs,add,list);
 const heading=el('header','tw-heading'),headingCopy=el('div'),title=el('h2');headingCopy.append(title);
 const ensemble=windowKey?null:button('',t('组合演示','Group demo'));
 if(ensemble){ensemble.id='tw-ensemble';headingCopy.append(ensemble);}
 const choices=el('div','tw-layout-choice rt-segments');choices.setAttribute('role','group');const single=button('',t('单区','Single')),split=button('',t('双区','Split'));single.id='tw-layout-single';split.id='tw-layout-split';choices.append(single,split);heading.append(headingCopy,choices);
 const message=el('p','tw-message');message.id='tw-message';message.setAttribute('role','status');
 const board=el('div','tw-board');board.id='task-pane-layer';const empty=el('div','tw-empty');const emptyTitle=el('strong'),emptyNote=el('p'),restore=button('tw-primary');restore.id='tw-restore';empty.append(emptyTitle,emptyNote,restore);board.append(empty);
 root.append(tabbar,heading,message,board);document.body.append(root);document.body.classList.add('tw-task-shell');
 const makeSheet=(id,titleText)=>window.HandWorkbenchSheet?.create({id,title:titleText,triggerLabel:titleText})||null;
 const taskList=makeSheet('tw-task-list',t('任务列表','Task list')),pairSheet=makeSheet('tw-pair-sheet',t('选择配对灵巧手','Choose a hand to pair'));
 let pairDraft=null,listRows=el('div','tw-session-rows');const listEntries=new Map();if(taskList)taskList.body.append(listRows);
 const pairSource=el('p','tw-pair-source'),pairChoices=el('div','tw-pair-choices'),pairReason=el('p','tw-pair-reason'),pairActions=el('div','tw-pair-actions'),pairCancel=button(''),pairSubmit=button('tw-primary');pairCancel.id='tw-pair-cancel';pairSubmit.id='tw-pair-submit';pairReason.setAttribute('role','status');pairActions.append(pairCancel,pairSubmit);if(pairSheet)pairSheet.body.append(pairSource,pairChoices,pairReason,pairActions);
 const active=t=>{const o=t?.observed||{},s=typeof t?.status==='string'?t.status:'';return o.hardware_active===true||o.following===true||o.program?.active===true||o.group?.active===true||o.glove?.hardware?.active===true||['active','following','playing','running'].includes(s);};
 const uncertain=t=>{const o=t?.observed||{};return o.stale===true||o.cleanup_required===true||o.hardware_active===null||['unknown','unconfirmed','unavailable','cleanup_required','conflict'].includes(t?.status);};
 const cap=(task,name)=>serviceFresh&&task?.capabilities?.['can_'+name]===true;
 const canContinue=task=>cap(task,'continue_teleoperation')&&!active(task)&&task?.observed?.cleanup_required!==true&&(!uncertain(task)||task.status==='calibrated'&&task.observed.continuation_verified===true);
 const reason=task=>typeof task?.capabilities?.blocked_reason==='string'?task.capabilities.blocked_reason:typeof task?.observed?.error==='string'?task.observed.error:'';
 function issue(value){
  if(!value)return '';
  const localized=window.WujiLocale?.notice?.(value)??value;
  return /^(?:HTTP\s+\d|\[Errno |Failed to fetch|[A-Za-z]+Error:)/i.test(localized)?t('操作结果待核对，请查看任务状态。','Review the task state to confirm the outcome.'):localized;
 }
 function status(task){const s=typeof task?.status==='string'?task.status:'';const labels={connected:['已接入','Connected'],receiving:['手套预览','Glove preview'],preview:['手套预览','Glove preview'],pairing:['正在配对','Pairing'],viewing:['官方画面','Official view'],calibrating:['标定中','Calibrating'],calibrated:['标定已保存','Calibration saved'],conflict:['归属待核对','Owner conflict'],offline:['控制端离线','Controller offline'],ready:['已接入','Connected'],prepared:['已准备','Prepared'],idle:['空闲','Idle'],active:['运行中','Running'],following:['跟随中','Following'],playing:['演示中','Playing'],running:['运行中','Running'],paused:['已暂停','Paused'],stopped:['已停止','Stopped'],disconnected:['已断开','Disconnected'],connecting:['正在接入','Connecting'],error:['需要处理','Needs attention'],unknown:['状态待核对','Status unverified'],unconfirmed:['停止待确认','Stop unconfirmed'],cleanup_required:['退出待核对','Cleanup unverified']};return serviceFresh&&labels[s]?t(...labels[s]):t('状态待核对','Status unverified');}
 const find=id=>tasks.find(task=>task.task_id===id);
 const deviceLabel=value=>typeof value==='string'?value:object(value)?[value.label||value.model||value.kind,value.side==='left'?t('左','Left'):value.side==='right'?t('右','Right'):'',value.serial||value.sn].filter(Boolean).join(' · '):'';
 function identities(task){const hands=Array.isArray(task?.devices?.hands)?task.devices.hands.map(deviceLabel).filter(Boolean).join(' + '):'';return [deviceLabel(task?.devices?.glove),deviceLabel(task?.devices?.hand),hands].filter(Boolean).join(' ↔ ');}
 function save(){if(windowKey)return;try{localStorage.setItem('wuji-task-layout-v1',JSON.stringify({layout,closed:[...closed],order}));}catch{}}
 function taskLabel(row){const localized=window.WujiLocale?.lang==='en'?row.label_en:row.label_zh;return typeof localized==='string'&&localized.trim()?localized:typeof row.label==='string'&&row.label.trim()?row.label:row.kind==='ensemble'?t('组合演示','Hand ensemble'):t('设备任务','Device task');}
 // Disambiguate same-side hands without changing the task ID or the pairing payload.
 const titles=new Map(),taskTitle=task=>titles.get(task.task_id)||task.label;
 function updateTitles(){
  const groups=new Map();titles.clear();
  for(const task of windowKey?registryTasks:tasks){
   if(aliases.has(task.task_id)||task.status==='disconnected')continue;
   const device=task.devices.hand||task.devices.glove,sn=typeof device==='string'?device:device?.serial||device?.sn;
   if(typeof sn!=='string'||!sn)continue;
   const label=taskLabel(task);
   if(!groups.has(label))groups.set(label,[]);
   groups.get(label).push({id:task.task_id,sn});
  }
  for(const [label,group]of groups)if(group.length>1)for(const {id,sn}of group){
   const suffix=sn.slice(-4),duplicate=group.some(row=>row.id!==id&&row.sn.slice(-4)===suffix);
   titles.set(id,label+' · '+(duplicate?sn:suffix));
  }
 }
 function normalize(row){if(!object(row)||!idOK(row.task_id)||!Number.isSafeInteger(row.revision)||row.revision<1||typeof row.endpoint_id!=='string'||!['hand','glove','glove_pair','pair','ensemble'].includes(row.kind))return null;return {...row,label:taskLabel(row),observed:object(row.observed)?row.observed:{},capabilities:object(row.capabilities)?row.capabilities:{},devices:object(row.devices)?row.devices:{},view:object(row.view)?row.view:{}};}
 function ordered(){const positions=new Map(order.map((id,index)=>[id,index]));return [...tasks].sort((a,b)=>(positions.get(a.task_id)??1e5)-(positions.get(b.task_id)??1e5));}
 // The registry also advertises an idle ensemble for every eligible workspace.
 // It stays in the task list, but only an explicit choice may occupy a pane.
 const openedGroups=new Set();
 const autoPane=task=>task.kind!=='ensemble'&&!closed.has(task.task_id);
 const tabOpen=task=>!closed.has(task.task_id)&&(task.kind!=='ensemble'||!!windowKey||
  openedGroups.has(task.task_id)||detached.has(task.task_id)||active(task)||task.observed.paused===true||
  task.status==='paused'||task.capabilities.can_pause===true||task.capabilities.can_resume===true||task.capabilities.can_stop===true);
 function openTab(task){closed.delete(task.task_id);if(task.kind==='ensemble')openedGroups.add(task.task_id);}
 function showEnsemble(){
  if(windowKey)return;
  const groups=tasks.filter(task=>task.kind==='ensemble'),id=groups[0]?.intent?.group_id;
  if(serviceFresh&&groups.length===1&&idOK(id)&&window.WujiEnsemble?.selected?.()!==id)window.WujiEnsemble?.select?.(id);
  location.hash='#devices';ws.showPage();
 }
 if(ensemble)ensemble.onclick=showEnsemble;
 function isTasksPage(){return document.body.dataset.page==='tasks';}
 function openTasks(){if(!tasks.length)return;location.hash='#tasks';ws.showPage();sync();}
 function focusTab(id){entries.get(id)?.tab.focus({preventScroll:true});entries.get(id)?.tab.scrollIntoView({block:'nearest',inline:'nearest'});}
 function select(id,{show=true,focus=false}={}){id=aliases.get(id)||id;const task=find(id);if(!task)return false;intentRevision++;openTab(task);if(id===secondary)secondary=selected;selected=id;if(selected===secondary)secondary='';if(show)openTasks();else sync();save();if(focus)focusTab(id);return true;}
 function setLayout(value){layout=value==='split'?'split':'single';if(layout==='split'&&(!secondary||secondary===selected||closed.has(secondary))){secondary=ordered().find(task=>task.task_id!==selected&&autoPane(task))?.task_id||'';}save();sync();}
 function closeView(id){const row=entries.get(id);if(!row)return;intentRevision++;row.floating?.dock();closed.add(id);openedGroups.delete(id);if(selected===id)selected=ordered().find(autoPane)?.task_id||'';if(secondary===id)secondary='';save();sync();if(selected)focusTab(selected);else list.focus();}
 function reopen(id){return select(id,{show:true,focus:true});}
 function setZone(id,zone){const row=find(id);if(!row)return;openTab(row);entries.get(id)?.floating?.dock();if(zone==='secondary'){layout='split';if(selected===id)selected=secondary&&secondary!==id?secondary:ordered().find(task=>task.task_id!==id&&autoPane(task))?.task_id||'';secondary=id;}else{if(secondary===id)secondary=selected&&selected!==id?selected:'';selected=id;}save();openTasks();}
 function floatView(id){const entry=entries.get(id);if(!entry||closed.has(id))return;openTab(entry.task);entry.floating?.float();sync();}
 async function returnView(id){
  const key=windowKey||id;
  try{if(typeof window.pywebview?.api?.close_task_window==='function'){const result=await window.pywebview.api.close_task_window(key);if(result?.ok!==true)throw Error(t('窗口未能关闭，请重试。','Could not close this view. Try again.'));}
   else if(windowKey){window.opener?.postMessage({type:'wuji-task-window-closed',task_id:windowKey},location.origin);window.close();return;}
   else popups.get(id)?.close();
   detached.delete(id);popups.delete(id);popupOwners.delete(id);sync();
  }catch(error){taskErrors.set(id,error.message);sync();}
 }
 async function popout(id){
  if(windowKey)return returnView(id);
  const task=find(id);if(!task||opening.has(id)||!serviceFresh)return;opening.add(id);taskErrors.delete(id);
  try{if(typeof window.pywebview?.api?.open_task_window==='function'){const result=await window.pywebview.api.open_task_window(id);if(result?.ok!==true||result.task_id!==id)throw Error(t('窗口未能打开，请重试。','Could not open this view. Try again.'));}
   else{let popup=popups.get(id);if(!popup||popup.closed){const url=new URL('/',location.origin);url.searchParams.set('task_window',id);url.hash='tasks';popup=window.open(url.href,'wuji-task-'+id,'popup=yes,width=1060,height=780,resizable=yes,scrollbars=yes');if(!popup)throw Error(t('请允许弹出窗口后重试。','Allow pop-up windows and try again.'));popups.set(id,popup);popupOwners.set(id,{endpoint:task.endpoint_id,origin:task.view.origin});}popup.focus();}
   detached.add(id);entries.get(id)?.floating?.dock();
  }catch(error){taskErrors.set(id,error.message);}finally{opening.delete(id);sync();}
 }
 function dispose(id){const entry=entries.get(id);if(!entry)return;entry.floating?.destroy();window.HandSessions?.taskFrames?.dispose(id);entry.wrap.remove();entry.pane.remove();entries.delete(id);openedGroups.delete(id);closed.delete(id);taskErrors.delete(id);order=order.filter(value=>value!==id);}
 function beginSwitch(id){switching.add(id);return{intentRevision,selected,closed:closed.has(id)};}
 async function finishSwitch(source,target,receipt,token){
  if(!token||token.closed||token.selected!==source||token.intentRevision!==intentRevision||!windowKey&&location.hash!=='#tasks')return false;
  if(windowKey){
   if(windowKey!==source)return false;
   if(typeof window.pywebview?.api?.rebind_task_window==='function'){const result=await window.pywebview.api.rebind_task_window(source,target.task_id,receipt);if(result?.ok!==true||result.task_id!==target.task_id)throw Error(t('任务窗口交接未完成。','Task window handover did not complete.'));}
   else if(window.pywebview?.api)throw Error(t('请从主工作台继续此任务。','Continue this task from the main workbench.'));
   else if(window.opener)await new Promise((resolve,reject)=>{const timer=setTimeout(()=>{rebindWaiters.delete(receipt.request_id);reject(Error(t('任务窗口交接尚未确认。','Task window handover is unconfirmed.')));},6500);rebindWaiters.set(receipt.request_id,{source,target:target.task_id,done:ok=>{clearTimeout(timer);ok?resolve():reject(Error(t('任务窗口交接未完成。','Task window handover did not complete.')));}});window.opener.postMessage({type:'wuji-task-window-rebound',task_id:source,target_task_id:target.task_id,receipt},location.origin);});
   windowKey=target.task_id;const url=new URL(location.href);url.searchParams.set('task_window',windowKey);history.replaceState(null,'',url.href);
  }
  switching.delete(source);if(lastSnapshot)render(lastSnapshot);reopen(target.task_id);return true;
 }
 function endSwitch(id){switching.delete(id);if(lastSnapshot)render(lastSnapshot);}
 async function action(id,name,extra={}){const task=find(id);if(!task||pending.has(id)||!serviceFresh)return;
  const permitted={pause:'pause',resume:'resume',stop:'stop',disconnect:'disconnect',pair:'pair',unpair:'unpair',continue_teleoperation:'continue_teleoperation'};
  if(!permitted[name]||!cap(task,permitted[name])||['pair','unpair'].includes(name)&&(active(task)||uncertain(task))||name==='continue_teleoperation'&&!canContinue(task))return;
  const expected=task.revision,version=++actionVersion;
  const dialog=['pair','unpair'].includes(name)&&pairDraft?.taskId===id&&pairDraft.revision===expected?pairDraft:null;
  pending.set(id,name);taskErrors.delete(id);sync();
  try{const sr=await fetch('/api/state',{cache:'no-store',signal:AbortSignal.timeout(5000)});if(!sr.ok)throw Error(t('工作台服务暂不可用','Workbench service is unavailable'));const state=await sr.json();if(!state.csrf)throw Error(t('请刷新工作台状态','Refresh workbench status'));
   if(find(id)?.revision!==expected)throw Error(t('任务已变化，请重新核对','Task changed. Review its current state'));
   const body={name:'task_session_action',task_id:id,expected_revision:expected,action:name,...extra};
   const reply=await fetch('/api/action',{method:'POST',headers:{'Content-Type':'application/json','X-Console-Token':state.csrf},body:JSON.stringify(body),signal:AbortSignal.timeout(15000)});const result=await reply.json();if(!reply.ok||result.ok===false)throw Error(result.error||t('操作未完成','Action did not complete'));
   if(dialog&&pairDraft===dialog){pairDraft=null;pairSheet?.close();}
   if(name==='continue_teleoperation'&&!closed.has(id)&&selected===id&&isTasksPage())window.HandSessions?.taskFrames?.route(id,'glove');
  }catch(error){const detail=['AbortError','TimeoutError'].includes(error.name)?t('请求超时，结果尚未确认。请核对任务状态。','The request timed out. Review the task state to confirm the outcome.'):error instanceof TypeError?t('连接中断，结果尚未确认。请核对任务状态。','The connection was interrupted. Review the task state to confirm the outcome.'):error.message;taskErrors.set(id,detail);}
  finally{pending.delete(id);if(version<=actionVersion)await refresh();sync();}
 }
 let dragTab=null,suppressTabClickUntil=0;
 function cancelDrag(){const drag=dragTab;if(!drag)return;dragTab=null;drag.ghost?.remove();delete root.dataset.dragging;delete drag.tab.dataset.dragging;if(drag.active)suppressTabClickUntil=performance.now()+350;try{if(drag.tab.hasPointerCapture(drag.pointer))drag.tab.releasePointerCapture(drag.pointer);}catch{}}
 function installDrag(tab,id){
  tab.addEventListener('click',event=>{if(performance.now()<suppressTabClickUntil){event.preventDefault();event.stopImmediatePropagation();}},true);
  tab.addEventListener('pointerdown',event=>{if(windowKey||event.button!==0||!event.isPrimary||!serviceFresh||opening.has(id))return;cancelDrag();dragTab={tab,id,pointer:event.pointerId,x:event.clientX,y:event.clientY,active:false,ghost:null};tab.setPointerCapture(event.pointerId);});
  tab.addEventListener('pointermove',event=>{const drag=dragTab;if(!drag||drag.pointer!==event.pointerId)return;if(!drag.active&&Math.hypot(event.clientX-drag.x,event.clientY-drag.y)<7)return;
   event.preventDefault();if(!drag.active){drag.active=true;drag.ghost=el('div','tw-drag-ghost',titles.get(id)||find(id)?.label||'');drag.ghost.setAttribute('aria-hidden','true');document.body.append(drag.ghost);root.dataset.dragging='true';tab.dataset.dragging='true';}
   drag.ghost.style.left=Math.max(8,Math.min(innerWidth-230,event.clientX+12))+'px';drag.ghost.style.top=Math.max(8,Math.min(innerHeight-48,event.clientY+12))+'px';
  });
  tab.addEventListener('pointerup',event=>{const drag=dragTab;if(!drag||drag.pointer!==event.pointerId)return;const moved=drag.active;cancelDrag();if(!moved||!find(id))return;event.preventDefault();
   // Captured pointer coordinates distinguish an intentional release beyond
   // the window from Escape, a cancelled drag, or an internal reorder.
   if(event.clientX<-8||event.clientY<-8||event.clientX>innerWidth+8||event.clientY>innerHeight+8){popout(id);return;}
   const target=document.elementFromPoint(event.clientX,event.clientY),other=target?.closest('.tw-tab-item')?.querySelector('.tw-tab')?.id.replace('task-tab-','');
   if(other&&other!==id&&find(other)){order=ordered().map(row=>row.task_id).filter(key=>key!==id);order.splice(order.indexOf(other),0,id);save();sync();return;}
   if(target&&board.contains(target)){const r=board.getBoundingClientRect();setZone(id,event.clientX>r.left+r.width/2?'secondary':'primary');}
  });
  tab.addEventListener('pointercancel',cancelDrag);tab.addEventListener('lostpointercapture',event=>{if(dragTab?.pointer===event.pointerId)cancelDrag();});
 }
 window.addEventListener('keydown',event=>{if(event.key==='Escape'&&dragTab){event.preventDefault();cancelDrag();}},true);
 function entryFor(task){let entry=entries.get(task.task_id);if(entry)return entry;
  const wrap=el('div','tw-tab-item'),tab=button('tw-tab'),dot=el('span','tw-dot'),name=el('span','tw-tab-name'),pause=button('tw-tab-pause stop-motion','■'),close=button('tw-tab-close','×');tab.id='task-tab-'+task.task_id;tab.setAttribute('role','tab');tab.setAttribute('aria-controls','task-pane-'+task.task_id);tab.append(dot,name);wrap.append(tab,pause,close);tabs.append(wrap);
  const pane=el('section','tw-pane');pane.id='task-pane-'+task.task_id;pane.dataset.taskId=task.task_id;pane.setAttribute('role','tabpanel');pane.setAttribute('aria-labelledby',tab.id);pane.tabIndex=-1;
  const head=el('header','tw-pane-head'),copy=el('div','tw-pane-copy'),paneTitle=el('strong'),state=el('span','tw-pane-state'),tools=el('div','tw-pane-tools'),pair=button('tw-pane-pair'),zone=button('tw-pane-zone','▥'),float=button('tw-pane-float','↗'),hide=button('tw-pane-close','×');copy.append(paneTitle,state);tools.append(pair,zone,float,hide);head.append(copy,tools);
  const detail=el('p','tw-pane-identities'),fault=el('p','tw-pane-error'),diagnostics=el('details','tw-pane-diagnostics'),diagnosticLabel=el('summary'),diagnosticText=el('pre'),proceedBar=el('div','tw-proceed'),proceed=button('tw-primary'),content=el('div','tw-pane-content'),windowReturn=button('tw-window-return');
  diagnostics.append(diagnosticLabel,diagnosticText);diagnostics.hidden=true;windowReturn.hidden=true;windowReturn.onclick=()=>returnView(task.task_id);proceedBar.append(proceed);fault.setAttribute('role','status');pane.append(head,detail,fault,diagnostics,proceedBar,windowReturn,content);board.append(pane);
  entry={task,wrap,tab,name,dot,pause,close,pane,paneTitle,state,pair,zone,float,hide,detail,fault,diagnostics,diagnosticLabel,diagnosticText,proceedBar,proceed,content,windowReturn,frame:null,frameError:'',framePage:null,floating:null};entries.set(task.task_id,entry);
  tab.onclick=()=>select(task.task_id);close.onclick=()=>closeView(task.task_id);pause.onclick=()=>action(task.task_id,cap(find(task.task_id),'resume')?'resume':cap(find(task.task_id),'pause')?'pause':'stop');hide.onclick=()=>closeView(task.task_id);float.onclick=()=>popout(task.task_id);zone.onclick=()=>setZone(task.task_id,secondary===task.task_id?'primary':'secondary');pair.onclick=()=>openPair(task.task_id);proceed.onclick=()=>action(task.task_id,'continue_teleoperation');
  tab.onkeydown=event=>{const list=ordered().filter(tabOpen),index=list.findIndex(row=>row.task_id===task.task_id);let next;if(event.key==='ArrowRight')next=list[(index+1)%list.length];else if(event.key==='ArrowLeft')next=list[(index+list.length-1)%list.length];else if(event.key==='Home')next=list[0];else if(event.key==='End')next=list.at(-1);if(next){event.preventDefault();select(next.task_id,{focus:true});}};
  installDrag(tab,task.task_id);wrap.draggable=false;
  wrap.ondragover=event=>{if(event.dataTransfer.types.includes('application/x-wuji-task'))event.preventDefault();};wrap.ondrop=event=>{const source=event.dataTransfer.getData('application/x-wuji-task');if(!find(source)||source===task.task_id)return;event.preventDefault();event.stopPropagation();order=ordered().map(row=>row.task_id).filter(id=>id!==source);order.splice(order.indexOf(task.task_id),0,source);save();sync();};
  if(window.FloatingPanel)entry.floating=window.FloatingPanel.create({panel:pane,home:board,reparent:false,title:task.label,storageKey:'wuji-task-float-'+task.task_id,initialRect:{x:Math.max(12,innerWidth-540),y:130,width:500,height:480},minWidth:300,minHeight:300,margin:10,onChange:()=>syncVisibility()});
  return entry;
 }
 function mount(entry,task){if(entry.frame||entry.frameError)return;entry.failedSpec=JSON.stringify(task.view);try{entry.frame=window.HandSessions?.taskFrames?.mount(task,entry.content);if(!entry.frame)throw Error(t('任务画面组件尚未就绪','Task view component is not ready'));entry.framePage=task.view.page||null;}catch(error){entry.frameError=error.message;}}
 function patch(entry,task){entry.task=task;const title=taskTitle(task),isOpen=tabOpen(task),inFlight=pending.has(task.task_id);entry.wrap.hidden=!isOpen;text(entry.paneTitle,title);entry.paneTitle.title=title;const floatTitle=entry.pane.querySelector('.float-panel-title');if(floatTitle)text(floatTitle,title);text(entry.name,title);text(entry.state,status(task));entry.dot.dataset.state=uncertain(task)||!serviceFresh?'unknown':active(task)?'active':['disconnected','error'].includes(task.status)?'offline':'connected';
  entry.tab.title=[title,status(task),identities(task)].filter(Boolean).join(' · ');entry.tab.setAttribute('aria-selected',String(task.task_id===selected));entry.tab.tabIndex=task.task_id===selected?0:-1;entry.pause.hidden=!active(task)&&!cap(task,'pause')&&!cap(task,'resume')&&!cap(task,'stop');entry.pause.disabled=(!cap(task,'pause')&&!cap(task,'resume')&&!cap(task,'stop'))||inFlight;const pauses=cap(task,'pause')&&['hand','ensemble'].includes(task.kind);entry.pause.title=cap(task,'resume')?t('继续此任务','Resume this task'):pauses?t('暂停此任务','Pause this task'):t('停止此任务','Stop this task');entry.pause.setAttribute('aria-label',entry.pause.title);text(entry.pause,cap(task,'resume')?'▶':pauses?'Ⅱ':'■');
  const closeText=t('关闭视图，会话继续','Close view; session continues');for(const b of [entry.close,entry.hide]){b.title=closeText;b.setAttribute('aria-label',closeText);}
  entry.zone.title=t('放到另一个分区','Move to the other pane');entry.zone.setAttribute('aria-label',entry.zone.title);entry.float.title=windowKey?t('返回工作台','Return to workbench'):t('在独立窗口中打开','Open in separate window');entry.float.setAttribute('aria-label',entry.float.title);entry.float.disabled=opening.has(task.task_id);entry.pair.hidden=!['glove','glove_pair','pair'].includes(task.kind);text(entry.pair,['glove_pair','pair'].includes(task.kind)?t('配对设置','Pair settings'):t('配对','Pair'));entry.pair.disabled=inFlight||!cap(task,['glove_pair','pair'].includes(task.kind)?'unpair':'pair')||active(task)||uncertain(task);
  entry.windowReturn.hidden=!detached.has(task.task_id);text(entry.windowReturn,t('返回工作台','Return to workbench'));entry.content.hidden=detached.has(task.task_id);
  entry.proceedBar.hidden=!['glove','glove_pair','pair'].includes(task.kind)||!canContinue(task);text(entry.proceed,t('继续遥操作','Continue to teleoperation'));entry.proceed.disabled=inFlight;
  text(entry.detail,identities(task));entry.detail.hidden=!entry.detail.textContent;
  entry.pane.dataset.status=entry.dot.dataset.state;entry.pane.dataset.zone=task.task_id===secondary?'secondary':'primary';entry.pane.setAttribute('aria-busy',String(inFlight));
 }
 function syncFrame(entry,task,show){
  if(!entry.frame&&entry.failedSpec&&entry.failedSpec!==JSON.stringify(task.view))entry.frameError='';
  const ownerCurrent=serviceFresh&&window.HandSessions?.taskFrames?.current(task)===true;
  // Only the first display creates a view. Existing frames keep their forms,
  // ownership checks, command handling and device leases even while hidden.
  if(show&&ownerCurrent)mount(entry,task);
  let checkedView;
  if(entry.frame){try{if(!serviceFresh)window.HandSessions.taskFrames.suspend(task.task_id);else window.HandSessions.taskFrames.update(task);if(ownerCurrent&&task.view.page&&entry.framePage!==task.view.page){window.HandSessions.taskFrames.route(task.task_id,task.view.page);entry.framePage=task.view.page;}}catch(error){entry.frameError=error.message;window.HandSessions.taskFrames.suspend(task.task_id);}checkedView=window.HandSessions.taskFrames.inspect(task.task_id);}
  patchIssue(entry,task,checkedView,!ownerCurrent&&!entry.frame);
 }
 function patchIssue(entry,task,checkedView,unverified=false){
  const raw=taskErrors.get(task.task_id)||entry.frameError||checkedView?.blockedReason||reason(task);
  const readOnly=unverified?t('设备归属待核对，当前视图为只读。','This view is read-only until the device owner is verified.'):'';
  const displayed=serviceFresh?issue(raw)||readOnly:entry.floating?.isFloating()&&!isTasksPage()?unavailableText():'';
  if(entry.lastIssue?.displayed===displayed&&entry.lastIssue.raw===raw&&entry.lastIssue.lang===window.WujiLocale?.lang)return;
  entry.lastIssue={displayed,raw,lang:window.WujiLocale?.lang};
  text(entry.fault,displayed);entry.fault.hidden=!displayed;
  entry.diagnostics.hidden=!displayed||!raw||raw===displayed;
  text(entry.diagnosticLabel,t('查看错误详情','View error details'));text(entry.diagnosticText,entry.diagnostics.hidden?'':raw);
  if(entry.diagnostics.hidden)entry.diagnostics.open=false;
 }
 function syncVisibility(reconcile=false){
  const onPage=isTasksPage()||!!windowKey;let visible=false;
  const present=new Map(tasks.map(task=>[task.task_id,task]));
  for(const [id,entry]of entries){
   const task=present.get(id),floating=entry.floating?.isFloating()===true;
   const show=!!task&&tabOpen(task)&&(floating||onPage&&(id===selected||layout==='split'&&id===secondary));
   const inPlace=show&&!detached.has(id);
   if(entry.pane.hidden===show)entry.pane.hidden=!show;
   // Navigation alone changes visibility. Registry updates still reconcile
   // every mounted owner, including closed tabs and off-page windows.
   if(task&&(entry.frame?reconcile===true:inPlace))syncFrame(entry,task,inPlace);
   if(entry.frame)window.HandSessions?.taskFrames?.setVisible(id,inPlace&&!entry.frameError);
   visible=visible||show;
  }
  root.hidden=!windowKey&&!tasks.length;root.classList.toggle('tw-offpage',!onPage);root.dataset.layout=layout==='split'&&secondary?'split':'single';root.dataset.hasFloating=String(visible&&!onPage);nav.hidden=!tasks.length;empty.hidden=!onPage||!!selected;queueGeometry();queueIndicator();}
 const unavailableText=()=>t('任务状态暂不可用。保留的画面可能已过时。','Task status is unavailable. Retained views may be stale.');
 function sync(){tasks=tasks.map(task=>({...task,label:taskLabel(task)}));updateTitles();const rows=ordered(),live=new Set(tasks.map(task=>task.task_id));if(selected&&(!live.has(selected)||closed.has(selected)))selected='';if(!selected)selected=rows.find(autoPane)?.task_id||'';if(!live.has(secondary)||secondary===selected||closed.has(secondary))secondary='';if(layout==='split'&&!secondary)secondary=rows.find(task=>task.task_id!==selected&&autoPane(task))?.task_id||'';
  rows.forEach((task,index)=>{const entry=entryFor(task);patch(entry,task);entry.wrap.style.order=String(index);});for(const [id,entry]of entries)if(!live.has(id)){entry.wrap.hidden=true;entry.pane.hidden=true;window.HandSessions?.taskFrames?.suspend(id);window.HandSessions?.taskFrames?.setVisible(id,false);}
  single.setAttribute('aria-pressed',String(layout==='single'));split.setAttribute('aria-pressed',String(layout==='split'));text(message,!serviceFresh&&tasks.length?unavailableText():switching.size?t('正在切换设备…','Switching device…'):'');message.hidden=!message.textContent;message.title=message.hidden?'':lastError;labels();renderList();renderPair();syncVisibility(true);}
 function render(value){if(!object(value)||!Number.isSafeInteger(value.revision)||value.revision<0||!Array.isArray(value.tasks))throw Error(t('任务列表格式无效','Invalid task-session response'));if(value.revision<revision)return;const next=[],seen=new Set();for(const row of value.tasks){const task=normalize(row);if(!task||seen.has(task.task_id))throw Error(t('任务身份或版本无效','Invalid task identity or revision'));seen.add(task.task_id);next.push(task);}aliases.clear();aliasEndpoints.clear();const sn=task=>typeof task?.devices?.hand==='string'?task.devices.hand:task?.devices?.hand?.serial||task?.devices?.hand?.sn;
  for(const task of next){const target=next.find(row=>row.task_id===task.paired_into);if(task.kind==='hand'&&target&&['pair','glove_pair'].includes(target.kind)&&sn(task)&&sn(task)===sn(target)){aliases.set(task.task_id,target.task_id);aliasEndpoints.set(task.endpoint_id,target.task_id);}}
  lastSnapshot=value;registryTasks=next;if(aliases.has(selected)){selected=aliases.get(selected);closed.delete(selected);}if(aliases.has(secondary))secondary=aliases.get(secondary);revision=value.revision;tasks=next.filter(task=>(task.status!=='disconnected'||switching.has(task.task_id))&&!aliases.has(task.task_id));
  const disconnected=next.filter(task=>task.status==='disconnected').map(task=>task.task_id);for(const id of disconnected)if(!switching.has(id))dispose(id);
  if(windowKey){const id=aliases.get(windowKey)||windowKey;tasks=tasks.filter(task=>task.task_id===id);closed.clear();selected=tasks[0]?.task_id||'';layout='single';if(disconnected.includes(windowKey)&&!switching.has(windowKey))returnView(windowKey);}
  candidates=Array.isArray(value.pair_candidates)?value.pair_candidates:[];serviceFresh=true;lastError='';if(!windowKey&&!tasks.length&&(isTasksPage()||location.hash==='#tasks')){location.hash='#home';ws.showPage();}else if(tasks.length&&location.hash==='#tasks'&&!isTasksPage())ws.showPage();sync();}
 async function refresh(){if(destroyed)return;if(reading){again=true;return;}reading=true;const version=++requestVersion,atAction=actionVersion;try{const r=await fetch('/api/task-sessions',{cache:'no-store',signal:AbortSignal.timeout(6000)});if(!r.ok)throw Error(t('任务状态暂不可用','Task status is unavailable'));const value=await r.json();if(version!==requestVersion||atAction!==actionVersion){again=true;return;}render(value);}catch(error){serviceFresh=false;lastError=error.message;sync();}finally{reading=false;if(again){again=false;queueMicrotask(refresh);}}}
 function renderList(){if(!taskList||!taskList.element.open)return;const live=new Set();for(const task of ordered()){live.add(task.task_id);let item=listEntries.get(task.task_id);if(!item){const row=el('article','tw-session-row'),copy=el('div'),name=el('strong'),info=el('p'),fault=el('p'),open=button(''),stop=button(''),disconnect=button('');fault.setAttribute('role','status');row.dataset.taskId=task.task_id;copy.append(name,info,fault);open.onclick=()=>{taskList.close();reopen(task.task_id);};stop.onclick=()=>action(task.task_id,'stop');disconnect.onclick=()=>action(task.task_id,'disconnect');row.append(copy,open,stop,disconnect);item={row,name,info,fault,open,stop,disconnect};listEntries.set(task.task_id,item);listRows.append(row);}text(item.name,taskTitle(task));text(item.info,status(task));const raw=taskErrors.get(task.task_id)||'';text(item.fault,issue(raw));item.fault.hidden=!raw;item.fault.title=raw;text(item.open,t('打开','Open'));text(item.stop,t('停止','Stop'));item.stop.hidden=!cap(task,'stop');item.stop.disabled=pending.has(task.task_id);text(item.disconnect,t('断开','Disconnect'));item.disconnect.disabled=!cap(task,'disconnect')||pending.has(task.task_id);}for(const [id,item]of listEntries)if(!live.has(id)){item.row.remove();listEntries.delete(id);}}
 function candidateRows(task){return candidates.map(row=>{if(typeof row==='string')return find(row);if(!object(row))return null;const current=find(row.task_id);return current?{...current,...row,capabilities:{...current.capabilities,...row.capabilities}}:row;}).filter(row=>object(row)&&idOK(row.task_id)&&row.task_id!==task.task_id&&Number.isSafeInteger(row.revision)&&row.revision>=1&&(!row.kind||row.kind==='hand'));}
 function renderPair(){if(!pairSheet||!pairDraft||!pairSheet.element.open)return;const task=find(pairDraft.taskId);if(!task){pairDraft=null;pairSheet.close();return;}const altered=task.revision!==pairDraft.revision;const paired=['pair','glove_pair'].includes(task.kind);text(pairSource,[task.label,identities(task)].filter(Boolean).join(' · '));
  const rows=candidateRows(task);const signature=JSON.stringify([rows.map(row=>[row.task_id,row.revision,row.label,row.devices,row.can_pair,row.blocked_reason,row.status,row.observed,row.capabilities]),paired,window.WujiLocale?.lang]);if(pairChoices.dataset.signature!==signature){pairChoices.dataset.signature=signature;pairChoices.replaceChildren();if(!paired)for(const row of rows){const label=el('label','tw-pair-choice'),radio=el('input');radio.type='radio';radio.name='tw-pair-hand';radio.value=row.task_id;radio.checked=pairDraft.selected===row.task_id;radio.disabled=row.can_pair!==true||uncertain(row)||active(row);const copy=el('span'),name=el('strong','',row.label||t('灵巧手','Hand')),detail=el('small','',deviceLabel(row.devices?.hand)||row.serial||'');copy.append(name,detail);if(row.blocked_reason){const blocked=el('small','',issue(row.blocked_reason));blocked.title=row.blocked_reason;copy.append(blocked);}label.append(radio,copy);radio.onchange=()=>{pairDraft.selected=row.task_id;pairDraft.handRevision=row.revision;renderPair();};pairChoices.append(label);}if(!rows.length&&!paired)pairChoices.append(el('p','',t('暂无可配对的灵巧手。请先接入设备。','No hand is available to pair. Connect a hand first.')));}
  const chosen=rows.find(row=>row.task_id===pairDraft.selected),blocked=altered?t('任务已变化，请关闭后重新选择。','Task changed. Close and choose again.'):taskErrors.get(task.task_id)||reason(task);text(pairReason,issue(blocked));pairReason.title=blocked;pairReason.hidden=!blocked;text(pairSubmit,paired?t('解除配对','Unpair'):t('建立配对','Pair devices'));pairSubmit.disabled=!serviceFresh||altered||pending.has(task.task_id)||active(task)||uncertain(task)||!cap(task,paired?'unpair':'pair')||!paired&&(!chosen||chosen.revision!==pairDraft.handRevision||chosen.can_pair!==true||uncertain(chosen)||active(chosen));}
 function openPair(id){const task=find(id);if(!pairSheet||!task)return;pairDraft={taskId:id,revision:task.revision,selected:'',handRevision:null};pairChoices.dataset.signature='';pairSheet.open();renderPair();}
 pairCancel.onclick=()=>{pairDraft=null;pairSheet?.close();};pairSubmit.onclick=()=>{if(pairSubmit.disabled||!pairDraft)return;const task=find(pairDraft.taskId);if(!task)return;if(['pair','glove_pair'].includes(task.kind))action(task.task_id,'unpair');else action(task.task_id,'pair',{hand_task_id:pairDraft.selected,hand_revision:pairDraft.handRevision});};
 if(pairSheet)pairSheet.element.addEventListener('close',()=>{pairDraft=null;});
 function labels(){if(ensemble)text(ensemble,t('组合演示','Group demo'));text(navLabel,t('设备任务','Device tasks'));text(title,t('设备任务','Device tasks'));text(add,t('＋ 添加设备','＋ Add device'));text(list,t('任务列表','Task list'));text(single,t('单区','Single'));text(split,t('双区','Split'));text(emptyTitle,t('视图已收起','Views are closed'));text(emptyNote,t('会话仍保留，可从任务列表重新打开。','Sessions remain available. Reopen a view from the task list.'));text(restore,t('打开任务列表','Open task list'));text(pairCancel,t('取消','Cancel'));root.setAttribute('aria-label',t('设备任务','Device tasks'));tabs.setAttribute('aria-label',t('设备任务','Device tasks'));if(windowKey){text(emptyTitle,lastError?t('设备任务暂不可用','Device task unavailable'):t('正在读取设备任务','Reading device task'));text(emptyNote,lastError?t('请返回工作台核对任务状态。','Return to the workbench to check the task state.'):'');text(restore,t('返回工作台','Return to workbench'));}taskList?.setLabels({title:t('任务列表','Task list'),closeLabel:t('关闭','Close')});pairSheet?.setLabels({title:t('选择配对灵巧手','Choose a hand to pair'),closeLabel:t('关闭','Close')});}
 function geometry(){geometryPending=false;if(root.hidden)return;if(windowKey){Object.assign(root.style,{left:'0',top:'0',width:innerWidth+'px',height:innerHeight+'px'});root.dataset.narrow='false';return;}const area=document.querySelector('.page-area'),r=area.getBoundingClientRect(),s=getComputedStyle(area),padX=parseFloat(s.paddingLeft)||0,padY=parseFloat(s.paddingTop)||0,narrow=innerWidth<=900,height=narrow?Math.max(layout==='split'&&innerWidth<=700?880:620,innerHeight-r.top-padY-24):Math.max(300,r.height-padY-(parseFloat(s.paddingBottom)||0));placeholder.style.minHeight=narrow?height+'px':'1px';root.style.left=(r.left+padX+(narrow?scrollX:0))+'px';root.style.top=(r.top+padY+(narrow?scrollY:0))+'px';root.style.width=Math.max(0,r.width-padX-(parseFloat(s.paddingRight)||0))+'px';root.style.height=height+'px';root.dataset.narrow=String(narrow);}
 function queueGeometry(){if(geometryPending)return;geometryPending=true;requestAnimationFrame(geometry);}
 function queueIndicator(){if(indicatorPending)return;indicatorPending=true;requestAnimationFrame(()=>{indicatorPending=false;const row=entries.get(selected),forced=matchMedia('(forced-colors: active)').matches,reduced=document.documentElement.dataset.reduceMotion==='true'||matchMedia('(prefers-reduced-motion: reduce)').matches;indicator.hidden=forced||!row||closed.has(selected)||!isTasksPage();if(indicator.hidden){indicatorMotion?.cancel();indicatorMotion=null;return;}const r=row.wrap.getBoundingClientRect(),b=tabs.getBoundingClientRect();if(r.width<1)return;const x=r.left-b.left+tabs.scrollLeft,y=r.top-b.top+tabs.scrollTop,key=[selected,x,y,r.width,r.height].join('|');if(key===indicatorKey&&!reduced)return;const old=getComputedStyle(indicator),from={transform:old.transform,width:old.width,height:old.height},canAnimate=!!indicatorKey&&!reduced;indicatorMotion?.cancel();indicatorMotion=null;indicatorKey=key;indicator.style.width=r.width+'px';indicator.style.height=r.height+'px';indicator.style.transform='translate('+x+'px,'+y+'px)';if(canAnimate&&typeof indicator.animate==='function')indicatorMotion=indicator.animate([from,{transform:indicator.style.transform,width:indicator.style.width,height:indicator.style.height}],{duration:280,easing:'cubic-bezier(.2,.85,.3,1)'});});}
 add.onclick=()=>{location.hash='#home';ws.showPage();window.WujiDeviceInventory?.findMore();};list.onclick=restore.onclick=()=>{if(windowKey){returnView(windowKey);return;}taskList?.open();renderList();};single.onclick=()=>setLayout('single');split.onclick=()=>setLayout('split');
 board.ondragover=event=>{if(event.dataTransfer.types.includes('application/x-wuji-task'))event.preventDefault();};board.ondrop=event=>{const id=event.dataTransfer.getData('application/x-wuji-task');if(!find(id))return;event.preventDefault();delete root.dataset.dragging;const r=board.getBoundingClientRect();setZone(id,event.clientX>r.left+r.width/2?'secondary':'primary');};
 window.addEventListener('workspace-page',syncVisibility);window.addEventListener('hashchange',syncVisibility);window.addEventListener('resize',()=>{queueGeometry();queueIndicator();});window.addEventListener('scroll',queueGeometry,{passive:true});document.querySelector('.page-area').addEventListener('scroll',queueGeometry,{passive:true});new ResizeObserver(queueGeometry).observe(document.querySelector('.page-area'));new ResizeObserver(queueIndicator).observe(tabs);new MutationObserver(queueIndicator).observe(document.documentElement,{attributes:true,attributeFilter:['data-reduce-motion']});matchMedia('(forced-colors: active)').addEventListener('change',queueIndicator);matchMedia('(prefers-reduced-motion: reduce)').addEventListener('change',queueIndicator);
 window.addEventListener('wuji-language',sync);document.addEventListener('visibilitychange',()=>{if(!document.hidden)refresh();});
 window.TaskWorkspace={refresh,render,beginSwitch,finishSwitch,endSwitch,show:openTasks,select,closeView,reopen,setLayout,setZone,float:floatView,popout,returnView,dock:id=>{entries.get(id)?.floating?.dock();sync();},openPair,openEndpoint(endpoint){const rows=tasks.filter(task=>task.endpoint_id===endpoint),current=rows.find(task=>task.kind!=='ensemble'&&!['disconnected','offline','calibrated'].includes(task.status)),target=aliasEndpoints.get(endpoint),history=rows.findLast(task=>task.kind!=='ensemble');return current?select(current.task_id):target?select(target):history?select(history.task_id):false;},snapshot:()=>({revision,registryTasks,windowKey,fresh:serviceFresh,selected,secondary,layout,closed:[...closed],detached:[...detached],aliases:Object.fromEntries(aliases),tasks:tasks.map(row=>({...row})),panes:[...entries].map(([id,e])=>({task_id:id,floating:e.floating?.isFloating()===true,frame:window.HandSessions?.taskFrames?.inspect(id)}))})};
 function windowClosed(id){if(!idOK(id))return;detached.delete(id);popups.delete(id);popupOwners.delete(id);sync();}
 window.addEventListener('task-window-opened',event=>{if(!windowKey&&idOK(event.detail?.task_id)){detached.add(event.detail.task_id);sync();}});
 window.addEventListener('task-window-closed',event=>{if(!windowKey)windowClosed(event.detail?.task_id);});
 const stableReceipt=value=>JSON.stringify(value,(_,item)=>object(item)?Object.fromEntries(Object.keys(item).sort().map(key=>[key,item[key]])):item);
 window.addEventListener('message',async event=>{
  const value=event.data,id=value?.task_id;if(event.origin!==location.origin)return;
  if(value?.type==='wuji-task-window-rebound-result'&&windowKey&&event.source===window.opener){const pending=rebindWaiters.get(value.request_id);if(pending?.source===id&&pending.target===value.target_task_id){rebindWaiters.delete(value.request_id);pending.done(value.ok===true);}return;}
  const popup=popups.get(id);if(!popup||event.source!==popup)return;
  if(value.type==='wuji-task-window-closed'){windowClosed(id);return;}
  if(value.type!=='wuji-task-window-rebound')return;
  // Finish or reject before the child's 6.5s acknowledgement timeout. A late
  // proof must never move only the parent registration to the new identity.
  const receipt=value.receipt,owner=popupOwners.get(id),deadline=performance.now()+5000;let ok=false;
  try{
   if(!owner||receipt?.version!==1||receipt.source_task_id!==id||receipt.target_task_id!==value.target_task_id||!idOK(value.target_task_id)||!/^[a-f0-9]{32}$/.test(receipt.request_id||'')||!/^[a-f0-9]{64}$/.test(receipt.after_context||''))return;
   await refresh();if(performance.now()>=deadline)return;const target=registryTasks.find(task=>task.task_id===value.target_task_id),serial=receipt.target?.serial,sn=device=>typeof device==='string'?device:device?.serial||device?.sn;
   if(!target||target.endpoint_id!==owner.endpoint||target.view.origin!==owner.origin||window.HandSessions?.taskFrames?.current(target)!==true||!serial||![sn(target.devices.glove),sn(target.devices.hand)].includes(serial))return;
   const response=await fetch('/api/task-view?task_id='+encodeURIComponent(target.task_id),{cache:'no-store',signal:AbortSignal.timeout(Math.max(1,Math.floor(deadline-performance.now())))}),proof=response.ok?await response.json():null;
   if(performance.now()>=deadline||proof?.current!==true||proof.owner_context!==receipt.after_context||stableReceipt(proof.last_transition_receipt)!==stableReceipt(receipt)||popups.get(id)!==popup||popup.closed||popups.has(target.task_id)&&popups.get(target.task_id)!==popup)return;
   popups.delete(id);popupOwners.delete(id);detached.delete(id);popups.set(target.task_id,popup);popupOwners.set(target.task_id,{endpoint:target.endpoint_id,origin:target.view.origin});detached.add(target.task_id);sync();ok=true;
  }catch{/* Keep the existing registration when its replacement cannot be proved. */}
  finally{popup.postMessage({type:'wuji-task-window-rebound-result',task_id:id,target_task_id:value.target_task_id,request_id:receipt?.request_id,ok},location.origin);}
 });
 async function windowState(){if(windowKey)return;for(const [id,popup]of popups)if(popup.closed)windowClosed(id);try{if(typeof window.pywebview?.api?.task_window_state==='function'){const value=await window.pywebview.api.task_window_state();if(value?.ok===true&&Array.isArray(value.task_ids)){const next=new Set(value.task_ids.filter(idOK));if(next.size===detached.size&&[...next].every(id=>detached.has(id)))return;detached.clear();for(const id of next)detached.add(id);sync();}}}catch{/* Keep the last confirmed window state when its bridge is unavailable. */}}
 if(!windowKey){window.addEventListener('pywebviewready',windowState);windowState();setInterval(windowState,2000);}
 if(windowKey)window.addEventListener('pagehide',()=>window.opener?.postMessage({type:'wuji-task-window-closed',task_id:windowKey},location.origin));
 // The frame host has already validated and applied this scope report.
 // A report only changes that pane's diagnostic, never the task registry.
 window.addEventListener('task-view-scope',event=>{
  const id=event.detail?.task_id,entry=entries.get(id),task=find(id);
  if(entry?.frame&&task)patchIssue(entry,task,window.HandSessions.taskFrames.inspect(id));
 });
 labels();refresh();setInterval(()=>{if(!document.hidden||tasks.some(active))refresh();},2000);
})();
