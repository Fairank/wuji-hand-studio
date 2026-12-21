/* Run the actual main preview, with a synthetic clock and no transport or GL. */
'use strict';
const assert=require('node:assert/strict'),test=require('node:test'),vm=require('node:vm');
const source=require('node:fs').readFileSync(require('node:path').join(__dirname,'web/visual.js'),'utf8');

function fixture(mode='glove_preview'){
 const listeners={},nodes=new Map(),timers=new Map(),reads=[],draws=[],decodes=[];
 const location={hash:'#virtual-glove',search:''};
 const state={csrf:'test-service',connection:'disconnected',view_source:'glove',device_profile:{id:'hand2_left'},mapping:[],
  glove:{connection:'receiving',busy:true,glove_serial:'WG_SYNTH',session_id:8,user:{user_id:'synthetic'},profile:'hand2_left',stream:{fresh:true}}};
 const response={mode,image:'data:synthetic-A',decode:3,age:5};
 let now=0,id=0,rows=0;
 class Element{
  constructor(){this.dataset={};this.classList={toggle(){},remove(){}};this.children=[];this.style={};this.textContent='';}
  append(...values){this.children.push(...values);}
  replaceChildren(...values){this.children=values;if(this===get('joint-detail-body'))rows++;}
  setAttribute(k,v){this[k]=v;}
  getAttribute(k){return this[k];}
  removeAttribute(k){delete this[k];}
  getClientRects(){return [1];}
  closest(q){return q==='#page-glove'&&document.body.dataset.page==='glove'?get('page-glove'):null;}
  querySelector(){return get('screen');}
  addEventListener(){}
  add(option){this.append(option);}
 }
 function get(key){if(!nodes.has(key))nodes.set(key,new Element());return nodes.get(key);}
 const visible=get('pose-image');
 Object.defineProperty(visible,'src',{configurable:true,get(){return this.url;},set(value){
  this.url=value;this.naturalWidth=760;this.complete=true;draws.push([now,value]);
 }});
 visible.removeAttribute=k=>{if(k==='src'){visible.url=null;visible.complete=false;visible.naturalWidth=0;}};
 const listen=(name,cb)=>{listeners[name]=cb;};
 const emit=(name,detail)=>listeners[name]({detail});
 const document={documentElement:{lang:'en'},body:{dataset:{page:'glove'}},hidden:false,getElementById:get,
  addEventListener:listen,createElement:()=>new Element()};
 const window={addEventListener:listen};
 const setTimer=(fn,ms=0)=>{timers.set(++id,{fn,at:now+ms});return id;};
 const wait=ms=>new Promise(resolve=>setTimer(resolve,ms));
 const context={document,window,location,performance:{now:()=>now},AbortController,AbortSignal,URLSearchParams,
  setTimeout:setTimer,clearTimeout:key=>timers.delete(key),queueMicrotask,getComputedStyle:()=>({visibility:'visible'}),
  Option:class{},ResizeObserver:class{observe(){}},
  Image:class{decode(){decodes.push(this.src);return wait(response.decode);}},
  fetch:async url=>{
   reads.push(now);
   const meta={ready:true,mode:response.mode,device_profile:state.device_profile.id,view_source:state.view_source,
    joints:Array.from({length:20},(_,index)=>({index,label:'J'+index,nid:index,status:'demo'})),feedback:{}};
   if(meta.mode==='glove_preview'){
    const g=state.glove;
    Object.assign(meta,{frame_age_ms:response.age,frame_timeout_ms:250,glove_seq:reads.length,
     target_frame:{source:'official_sdk',profile:g.profile,bridge_session_id:g.session_id,glove_serial:g.glove_serial,
      sdk_user_id:g.user.user_id,source_seq:reads.length,source_target_sha256:'a'.repeat(64),source_context_sha256:'b'.repeat(64)}});
   }else if(meta.mode==='live'){
    meta.joints[0]={index:0,label:'J0',nid:0,status:'live',hz:125};
    meta.feedback.joint_rates=[{nid:0,host_hz:125}];
   }
   const payload={service_token:response.token||state.csrf,image:response.image,meta};
   await wait(2);return {ok:true,json:async()=>payload};
  }};
 vm.runInNewContext(source,context);
 const flush=async()=>{for(let n=0;n<20;n++)await Promise.resolve();};
 async function advance(until){
  await flush();
  for(let n=0;;n++){
   const first=[...timers].filter(([,t])=>t.at<=until).sort((a,b)=>a[1].at-b[1].at)[0];
   if(!first)break;
   assert(n<500,'bounded virtual frame requests');
   const [key,t]=first;timers.delete(key);now=t.at;t.fn();await flush();
  }
  now=until;
 }
 function publish(){emit('console-state',structuredClone(state));}
 if(mode==='virtual_idle')state.glove={busy:false,connection:'disconnected'};
 publish();
 return {reads,draws,decodes,state,response,advance,emit,get,location,document,publish,rows:()=>rows};
}

test('only the certified virtual source uses a 40ms request budget and avoids hidden joint work',async()=>{
 const f=fixture();await f.advance(8);const initial=f.rows();
 await f.advance(121);assert.deepEqual(f.reads,[0,40,80,120]);assert.equal(f.rows(),initial);
 assert.equal(f.draws.length,3);
 f.response.age=249;await f.advance(205);assert.equal(f.draws.length,4);
 await f.advance(219);assert.deepEqual(f.reads,[0,40,80,120,160,210]);
});
test('idle reuses only an intact matching image, preserving camera changes and service boundaries',async()=>{
 const f=fixture('virtual_idle');await f.advance(110);
 assert.deepEqual(f.reads,[0,50,100]);assert.equal(f.decodes.length,1);assert.equal(f.draws.length,1);
 f.response.image='data:camera-moved';await f.advance(158);assert.equal(f.decodes.length,2);
 f.get('pose-image').complete=false;await f.advance(210);assert.equal(f.decodes.length,3);
 f.state.csrf='new-service';f.publish();await f.advance(220);assert.equal(f.decodes.length,4);
 f.response.token='foreign-service';await f.advance(269);assert.equal(f.get('pose-image').src,null);
});
test('floating virtual panels keep their diagnostics and a nonvirtual glove view stays at 50ms',async()=>{
 const f=fixture();
 f.get('joint-grid').closest=()=>null;
 await f.advance(46);assert.deepEqual(f.reads,[0,40]);assert.equal(f.get('joint-detail-body').children.length,1);
 f.location.hash='#glove';f.emit('hashchange');
 await f.advance(149);assert.deepEqual(f.reads,[0,40,46,96,146]);
});
test('offline visibility changes cannot revive the previous service or its idle image',async()=>{
 const f=fixture('virtual_idle');await f.advance(10);
 f.emit('console-offline');f.emit('resize');await f.advance(107);
 assert.equal(f.draws.length,1);assert.equal(f.decodes.length,1);
 f.publish();await f.advance(118);assert.equal(f.draws.length,2);
});
test('a delayed idle reply cannot replace an active source, and an ended source cannot paint an old target',async()=>{
 const f=fixture();f.response.mode='virtual_idle';
 await f.advance(9);assert.equal(f.draws.length,0);
 f.response.mode='glove_preview';await f.advance(57);assert.equal(f.draws.length,1);
 // Even without a new service, serial or session, retire the target immediately.
 f.state.glove.busy=false;f.state.glove.connection='error';f.publish();
 assert.equal(f.get('pose-image').src,null);
 await f.advance(64);assert.equal(f.draws.length,1);
 f.response.mode='virtual_idle';await f.advance(116);assert.equal(f.draws.length,2);
 f.state.glove.busy=true;f.state.glove.connection='receiving';f.publish();
 assert.equal(f.get('pose-image').src,null);
 await f.advance(124);assert.equal(f.draws.length,2);
 f.response.mode='glove_preview';await f.advance(173);assert.equal(f.draws.length,3);
});
test('switching a visible source wakes now, clears feedback rows and never publishes an old decode',async()=>{
 const f=fixture();await f.advance(9);
 f.response.mode='live';f.state.connection='connected';f.state.view_source='feedback';
 f.location.hash='#feedback';f.document.body.dataset.page='feedback';f.publish();
 await f.advance(15);assert.deepEqual(f.reads,[0,9]);assert.equal(f.get('joint-detail-body').children.length,1);
 await f.advance(65);assert.deepEqual(f.reads,[0,9,59]);
 f.location.hash='#virtual-glove';f.document.body.dataset.page='glove';f.state.view_source='glove';
 f.response.mode='glove_preview';f.response.decode=30;f.publish();
 assert.equal(f.get('joint-detail-body').children.length,0);
 await f.advance(70);f.response.image='data:new-side';f.state.device_profile.id=f.state.glove.profile='hand2_right';f.publish();
 await f.advance(104);assert.equal(f.draws.length,4);assert.equal(f.draws.at(-1)[1],'data:new-side');
 f.document.hidden=true;f.emit('visibilitychange');await f.advance(205);assert.equal(f.reads.at(-1),70);
});
