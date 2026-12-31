/* Real Viewer UI, local synthetic snapshots and a controllable clock. */
'use strict';
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const test=require('node:test'),assert=require('node:assert/strict');
const source=fs.readFileSync(path.join(__dirname,'web','official_viz.js'),'utf8');
const serial='WG1_TEST',device={sn:serial,device_type:'wuji_glove'};
const session='a'.repeat(32),url='http://127.0.0.1:17001/?url=rerun%2Bhttp%3A%2F%2F127.0.0.1%3A17002%2Fproxy';
const live={active:true,supported:true,backend:'windows_native',phase:'running',device,reported_device:device,session_id:session,viewer_url:url};
const idle={active:false,supported:true,phase:'idle',backend:'windows_native'};
const turn=()=>new Promise(resolve=>setImmediate(resolve));
function fixture(){
 const listeners={},elements=[],reads=[],timers=new Map(),frames=[];
 function events(){return {
  addEventListener(k,fn){listeners[k]=fn;},removeEventListener(k){delete listeners[k];},
  dispatchEvent(e){listeners[e.type]?.(e);}
 };}
 function node(tag){
  const el={nodeType:1,dataset:{},textContent:'',value:'',setAttribute(){},removeAttribute(k){delete this[k];},
   append(){},after(){},prepend(){},replaceChildren(){},closest(){return {};},focus(){},remove(){this.removed=true;},
   getClientRects:()=>document.body.dataset.page==='connection'?[{}]:[],
   querySelector:key=>elements.find(x=>x.id===key.slice(1))||Object.assign(node(),{id:key.slice(1)}),
   addEventListener(k,fn){this['on'+k]=fn;}};
  elements.push(el);if(tag==='iframe'){
   el.sent=[];el.contentWindow={postMessage:(data,origin)=>el.sent.push({data,origin})};
   el.setAttribute=(key,value)=>{el[key]=value;};
   frames.push(el);
  }return el;
 }
 const document={...events(),body:node(),documentElement:node(),createElement:node,hidden:false};
 document.body.dataset.page='home';
 const window={...events()};window.parent=window;
 const location={origin:'http://127.0.0.1:19999',hash:'#home'};
 const emit=(type,detail)=>window.dispatchEvent({type,detail});
 const page=name=>{document.body.dataset.page=name;location.hash='#'+name;emit('workspace-page',name);};
 const status=(v=live,csrf='service',owner={mode:'official',kind:'glove',session:v.session_id,serial:v.device?.sn},transition={})=>
  emit('console-state',{csrf,official_viz:v,connection_switch:{...transition,current_owner:v.active?owner:null}});
 const use=()=>emit('device-inventory-use',{mode:'official',device:{...device,kind:'glove'}});
 class Observer{observe(){}disconnect(){}}
 const fetch=(endpoint,opts)=>new Promise(resolve=>{
  reads.push({endpoint,method:opts.method||'GET',finish:body=>resolve({ok:true,json:async()=>body})});
 });
 vm.runInNewContext(source,{window,document,location,fetch,URL,AbortSignal,queueMicrotask,Option:class{},
  getComputedStyle:()=>({visibility:'visible'}),MutationObserver:Observer,ResizeObserver:Observer,
  CustomEvent:class{constructor(type,opts){this.type=type;this.detail=opts?.detail;}},
  setInterval(){},clearInterval(){},setTimeout(fn,ms){timers.set(fn,ms);return fn;},clearTimeout(fn){timers.delete(fn);}});
 const panel=window.WujiOfficialViz.mount(node());
 const reply=async(data=live)=>{reads.at(-1).finish(data);await turn();};
 const message=(el,data,origin=new URL(el.src).origin,source=el.contentWindow)=>window.dispatchEvent({type:'message',data,origin,source});
 const timeout=ms=>{const fn=[...timers].find(([,delay])=>delay===ms)?.[0];assert.ok(fn,'missing '+ms+'ms timer');timers.delete(fn);fn();};
 return {window,document,status,use,page,emit,reply,panel,reads,frames,timers,message,timeout};
}

test('a directory click warms only its verified running session, reusing the frame on View and a quick return',async()=>{
 const f=fixture();f.status(idle);f.use();assert.equal(f.reads.length,0);
 f.status();f.status();assert.equal(f.reads.length,1);await f.reply();
 assert.equal(f.frames.length,1);const frame=f.frames[0];
 f.page('connection');await f.reply();f.page('home');f.page('connection');await f.reply();
 assert.equal(f.frames.length,1);assert.equal(frame.src,url);
 f.page('home');assert.equal(f.timers.size,1);
 for(const fn of [...f.timers.keys()])fn();
 f.status();assert.equal(frame.removed,true);assert.equal(f.frames.length,1);
 assert.ok(f.reads.every(r=>r.method==='GET'&&r.endpoint.startsWith('/api/official-viz?')));
});
test('an old status GET cannot delay a newly running Viewer until the next poll or revive a disconnected one',async()=>{
 const f=fixture();f.status(idle);f.page('connection');assert.equal(f.reads.length,1);
 f.status();f.status();await f.reply(idle);assert.equal(f.reads.length,2);await f.reply();
 assert.equal(f.frames.length,1);
 void f.panel.refresh();f.status(idle);assert.equal(f.frames[0].removed,true);
 await f.reply();assert.equal(f.frames.length,1);
});
test('hidden preloading needs a matching explicit request, exact owner, serial, session and top-level window',async()=>{
 for(const fault of ['none','serial','session','owner','nested','hidden','foreignPage']){
  const f=fixture();f.status(idle);if(fault!=='none')f.use();
  if(fault==='nested')f.window.parent={};
  if(fault==='hidden')f.document.hidden=true;
  if(fault==='foreignPage')f.page('settings');
  f.status(live,'service',fault==='owner'?null:undefined);
  if(f.reads.length)await f.reply(fault==='serial'?{...live,reported_device:{sn:'OTHER'}}:fault==='session'?{...live,session_id:'b'.repeat(32)}:live);
  assert.equal(f.frames.length,0,fault);
 }
});
test('navigation, privacy and session changes retire a live frame immediately and ignore late reads',async()=>{
 for(const close of [
  f=>f.status(idle),f=>f.status(live,'new'),f=>f.status({...live,session_id:'b'.repeat(32)}),
  f=>f.status({...live,phase:'stopping'}),f=>f.emit('console-offline'),f=>f.page('settings'),
  f=>f.panel.setTask('calibration'),f=>f.emit('device-inventory-selection',{device:{sn:'OTHER'}}),
  f=>{f.document.hidden=true;f.emit('visibilitychange');},f=>f.panel.destroy()
 ]){
  const f=fixture();f.status(idle);f.use();f.status();await f.reply();const frame=f.frames[0];
  void f.panel.refresh();close(f);assert.equal(frame.removed,true,String(close));await f.reply();
  assert.equal(f.frames.length,1,String(close));
 }
});
test('a discarded Viewer cannot reopen a cached port on return, and same-URL replacement needs new ownership',async()=>{
 const f=fixture();f.status(idle);f.use();f.status();await f.reply();
 f.page('settings');f.page('connection');assert.equal(f.frames.length,1);
 await f.reply();assert.equal(f.frames.length,2);
 const replacement={...live,session_id:'b'.repeat(32)};
 f.status(replacement);assert.equal(f.frames[1].removed,true);
 await f.reply(live);assert.equal(f.frames.length,2);
 void f.panel.refresh();await f.reply(replacement);assert.equal(f.frames.length,3);
 f.status(replacement,'service',null);assert.equal(f.frames[2].removed,true);
});
test('session cleanup avoids stale activation and the legacy controller still works when visible',async()=>{
 const f=fixture();f.status(idle);f.use();f.status();f.emit('console-offline');await f.reply();
 assert.equal(f.frames.length,0);
 const controller={active:true,supported:true,phase:'running',backend:'linux_controller',device,viewer_url:url};
 f.status(controller,'new-service',null);f.page('connection');await f.reply(controller);
 assert.equal(f.frames.length,1);
 f.page('home');assert.equal(f.frames[0].removed,true);assert.equal(f.timers.size,0);
});

const origin='http://127.0.0.1:17003',prepare=origin+'/prepare/'+'c'.repeat(32);
const starting={...idle,phase:'starting',busy:true,device:{...device,handedness:'right'},session_id:session};
const ticket={...starting,renderer_prepare_url:prepare};
async function prepareGlove(){
 const f=fixture();f.status(idle);f.use();f.status(starting);f.status(starting);
 assert.equal(f.reads.length,1);await f.reply(ticket);
 assert.equal(f.frames.length,1);const [node]=f.frames;
 assert.equal(node.hidden,true);assert.equal(node.src,prepare);assert.equal(node.sandbox,'allow-scripts allow-same-origin');
 assert.equal(node.referrerPolicy,'no-referrer');assert.notEqual(node.id,'ov-frame');assert.equal(node.sent.length,0);
 return f;
}
test('the same compiled iframe opens exactly once after both running reads, with only the verified session and theme',async()=>{
 const f=await prepareGlove(),[node]=f.frames;
 f.message(node,'READY');f.message(node,'WASM_READY');f.message(node,'WASM_READY');
 void f.panel.refresh();await f.reply(ticket);
 assert.equal(node.sent.length,0);f.status();assert.equal(node.sent.length,0);
 f.document.documentElement.dataset.theme='dark';await f.reply();
 assert.equal(f.frames.length,1);assert.equal(node.hidden,false);assert.equal(node.id,'ov-frame');assert.equal(node.src,prepare);
 assert.deepEqual(JSON.parse(JSON.stringify(node.sent)),[{data:{type:'OPEN',theme:'dark',session},origin}]);
 f.message(node,'READY','http://127.0.0.1:1');f.message(node,'READY',origin,{});
 assert.ok([...f.timers.values()].includes(2800));f.message(node,'READY');
 assert.ok(![...f.timers.values()].includes(2800));
 f.page('connection');await f.reply();f.status();assert.equal(f.frames.length,1);assert.equal(node.sent.length,1);
 f.panel.destroy();assert.equal(node.removed,true);assert.equal(f.timers.size,0);
});
test('visible connection view primes Windows gloves only and ignores stale reads or URLs from notifications',async()=>{
 const f=fixture();f.status(idle);f.page('connection');f.status({...ticket,renderer_prepare_url:'https://wrong.test'});
 await f.reply(ticket);assert.equal(f.frames.length,0);assert.equal(f.reads.length,2);await f.reply(ticket);
 const [node]=f.frames;assert.equal(node.src,prepare);assert.equal(node.hidden,true);
 f.message(node,'WASM_READY');f.status();await f.reply();assert.equal(node.sent.length,1);
 assert.ok(f.reads.every(r=>r.method==='GET'&&r.endpoint==='/api/official-viz?theme=light'));
});
test('no preparation on an unconfirmed start, unsafe ticket or another platform, side, serial or session',async()=>{
 for(const change of [{backend:'macos_native'},{active:true},{busy:false},{session_id:'invalid'},{supported:false},
  {device},{device:{...starting.device,device_type:'wuji_hand'}},{device:{...starting.device,sn:'WG1_OTHER'}},{error:'not ready'}]){
  const f=fixture();f.status(idle);f.use();f.status({...starting,...change});
  assert.equal(f.reads.length,0,JSON.stringify(change));
 }
 for(const change of [{device:{...device,handedness:'left'}},{session_id:'b'.repeat(32)},{device:{...starting.device,sn:'WG1_OTHER'}},
  ...[null,prepare+'?escape',prepare+'#fragment',prepare.replace('/prepare/','/api/'),prepare.replace('17003','99999'),
      prepare.replace('17003','19999'),prepare.replace('17003','1023'),prepare.replace('127.0.0.1','localhost'),
      prepare.replace('127.0.0.1','user@127.0.0.1')].map(renderer_prepare_url=>({renderer_prepare_url}))]){
  const f=fixture();f.status(idle);f.use();f.status(starting);await f.reply({...ticket,...change});
  assert.equal(f.frames.length,0,JSON.stringify(change));
 }
});
test('a replacement switch, ticket, or owner cannot promote an earlier module',async()=>{
 for(const change of ['attempt_id','request_id','ticket','owner']){
  const f=await prepareGlove(),[node]=f.frames;f.message(node,'WASM_READY');
  if(change==='ticket'){void f.panel.refresh();await f.reply({...ticket,renderer_prepare_url:origin+'/prepare/'+'a'.repeat(32)});}
  else if(change==='owner')f.status(live,'service',{mode:'official',kind:'hand',serial,session});
  else f.status(starting,'service',undefined,{[change]:'d'.repeat(32)});
  assert.equal(node.removed,true,change);
  f.status();await f.reply();assert.equal(node.sent.length,0);assert.equal(f.frames.length,2);assert.equal(f.frames[1].src,url);
 }
});
test('no waiting for a missing, late, failed, or untrusted compile notification',async()=>{
 for(const signal of ['absent','failed','error','differentWindow','differentOrigin','expired','wrongSide']){
  const f=await prepareGlove(),[node]=f.frames;
  if(signal==='differentWindow')f.message(node,'WASM_READY',origin,{});
  if(signal==='differentOrigin')f.message(node,'WASM_READY','https://wrong.test');
  if(signal==='failed')f.message(node,'WASM_FAILED');
  if(signal==='error')node.onerror();
  if(signal==='expired')f.timeout(10000);
  if(signal==='wrongSide')f.message(node,'WASM_READY');
  f.status();await f.reply(signal==='wrongSide'?{...live,reported_device:{...device,side:'left'}}:live);
  assert.equal(node.sent.length,0,signal);assert.equal(node.removed,true,signal);
  assert.equal(f.frames[1].src,url);f.message(node,'WASM_READY',origin);assert.equal(f.frames.length,2);
 }
});
test('OPEN failure falls back exactly once, removing the prepared frame before a direct viewer is created',async()=>{
 for(const signal of ['failed','timeout','error','throw']){
  const f=await prepareGlove(),[node]=f.frames;
  f.message(node,'WASM_READY');if(signal==='throw')node.contentWindow.postMessage=()=>{throw Error('gone');};
  f.status();await f.reply();
  if(signal==='timeout')f.timeout(2800);
  if(signal==='failed')f.message(node,'WASM_FAILED');
  if(signal==='error')node.onerror();
  assert.equal(node.removed,true);assert.equal(f.frames[1].src,url);
  f.message(node,'WASM_FAILED',origin);f.message(node,'READY',origin);node.onerror();
  void f.panel.refresh();await f.reply();assert.equal(f.frames.length,2,signal);
  assert.ok(![...f.timers.values()].includes(2800));
 }
});
test('invalidating a pending or opening renderer cancels all work, including delayed fallback',async()=>{
 for(const open of [false,true])for(const close of [
  f=>f.status(idle),f=>f.status(idle,'changed'),f=>f.emit('console-offline'),f=>f.page('settings'),
  f=>f.status({...starting,session_id:'b'.repeat(32)}),f=>f.status(live,'service',null),
  f=>f.panel.setTask('calibration'),f=>f.emit('device-inventory-selection',{device:{sn:'OTHER'}}),
  f=>{f.document.hidden=true;f.emit('visibilitychange');},f=>f.panel.destroy()
 ]){
  const f=await prepareGlove(),[node]=f.frames;f.message(node,'WASM_READY');
  if(open){f.status();await f.reply();}
  const fallback=[...f.timers].find(([,delay])=>delay===2800)?.[0];
  close(f);assert.equal(node.removed,true,String(close));fallback?.();
  f.message(node,'WASM_READY',origin);f.message(node,'WASM_FAILED',origin);
  assert.equal(f.frames.length,1,String(close));assert.equal(node.sent.length,open?1:0);
 }
});
