'use strict';
const {test}=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const file=name=>fs.readFileSync(path.join(__dirname,'web',name),'utf8');
function lab(){
 const ctx={};
 for (const f of ['offline_traces.js','offline_model.js'])vm.runInNewContext(file(f),ctx);
 return ctx.WujiOffline;
}
test('the lab is opt-in, isolated and has no transport to a real device',()=>{
 const page=file('index.html'),entry=file('workbench_tools.js');
 assert.match(page,/workbench_tools\.js/);assert.doesNotMatch(page,/offline_traces|offline_lab\.html/);
 assert.match(entry,/sandbox.+allow-scripts/);assert.doesNotMatch(entry,/allow-same-origin/);
 assert.match(file('offline_lab.html'),/connect-src 'none'/);
 for(const f of ['offline_lab.js','offline_model.js'])assert.doesNotMatch(file(f),/fetch\(|XMLHttpRequest|WebSocket|postMessage|localStorage|pywebview|\/api\//);
});
test('five traces, separate hand generations and sides, measured radians, no fake 2.3',()=>{
 const m=lab();assert.equal(m.traces.length,5);
 for(const trace of m.traces){
  assert.match(trace.profile,/^hand[12]_(left|right)$/);assert.equal(trace.frames.length,200);
  for(const f of trace.frames){
   assert.equal(f.length,115);assert.ok(f.every(Number.isFinite));
  }
 }
 assert.equal(new Set(m.traces.map(x=>x.profile)).size,4);
});
test('measured overlay requires explicit nid, monotonic host times and finite unambiguous readings',()=>{
 const m=lab();
 const row=(host_s,joints=[{nid:31,position_rad:.25}])=>JSON.stringify({host_s,joints});
 const series=m.parse([row(120),row(120.02),row(120.25)].join('\n'));
 assert.equal(series.size,1);
 assert.equal(m.at(series.get(31),0),.25);
 assert.equal(m.at(series.get(31),.08),null);
 assert.equal(m.at(series.get(31),.3),null);
 for(const values of [[row(1),row(1)],[row(2),row(1)],[row(1),row(2,[])],[row(1),row(2,[{nid:31,position_rad:null}])],[row(1),row(2,[{nid:5,position_rad:1},{nid:5,position_rad:2}])],['{}','{}'],['oops']]){
  assert.throws(()=>m.parse(values.join('\n')));
 }
});
// Exercise the production deferred scripts in markup order, with no host or network.
function replay({lang='en',missing='',canvas=true}={}){
 const html=file('offline_lab.html'),nodes={},listeners={},draws=[];
 let raf,now=0;const plot=[];
 for(const [,tag,attrs,id,content] of html.matchAll(/<(\w+)\b([^>]*\bid="([^"]+)"[^>]*)>([^<]*)/g)){
  nodes[id]={textContent:content,disabled:/\bdisabled\b/.test(attrs),inert:/\binert\b/.test(attrs),
   dataset:{},selectedIndex:0,value:tag==='input'?'0':'',clientHeight:180,clientWidth:300,
   setAttribute(k,v){this[k]=v;},removeAttribute(k){delete this[k];},
   add(){},replaceChildren(){},get valueAsNumber(){return Number(this.value);},
   focus(){document.activeElement=this;},getBoundingClientRect(){return {left:0,width:this.clientWidth};},
   click(detail=1){if(!this.disabled)this.onclick?.({detail});},
   getContext(){
    draws.push({id,locked:nodes.link.disabled,handler:typeof nodes.link.onclick});
    return canvas?new Proxy({},{get:(_,key)=>(...args)=>{
     if(id==='record-plot'&&['arc','lineTo'].includes(key))plot.push([key,...args]);
    }}):null;
   }};
 }
 const document={getElementById:id=>nodes[id],documentElement:{dataset:{}},
  addEventListener(type,cb){listeners[type]=cb;}};
 const parent={},ctx=vm.createContext({document,parent,Blob,location:{origin:'http://127.0.0.1',search:'?theme=dark&lang='+lang},URLSearchParams,
  addEventListener(type,cb){listeners[type]=cb;},
  Option:class{},ResizeObserver:class{observe(){}},devicePixelRatio:1,getComputedStyle:()=>({getPropertyValue:()=>''}),
  performance:{now:()=>now},requestAnimationFrame(cb){raf=cb;return 1;},cancelAnimationFrame(){raf=null;}});
 return {nodes,draws,document,plot,advance:ms=>raf?.(ms),tick:ms=>{now=ms;raf?.(ms)},
  json:(blob,origin='http://127.0.0.1',source=parent)=>listeners.message?.({source,origin,data:{type:'wuji-jsonl.v1',blob}}),
  receive:(recording,source=parent)=>listeners.message?.({source,origin:'http://127.0.0.1',data:{type:'wuji-recording.v1',recording}}),load(){
  for(const [,src] of html.matchAll(/<script defer src="\/([^"]+)"/g)){
   if(src!==missing)vm.runInContext(file(src),ctx,{filename:src});
  }
  listeners.DOMContentLoaded?.();
 }};
}
test('replay is visibly loading and locked until both canvases and the handlers are ready',()=>{
 const f=replay(),{link,play,seek,drop,startup}=f.nodes;
 for(const button of [link,play,seek,drop])assert.equal(button.disabled,true);
 assert.match(startup.textContent,/准备/);assert.match(startup.textContent,/Preparing/);
 link.click();play.click();f.load();
 assert.deepEqual(f.draws.map(d=>d.id),['hand','plot']);
 assert.ok(f.draws.every(d=>d.locked&&d.handler==='function'));
 assert.equal(startup.hidden,true);assert.equal(f.document.documentElement.dataset.theme,'dark');
 assert.equal(link.disabled,false);assert.equal(play.disabled,true);
 link.click();assert.equal(play.disabled,false);play.click();f.advance(120);
 assert.ok(seek.valueAsNumber>0);
 drop.click();f.advance(180);assert.equal(play.disabled,true);
 link.click();assert.equal(play.disabled,false);assert.equal(seek.valueAsNumber,0);
 f.advance(240);assert.equal(seek.valueAsNumber,0);
});
test('MCAP replay reads frame-specific units, accepts only the parent and never starts itself',()=>{
 const f=replay({lang:'zh'});f.load();
 const data={serial:'TEST',nids:[1],frames:[[0,[.02],[.21],['A']],[1,[.38],[.031],[null]],[7,[.02],[.031],['N*m']]]};
 const {nid,'record-play':play,'record-seek':seek,'record-value':value}=f.nodes;
 f.receive(data,{});assert.equal(nid.disabled,true);
 f.receive(data);assert.equal(nid.disabled,false);assert.equal(play.disabled,true);
 nid.value='1';nid.onchange();assert.equal(play.disabled,false);
 assert.match(value.textContent,/0\.210 A/);assert.equal(seek.max,2);
 f.advance(1200);assert.equal(seek.valueAsNumber,0);
 play.click();f.advance(1000);assert.match(value.textContent,/0\.031.*未知/);assert.doesNotMatch(value.textContent,/N·m| A/);
 f.advance(7001);assert.match(value.textContent,/0\.031 N·m/);assert.equal(seek.valueAsNumber,2);
 f.nodes.clear.click();assert.equal(nid.disabled,true);assert.equal(value.textContent,'');
});
test('JSONL retains the whole log and keeps missing or contradictory mode evidence unitless',async()=>{
 const f=replay();f.load();
 const frames=[['mit',{effort_A:.11}],['mit_v2',{effort_A:null,effort_Nm:.22}],['off',{effort_raw:.33}],
  [undefined,{effort_A:.44}],['mit',{effort_Nm:.55}],['position',{effort_Nm:0}],['mit',{effort_A:.06}],
  ['mit_v2',{effort_Nm:.07}],['mit',{effort_A:.08}]];
 const raw=frames.map(([control_mode,effort],host_s)=>JSON.stringify({host_s,control_mode,
  effort_verified:host_s===6?undefined:host_s===7?false:host_s===8?'true':true,joints:[{nid:1,position_rad:.15,...effort}]})).join('\n');
 const {file,nid,'record-value':value,'record-seek':seek}=f.nodes;
 file.files=[{size:raw.length,text:async()=>raw}];await file.onchange();
 nid.value='1';nid.onchange();assert.equal(seek.max,8);
 const read=i=>{seek.value=i;seek.oninput();return value.textContent;};
 assert.match(read(0),/0\.110 A/);assert.match(read(1),/0\.220 N·m/);
 for(const i of [2,3,4])assert.doesNotMatch(read(i),/N·m| A\b/);
 assert.match(read(5),/0\.000 N·m/);
 for(const i of [6,7,8])assert.match(read(i),/0\.0\d0.*unknown/);
 let finish;file.files=[{size:2,text:()=>new Promise(resolve=>{finish=resolve;})}];
 const pending=file.onchange();f.nodes.clear.click();finish(raw);await pending;
 assert.equal(nid.disabled,true);assert.equal(value.textContent,'');
});
test('the parent file picker delivers a local JSONL blob, focuses the channel and folds the simulation',async()=>{
 const f=replay();f.load();
 const blob=new Blob([[0,.05,.1].map(host_s=>JSON.stringify({host_s,joints:[{nid:1,position_rad:host_s}]})).join('\n')]);
 const n=f.nodes;
 assert.ok(n['local-import'].hidden);
 await f.json(blob,'http://localhost:123');assert.equal(n.nid.disabled,true);
 await f.json(blob,undefined,{});assert.equal(n.nid.disabled,true);
 await f.json(blob);assert.equal(n.nid.disabled,false);assert.equal(f.document.activeElement,n.nid);
 assert.equal(n.simulation.open,false);assert.equal(n['record-play'].disabled,true);
 assert.match(n['record-name'].textContent,/JSONL/);
 n.nid.value='1';n.nid.onchange();assert.equal(n['record-back'].disabled,true);
 n['record-next'].click();assert.equal(n['record-seek'].valueAsNumber,1);
 n['record-next'].click();assert.equal(n['record-next'].disabled,true);
 n['record-back'].click();assert.equal(n['record-seek'].valueAsNumber,1);
 n['record-plot'].onclick({clientX:298});assert.equal(n['record-seek'].valueAsNumber,2);
 n.simulation.open=true;n.model.selectedIndex=2;n.model.onchange();n.joint.onchange();
 assert.equal(n['record-seek'].valueAsNumber,2);assert.equal(n.nid.value,'1');
 assert.equal(n['compare-channel'].checked,false);assert.equal(n.measured.textContent,'');
 n['record-play'].click();n.link.click();n.play.click();f.advance(80);
 assert.equal(n['record-seek'].valueAsNumber,0);assert.ok(n.seek.valueAsNumber>0);
 n.simulation.open=false;n.simulation.ontoggle();const held=n.seek.valueAsNumber;f.advance(130);
 assert.equal(n.seek.valueAsNumber,held);
});
test('sparse channels keep isolated samples without bridging missing frames or drawing unbounded traces',()=>{
 for(const count of [1701,50001]){
  const f=replay();f.load();
  const frames=Array.from({length:count},(_,i)=>[i*.005,[i%2 ? .2 : null],[null],[null]]);
  f.receive({serial:'TEST',nids:[1],frames});
  f.nodes.nid.value='1';f.nodes.nid.onchange();
  const dots=f.plot.filter(p=>p[0]==='arc');
  assert.ok(dots.length>300&&dots.length<=1602,'isolated samples '+dots.length);
  assert.equal(f.plot.filter(p=>p[0]==='lineTo').length,4,'only grid and cursor are continuous');
 }
});
test('changing a channel respects an explicit overlay opt-out',()=>{
 const f=replay();f.load();
 f.receive({serial:'TEST',nids:[1,2],frames:[[0,[.1,.2],[null,null],[null,null]]]});
 const n=f.nodes,check=n['compare-channel'];
 n.nid.value='1';n.nid.onchange();assert.equal(check.checked,true);
 check.checked=false;check.onchange();
 n.nid.value='2';n.nid.onchange();
 assert.equal(check.checked,false);assert.equal(n.measured.textContent,'');
});
test('paused playback resumes from elapsed time inside a missing interval and seeking resets that clock',()=>{
 const f=replay();f.load();
 f.receive({serial:'TEST',nids:[1],frames:[[0,[.1],[null],[null]],[1.6,[.2],[null],[null]]]});
 const {nid,'record-play':play,'record-seek':seek,'record-value':value}=f.nodes;
 nid.value='1';nid.onchange();play.click();f.tick(850);play.click();
 assert.match(value.textContent,/Gap/);f.tick(2200);play.click();f.tick(3120);
 assert.equal(seek.valueAsNumber,1);
 seek.value=0;seek.oninput();play.click();f.tick(3900);
 assert.equal(seek.valueAsNumber,0);
});
test('timeline clicks choose a real timestamp, including duplicate times and a sparse final interval',()=>{
 const {nearest}=lab(),frames=[[0],[.02],[.02],[.03],[6]];
 for(const [time,index] of [[0,0],[.02,1],[.029,3],[1.4,3],[5.99,4],[6,4]])assert.equal(nearest(frames,time),index);
});
test('a repeated click on the initial connection button cannot immediately undo the connection',()=>{
 const f=replay({lang:'zh'});f.load();
 const {link,play}=f.nodes;
 link.click(1);link.click(2);assert.equal(play.disabled,false);assert.equal(link.textContent,'断开模拟');
 link.click(0);assert.equal(play.disabled,true);assert.equal(link.textContent,'模拟连接');
});
test('missing data, model or canvas keeps the controls locked and gives a localized recovery hint',()=>{
 for(const failure of [{missing:'offline_traces.js'},{missing:'offline_model.js'},{canvas:false,lang:'zh'}]){
  const f=replay(failure);f.load();
  const {link,play,seek,startup}=f.nodes;
  link.click();assert.ok(link.disabled&&play.disabled&&seek.disabled);assert.ok(!startup.hidden);
  assert.match(startup.textContent,failure.lang==='zh'?/重新打开/:/reopen/i);
 }
});
test('health snapshot never combines device identity or reuses a stale firmware result',()=>{
 const ctx={};vm.runInNewContext(file('health_snapshot.js'),ctx);
 const device={sn:'testA',kind:'hand',generation:'hand2',selectable:true,last_seen:56,hardware_revision:'2.3'};
 const inv={devices:[device],ttl_s:5},fw={device,current_version:'3.2.0',phase:'up_to_date',checked_at:58};
 const view=(d=inv,m=fw)=>ctx.WujiHealth.read(d,m,60000);
 assert.equal(view().rows[0].version,'3.2.0');
 for(const bad of [{...device,sn:'testB'},{...device,generation:'hand1'},{...device,kind:'glove'}])assert.equal(view(inv,{...fw,device:bad}).rows[0].version,null);
 for(const bad of [{...device,stale:true},{...device,conflict:true},{...device,last_seen:20}])assert.equal(view({devices:[bad],ttl_s:5}).rows[0].version,null);
 assert.equal(view(inv,{...fw,busy:true}).rows[0].version,null);
 assert.equal(view(inv,{...fw,phase:'failed'}).rows[0].version,null);
});
