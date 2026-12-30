'use strict';
// Synthetic read-only UI states. No local service, network, SDK or browser required.
const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs'),vm=require('node:vm'),path=require('node:path');
const script=fs.readFileSync(path.join(__dirname,'web','connection_progress.js'),'utf8');
const serial='HW-100',requestId='a'.repeat(32),attempt='b'.repeat(32),profile='hand2_left';
const hand={mode:'hand',kind:'hand',serial,session:1};
const glove={mode:'teleoperation',kind:'glove',serial:'GW-200',session:2,user_id:'private',profile};
const idle=()=>({csrf:'service',official_viz:{network_revision:1},device_profile:{id:profile},
 connection_switch:{busy:false,phase:'idle',current_owner:null}});
function report(o=hand,id=requestId){
 const s=idle(),target={mode:o.mode,serial:o.serial,profile:o.mode==='hand'?profile:o.profile,user_id:o.user_id};
 s.connection_switch={busy:false,phase:'connected',current_owner:o,request_id:id,attempt_id:attempt,target,
  receipt:{version:1,request_id:id,attempt_id:attempt,target:{...target},sdk_session:o.mode==='teleoperation'?o.session:null}};
 if(o.mode==='hand')Object.assign(s,{connection:'connected',session_generation:o.session,device_id:o.serial,
  identified_device:{source:'sdk_identity',serial:o.serial,profile},stale:false,metrics:{age_ms:6},
  latest:{seq:1,joints:Array.from({length:20},(_,nid)=>({nid,position_rad:0}))}});
 if(o.mode==='teleoperation')s.glove={connection:'receiving',busy:true,glove_serial:o.serial,session_id:o.session,
  profile,user:{user_id:o.user_id},stream:{age_ms:11,timeout_ms:250,frames:2,seq:1,q:Array(20).fill(0),fresh:true,retarget_hz:61}};
 if(o.mode==='official')Object.assign(s.official_viz,{active:true,phase:'running',session_id:o.session,reported_device:{sn:o.serial}});
 return s;
}
function rig(){
 let now=0,selected,inventory=null;
 const listeners={},listen=(name,cb)=>(listeners[name]??=[]).push(cb);
 const event=(name,detail)=>listeners[name]?.forEach(fn=>fn({detail}));
 class Node {
  children=[];dataset={};textContent='';
  append(...nodes){this.children.push(...nodes);}
  setAttribute(key,value){this[key]=value;}
  text(){return this.hidden?'':[this.textContent,...this.children.map(c=>c.text())].join(' ');}
 }
 const hosts={main:new Node(),hand:new Node(),glove:new Node()};
 const document={addEventListener:listen,getElementById:id=>id==='device-inventory'?hosts.main:null,
  querySelector:q=>q.includes('glove')?hosts.glove:q.includes('feedback')?hosts.hand:null,createElement:()=>new Node()};
 const window={addEventListener:listen,WujiLocale:{lang:'en'},WujiDeviceInventory:{
  snapshot:()=>inventory,selection:()=>selected}};
 vm.runInNewContext(script,{document,window,performance:{now:()=>now},Date});
 const state=(value,ms=0)=>{now+=ms;event('console-state',value);};
 state(idle());
 return {state,event,document,window,text:(where='main')=>hosts[where].text().trim(),
  select(row){selected=row;inventory={devices:[row],ttl_s:30};event('device-inventory-update',inventory);},
  start(o=hand,id=requestId){event('connection-progress-start',{mode:o.mode,serial:o.serial,requestId:id});}};
}
test('selection hides idle timing on the device page until opening, including an existing owner',()=>{
 const r=rig(),panel=r.document.getElementById('device-inventory').children[0];
 r.select({kind:'hand',serial,source:'official_cli',selectable:true});
 assert.equal(panel.dataset.selectionOnly,'true');
 r.start();assert.equal(panel.dataset.selectionOnly,'false');
 const other=rig();other.state(report());
 const attrs=other.document.getElementById('device-inventory').children[0].dataset;
 assert.equal(attrs.selectionOnly,'false');
 assert.equal(attrs.showTiming,'false');
 other.select({kind:'hand',serial});assert.equal(attrs.sameDevice,'true');
 other.select({kind:'hand',serial:'another'});assert.equal(attrs.sameDevice,'false');
});
test('passive discovery shows a real timestamp, never a fabricated duration or a connection',()=>{
 const r=rig();assert.equal(r.text(),'');
 const row={kind:'hand',serial,source:'official_cli',last_seen:Date.now()/1000-1,stale:false,selectable:true};
 r.select(row);assert.match(r.text(),/\d\d:\d\d:\d\d/);assert.doesNotMatch(r.text(),/ ms|Receiving/);
 for(const bad of [{last_seen:Date.now()/1000+30},{stale:true},{source:'sdk_identity'},{conflict:true}]){
  r.select({...row,...bad});assert.doesNotMatch(r.text(),/\d\d:\d\d:\d\d/);
 }
});
test('open and first fresh frame are separate observations, each relative to request',()=>{
 const r=rig();r.start();const s=report();s.stale=true;r.state(s,120);
 assert.match(r.text('hand'),/120 ms/);assert.doesNotMatch(r.text(),/Receiving/);
 s.stale=false;s.latest.joints=[];r.state(s,30);assert.doesNotMatch(r.text(),/150 ms/);
 r.state(report(),50);r.state(report(),80);assert.match(r.text(),/120 ms.*200 ms/);assert.doesNotMatch(r.text(),/280 ms/);
 assert.equal(r.text('glove'),'');
});
test('no timing attached to a preexisting connection or a switch that kept the same session',()=>{
 const r=rig();r.state(report());assert.match(r.text(),/Receiving/);assert.doesNotMatch(r.text(),/\d+ ms/);
 r.start();r.state(report(),120);assert.doesNotMatch(r.text(),/120 ms/);
});
test('feedback observed before the final receipt is held until confirmed for this same session',()=>{
 const r=rig();r.start(glove);
 const connecting=report(glove);Object.assign(connecting.connection_switch,{busy:true,phase:'connecting',receipt:null});
 r.state(connecting,124);assert.match(r.text(),/Opening/);assert.doesNotMatch(r.text(),/Receiving/);
 r.state(report(glove),120);assert.match(r.text(),/124 ms.*124 ms/);assert.doesNotMatch(r.text(),/244 ms/);
 const replaced=rig();replaced.start(glove);replaced.state(connecting,161);
 replaced.state(report({...glove,session:3}),100);assert.doesNotMatch(replaced.text(),/161 ms|261 ms/);
});
test('mismatched selected profile and receipt cannot time a different side',()=>{
 const r=rig();r.start();const wrong=report();wrong.connection_switch.receipt.target.profile='hand2_right';
 r.state(wrong,341);assert.doesNotMatch(r.text(),/341 ms/);
});
test('a provisional observation cannot survive an intervening change of wearer',()=>{
 const r=rig();r.start(glove);const s=report(glove);
 Object.assign(s.connection_switch,{busy:true,phase:'connecting',receipt:null});
 r.state(s,123);
 const next=structuredClone(s);next.connection_switch.target.user_id='different';r.state(next,100);
 r.state(report(glove),60);assert.doesNotMatch(r.text(),/123 ms|283 ms/);
});
test('locating another hand does not change which glove owns feedback and timings',()=>{
 const r=rig();r.start(glove);r.state(report(glove),122);
 r.select({kind:'hand',serial,source:'official_cli',last_seen:Date.now()/1000-1,stale:false,selectable:true});
 assert.match(r.text(),/GW-200.*122 ms.*1\/1.*HW-100/);assert.doesNotMatch(r.text('glove'),/HW-100/);
 assert.doesNotMatch(r.text(),/\d\d:\d\d:\d\d/);
 assert.equal(r.text('hand'),'');
});
test('replaced attempt during opening and stale completions cannot revive a timing',()=>{
 const r=rig(),s=report();r.start();
 Object.assign(s.connection_switch,{busy:true,phase:'connecting',current_owner:null,receipt:null});
 r.state(s,90);assert.match(r.text(),/Opening/);
 const next=report();next.connection_switch.receipt.attempt_id=next.connection_switch.attempt_id='d'.repeat(32);
 r.state(next,20);r.state(report(),60);assert.doesNotMatch(r.text(),/110 ms|170 ms/);
});
test('timings cannot cross a transaction, receipt, service, port, session or identity change',()=>{
 for(const change of [
  s=>s.csrf='new',s=>s.official_viz.network_revision++,s=>s.connection_switch.request_id='d'.repeat(32),
  s=>s.connection_switch.attempt_id='c'.repeat(32),s=>s.connection_switch.receipt.target.serial='OTHER',
  s=>s.connection_switch.receipt=null,s=>s.connection_switch.cancel_requested=true,
  s=>s.connection_switch.current_owner={...hand,session:++s.session_generation},
  s=>s.identified_device.profile='hand1_left',s=>s.connection_switch.current_owner=null
 ]){
  const r=rig();r.start();r.state(report(),103);assert.match(r.text(),/103 ms/);
  const next=report();change(next);r.state(next,5);assert.doesNotMatch(r.text(),/103 ms/,String(change));
  r.state(report(),9);assert.doesNotMatch(r.text(),/103 ms|117 ms/,String(change));
 }
});
test('failed attempts retire and fast explicit retries are timed independently',()=>{
 const r=rig();r.start();const failed=report();Object.assign(failed.connection_switch,{phase:'failed',error:'fail',receipt:null,current_owner:null});
 r.state(failed,80);assert.doesNotMatch(r.text(),/Receiving|80 ms/);
 const id='e'.repeat(32);r.start(hand,id);r.state(failed,10);r.state(report(hand,id),90);
 assert.match(r.text(),/100 ms/);assert.doesNotMatch(r.text(),/180 ms/);
 r.event('console-offline');assert.equal(r.text(),'');
});
test('glove counts status samples, never UI rerenders or unknown telemetry',()=>{
 const r=rig();r.start(glove);const s=report(glove);r.state(s,130);
 assert.match(r.text('glove'),/130 ms.*1\/1.*11 ms/);
 r.event('wuji-language');r.event('device-inventory-selection');r.state(s);
 assert.match(r.text(),/1\/1/);assert.doesNotMatch(r.text(),/private/);
 const stale=report(glove);stale.glove.stream.age_ms=300;r.state(stale,60);
 assert.match(r.text(),/1\/2/);assert.doesNotMatch(r.text(),/Receiving/);
 const unknown=report(glove);unknown.glove.stream.q=[null];r.state(unknown,10);
 assert.doesNotMatch(r.text(),/2\/3|Receiving/);
 r.window.WujiLocale.lang='zh';r.event('wuji-language');assert.match(r.text(),/手套/);
 for(let i=0;i<20;i++)r.state(report(glove),5);
 assert.match(r.text(),/20\/20/);
 r.state(report({...glove,user_id:'changed'}),10);assert.match(r.text(),/1\/1/);assert.doesNotMatch(r.text(),/130 ms/);
});
test('a different glove SDK session on a receipt cannot confirm this request',()=>{
 const r=rig();r.start(glove);const s=report(glove);s.connection_switch.receipt.sdk_session++;r.state(s,145);
 assert.doesNotMatch(r.text(),/145 ms/);
});
test('viewer reports a running session only, not SDK feedback',()=>{
 const r=rig(),viewer={...hand,mode:'official',session:'native'};r.start(viewer);r.state(report(viewer),123);
 assert.match(r.text(),/123 ms/);assert.match(r.text(),/Not reported/);assert.doesNotMatch(r.text(),/Receiving/);
});
test('hidden or offline gaps retire elapsed time and status samples',()=>{
 const r=rig();r.start(glove);r.state(report(glove),155);
 r.document.hidden=true;r.event('visibilitychange');assert.equal(r.text(),'');
 r.document.hidden=false;r.event('visibilitychange');r.state(report(glove),50);
 assert.doesNotMatch(r.text(),/155 ms|205 ms/);assert.match(r.text(),/1\/1/);
});
