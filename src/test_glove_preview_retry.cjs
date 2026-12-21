/* Drive the real retry entry and purpose coordinator with an isolated transport. */
'use strict';
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const {test}=require('node:test'),assert=require('node:assert/strict');
const read=name=>fs.readFileSync(path.join(__dirname,name),'utf8');
const glove=read('web/glove.js');
const workflow={require,__dirname,process,structuredClone,console,AbortSignal,AbortController,setTimeout,setInterval,clearInterval,URL};
vm.runInNewContext(read('test_device_connect_navigation_0267.cjs').split('for(const [kind,mode,viewHash]')[0]+'\nthis.fixture=fixture;',workflow);
const real='#glove',preview='#virtual-glove',hand='WH_SYNTHETIC_READONLY';

async function setup(hash){
 const f=workflow.fixture();
 await f.use('preview');
 f.calls.length=0;
 f.location.hash=hash;
 const state=f.state(),g=state.glove,button={};
 Object.assign(g,{
  stream:{fresh:false},hardware:{active:false,stop_confirmed:false,enable_attempted:false},
  feedback:{device_id:hand,connection:'connected',stale:false,
            identified_device:{serial:hand,source:'sdk_identity',profile:g.profile}},
  feedback_release_allowed:true
 });
 f.window.dispatchEvent({type:'console-state',detail:structuredClone(state)});
 let operation;
 const shared=f.window.WujiDeviceUse;
 const context={window:{WujiDeviceUse:{...shared,open:(...args)=>(operation=shared.open(...args))}},
   location:f.location,state,online:true,pending:false,lease:null,$:()=>button,t:(zh,en)=>en};
 const entry=glove.slice(glove.indexOf(' function renderSharedStart('),glove.indexOf(' function visibleStopWarnings('));
 vm.runInNewContext(glove.match(/const virtualMode=[^;]+;/)[0]+'\n'+entry+
   '\nthis.render=()=>renderSharedStart(true,false);this.click=()=>beginSharedTeleoperation({detail:1});',context);
 return {f,g,button,render:context.render,click(){operation=null;context.click();return operation;},
         posts:()=>f.calls.filter(call=>call.body).map(call=>call.body)};
}

for(const hash of [preview,real]){
 test(hash+' retries the exact stale SDK owner and requests hand feedback only in real mode',async()=>{
  const {f,g,button,render,click,posts}=await setup(hash);
  render();
  assert.equal(button.hidden,false);
  assert.equal(button.disabled,false);
  assert.equal(posts().length,0);
  await click();
  assert.equal(posts().length,1);
  const [command]=posts();
  assert.equal(command.name,'connection_switch');
  assert.equal(command.expected_owner,f.state().connection_switch.expected_owner);
  const target={mode:'teleoperation',serial:g.glove_serial,profile:g.profile,user_id:g.user.user_id};
  if(hash===real)target.hand_serial=hand;
  assert.deepEqual({...command.target},target);
  assert.equal(f.location.hash,hash);
 });
 test(hash+' retry cannot carry an earlier mode into a changed view',async()=>{
  const {f,render,click,posts}=await setup(hash);
  render();
  f.location.hash=hash===real?preview:real;
  await click();
  assert.equal(posts().length,0);
  render();
  await click();
  assert.equal(posts().length,1);
  assert.equal(posts()[0].target.hand_serial,hash===real?undefined:hand);
 });
}

test('preview still refuses an unverified prior pair or an unsettled real hand',async()=>{
 const {g,button,render,click,posts}=await setup(preview);
 g.feedback.identified_device.serial='WH_OTHER';
 render();
 assert.equal(button.hidden,true);
 await click();
 g.feedback.identified_device.serial=hand;
 g.hardware.active=true;
 render();
 assert.equal(button.hidden,true);
 await click();
 assert.equal(posts().length,0);
});

function changeView(f,hash){
 f.location.hash=hash;
 f.window.dispatchEvent({type:'workspace-page',detail:'glove'});
}

async function until(predicate){
 for(let i=0;i<60&&!predicate();i++)await Promise.resolve();
 assert.ok(predicate(),'expected isolated transport boundary');
}

for(const step of ['first read','second read','hash only','away and back','progress event']){
 test('retire a real-hand retry before dispatch on navigation during '+step,async()=>{
  const {f,render,click,posts}=await setup(real);
  render();
  let moved=false;
  if(step==='progress event')f.window.addEventListener('connection-progress-start',()=>{
   if(!moved){moved=true;changeView(f,preview);}
  });
  const pending=click().catch(error=>error.name);
  if(step!=='progress event'){
   if(step!=='first read')await until(()=>f.calls.filter(c=>c.url==='/api/state').length===2);
   assert.equal(posts().length,0);
   if(step==='hash only')f.location.hash=preview;
   else changeView(f,preview);
   if(step==='away and back')changeView(f,real);
  }
  const outcome=await pending;
  assert.equal(posts().length,0);
  assert.ok(!outcome||outcome==='SwitchCancelled');
  changeView(f,preview);
  render();
  await click();
  assert.equal(posts().length,1);
  assert.equal(Object.hasOwn(posts()[0].target,'hand_serial'),false);
 });
}

test('navigation after the real retry POST preserves its receipt without another command',async()=>{
 const {f,render,click,posts}=await setup(real);
 render();
 const submitted=click();
 await until(()=>posts().length===1);
 changeView(f,preview);
 const response=await submitted;
 assert.equal(response.target.hand_serial,hand);
 assert.equal(posts().length,1);
 assert.equal(f.location.hash,preview);
});
