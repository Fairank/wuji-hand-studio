const test=require('node:test'),assert=require('node:assert/strict');
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const source=fs.readFileSync(path.join(__dirname,'web/live_physics_bridge.js'),'utf8');
const step=()=>new Promise(resolve=>setImmediate(resolve));
function harness(){
 const timers=new Map(),requests=[],document=new EventTarget(),win=new EventTarget();
 const input={mode:'auto',azimuth:0,elevation:0,amount:0,zoom:1},frames=[],states=[];
 let next=0,now=1;
 const ctx={window:win,document,AbortController,Uint8Array,performance:{now:()=>now},
  crypto:{getRandomValues:a=>a.fill(++next)},clearTimeout:id=>timers.delete(id),
  setTimeout:(fn,ms)=>{timers.set(++next,{fn,ms});return next},
  fetch:(url,opts)=>new Promise(resolve=>{
   const cmd=JSON.parse(opts.body);
   requests.push({...cmd,url,opts,finish:(args={})=>resolve({ok:true,json:async()=>({ok:true,session:cmd.session,jpeg:'pic',...args})})});
  })};
 win.WujiPhysicsView={create:(root,onChange)=>{
  ctx.change=onChange;
  return {status:value=>states.push(value),frame:frame=>frames.push(frame),values:()=>input,destroy:()=>states.push('dead')};
 }};
 vm.runInNewContext(source,ctx);
 const stream=win.WujiPhysicsBridge.start({},'token');
 const fire=()=>{
  assert.equal(timers.size,1);
  const [id,{fn,ms}]=timers.entries().next().value;timers.delete(id);now+=ms;fn();return ms;
 };
 return {requests,input,states,frames,change:ctx.change,fire,stream,timers,
  hide:value=>{document.hidden=value;document.dispatchEvent(new Event('visibilitychange'))},
  unload:()=>win.dispatchEvent(new Event('pagehide'))};
}
test('no overlapping frames, input coalesces, pause keeps the worker alive without rendering',async()=>{
 const h=harness();await step();
 const open=h.requests[0];assert.equal(open.action,'open');assert.equal(open.side,'right');
 assert.equal(open.url,'/api/live-physics');assert.equal(open.opts.headers['X-Console-Token'],'token');
 open.finish();await step();h.fire();
 for(let i=0;i<10;i++){h.input.amount=i/10;h.change({action:'input'})}
 assert.equal(h.requests.length,2);
 h.requests[1].finish();await step();assert.equal(h.fire(),42);assert.equal(h.requests[2].amount,.9);
 h.input.mode='paused';h.change({action:'input'});h.requests[2].finish();await step();h.fire();
 assert.equal(h.requests[3].mode,'paused');h.requests[3].finish();await step();
 assert.equal(h.fire(),8000);assert.equal(h.requests[4].action,'ping');
 h.input.mode='auto';h.change({action:'reset'});h.requests[4].finish();await step();h.fire();
 assert.equal(h.requests[5].reset,true);h.requests[5].finish();await step();h.fire();assert.equal(h.requests[6].reset,false);
 h.stream.destroy();h.requests.at(-1).finish();h.requests[6].finish();await step();assert.equal(h.timers.size,0);
});
test('late open cannot paint over a new side and stale frames cannot touch a hidden sheet',async()=>{
 const h=harness();await step();const first=h.requests[0];
 h.change({action:'side',side:'left'});await step();
 assert.equal(first.opts.signal.aborted,true);assert.equal(h.requests[1].action,'close');
 assert.equal(h.requests[1].session,first.session);
 h.requests[1].finish();await step();const left=h.requests[2];
 assert.equal(left.side,'left');assert.notEqual(left.session,first.session);
 left.finish();first.finish();await step();h.fire();h.hide(true);
 assert.equal(h.states.at(-1),'paused');
 h.requests[3].finish();h.requests[4].finish();await step();
 assert.equal(h.frames.length,0);assert.equal(h.timers.size,0);
 h.hide(false);await step();assert.notEqual(h.requests[5].session,left.session);
 h.unload();h.stream.destroy();h.hide(false);
 h.requests[5].finish();h.requests[6].finish();await step();
 assert.equal(h.requests.length,7);assert.equal(h.states.at(-1),'dead');assert.equal(h.timers.size,0);
});
test('wrong owner stops rendering until explicit retry with a fresh session',async()=>{
 const h=harness();await step();h.requests[0].finish();await step();h.fire();
 h.requests[1].finish({session:'wrong'});await step();
 assert.equal(h.states.at(-1),'error');assert.equal(h.frames.length,0);
 h.change({action:'retry'});h.requests[2].finish();await step();
 assert.notEqual(h.requests[0].session,h.requests[3].session);
 h.requests[3].finish();await step();h.fire();h.requests[4].finish();await step();
 assert.equal(h.frames.length,1);
 h.stream.destroy();h.requests[5].finish();await step();assert.equal(h.timers.size,0);
});
