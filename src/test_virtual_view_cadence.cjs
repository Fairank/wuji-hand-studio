/* Run the actual main preview, with a synthetic clock and no transport or GL. */
'use strict';
const assert=require('node:assert/strict'),test=require('node:test'),vm=require('node:vm');
const source=require('node:fs').readFileSync(require('node:path').join(__dirname,'web/visual.js'),'utf8');

test('MIT_V2 does not present saved MIT gains or current as active parameters',()=>{
 const js=require('node:fs').readFileSync(require('node:path').join(__dirname,'web/parameters.js'),'utf8');
 const render=js.slice(js.indexOf('    const connected=state?.connection'),js.indexOf('    const count=Object.keys(inputs)'));
 const editable_parameters={KP:5,KD:.01,CURRENT_LIMIT_A:.5,COMMAND_RATE_HZ:500,MIT_V2_KP:.83,MIT_V2_KD:.016};
 const outputs=Object.keys(editable_parameters).map(loaded=>({dataset:{loaded}}));
 const state={connection:'connected',latest:{control_mode:'mit_v2'},hardware:{commissioning_policy:{editable_parameters}}};
 const read=()=>{vm.runInNewContext(render,{state,root:{querySelectorAll:()=>outputs}});return outputs.map(x=>x.textContent);};
 assert.deepEqual(read(),['—','—','—','500','0.83','0.016']);
 state.latest.control_mode='mit';
 assert.deepEqual(read(),['5','0.01','0.5','500','—','—']);
 for(const mode of ['Position','Unknown',null]){
  state.latest.control_mode=mode;
  assert.deepEqual(read(),['—','—','—','500','—','—']);
 }
 state.latest.control_mode='MitV2';state.stale=true;
 assert.deepEqual(read(),Array(6).fill('—'));
});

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
 let refreshes=0;
 const window={addEventListener:listen};
 if(mode==='demo'){
  location.hash='#library';document.body.dataset.page='library';
  get('mode-preview').setAttribute('aria-pressed','true');
  window.WujiDemonstration={profile:()=>state.device_profile.id};
  window.WujiConnection={refresh:async()=>{refreshes++;}};
  response.run={active:true,running:true,run_id:'dance-1',action:'dance_jellyfish',elapsed_s:15.8,
   duration_s:16,cycles:1,display_profile:'hand2_left',hardware_motion:false};
  response.extra={};
  state.demonstration_playback={hand2_left:{...response.run}};state.view_source='preview';
 }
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
   if(mode==='demo'){
    Object.assign(meta,{demonstration_profile:'hand2_left',demonstration_display:'preview',
     playback:{...response.run}},response.extra);
   }else if(meta.mode==='glove_preview'){
    const g=state.glove;
    Object.assign(meta,{frame_age_ms:response.age,frame_timeout_ms:250,glove_seq:reads.length,
     target_frame:{source:'official_sdk',profile:g.profile,bridge_session_id:g.session_id,glove_serial:g.glove_serial,
      sdk_user_id:g.user.user_id,source_seq:reads.length,source_target_sha256:'a'.repeat(64),source_context_sha256:'b'.repeat(64)}});
   }else if(meta.mode==='live'){
    meta.joints[0]={index:0,label:'J0',nid:0,status:'live',hz:125};
    meta.feedback.joint_rates=[{nid:0,host_hz:125}];
    if(response.feedback)meta.feedback=structuredClone(response.feedback);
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
 return {reads,draws,decodes,state,response,advance,emit,get,location,document,window,publish,rows:()=>rows,refreshes:()=>refreshes};
}

function feedbackFixture(mode,fields){
 const f=fixture();
 f.response.mode='live';f.location.hash='#feedback';f.document.body.dataset.page='feedback';
 const latest={control_mode:mode,joints:Array.from({length:4},(_,i)=>({nid:i+1,position_rad:.2,velocity_rad_s:.1,...fields}))};
 Object.assign(f.state,{connection:'connected',view_source:'feedback',stale:false,device_id:'hand-test',session_generation:1,latest});
 f.response.feedback={latest,device_id:'hand-test',stale:false,joint_rates:[{nid:1,host_hz:125}]};
 f.publish();
 return f;
}

function renderTouch(f){
 const studio=require('node:fs').readFileSync(require('node:path').join(__dirname,'web/studio.js'),'utf8');
 const context={state:f.state,window:f.window,L:{lang:'en'},$:f.get,text:(zh,en)=>en,document:f.document};
 vm.runInNewContext(studio.slice(studio.indexOf('  const node='),studio.indexOf('  async function post('))+
   studio.slice(studio.indexOf('  function touchState('),studio.indexOf('  function render(){'))+'\ntouchState()',context);
 return f.get('touch-grid').children[0].children[1].textContent;
}

test('live joints select units from the connected mode and never guess a unit from values',async()=>{
 for(const [mode,fields,unit,value] of [
  ['mit_v2',{effort_A:null,effort_Nm:-.03},'N·m','-0.030'],
  ['position',{effort_A:null,effort_Nm:0},'N·m','0.000'],
  ['mit',{effort_A:.03},'A','0.030'],['legacy',{effort_A:-.03},'A','-0.030'],
  ['unavailable',{effort_A:null,effort_raw:.03},'unknown','0.030'],
  ['off',{effort_A:null,effort_raw:.03},'unknown','0.030'],
  ['unknown',{effort_A:.03},'unknown','—'],[undefined,{effort_A:.03},'unknown','—'],
  ['position',{effort_Nm:NaN,effort_A:.03},'N·m','—']
 ]){
  const f=feedbackFixture(mode,fields);await f.advance(10);
  const cells=f.get('joint-detail-body').children[0].children;
  assert.deepEqual(cells.slice(-3).map(x=>x.textContent),['0.200','0.100',value],mode);
  assert.ok(f.get('joint-effort-label').textContent.includes(unit),mode);
  if(mode==='mit_v2'){
   assert.match(f.get('joint-mode').textContent,/MIT_V2/);
   assert.doesNotMatch(f.get('joint-mode').textContent,/unavailable|incompatible/i);
  }
  if(mode==='mit')assert.match(f.get('joint-mode').textContent,/^MIT · $/);
 }
});

test('touch peaks require all four finite values from the stated mode and fresh connected owner',()=>{
 const f=feedbackFixture('mit_v2',{effort_A:null,effort_Nm:-.03});
 assert.match(renderTouch(f),/torque.*0\.030 N·m/);
 f.state.latest.joints[1].effort_Nm=null;assert.match(renderTouch(f),/—/);
 f.state.latest.control_mode='mit';for(const j of f.state.latest.joints)j.effort_A=-.04;
 assert.match(renderTouch(f),/current.*0\.040 A/);
 f.state.stale=true;assert.match(renderTouch(f),/—/);
 f.state.stale=false;f.state.connection='disconnected';assert.match(renderTouch(f),/—/);
});
test('a pending effort is never labeled from the current mode without a fresh matching sample',async()=>{
 for(const issue of ['none','absent','mode','future','expired','seq','nid','unit','conflict']){
  const f=feedbackFixture('mit_v2',{effort_A:null,effort_raw:.77});
  const sample={control_mode:'mit_v2',seq:7,host_s:10,joints:[4,3,2,1].map(nid=>({nid,effort_Nm:-.01*nid}))};
  const frame=f.state.latest;
  Object.assign(frame,{seq:9,host_s:10.125,effort_verified:false,effort_sample:sample});
  if(issue==='absent')delete frame.effort_sample;
  if(issue==='mode')sample.control_mode='mit';
  if(issue==='future')sample.host_s=10.3;
  if(issue==='expired')sample.host_s=9.8;
  if(issue==='seq')sample.seq=9;
  if(issue==='nid')sample.joints[1].nid=4;
  if(issue==='unit')delete sample.joints[0].effort_Nm;
  if(issue==='conflict')sample.joints[0].effort_A=.1;
  f.publish();await f.advance(10);
  const cells=f.get('joint-detail-body').children[0].children;
  assert.equal(cells.at(-1).textContent,issue==='none'?'-0.010':'0.770',issue);
  assert.match(f.get('joint-effort-label').textContent,issue==='none'?/N·m/:/unknown/,issue);
  assert.match(renderTouch(f),issue==='none'?/torque.*0\.040 N·m/:/—/,issue);
  if(issue==='none')assert.match(f.get('joint-mode').textContent,/125 ms/);
  assert.equal(f.window.WujiJointFeedback.control(frame,'hand2_left',torqueHardware).blocked,'');
 }
});

test('stale frames and same-hand session replacement retire the earlier readings before a late decode',async()=>{
 const f=feedbackFixture('mit',{effort_A:.07});await f.advance(10);
 const rows=()=>f.get('joint-detail-body').children;
 assert.equal(rows()[0].children.at(-1).textContent,'0.070');
 f.response.decode=30;await f.advance(53);
 f.state.stale=true;f.publish();assert.equal(rows().length,0);
 f.response.feedback.stale=true;await f.advance(96);
 assert.ok(!f.get('joint-effort-label').textContent.includes(' A'));
 assert.ok(!rows().some(row=>row.children.some(cell=>cell.textContent==='0.070')));
 f.state.stale=false;f.response.feedback.stale=false;f.response.decode=3;f.publish();await f.advance(152);
 assert.equal(rows()[0].children.at(-1).textContent,'0.070');
 f.state.session_generation++;f.publish();assert.equal(rows().length,0);
 f.response.feedback.latest={control_mode:'position',joints:[{nid:1,effort_Nm:1.1}]};
 f.state.latest=f.response.feedback.latest;f.publish();await f.advance(172);
 assert.equal(rows()[0].children.at(-1).textContent,'1.100');
 f.emit('console-offline');assert.equal(rows().length,0);
 assert.equal(f.get('joint-mode').textContent,'');
});

function renderPolicy(f,warnings,lang='en',overrides={},matches=true){
 const playback=require('node:fs').readFileSync(require('node:path').join(__dirname,'web/playback.js'),'utf8');
 const context={state:f.state,window:f.window,tr:(zh,en)=>lang==='en'?en:zh,get:f.get,globalStop:{},pauseNote:{},document:f.document,
  historyKey:'',matchesDisplayHand:()=>matches,updateRateSummary(){},settings:f.document.createElement(),probe:f.document.createElement()};
 f.window.WujiLocale={lang};f.get('trial-speed').options=[];
 f.get('play-action').value='fist';f.get('trial-clear').checked=f.get('probe-clear').checked=true;
 f.state.hardware={active:false,ready:true,trial_ready:true,probe_ready:true,actions:['fist'],warnings,...overrides};
 vm.runInNewContext(playback.slice(playback.indexOf('  function pendingStops('),playback.indexOf('  async function hardwareAction(')),context);
 context.renderHardware();
 return f.get('motion-warnings').textContent;
}

test('a read-only hand cannot be shown as ready even if a prior worker flagged readiness',()=>{
 const f=feedbackFixture('position',{effort_Nm:.1});
 for(const mode of ['position','mit_v2','unknown','unavailable','off','mit','legacy']){
  f.state.latest.control_mode=mode;
  const blocked=!['mit','legacy'].includes(mode);
  renderPolicy(f,[]);
  for(const id of ['trial-start','probe-start','hardware-start'])assert.equal(f.get(id).disabled,blocked,mode);
  if(blocked)assert.match(f.get('hardware-status').textContent,/unavailable/i,mode);
 }
 f.state.device_profile.id='hand1_right';delete f.state.latest.control_mode;
 renderPolicy(f,[]);assert.equal(f.get('trial-start').disabled,false);
 f.state.stale=true;renderPolicy(f,[]);assert.equal(f.get('trial-start').disabled,true);
});

test('known Info and Warning are logged, a fault with the same name and unknown errors stay distinct',()=>{
 const f=feedbackFixture('mit_v2',{effort_Nm:.1}),info={name:'Enc1BitRate',code:3,severity:'Info',nid:1};
 assert.doesNotMatch(renderPolicy(f,[info],'zh'),/停用/);
 assert.match(f.get('motion-blocker').textContent,/MIT_V2/);
 const result=renderPolicy(f,[info,{...info,nid:2,severity:'ImmediateStop'},{...info,nid:3,severity:'Warning'}]);
 assert.match(result,/Info.*record/i);assert.match(result,/ImmediateStop.*disable/i);assert.match(result,/Warning.*record/i);
 assert.match(renderPolicy(f,[{...info,name:'Unknown'}]),/disable/i);
 assert.match(renderPolicy(f,[{...info,code:-1}]),/disable/i);
});

const torqueHardware={control_mode:'MitV2',effort_unit:'N·m',torque_limit_Nm:.13,
 commissioning_policy:{kp:.75,kd:.011,torque_limit_Nm:.13,editable_parameters:{PROBE_SPEED_RAD_S:.1}}};
test('a different displayed target blocks normal, calibrated and single-joint movement',()=>{
 const f=feedbackFixture('mit_v2',{effort_Nm:.1});
 renderPolicy(f,[],'en',torqueHardware,false);
 for(const id of ['trial-start','probe-start','hardware-start','probe-clear','trial-clear'])assert.equal(f.get(id).disabled,true,id);
 assert.match(f.get('motion-blocker').textContent,/differs/);
});
test('MIT_V2 trial and probe use independent torque settings and their reports retain their own mode',()=>{
 const f=feedbackFixture('mit_v2',{effort_Nm:.1});
 const trial_result={kind:'low_torque_showcase_trial',control_mode:'MitV2',effort_unit:'N·m',peak_torque_Nm:.087,
  accepted:true,finished_cycles:1,requested_cycles:1,return_error_deg:.1,started_unix:12,action:'fist',amplitude:.5};
 f.state.motion_history=[trial_result];
 const probe_result={...trial_result,peak_torque_Nm:.099,peak_actual_delta_deg:.3};
 renderPolicy(f,[],'zh',{...torqueHardware,trial_result,probe_result,ready:false});
 assert.equal(f.get('trial-start').disabled,false);assert.equal(f.get('probe-start').disabled,false);
 assert.equal(f.get('hardware-start').disabled,true);
 assert.match(f.get('active-motion-parameters').textContent,/MIT_V2.*0\.75.*0\.011.*0\.13.*N·m/);
 assert.match(f.get('trial-result').textContent,/MIT_V2.*0\.087 N·m/);
 assert.match(f.get('probe-result').textContent,/MIT_V2.*0\.099 N·m/);
 assert.match(f.get('motion-history').children[0].textContent,/MIT_V2.*0\.087 N·m/);
 f.state.latest.control_mode='mit';renderPolicy(f,[],'en',{trial_result});
 assert.match(f.get('trial-result').textContent,/MIT_V2.*0\.087 N·m/);
 renderPolicy(f,[],'en',{trial_result:{...trial_result,kind:'low_current_showcase_trial',control_mode:'Mit',effort_unit:'A',peak_current_A:.2}});
 assert.match(f.get('trial-result').textContent,/MIT.*0\.200 A/);
});
test('MIT_V2 rejects an old controller, mismatched mode, unknown units and missing or invalid limits',()=>{
 const f=feedbackFixture('mit_v2',{effort_Nm:.1});
 for(const change of [{control_mode:'Mit'},{control_mode:'MitV2x'},{effort_unit:'A'},{effort_unit:null},
         {commissioning_policy:null},{torque_limit_Nm:0},{torque_limit_Nm:.25},
         {commissioning_policy:{...torqueHardware.commissioning_policy,kp:NaN}}]){
  renderPolicy(f,[],'en',{...torqueHardware,...change});
  for(const id of ['trial-start','probe-start','hardware-start'])assert.equal(f.get(id).disabled,true,JSON.stringify(change));
 }
 for(const mode of ['position','unknown','off','unavailable','MIT_V2','mit']){
  f.state.latest.control_mode=mode;renderPolicy(f,[],'en',torqueHardware);
  assert.equal(f.get('trial-start').disabled,true,mode);
 }
});

const completeRun={running:false,elapsed_s:16};
function checkPose(f,src){
 assert.equal(f.get('pose-image').src,src);
 assert.equal(f.get('pose-image').hidden,false);
 assert.equal(f.get('pose-unavailable').hidden,true);
 assert.equal(f.get('screen').dataset.viewStatus,'ready');
}

test('natural end waits for a decoded final frame, including when the renderer leads the state',async()=>{
 const f=fixture('demo');await f.advance(10);checkPose(f,'data:synthetic-A');
 Object.assign(f.response.extra,{ready:false,mode:'loading',demo_final_pending:true});
 f.response.image='data:obsolete';await f.advance(59);checkPose(f,'data:synthetic-A');
 f.response.extra={};Object.assign(f.response.run,completeRun);f.response.image='data:final';
 await f.advance(261);checkPose(f,'data:synthetic-A');
 assert.deepEqual(f.decodes,['data:synthetic-A']);assert.equal(f.refreshes(),1);
 Object.assign(f.state.demonstration_playback.hand2_left,completeRun);f.publish();
 f.response.decode=23;await f.advance(310);checkPose(f,'data:synthetic-A');
 await f.advance(327);checkPose(f,'data:final');
 assert.deepEqual(f.draws.map(r=>r[1]),['data:synthetic-A','data:final']);
});

test('the state can finish before a reply or while the previous moving image decodes',async()=>{
 for(const at of [12,58]){
  const f=fixture('demo');await f.advance(10);
  f.response.image='data:late';f.response.decode=17;await f.advance(at);
  Object.assign(f.state.demonstration_playback.hand2_left,completeRun);f.publish();
  await f.advance(87);checkPose(f,'data:synthetic-A');
  Object.assign(f.response.run,completeRun);f.response.image='data:final';
  await f.advance(120);checkPose(f,'data:final');
  assert.deepEqual(f.draws.map(r=>r[1]),['data:synthetic-A','data:final']);
 }
});

test('a missed state refresh cannot hide sustained disagreement or repeat the refresh',async()=>{
 const f=fixture('demo');await f.advance(10);
 Object.assign(f.response.run,completeRun);await f.advance(475);
 checkPose(f,'data:synthetic-A');await f.advance(1060);
 assert.equal(f.refreshes(),1);assert.equal(f.get('pose-image').hidden,true);
 assert.equal(f.get('pose-unavailable').hidden,false);
});

test('pause, stop, replay, wrong source, failed rendering and offline events still retire the frame',async()=>{
 for(const change of [
  f=>Object.assign(f.response.run,{elapsed_s:9}),
  f=>Object.assign(f.response.run,{cycles:0}),
  f=>Object.assign(f.response.run,{run_id:'other'}),
  f=>Object.assign(f.response.run,{action:'fist'}),
  f=>Object.assign(f.response.run,{display_profile:'hand2_right'}),
  f=>Object.assign(f.response.extra,{mode:'loading',ready:false}),
  f=>Object.assign(f.response.extra,{mode:'error',ready:false}),
  f=>Object.assign(f.response.extra,{demonstration_display:'feedback'}),
  f=>{f.response.token='replacement';},
  f=>{f.state.demonstration_playback.hand2_left.active=false;f.publish();},
  f=>{f.state.demonstration_playback.hand2_left.run_id='replay';f.publish();},
  f=>{f.get('mode-preview').setAttribute('aria-pressed','false');f.publish();},
  f=>{f.emit('console-offline');}
 ]){
  const f=fixture('demo');await f.advance(10);checkPose(f,'data:synthetic-A');
  Object.assign(f.response.run,completeRun);change(f);await f.advance(80);
  assert.notEqual(f.get('screen').dataset.viewStatus,'ready',String(change));
  assert.equal(f.get('pose-unavailable').hidden,false,String(change));
 }
});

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
