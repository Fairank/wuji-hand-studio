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
 let raf;
 for(const [,tag,attrs,id,content] of html.matchAll(/<(\w+)\b([^>]*\bid="([^"]+)"[^>]*)>([^<]*)/g)){
  nodes[id]={textContent:content,disabled:/\bdisabled\b/.test(attrs),inert:/\binert\b/.test(attrs),
   dataset:{},selectedIndex:0,value:tag==='input'?'0':'',clientHeight:180,clientWidth:300,
   setAttribute(k,v){this[k]=v;},removeAttribute(k){delete this[k];},
   add(){},replaceChildren(){},get valueAsNumber(){return Number(this.value);},
   click(detail=1){if(!this.disabled)this.onclick?.({detail});},
   getContext(){
    draws.push({id,locked:nodes.link.disabled,handler:typeof nodes.link.onclick});
    return canvas?new Proxy({},{get:()=>()=>{}}):null;
   }};
 }
 const document={getElementById:id=>nodes[id],documentElement:{dataset:{}},
  addEventListener(type,cb){listeners[type]=cb;}};
 const ctx=vm.createContext({document,location:{search:'?theme=dark&lang='+lang},URLSearchParams,
  Option:class{},ResizeObserver:class{observe(){}},devicePixelRatio:1,getComputedStyle:()=>({getPropertyValue:()=>''}),
  performance:{now:()=>0},requestAnimationFrame(cb){raf=cb;return 1;},cancelAnimationFrame(){raf=null;}});
 return {nodes,draws,document,advance:ms=>raf?.(ms),load(){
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
