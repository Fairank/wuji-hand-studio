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
 const {traces,jsonl,mcap,overlay,at}=WujiOffline,model=$('model'),joint=$('joint'),range=$('seek'),nid=$('nid');
 const names=t(['拇指','食指','中指','无名指','小指'],['Thumb','Index','Middle','Ring','Little']);
 for(const [i,trace] of traces.entries()){
  const h=trace.profile.startsWith('hand1')?'Hand 1':'Hand 2 beta2',side=trace.profile.endsWith('left')?t('左手','Left'):t('右手','Right');
  model.add(new Option((trace.glove?t('合成手套 → ','Synthetic glove → '):'')+h+' · '+side,i));
 }
 for(let j=0;j<20;j++)joint.add(new Option(names[j>>2]+' · J'+(j%4),j));
 joint.value='6';
 text('modelLabel','离线模型与输入','Model & input');text('jointLabel','观察关节','Observed joint');
 text('drop','模拟掉线','Simulate loss');text('localFile','导入 JSONL','Import JSONL');
 const simulation=$('simulation'),compare=$('compare-channel');
 $('local-import').hidden=parent!==globalThis;
 text('nodeLabel','实测通道','Channel');text('clear','清除记录','Clear recording');text('export','导出仿真 JSON','Export simulation JSON');
 text('importTitle','实测记录','Recording');
 text('simulation-title','仿真示例与对比 · 前 4 秒','Simulation and comparison · first 4 s');
 text('instructions','仿真只对比记录的前 4 秒。叠加前请核对手型、侧别、关节方向和零位。','Compare the first four seconds only. Verify model, side, joint direction and zero offset before comparing.');
 text('compare-name','叠加所选实测通道','Overlay selected channel');
 text('record-back','上一帧','Previous frame');text('record-next','下一帧','Next frame');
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
   const raw=!compare.checked||nid.value===''?null:at(series.get(Number(nid.value)),(i+1)*.02);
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
  $('measured').textContent=!compare.checked||nid.value===''?'':t('实测 ','Measured ')+(measured===null?'—':angle(measured));
  $('difference').textContent=t('仿真跟踪偏差 ','Simulation tracking error ')+angle(Math.abs(sim-target));
 }
 function controls(){
  const connected=state==='connected';
  $('link').textContent=connected?t('断开模拟','Disconnect'):state==='lost'?t('重新连接','Retry'):t('模拟连接','Connect');
  $('drop').disabled=$('play').disabled=range.disabled=!connected;
  $('status').dataset.lost=String(state==='lost');
  $('status').textContent=state==='lost'?t('模拟链路中断，回放已停止。重新连接后需手动播放。','Link lost. Reconnect and press Play to restart.'):connected?t('虚拟设备已连接 · 仅离线回放','Virtual device connected · offline playback only'):t('静态预览 · 虚拟设备未连接','Static preview · virtual device disconnected');
  $('play').textContent=running?t('暂停仿真','Pause simulation'):range.value==='199'?t('重播仿真','Replay simulation'):t('播放仿真','Play simulation');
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
  pauseLog();
  if(running)stop();
  else{if(range.value==='199'){range.value=0;render()}running=true;origin=performance.now()-range.valueAsNumber*20;raf=requestAnimationFrame(next)}
  controls();
 };
 range.oninput=()=>{stop();controls();render()};
 simulation.ontoggle=()=>{if(!simulation.open){stop();controls();}else render();};
 // The measured timeline uses recording timestamps. It never drives the
 // four-second simulated hand, and seeking never starts either player.
 const seek=$('record-seek'),play=$('record-play');
 seek.setAttribute('aria-label',t('实测回放进度','Recording position'));
 $('record-plot').setAttribute('aria-label',t('整段实测关节角','Recorded joint angle'));
 let log=null,channel=-1,playing=false,clock=0,started=0,cursor=0,linePoints=[],span=1,offset=0,inGap=false;
 const steps=[$('record-back'),$('record-next')];
 function pauseLog(){
  if(playing)cancelAnimationFrame(clock);
  playing=false;text('record-play','播放记录','Play recording');
 }
 function drawLog(gap=false){
  if(!log||channel<0)return;
  const index=seek.valueAsNumber,[time,q,values,units]=log.frames[index],duration=log.frames.at(-1)[0];
  inGap=gap;steps[0].disabled=index===0;steps[1].disabled=index===log.frames.length-1;
  const unit=units[channel],effort=values[channel],position=q[channel];
  const reading=!Number.isFinite(effort)?'—':effort.toFixed(3)+(unit==='A'?' A':unit==='N*m'?' N·m':t('（单位未知）',' (unit unknown)'));
  $('record-value').textContent=gap?t('帧缺失','Gap in recording'):
   t('角度 ','Angle ')+(Number.isFinite(position)?angle(deg(position)):'—')+' · '+
   (unit==='A'?t('电流 ','Current '):unit==='N*m'?t('力矩 ','Torque '):t('原始值 ','Raw '))+reading;
  const shown=gap?cursor:time;
  const timestamp=shown.toFixed(3)+' / '+duration.toFixed(3)+' s';
  $('record-time').value=timestamp;
  $('record-frame').textContent=t('帧 ','Frame ')+(index+1)+' / '+log.frames.length;
  seek.setAttribute('aria-valuetext',timestamp+' · '+$('record-value').textContent);
  const chart=surface('record-plot'),{c,w,h}=chart;
  const x=s=>52+(w-80)*s/(duration||1),y=p=>h-28-(h-44)*(p-offset)/span;
  c.font='11px system-ui';c.textBaseline='middle';c.fillStyle=muted;c.textAlign='right';
  for(const n of [0,.5,1]){
   const value=offset+n*span;
   chart.line([[x(0),y(value)],[w-28,y(value)]],line);
   c.fillText(angle(deg(value)),44,y(value));
  }
  c.textAlign='center';
  const ticks=w<440?2:4;
  for(let i=0;i<=(duration?ticks:0);i++){
   const stamp=duration*i/ticks;
   c.fillText(Number(stamp.toFixed(duration<1?3:2))+' s',x(stamp),h-10);
  }
  const path=linePoints.map(p=>p&&[x(p[0]),y(p[1])]);
  chart.line(path,mint,2);
  for(let i=0;i<path.length;i++)if(path[i]&&!path[i-1]&&!path[i+1])chart.dot(path[i],2,mint);
  chart.line([[x(shown),8],[x(shown),h-24]],muted,1,[3,3]);
  if(!gap&&Number.isFinite(position))chart.dot([x(time),y(position)],4,mint);
 }
 function selectChannel(){
  pauseLog();cursor=0;channel=log&&nid.value!==''?log.nids.indexOf(Number(nid.value)):-1;
  const selected=channel>=0;
  play.disabled=seek.disabled=!selected||log.frames.length<2;
  $('record-data').hidden=!selected;$('record-value').textContent='';seek.value=0;
  $('compare-label').hidden=!selected;
  for(const step of steps)step.disabled=true;
  series=selected?overlay(log,Number(nid.value)):new Map();
  if(!selected)return;
  const frames=log.frames;seek.max=frames.length-1;
  // Bound the chart to 400 groups of four points. Keep first, last and both
  // extrema of the valid samples, in frame order. Track gaps even when a
  // group's internal samples are omitted so no line can bridge missing data.
  const size=Math.ceil(frames.length/400);
  let min=Infinity,max=-Infinity,prior=null,segment=0,drawn=0;
  linePoints=[];
  for(let start=0;start<frames.length;start+=size){
   const end=Math.min(start+size,frames.length);
   let first,last,lo,hi;
   for(let i=start;i<end;i++){
    const [time,q]=frames[i],p=q[channel];
    if(!Number.isFinite(p)){prior=null;continue;}
    if(prior===null||time-prior>.1)segment++;
    prior=time;
    const point={i,time,p,segment};
    first??=point;last=point;
    if(!lo||p<lo.p)lo=point;
    if(!hi||p>hi.p)hi=point;
   }
   if(!first)continue;
   min=Math.min(min,lo.p);max=Math.max(max,hi.p);
   const selected=new Set([first,lo,hi,last]);
   for(const point of [...selected].sort((a,b)=>a.i-b.i)){
    if(drawn&&point.segment!==drawn)linePoints.push(null);
    linePoints.push([point.time,point.p]);drawn=point.segment;
   }
  }
  span=Math.max(0.02,max-min);
  offset=Number.isFinite(min)?(min+max-span)/2:-span/2;
  drawLog();
 }
 function advance(now){
  if(!playing)return;
  const frames=log.frames,previous=cursor;
  cursor=Math.min(frames.at(-1)[0],Math.max(cursor,(now-started)/1000));
  let i=seek.valueAsNumber;
  while(i+1<frames.length&&frames[i+1][0]<=cursor)i++;
  const gap=cursor-frames[i][0]>.1&&i<frames.length-1;
  if(i!==seek.valueAsNumber||gap!==inGap||(gap&&Math.floor(cursor*10)!==Math.floor(previous*10))){seek.value=i;drawLog(gap);}
  if(i===frames.length-1)pauseLog();else clock=requestAnimationFrame(advance);
 }
 play.onclick=event=>{
  if(!log||channel<0||event.detail>1)return;
  if(playing){pauseLog();return;}
  stop();controls();
  if(seek.valueAsNumber===log.frames.length-1){seek.value=0;cursor=0;drawLog();}
  started=performance.now()-cursor*1000;playing=true;
  text('record-play','暂停记录','Pause recording');clock=requestAnimationFrame(advance);
 };
 seek.oninput=()=>{pauseLog();cursor=log?.frames[seek.valueAsNumber]?.[0]??0;drawLog();};
 steps.forEach((button,i)=>{button.onclick=()=>{
  if(!log||channel<0)return;
  seek.value=Math.max(0,Math.min(log.frames.length-1,seek.valueAsNumber+(i?1:-1)));
  seek.oninput();
 };});
 $('record-plot').onclick=event=>{
  if(!log||channel<0)return;
  const rect=$('record-plot').getBoundingClientRect();
  const ratio=Math.min(1,Math.max(0,(event.clientX-rect.left-52)/Math.max(1,rect.width-80)));
  seek.value=WujiOffline.nearest(log.frames,ratio*log.frames.at(-1)[0]);seek.oninput();
  seek.focus({preventScroll:true});
 };
 function reset(clear=true){
  log=null;selectChannel();linePoints=[];$('record-name').textContent='';$('record-time').value='';
  revision++;series=new Map();nid.replaceChildren(new Option(t('选择电机','Choose NID'),''));nid.disabled=true;
  if(clear)$('file').value='';
  $('clear').disabled=true;$('record-frame').textContent='';
  text('message','选择记录文件后可按通道回放。','Choose a recording to inspect its channels.');
 }
 // Changing the comparison target cannot silently pair a different joint
 // or discard the independently loaded recording.
 model.onchange=()=>{compare.checked=false;stop();state='idle';range.value=0;controls();prepare()};
 joint.onchange=()=>{compare.checked=false;prepare()};
 compare.onchange=prepare;
 nid.onchange=()=>{selectChannel();prepare()};
 $('clear').onclick=()=>{reset();prepare();simulation.open=true;$('simulation-title').focus?.();};
 function load(recording){
  stop();controls();log=recording;compare.checked=true;simulation.open=false;
  for(const n of [...log.nids].sort((a,b)=>a-b))nid.add(new Option(t('通道 ','Channel ')+n,n));
  nid.disabled=false;$('clear').disabled=false;
  $('record-name').textContent=[log.format,log.serial,log.frames.length+t(' 帧',' frames'),log.frames.at(-1)[0].toFixed(3)+' s'].filter(Boolean).join(' · ');
  text('message','按 NID 选择通道，一代手使用数组索引。未核验单位时仅显示原始值。','Choose a channel by NID or Hand 1 index. Unverified readings have no units.');
  if(document.hasFocus?.()!==false)nid.focus({preventScroll:true});
 }
 addEventListener('message',event=>{
  if(parent===globalThis||event.source!==parent||event.origin!==location.origin)return;
  if(event.data?.type==='wuji-jsonl.v1'&&event.data.blob instanceof Blob)return readJsonl(event.data.blob);
  if(event.data?.type!=='wuji-recording.v1')return;
  reset();prepare();
  try{load(mcap(event.data.recording));}
  catch{text('message','MCAP 记录无效，请重新选择。','Invalid MCAP recording. Choose another file.');}
 });
 $('file').onchange=()=>readJsonl($('file').files[0]);
 async function readJsonl(file){
  if(!file)return;
  reset(false);prepare();const ticket=revision;
  $('clear').disabled=false;
  text('message','正在读取 JSONL…','Reading JSONL…');
  try{
   if(file.size>32*1024*1024)throw Error('limit');
   const raw=await file.text();if(ticket!==revision)return;
   load(jsonl(raw));
  }catch{if(ticket===revision){reset();text('message','记录超限或格式无效。请检查时间戳和关节数据。','Recording too large or invalid. Check timestamps and joints.')}}
 }
 $('export').onclick=()=>{
  const src=trace(),payload={format:'wuji.offline.v1',source:src.glove?'synthetic_sdk_glove':'synthetic_preset',profile:src.profile,
   model:src.profile.startsWith('hand2')?'Hand 2 beta2':'Hand 1',units:'rad',joint_order:'MJCF actuator index 0..19',simulation_only:true,
   samples:src.frames.map((row,i)=>({t_s:(i+1)/50,target:row.slice(75,95).map(x=>x/1e5),position:row.slice(95).map(x=>x/1e5)}))};
  const a=document.createElement('a');a.href=URL.createObjectURL(new Blob([JSON.stringify(payload)],{type:'application/json'}));
  a.download='simulation-'+src.profile+'.json';a.click();setTimeout(()=>URL.revokeObjectURL(a.href),30000);
 };
 reset();controls();prepare();new ResizeObserver(render).observe($('hand'));
 new ResizeObserver(()=>drawLog(inGap)).observe($('record-plot'));
 document.addEventListener('visibilitychange',()=>{if(document.hidden){pauseLog();stop();controls()}});
 }
})();
