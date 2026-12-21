(() => {
 'use strict';
 const $=id=>document.getElementById(id),q=new URLSearchParams(location.search);
 const t=(zh,en)=>q.get('lang')==='en'?en:zh, text=(id,zh,en)=>{$(id).textContent=t(zh,en)};
 document.documentElement.lang=t('zh-CN','en');
 document.documentElement.dataset.theme=q.get('theme')==='dark'?'dark':'light';
 text('startup','正在准备轨迹回放…','Preparing replay…');
 // This script sets the language and theme before the larger deferred traces.
 // DOMContentLoaded runs once all deferred scripts have finished or failed.
 document.addEventListener('DOMContentLoaded',()=>{
  try{
   initialize();
   $('startup').hidden=true;
   $('link').disabled=false;
   $('replay').removeAttribute('inert');
  }catch{
   $('startup').dataset.error='true';
   text('startup','轨迹回放未能加载，请关闭后重新打开。','Replay could not load. Close and reopen this window.');
  }
  $('replay').setAttribute('aria-busy','false');
 },{once:true});
 function initialize(){
 const {traces,parse,at}=WujiOffline,model=$('model'),joint=$('joint'),range=$('seek'),nid=$('nid');
 const names=t(['拇指','食指','中指','无名指','小指'],['Thumb','Index','Middle','Ring','Little']);
 for(const [i,trace] of traces.entries()){
  const h=trace.profile.startsWith('hand1')?'Hand 1':'Hand 2 beta2',side=trace.profile.endsWith('left')?t('左手','Left'):t('右手','Right');
  model.add(new Option((trace.glove?t('合成手套 → ','Synthetic glove → '):'')+h+' · '+side,i));
 }
 for(let j=0;j<20;j++)joint.add(new Option(names[j>>2]+' · J'+(j%4),j));
 joint.value='6';
 text('modelLabel','离线模型与输入','Model & input');text('jointLabel','观察关节','Observed joint');
 text('drop','模拟掉线','Simulate loss');text('localFile','反馈记录','Feedback log');
 text('nodeLabel','实测通道（NID / 索引）','Channel (NID / index)');text('clear','清除','Clear');text('export','导出轨迹 JSON','Export trace JSON');
 text('importTitle','对比本地实测记录','Compare a local recording');
 text('instructions','选择工作台采集的 feedback.jsonl（最多 32 MB）。按首帧对齐前 4 秒，手动核对型号、侧别、关节、方向与零位。实测曲线为原始角度，缺失帧留空。','Select feedback.jsonl (up to 32 MB). Aligned to the first frame for 4 seconds. Verify model, side, joint, direction and zero offset. Raw angles only. Gaps are left blank.');
 $('seek').setAttribute('aria-label',t('回放时间','Playback time'));
 $('hand').setAttribute('aria-label',t('模型关节与末端投影','Model joints and endpoints'));
 $('plot').setAttribute('aria-label',t('四秒关节角轨迹','Four seconds of joint angles'));
 let state='idle',running=false,raf=0,origin=0,revision=0,series=new Map(),points=[],bounds=[],data=[],low=0,high=0;
 const deg=x=>x*180/Math.PI,angle=x=>x.toFixed(1)+'°',trace=()=>traces[model.selectedIndex];
 function prepare(){
  const src=trace(),j=joint.selectedIndex,left=src.profile.endsWith('left'),h1=src.profile.startsWith('hand1');
  points=src.frames.map(row=>Array.from({length:25},(_,n)=>{
   const [x,y,z]=row.slice(n*3,n*3+3);
   return h1?[y*.84+x*.54,-z*.98+x*.17]:[x*(left?-.84:.84)+y*.54,z*.98+y*.17];
  }));
  const all=points.flat().concat([[0,0]]),xs=all.map(p=>p[0]),ys=all.map(p=>p[1]);
  bounds=[Math.min(...xs),Math.max(...xs),Math.min(...ys),Math.max(...ys)];
  data=src.frames.map((row,i)=>{
   const raw=nid.value===''?null:at(series.get(Number(nid.value)),(i+1)*.02);
   return [deg(row[75+j]/1e5),deg(row[95+j]/1e5),raw===null?null:deg(raw)];
  });
  const values=data.flat().filter(Number.isFinite);
  low=Math.floor(Math.min(0,...values)/5)*5;high=Math.max(5,Math.ceil(Math.max(...values)/5)*5);
  render();
 }
 function surface(id){
  const a=$(id),w=a.clientWidth,h=a.clientHeight,d=Math.min(devicePixelRatio||1,2);
  if(a.width!==Math.round(w*d)||a.height!==Math.round(h*d)){a.width=Math.round(w*d);a.height=Math.round(h*d)}
  const c=a.getContext('2d');c.setTransform(d,0,0,d,0,0);c.clearRect(0,0,w,h);c.lineCap='round';c.lineJoin='round';
  function line(path,color,width=1,dash=[]){
   c.beginPath();c.strokeStyle=color;c.lineWidth=width;c.setLineDash(dash);let continuous=false;
   for(const p of path){if(!p){continuous=false;continue}if(continuous)c.lineTo(...p);else c.moveTo(...p);continuous=true}
   c.stroke();c.setLineDash([]);
  }
  function dot(p,size,color){c.beginPath();c.arc(...p,size,0,Math.PI*2);c.fillStyle=color;c.fill()}
  return {w,h,c,line,dot};
 }
 const style=getComputedStyle(document.documentElement),[blue,coral,mint,muted,line,paper,ink]=['blue','coral','mint','dim','line','paper','ink'].map(k=>style.getPropertyValue('--'+k).trim());
 function render(){
  const i=range.valueAsNumber,j=joint.selectedIndex,hand=surface('hand'),[l,r,u,b]=bounds;
  const scale=Math.min((hand.w-32)/(r-l),(hand.h-32)/(b-u));
  const xy=([x,y])=>[hand.w*.5+(x-(l+r)*.5)*scale,hand.h*.5+(y-(u+b)*.5)*scale];
  const coords=points[i].map(xy),wrist=xy([0,0]);
  hand.line([wrist,coords[0],coords[5],coords[10],coords[15],coords[20],wrist],line,3);
  for(let k=0;k<5;k++){
   const finger=coords.slice(k*5,k*5+5),color=k===(j>>2)?blue:muted;
   hand.line([wrist,finger[0]],line,3);hand.line(finger,color,6);
   for(const p of finger){hand.dot(p,4.7,color);hand.dot(p,2,paper)}
  }
  const center=coords[(j>>2)*5+j%4];hand.dot(center,8,blue);hand.dot(center,4,paper);hand.dot(wrist,6,muted);
  const chart=surface('plot'),{c,w,h}=chart,X=n=>44+(w-58)*n/199,Y=v=>10+(h-35)*(high-v)/(high-low);
  c.font='12px system-ui';c.textBaseline='middle';c.textAlign='right';
  for(const n of [low,(high+low)/2,high]){chart.line([[X(0),Y(n)],[X(199),Y(n)]],line);c.fillStyle=muted;c.fillText(n+'°',X(0)-5,Y(n))}
  c.textAlign='center';for(let n=0;n<=4;n++)c.fillText(n+'s',X(Math.max(0,n*50-1)),h-9);
  chart.line([[X(i),10],[X(i),h-25]],muted);
  for(const n of [1,0,2]){
   const color=[coral,blue,mint][n],path=data.map((d,index)=>d[n]===null?null:[X(index),Y(d[n])]);
   chart.line(path,color,n===1?2.6:1.7,n===0?[4,4]:[]);if(path[i])chart.dot(path[i],3.5,color);
  }
  $('time').value=((i+1)*.02).toFixed(2)+' / 4.00 s';
  const [target,sim,measured]=data[i];
  $('target').textContent=t('目标 ','Target ')+angle(target);
  $('sim').textContent=t('仿真 ','Sim ')+angle(sim);
  $('measured').textContent=nid.value===''?'':t('实测 ','Measured ')+(measured===null?'—':angle(measured));
  $('difference').textContent=t('仿真跟踪偏差 ','Simulation tracking error ')+angle(Math.abs(sim-target));
 }
 function controls(){
  const connected=state==='connected';
  $('link').textContent=connected?t('断开模拟','Disconnect'):state==='lost'?t('重新连接','Retry'):t('模拟连接','Connect');
  $('drop').disabled=$('play').disabled=range.disabled=!connected;
  $('status').dataset.lost=String(state==='lost');
  $('status').textContent=state==='lost'?t('模拟链路中断，回放已停止。重新连接后需手动播放。','Link lost. Reconnect and press Play to restart.'):connected?t('虚拟设备已连接 · 仅离线回放','Virtual device connected · offline playback only'):t('静态预览 · 虚拟设备未连接','Static preview · virtual device disconnected');
  $('play').textContent=running?t('暂停','Pause'):range.value==='199'?t('重播','Replay'):t('播放','Play');
  $('source').textContent=trace().glove?t('SDK 2026.12.7 合成手套输入 · MuJoCo · 50 Hz','Synthetic SDK 2026.12.7 input · MuJoCo · 50 Hz'):t('预设动作 · MuJoCo · 50 Hz','Preset · MuJoCo · 50 Hz');
 }
 function stop(){running=false;cancelAnimationFrame(raf)}
 function transition(next){stop();state=next;if(next!=='lost')range.value=0;controls();render()}
 $('link').onclick=event=>{
  if(event.detail>1)return;
  transition(state==='connected'?'idle':'connected');
 };
 $('drop').onclick=()=>transition('lost');
 function next(now){
  if(!running||state!=='connected')return;
  const i=Math.max(0,Math.min(199,Math.floor((now-origin)/20)));
  if(i!==range.valueAsNumber){range.value=i;render()}
  if(i===199){stop();controls()}else raf=requestAnimationFrame(next);
 }
 $('play').onclick=()=>{
  if(state!=='connected')return;
  if(running)stop();
  else{if(range.value==='199'){range.value=0;render()}running=true;origin=performance.now()-range.valueAsNumber*20;raf=requestAnimationFrame(next)}
  controls();
 };
 range.oninput=()=>{stop();controls();render()};
 function reset(clear=true){
  revision++;series=new Map();nid.replaceChildren(new Option(t('选择电机','Choose NID'),''));nid.disabled=true;
  if(clear)$('file').value='';$('message').textContent='';
 }
 model.onchange=()=>{reset();stop();state='idle';range.value=0;controls();prepare()};
 joint.onchange=()=>{nid.value='';prepare()};
 nid.onchange=prepare;
 $('clear').onclick=()=>{reset();prepare()};
 $('file').onchange=async()=>{
  reset(false);prepare();const ticket=revision,file=$('file').files[0];if(!file)return;
  try{
   if(file.size>32*1024*1024)throw Error('limit');
   const raw=await file.text();if(ticket!==revision)return;
   series=parse(raw);
   for(const n of [...series.keys()].sort((a,b)=>a-b))nid.add(new Option(t('通道 ','Channel ')+n,n));
   nid.disabled=false;text('message','已在本地读取。请选择反馈通道，一代手使用数组索引。','Loaded locally. Choose a channel. Hand 1 uses array indices.');
  }catch{if(ticket===revision)text('message','记录超限或格式无效。请检查时间戳和关节数据。','Recording too large or invalid. Check timestamps and joints.')}
 };
 $('export').onclick=()=>{
  const src=trace(),payload={format:'wuji.offline.v1',source:src.glove?'synthetic_sdk_glove':'synthetic_preset',profile:src.profile,
   model:src.profile.startsWith('hand2')?'Hand 2 beta2':'Hand 1',units:'rad',joint_order:'MJCF actuator index 0..19',simulation_only:true,
   samples:src.frames.map((row,i)=>({t_s:(i+1)/50,target:row.slice(75,95).map(x=>x/1e5),position:row.slice(95).map(x=>x/1e5)}))};
  const a=document.createElement('a');a.href=URL.createObjectURL(new Blob([JSON.stringify(payload)],{type:'application/json'}));
  a.download='simulation-'+src.profile+'.json';a.click();setTimeout(()=>URL.revokeObjectURL(a.href),30000);
 };
 reset();controls();prepare();new ResizeObserver(render).observe($('hand'));
 document.addEventListener('visibilitychange',()=>{if(document.hidden){stop();controls()}});
 }
})();
