/* Application update controls only. The backend owns downloads and installation. */
(()=>{
 'use strict';
 const host=document.getElementById('settings-updates');if(!host||document.getElementById('workbench-update'))return;
 const source='Fairank/wuji-hand-studio',phases=new Set(['idle','checking','available','up_to_date','unpublished','downloading','ready','applying','completed','error']);
 const t=(zh,en)=>window.WujiLocale?.lang==='en'?en:zh;
 const card=document.createElement('section');card.id='workbench-update';card.className='wb-card workbench-update update-card';card.setAttribute('aria-labelledby','wbu-title');
 card.innerHTML=`<header class="wbu-heading update-heading"><div><h3 id="wbu-title" tabindex="-1"></h3><p id="wbu-description"></p></div><span id="wbu-state" class="update-state" role="status"></span></header>
 <div class="update-versions"><div><span id="wbu-current-label"></span><strong id="wbu-current"></strong></div><div id="wbu-latest-row"><span id="wbu-latest-label"></span><strong id="wbu-latest"></strong></div></div>
 <div class="update-actions"><button id="wbu-check" type="button"></button><button id="wbu-prepare" type="button" class="primary"></button><button id="wbu-apply" type="button" class="primary"></button></div>
 <p id="wbu-completed" role="status" hidden></p><p id="wbu-message" role="status" aria-live="polite"></p><p id="wbu-error" role="alert"></p>
 <div id="wbu-progress-wrap" hidden><div class="wbu-progress-heading"><span id="wbu-progress-label"></span><span id="wbu-progress-detail"></span></div><progress id="wbu-progress" max="100" aria-labelledby="wbu-progress-label"></progress></div>
 <p id="wbu-checked-at" class="wbu-meta"></p>`;
 const errorDetails=document.createElement('details');errorDetails.id='wbu-error-details';errorDetails.hidden=true;errorDetails.innerHTML='<summary id="wbu-error-details-label"></summary><pre id="wbu-error-details-text"></pre>';card.querySelector('#wbu-error').after(errorDetails);
 function mount(){
  const bar=host.querySelector?.('.update-checks');
  if(bar)bar.after(card);else host.prepend(card);
 }
 mount();const updateEntry=window.parent===window&&!new URLSearchParams(location.search).has('task_view')?document.createElement('button'):null;if(updateEntry){updateEntry.id='desktop-software-update';updateEntry.type='button';updateEntry.className='desktop-menu-row';updateEntry.onclick=open;document.getElementById('desktop-viewer')?.before(updateEntry);}const $=id=>card.querySelector('#'+id);
 let data=null,fresh=false,loading=null,pending='',pendingDispatched=false,transportError='',actionError='',actionErrorStage='',lastAttempt=0,revision=0,destroyed=false,wasVisible=false,sheet=null,sheetObserver=null,applyUnconfirmed=false;
 const activePhases=new Set(['checking','downloading','applying']);
 const visible=()=>!document.hidden&&card.getClientRects().length>0;
 const text=(id,value)=>{if($(id).textContent!==value)$(id).textContent=value;};
 const version=value=>typeof value==='string'&&/^\d+\.\d+\.\d+$/.test(value);
 function newer(left,right){if(!version(left)||!version(right))return false;const a=left.split('.').map(Number),b=right.split('.').map(Number);for(let i=0;i<3;i++){if(a[i]!==b[i])return a[i]>b[i];}return false;}
 function valid(value){return value&&typeof value==='object'&&!Array.isArray(value)&&value.source===source&&typeof value.current_version==='string'&&value.current_version.length>0&&value.current_version.length<81&&phases.has(value.phase)&&typeof value.busy==='boolean'&&typeof value.available==='boolean'&&typeof value.supported==='boolean'&&typeof value.can_apply==='boolean'&&(value.latest_version==null||typeof value.latest_version==='string'&&value.latest_version.length<81)&&(value.prepared==null||typeof value.prepared==='object'&&!Array.isArray(value.prepared)&&version(value.prepared.version))&&(value.error==null||typeof value.error==='string');}
 let service=window.WujiConnection?.state?.()?.csrf||null,rejectedPackage=null;
 function packageKey(value){
  if(value?.phase!=='ready'||!value.prepared||value.error)return null;
  return JSON.stringify([value.current_version,value.latest_version,value.prepared.version,value.prepared.sha256]);
 }
 function accept(value){
  if(!valid(value))throw Error('Incomplete software update state');
  // A rejected restart can leave the same downloaded installer ready on every poll.
  if(!rejectedPackage||rejectedPackage!==packageKey(value)){actionError='';rejectedPackage=null;}
  data=value;fresh=true;transportError='';applyUnconfirmed=false;
 }
 function userError(error,state={}){
  const value=String(error||'').split(/\r?\n/,1)[0].toLowerCase();
  if(/workbench service is offline|工作台服务已离线/.test(value))return t('工作台服务已离线，请重新读取更新状态。','Workbench service is offline. Reload update status.');
  if(state.cancelled===true||/cancelled|canceled|取消/.test(value))return t('本次更新已取消。需要时可重新开始。','This update was cancelled. You can start again when ready.');
  if(/rate.?limit|too many requests|(?:http(?: error)?|status)\s*[:=]?\s*(?:403|429)\b|限流/.test(value))return t('更新服务暂时限制请求，请稍后重试。','The update service is limiting requests. Please try again later.');
  if(/sha.?256|digest|checksum|integrity/.test(value))return t('安装包未通过完整性校验，请重新下载。','The installer did not pass integrity verification. Download it again.');
  if(/truncat|extra bytes|size limit|content-length|response size/.test(value))return t('安装包下载不完整，请重新下载。','The installer download is incomplete. Download it again.');
  if(/session|idle|device|设备|会话/.test(value))return t('请先结束设备、标定和诊断会话，再重试。','Finish device, calibration and diagnostic sessions, then retry.');
  if((state.error_stage==='check'||/metadata/.test(value))&&/timed out|timeout|\bstall(?:ed|ing)?\b/.test(value))return t('检查版本时等待响应超时，请重新检查。','The version check timed out while waiting for a response. Check again.');
  if(/preparation timed out|download.*(?:timed out|timeout|deadline|time limit)|(?:deadline|time limit).*download/.test(value))return t('下载用时超过限制，已停止。可重新下载安装包。','The download exceeded its time limit and stopped. Download the installer again.');
  if(/\bstall(?:ed|ing)?\b|no (?:download )?progress|无进展/.test(value))return t('下载长时间没有收到新数据，已停止。请重试。','The download stopped because no new data arrived. Please retry.');
  if(/restart was not verified/.test(value))return t('软件已安装，未能确认重启成功。请重新打开工作台并核对版本。','Installed, but the restart could not be verified. Reopen the workbench and check the version.');
  if(/updater is missing/.test(value))return t('缺少更新程序，请重新安装工作台。','The updater is missing. Reinstall the workbench.');
  if(/installer stopped during preparation|installer exited with code 7\b/.test(value))return t('安装准备未完成。请查看详细记录后重试。','Installation stopped during preparation. Check the details and try again.');
  if(state.error_stage==='install'||/updat(?:e|er) helper|installer (?:failed|exit)|安装助手/.test(value))return t('安装未完成。请查看详细记录后重试。','Installation did not finish. Check the details and try again.');
  if(state.error_stage==='download'&&/timeout|timed out/.test(value))return t('下载等待数据超时，已停止。可重新下载安装包。','The download stopped while waiting for data. Download the installer again.');
  if(/permission|filesystem|directory|access denied|disk|enospc|no space left|storage is full|read.only|file or folder is missing|file path is too long|磁盘|权限|存储空间|只读/.test(value))return t('暂时无法保存安装包，请检查本机存储后重试。','The installer could not be saved. Check local storage and retry.');
  if(/network|dns|http|urlopen|connect|timeout|timed out|fetch|abort|网络/.test(value))return t('暂时无法连接更新服务，请稍后重试。','The update service is unavailable. Try again shortly.');
  return t('软件更新未完成，请重试。','The software update did not complete. Try again.');
 }
 function checkedAt(value){if(value==null)return '';const date=new Date(typeof value==='number'&&value<1e12?value*1000:value);return Number.isFinite(date.getTime())?date.toLocaleString(window.WujiLocale?.lang==='en'?'en-GB':'zh-CN'):'';}
 function progress(s,phase){
  const p=s.progress||{},bytes=Number.isSafeInteger(p.received_bytes)&&p.received_bytes>=0?p.received_bytes:null,total=Number.isSafeInteger(p.total_bytes)&&p.total_bytes>0?p.total_bytes:null;
  const failed=phase==='error'&&['downloading','verifying'].includes(p.stage)&&bytes!==null&&bytes>0;
  const downloading=phase==='downloading'&&p.stage!=='verifying',determinate=(downloading||failed)&&bytes!==null&&total!==null&&bytes<=total;
  const active=activePhases.has(phase),bar=$('wbu-progress');$('wbu-progress-wrap').hidden=!active&&!failed;bar.hidden=failed&&!determinate;
  const label=failed?s.cancelled===true?t('下载已取消','Download cancelled'):p.stage==='verifying'?t('安装包校验未通过','Installer verification failed'):t('下载已中断','Download interrupted'):phase==='checking'?t('正在检查新版本','Checking for updates'):applyUnconfirmed?t('正在核对安装结果','Checking installation outcome'):phase==='applying'?t('正在重启并安装','Restarting to install'):p.stage==='verifying'?t('正在校验安装包','Verifying installer'):t('正在下载安装包','Downloading installer');
  text('wbu-progress-label',label);text('wbu-progress-detail',determinate?Math.floor(bytes/total*100)+'% · '+(bytes/1048576).toFixed(1)+' / '+(total/1048576).toFixed(1)+' MB':(downloading||failed)&&bytes!==null&&bytes>0?(bytes/1048576).toFixed(1)+' MB':'');
  if(determinate){bar.value=bytes/total*100;bar.setAttribute('aria-valuetext',Math.floor(bytes/total*100)+'%');}else{bar.removeAttribute('value');bar.removeAttribute('aria-valuetext');}
 }
 function render(){
  if(destroyed)return;const s=data||{},phase=pending==='workbench_update_check'?'checking':pending==='workbench_update_prepare'?'downloading':pending==='workbench_update_apply'?'applying':applyUnconfirmed?'applying':fresh?s.phase:s.phase==='applying'?'applying':'unknown',busy=!!pending||activePhases.has(phase)||fresh&&s.busy;
  const prepared=s.prepared&&newer(s.prepared.version,s.current_version)&&(!s.latest_version||s.prepared.version===s.latest_version),ready=phase==='ready'&&prepared;
  const labels={idle:['尚未检查','Not checked'],checking:['正在检查','Checking'],available:['有可用更新','Update available'],up_to_date:['已是最新版本','Up to date'],unpublished:['尚无正式版更新','No stable release'],downloading:['正在下载','Downloading'],ready:['安装包已就绪','Installer ready'],applying:['正在准备安装','Preparing installation'],completed:['更新已完成','Update complete'],error:['需要重试','Retry needed'],unknown:['状态待核对','Status unverified']};
  if(updateEntry)updateEntry.textContent=t('软件更新','Software update');if(sheet)sheet.setLabels({title:t('软件更新','Software update'),closeLabel:t('关闭','Close')});text('wbu-title',t('工作台软件','Workbench software'));text('wbu-description',t('更新工作台及其随包组件，保留用户资料。','Update the workbench and the components included in its installer while keeping your data.'));
  card.dataset.phase=phase;card.dataset.busy=String(!!busy);card.setAttribute('aria-busy',String(!!busy));
  text('wbu-current-label',t('当前版本','Current version'));text('wbu-current',s.current_version||'—');text('wbu-latest-label',t('可用版本','Available version'));text('wbu-latest',s.latest_version||'—');$('wbu-latest-row').hidden=!fresh||!newer(s.latest_version,s.current_version)||phase==='unpublished';
  const completed=fresh&&phase==='up_to_date'&&!s.available&&!s.error&&!newer(s.latest_version,s.current_version)&&version(s.completed_version)&&s.completed_version===s.current_version;
  const rawError=phase==='applying'&&!fresh?'':transportError||actionError||(fresh&&s.error)||'';
  const message=applyUnconfirmed?t('请等待工作台重新打开，再核对安装结果。','Wait for the workbench to reopen, then check the installation result.')
   :phase==='applying'?t('后续进度会显示在安装窗口。','The installer window will show the remaining progress.')
   :rawError?''
   :fresh&&s.platform==='macos'?t('退出后用新版 HandWorkbench.app 替换原应用。个人资料保存在应用之外。','Quit and replace HandWorkbench.app with the new version. Profiles are stored outside the app.')
   :fresh&&s.supported===false?t('请在 Windows 安装版中下载安装更新。','Download and install updates in the installed Windows app.')
   :ready&&!s.can_apply?t('请先结束设备、标定和诊断会话，再重启安装。','Finish device, calibration and diagnostic sessions before restarting.'):'';
  const label=phase==='unknown'&&!data&&!rawError?t('正在读取状态','Reading status'):t(...labels[phase]);
  $('wbu-state').hidden=!!rawError||completed||activePhases.has(phase);text('wbu-state',label);
  $('wbu-completed').hidden=!completed;text('wbu-completed',completed?t('更新已完成','Update complete'):'');
  $('wbu-message').hidden=!message;text('wbu-message',message);
  $('wbu-error').hidden=!rawError;text('wbu-error',rawError?userError(rawError,transportError?{}:actionError?{error_stage:actionErrorStage}:s):'');
  errorDetails.hidden=!rawError;text('wbu-error-details-label',t('查看错误详情','View error details'));text('wbu-error-details-text',String(rawError).slice(0,1600));if(!rawError)errorDetails.open=false;progress(pending?{}:s,phase);
  text('wbu-check',!fresh?t('重新读取工作台状态','Reload workbench status'):t('检查更新','Check updates'));
  text('wbu-prepare',s.error_stage==='download'||actionError&&actionErrorStage==='download'?t('重新下载安装包','Download installer again'):t('下载安装包','Download installer'));
  text('wbu-apply',t('重启并安装','Restart and install'));
  $('wbu-check').disabled=!!busy;$('wbu-prepare').hidden=phase==='ready'||phase==='applying'||!s.available&&phase!=='downloading';$('wbu-prepare').disabled=!fresh||!!busy||s.supported!==true||s.available!==true||phase==='ready'||phase==='applying';
  $('wbu-apply').hidden=!ready&&phase!=='applying';$('wbu-apply').disabled=!fresh||!!busy||s.supported!==true||!ready||s.can_apply!==true;
  const mac=fresh&&s.platform==='macos';
  $('wbu-check').hidden=mac;
  if(mac){
   text('wbu-description',t('Mac 版 · Apple 芯片','Mac · Apple silicon'));
   $('wbu-state').hidden=$('wbu-latest-row').hidden=$('wbu-prepare').hidden=$('wbu-apply').hidden=true;
  }
  window.WujiSettings?.setCheck?.($('wbu-check'),fresh&&!mac?()=>act('workbench_update_check'):null);
  const stamp=checkedAt(s.checked_at);$('wbu-checked-at').hidden=!stamp;text('wbu-checked-at',stamp?t('上次检查 ','Last checked ')+stamp:'');
 }
 async function refresh(){
  if(destroyed||pending)return;if(loading)return loading;const own=revision;lastAttempt=Date.now();
  const request=(async()=>{try{const response=await fetch('/api/workbench-update',{cache:'no-store',signal:AbortSignal.timeout(6000)});if(!response.ok)throw Error('Update status HTTP '+response.status);const next=await response.json();if(own===revision)accept(next);}
   catch(error){if(own===revision){fresh=false;transportError=error.message||'Update state unavailable';}}
   finally{if(loading===request)loading=null;render();}})();loading=request;return request;
 }
 async function act(name){
  if(pending||!fresh)return;
  if(name==='workbench_update_prepare'&&($('wbu-prepare').hidden||$('wbu-prepare').disabled))return;
  if(name==='workbench_update_apply'&&($('wbu-apply').hidden||$('wbu-apply').disabled))return;
  if(name==='workbench_update_check'&&$('wbu-check').disabled)return;
  const own=++revision;loading=null;pending=name;pendingDispatched=false;actionError='';rejectedPackage=null;actionErrorStage=name==='workbench_update_apply'?'install':name==='workbench_update_prepare'?'download':'check';render();lastAttempt=Date.now();let dispatched=false,rejected=false;
  try{const response=await fetch('/api/state',{cache:'no-store',signal:AbortSignal.timeout(5000)});if(!response.ok)throw Error('Workbench connection unavailable');const state=await response.json();if(own!==revision)return;if(typeof state.csrf!=='string'||!state.csrf)throw Error('Workbench connection unavailable');
   if(serviceChanged(state.csrf))return;
   dispatched=true;pendingDispatched=true;const sent=await fetch('/api/action',{method:'POST',headers:{'Content-Type':'application/json','X-Console-Token':state.csrf},body:JSON.stringify({name}),signal:AbortSignal.timeout(15000)});rejected=!sent.ok;const body=await sent.json();if(own!==revision)return;
   if(!sent.ok||body.ok!==true){rejected=true;throw Error(body.error||'Software update action failed');}accept(body.workbench_update);
  }catch(error){if(own===revision){fresh=false;applyUnconfirmed=name==='workbench_update_apply'&&dispatched&&!rejected;actionError=applyUnconfirmed?'':error.message||'Software update action failed';}}
  finally{if(own===revision){
   pending='';pendingDispatched=false;render();
   if(rejected&&name==='workbench_update_apply'){rejectedPackage=packageKey(data);await refresh();}
  }}
 }
 $('wbu-check').onclick=()=>fresh?act('workbench_update_check'):refresh();$('wbu-prepare').onclick=()=>act('workbench_update_prepare');$('wbu-apply').onclick=()=>act('workbench_update_apply');
 function open(){
  if(destroyed)return;
  if(!sheet){
   if(!window.HandWorkbenchSheet)return;
   sheet=window.HandWorkbenchSheet.create({id:'workbench-update-sheet',title:t('软件更新','Software update')});sheet.element.classList.add('wbu-sheet');
   // The native close event can wait for a frame when the window is hidden.
   const restore=()=>{
    if(!destroyed&&!sheet.element.open&&sheet.body.contains(card)){
     mount();render();syncVisibility();
    }
   };
   sheet.element.addEventListener('close',restore);
   sheetObserver=new MutationObserver(restore);
   sheetObserver.observe(sheet.element,{attributes:true,attributeFilter:['open']});
  }
  document.getElementById('desktop-menu')?.close();sheet.body.append(card);sheet.open();render();refresh();
 }
 function syncVisibility(){if(destroyed)return;const now=visible();if(updateEntry)updateEntry.hidden=now&&card.parentElement===host;if(now&&!wasVisible&&Date.now()-lastAttempt>1000)refresh();wasVisible=now;}
 const observer=new MutationObserver(syncVisibility);for(let node=host;node;node=node.parentElement)observer.observe(node,{attributes:true,attributeFilter:['hidden','class','style']});
 const onLanguage=()=>render();
 function resetRequests(){
  revision++;loading=null;pending='';pendingDispatched=false;fresh=false;actionError='';rejectedPackage=null;
 }
 function serviceChanged(token){
  if(!token||service===token)return false;
  const replaced=service!==null;service=token;
  if(replaced){resetRequests();data=null;applyUnconfirmed=false;transportError='';render();refresh();}
  return replaced;
 }
 const onState=event=>serviceChanged(event.detail?.csrf);
 const onOffline=()=>{applyUnconfirmed=applyUnconfirmed||pending==='workbench_update_apply'&&pendingDispatched||data?.phase==='applying';resetRequests();transportError=t('工作台服务已离线，请重新读取更新状态。','Workbench service is offline. Reload update status.');render();};
 window.addEventListener('console-state',onState);
 window.addEventListener('wuji-language',onLanguage);window.addEventListener('console-offline',onOffline);window.addEventListener('workspace-page',syncVisibility);document.addEventListener('visibilitychange',syncVisibility);
 const timer=setInterval(()=>{const busy=data?.busy||activePhases.has(data?.phase),due=Date.now()-lastAttempt>=(busy?900:5900);if(due&&(busy||visible()))refresh();},1000);
 window.WujiWorkbenchUpdate={refresh,snapshot:()=>({data,fresh}),open,showInSettings(){if(!destroyed)window.WujiSettings.reveal('updates',$('wbu-title'));},destroy(){window.WujiSettings?.setCheck?.($('wbu-check'),null);destroyed=true;revision++;loading=null;clearInterval(timer);observer.disconnect();window.removeEventListener('console-state',onState);window.removeEventListener('wuji-language',onLanguage);window.removeEventListener('console-offline',onOffline);window.removeEventListener('workspace-page',syncVisibility);document.removeEventListener('visibilitychange',syncVisibility);sheetObserver?.disconnect();sheet?.destroy();updateEntry?.remove();card.remove();}};
 render();refresh();syncVisibility();
})();
