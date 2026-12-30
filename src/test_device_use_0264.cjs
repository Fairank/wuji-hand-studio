/* Explicit feature choices share the real switch coordinator; route loads stay passive. */
'use strict';
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm'),test=require('node:test'),assert=require('node:assert/strict'),crypto=require('node:crypto');
const source=fs.readFileSync(process.env.DEVICE_USE_SOURCE||path.join(__dirname,'web/device_workflows.js'),'utf8');
const SN='WG_SYNTHETIC_UNIFIED_0264',TOKEN='synthetic-controller-264',BEFORE='a'.repeat(64),AFTER='b'.repeat(64),SESSION='c'.repeat(32),USER='synthetic-user-264';
function fixture({saved=false,current=false,hold=false}={}){
 let handler,state={csrf:TOKEN,connection:'disconnected',device_profile:{id:'hand2_left',generation:'hand2',side:'left'},glove:{connection:'disconnected',busy:false},official_viz:{backend:'windows_native',active:true,phase:'running',session_id:SESSION,reported_device:{sn:SN,kind:'glove',side:'left'},device:{sn:SN,kind:'glove',side:'left'}},connection_switch:{can_switch:true,busy:false,expected_owner:BEFORE,current_owner:{mode:'official',kind:'glove',serial:SN,session:SESSION,purpose:'cli_view'},resume:{serial:SN,user_id:USER,profile:'hand2_left'}}};
 if(saved){delete state.connection_switch.resume;state.connection_switch.saved_profile_supported=true;}if(current){state.glove={busy:true,connection:'receiving',session_id:43,glove_serial:SN,user:{user_id:USER},profile:'hand2_left'};state.connection_switch.current_owner={mode:'teleoperation',kind:'glove',serial:SN,session:43,user_id:USER,profile:'hand2_left',purpose:'teleoperation'};delete state.connection_switch.resume;state.calibrated_teleoperation={serial:SN,can_continue:true,run_id:'e'.repeat(32),expected_revision:'old-proof',side:'left'};}const pending=[],calls=[],events=[],listeners={},row={sn:SN,kind:'glove',selectable:true,stale:false,official_available:true},location={hash:'#home'};let receipt;
 const window={WujiDeviceInventory:{setUseHandler:f=>handler=f,refresh:async()=>{},snapshot:()=>({devices:[row]}),selection:()=>row,show:()=>{location.hash='#home';}},WujiWorkspace:{showPage:()=>{}},WujiConnectionHub:{show:()=>{}},WujiOfficialViz:{showDeviceMode:()=>{},selectDevice:async()=>{}},addEventListener:(name,f)=>(listeners[name]??=[]).push(f),removeEventListener:()=>{},dispatchEvent:e=>{events.push(e);for(const f of listeners[e.type]||[])f(e);}};
 const context={window,document:{documentElement:{dataset:{}},querySelector:()=>null,querySelectorAll:()=>[],getElementById:()=>null,addEventListener:()=>{}},location,crypto:crypto.webcrypto,CustomEvent:class{constructor(type,options={}){this.type=type;this.detail=options.detail;}},Event:class{constructor(type){this.type=type;}},AbortSignal,AbortController,setInterval,clearInterval,setTimeout,URL,Date,console,fetch:async(url,options={})=>{const action=options.body&&JSON.parse(options.body);calls.push({url,action});if(url==='/api/state')return {ok:true,json:async()=>structuredClone(state)};if(url.startsWith('/api/task-view'))return {ok:true,json:async()=>({current:true,owner_context:AFTER,last_transition_receipt:receipt})};if(action?.name==='connection_switch'){if(hold)await new Promise(resolve=>pending.push({resolve,action}));receipt={version:1,request_id:action.request_id,attempt_id:'d'.repeat(32),expected_owner:action.expected_owner,after_context:AFTER,target_task_id:'synthetic-owned-task',target:action.target};state={...state,official_viz:{active:false},glove:{busy:true,connection:'receiving',session_id:43,glove_serial:SN,user:{user_id:USER},profile:'hand2_left'},connection_switch:{can_switch:true,busy:false,expected_owner:AFTER,attempt_id:receipt.attempt_id,current_owner:{mode:'teleoperation',kind:'glove',serial:SN,session:43,user_id:USER,profile:'hand2_left',purpose:'teleoperation'}}};return {ok:true,json:async()=>({ok:true,connection_switch_receipt:receipt})};}throw Error('Unexpected synthetic request '+url);}};
 vm.createContext(context);vm.runInContext(source,context);window.dispatchEvent(new context.CustomEvent('console-state',{detail:structuredClone(state)}));return {window,context,calls,events,location,pending,replaceService(token){window.dispatchEvent(new context.Event('console-offline'));state={...structuredClone(state),csrf:token,connection_switch:{...state.connection_switch,expected_owner:'e'.repeat(64)}};window.dispatchEvent(new context.CustomEvent('console-state',{detail:structuredClone(state)}));},use:(mode)=>handler(mode,row),state:()=>state};
}
test('explicit SDK takeover transfers the exact already-owned glove in one explicit request',async()=>{const f=fixture();await f.window.WujiDeviceUse.open('teleoperation');const switched=f.calls.filter(x=>x.action?.name==='connection_switch');assert.equal(switched.length,1);assert.equal(switched[0].action.expected_owner,BEFORE);assert.deepEqual(JSON.parse(JSON.stringify(switched[0].action.target)),{mode:'teleoperation',serial:SN,user_id:USER,profile:'hand2_left'});assert.equal(f.state().glove.glove_serial,SN);assert.equal(f.location.hash,'#glove');});
test('directory Teleoperation views either current glove session without discovery or commands',async()=>{
 for(const current of [false,true]){
  const f=fixture({current}),before=structuredClone(f.state());
  f.window.WujiDeviceInventory.refresh=()=>assert.fail('no discovery');
  await f.use('preview');
  assert.equal(f.location.hash,'#glove');
  assert.equal(f.calls.some(c=>c.action),false);
  assert.deepEqual(f.state(),before);
 }
});
test('a changed or unverified glove session cannot turn navigation into a switch',async()=>{
 for(const current of [false,true]){
  const f=fixture({current});
  f.state().connection_switch.current_owner=null;
  await assert.rejects(f.use('preview'));
  assert.equal(f.location.hash,'#home');
  assert.equal(f.calls.some(c=>c.action),false);
  f.window.dispatchEvent({type:'console-state',detail:structuredClone(f.state())});
  await assert.rejects(f.use('preview'));
  assert.equal(f.calls.some(c=>c.action),false);
 }
});
test('initial script setup and service reads do not connect, follow or stop a device',()=>{const f=fixture();assert.equal(f.calls.filter(x=>x.action).length,0);assert.equal(f.location.hash,'#home');});

test('native saved-profile capability delegates exact wearer loading without a second Linux profile picker',async()=>{const f=fixture({saved:true});let error;try{await f.window.WujiDeviceUse.open('teleoperation');}catch(e){error=e;}const switches=f.calls.filter(x=>x.action?.name==='connection_switch');assert.equal(switches.length,1,error?.message);assert.equal(f.calls.filter(x=>x.action?.name==='connection_switch_users').length,0);assert.equal(Object.hasOwn(switches[0].action.target,'user_id'),false);assert.equal(switches[0].action.target.serial,SN);});
test('an actual current SDK owner wins over an earlier calibration continuation offer',async()=>{const f=fixture({current:true});await f.window.WujiDeviceUse.open('teleoperation');const request=f.calls.find(x=>x.action?.name==='connection_switch');assert.equal(request.action.target.user_id,USER);assert.equal(request.action.target.profile,'hand2_left');});

test('explicit teleoperation function entry uses the active owner without another device selection',async()=>{const f=fixture();await f.window.WujiDeviceUse?.open('teleoperation');const requests=f.calls.filter(x=>x.action?.name==='connection_switch');assert.equal(requests.length,1);assert.equal(requests[0].action.target.serial,SN);assert.equal(f.location.hash,'#glove');});

test('global pending switch retires on a new controller and an old finally cannot clear the new slot',async()=>{const f=fixture({hold:true}),target={mode:'teleoperation',serial:SN,user_id:USER,profile:'hand2_left'},a=f.window.WujiConnectionSwitch.run(target);let b;
 try{for(let i=0;i<15&&f.pending.length<1;i++)await Promise.resolve();assert.equal(f.pending.length,1);f.replaceService('synthetic-replacement-controller');b=f.window.WujiConnectionSwitch.run(target);b.catch(()=>{});for(let i=0;i<20&&f.pending.length<2;i++)await Promise.resolve();assert.equal(f.pending.length,2,'New service must accept its own explicit switch before old A responds');f.pending[0].resolve();await a.catch(()=>{});assert.equal(f.window.WujiConnectionSwitch.busy(),true,'A finally must not release B pending');f.pending[1].resolve();await b;assert.equal(f.window.WujiConnectionSwitch.busy(),false);assert.equal(f.calls.filter(x=>x.action?.name==='connection_switch').length,2);}finally{for(const p of f.pending)p.resolve();await Promise.allSettled([a,b].filter(Boolean));}});

test('global hand purpose submits exact serial and never overrides the official discovered route',async()=>{const f=fixture();await f.window.WujiDeviceUse.open('hand',{kind:'hand',serial:'WH_SYNTHETIC_ADDRESS',address:'192.0.2.51:50001'}).catch(()=>{});const request=f.calls.find(x=>x.action?.name==='connection_switch');assert.equal(request.action.target.mode,'hand');assert.equal(Object.hasOwn(request.action.target,'address'),false);assert.equal(request.action.target.serial,'WH_SYNTHETIC_ADDRESS');});

test('an explicit SDK profile or pairing edit crosses the same purpose adapter without losing its exact fields',async()=>{const f=fixture({current:true});await f.window.WujiDeviceUse.open('teleoperation',{kind:'glove',mode:'teleoperation',serial:SN,user_id:'explicit-person',profile:'hand2_right',timeout_ms:1000,hand_serial:'WH_SYNTHETIC_PAIR'}).catch(()=>{});const request=f.calls.find(x=>x.action?.name==='connection_switch');assert.equal(request.action.target.user_id,'explicit-person');assert.equal(request.action.target.profile,'hand2_right');assert.equal(request.action.target.timeout_ms,1000);assert.equal(request.action.target.hand_serial,'WH_SYNTHETIC_PAIR');});


test('native ordinary purpose does not turn an old continuation or resume into an explicit wearer',async()=>{
 const f=fixture({saved:true});f.state().calibrated_teleoperation={serial:SN,can_continue:true,run_id:'f'.repeat(32),expected_revision:'old-person-proof',side:'right'};
 f.state().connection_switch.resume={serial:SN,user_id:'old-person-A',profile:'hand2_right',timeout_ms:650};
 await f.window.WujiDeviceUse.open('teleoperation').catch(()=>{});const request=f.calls.find(x=>x.action?.name==='connection_switch');assert.equal(Object.hasOwn(request.action.target,'user_id'),false);assert.equal(Object.hasOwn(request.action.target,'profile'),false);
});
test('native ordinary purpose ignores a resume wearer even without a continuation',async()=>{
 const f=fixture({saved:true});f.state().connection_switch.resume={serial:SN,user_id:'old-person-A',profile:'hand2_right',timeout_ms:650};
 await f.window.WujiDeviceUse.open('teleoperation').catch(()=>{});const request=f.calls.find(x=>x.action?.name==='connection_switch');assert.equal(Object.hasOwn(request.action.target,'user_id'),false);assert.equal(Object.hasOwn(request.action.target,'profile'),false);
});
test('native saved capability still preserves the actual SDK owner and explicitly selected wearer',async()=>{
 const f=fixture({saved:true,current:true});await f.window.WujiDeviceUse.open('teleoperation');let request=f.calls.find(x=>x.action?.name==='connection_switch');assert.equal(request.action.target.user_id,USER);assert.equal(request.action.target.profile,'hand2_left');
 const e=fixture({saved:true});await e.window.WujiDeviceUse.open('teleoperation',{kind:'glove',mode:'teleoperation',serial:SN,user_id:'explicit-person-B',profile:'hand2_right'}).catch(()=>{});request=e.calls.find(x=>x.action?.name==='connection_switch');assert.equal(request.action.target.user_id,'explicit-person-B');assert.equal(request.action.target.profile,'hand2_right');
});
