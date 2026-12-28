/* Run the real playlist editor and mode checks with simulated HTTP, DOM and state events. */
'use strict';
const assert=require('node:assert/strict'),test=require('node:test'),fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const source=name=>fs.readFileSync(path.join(__dirname,'web',name+'.js'),'utf8');
const editor=source('playlist_editor'),visual=source('visual');
const control=vm.runInNewContext(visual.slice(visual.indexOf('  function describeEffort('),visual.indexOf('  function labelEffort('))+'\ndescribeControl',{text:(zh,en)=>en});
const settle=()=>new Promise(resolve=>setImmediate(resolve));
function hand(mode='mit_v2'){
 const v2=mode==='mit_v2';
 return {csrf:'service',device_id:'TEST',session_generation:1,device_profile:{generation:'hand2',id:'hand2_right'},
  connection:'connected',stale:false,latest:{control_mode:mode},glove:{busy:false},recording:{active:false},program:{active:false},
  hardware:{active:false,trial_ready:true,control_mode:v2?'MitV2':'Mit',effort_unit:v2?'N·m':'A',torque_limit_Nm:v2?.08:null,
   commissioning_policy:{kp:1,kd:.02,...v2?{torque_limit_Nm:.08}:{current_limit_A:.2}}}};
}
async function fixture(initial=hand()){
 const nodes=new Map(),requests=[];
 let current,heartbeat;
 const get=id=>{
  if(!nodes.has(id)){
   const events=new EventTarget();
   Object.assign(events,{value:id==='wb-order'?'sequence':'1',options:[{},{}],disabled:false,checked:false,hidden:false,
    querySelector:get,querySelectorAll:()=>[get('pe-clear')],setAttribute(){},reportValidity:()=>true,after(){},prepend(){},
    replaceChildren(...options){this.options=options;},click(){if(!this.disabled)this.onclick?.();}});
   nodes.set(id,events);
  }
  return nodes.get(id);
 };
 const window=Object.assign(new EventTarget(),{WujiLocale:{lang:'en'},WujiJointFeedback:{control},
  WujiDemonstration:{profile:()=>initial.device_profile.id,selectedHand:()=>initial.device_id},
  PlaylistRows:{mount:()=>({render(){},setDisabled(){}})},WujiConnection:{refresh:async()=>current}});
 const publish=state=>{current=structuredClone(state);window.dispatchEvent(new CustomEvent('console-state',{detail:current}));};
 const fetch=async(url,options)=>{
  if(url==='/api/catalog')return {ok:true,json:async()=>({actions:[{id:'demo',group:'dance',en:'Demo'}],official_inventory:[]})};
  if(url==='/api/state')return {ok:true,json:async()=>current};
  assert.equal(url,'/api/action');
  return new Promise(resolve=>requests.push({command:JSON.parse(options.body),reply:data=>resolve({ok:true,json:async()=>data})}));
 };
 vm.runInNewContext(editor,{window,document:{getElementById:get,createElement:get},Event,CustomEvent,Option:class{},AbortSignal,fetch,
  setInterval:fn=>{heartbeat=fn;},localStorage:{getItem:key=>key==='wuji-dance-program'?'[{"action":"demo","cycles":1,"speed":1}]':null}});
 await settle();
 publish(initial);get('pe-mode-hardware').click();
 const box=get('pe-clear'),start=get('wb-program-hardware');
 return {window,get,requests,publish,box,start,heartbeat,confirm(){box.checked=true;box.onchange();},fire:type=>window.dispatchEvent(new Event(type))};
}

test('MIT and verified MIT_V2 use a fresh playlist confirmation once, including after failed start',async()=>{
 for(const mode of ['mit','mit_v2']){
  const f=await fixture(hand(mode));
  assert.equal(f.box.disabled,false);assert.equal(f.start.disabled,true);
  f.confirm();f.publish(hand(mode));assert.equal(f.start.disabled,false);
  assert.equal(f.get('trial-clear').checked,false);
  f.start.click();f.start.onclick();
  assert.equal(f.requests.length,1);assert.equal(f.requests[0].command.workspace_clear,true);
  const sent=f.requests[0].command;
  assert.equal(sent.mode,'hardware');assert.equal(f.box.checked,false);
  assert.equal(sent.expected_serial,'TEST');assert.equal(sent.expected_profile,'hand2_right');
  assert.equal(sent.expected_generation,1);
  assert.equal(sent.expected_control_mode,hand(mode).hardware.control_mode);
  f.requests[0].reply({ok:false,error:'Start rejected'});await settle();
  assert.equal(f.box.checked,false);assert.equal(f.start.disabled,true);
 }
});

test('invalid feedback, identity, readiness or torque policy blocks even direct event handlers',async()=>{
 for(const change of [
  s=>s.hardware.trial_ready=false,s=>delete s.hardware.trial_ready,s=>s.stale=true,s=>delete s.stale,
  s=>s.connection='disconnected',s=>s.hardware.active=null,s=>s.hardware.start_pending=true,s=>s.recording.active=true,
  s=>s.glove.busy=true,s=>s.device_profile.id='hand1_right',s=>s.session_generation=null,s=>s.device_id='',
  s=>s.unconfirmed_devices=[{device_id:'TEST'}],s=>s.csrf='',
  s=>s.latest=null,s=>s.latest.control_mode='position',s=>s.latest.control_mode='unknown',s=>s.latest.control_mode='mit',
  s=>s.hardware.control_mode='Mit',s=>s.hardware.effort_unit='A',s=>delete s.hardware.commissioning_policy,
  s=>s.hardware.torque_limit_Nm=.3,s=>s.hardware.commissioning_policy.kp=0,s=>s.hardware.commissioning_policy.kd=-1
 ]){
  const s=hand();change(s);const f=await fixture(s);
  assert.equal(f.box.disabled,true,String(change));f.confirm();f.start.onclick();
  assert.equal(f.box.checked,false,String(change));assert.equal(f.requests.length,0,String(change));
 }
 const p=await fixture(hand('position'));
 assert.match(p.get('pe-readiness').textContent,/Position/);
});

test('a disabled trial checkbox cannot be changed or used to authorize a playlist',async()=>{
 const f=await fixture(),trial=f.get('trial-clear');trial.disabled=true;
 f.publish(hand());assert.equal(f.box.disabled,true);f.confirm();f.start.onclick();
 assert.equal(trial.checked,false);assert.equal(f.requests.length,0);
 trial.disabled=false;f.publish(hand());trial.checked=true;trial.dispatchEvent(new Event('change'));
 assert.equal(f.box.checked,false);assert.equal(f.start.disabled,true);
 f.confirm();trial.disabled=true;f.start.onclick();assert.equal(f.requests.length,0);
 assert.equal(f.box.checked,false);assert.equal(trial.checked,true);
});

test('selected hand and profile must still match at click time',async()=>{
 for(const field of ['selectedHand','profile']){
  const f=await fixture();f.confirm();f.window.WujiDemonstration[field]=()=>'other';
  f.start.onclick();assert.equal(f.requests.length,0);assert.equal(f.box.checked,false);
 }
 const f=await fixture();f.confirm();f.window.WujiDemonstration.connectionMatches=()=>false;
 f.start.onclick();assert.equal(f.requests.length,0);assert.equal(f.box.checked,false);
});

test('owner, live settings, target or feedback changes revoke consent until explicitly checked again',async()=>{
 for(const change of [
  s=>s.csrf='new',s=>s.session_generation++,s=>s.device_id='other',s=>s.device_profile.id='hand2_left',
  s=>s.hardware.commissioning_policy.kp++,s=>s.hardware.commissioning_policy.kd+=.01,
  s=>s.hardware.torque_limit_Nm=s.hardware.commissioning_policy.torque_limit_Nm=.05,
  s=>s.stale=true,s=>s.hardware.trial_ready=false,s=>s.connection='disconnected',s=>Object.assign(s,hand('mit'))
 ]){
  const f=await fixture(),s=hand();f.confirm();change(s);f.publish(s);f.publish(hand());f.start.onclick();
  assert.equal(f.box.checked,false,String(change));assert.equal(f.requests.length,0,String(change));
 }
 for(const event of ['console-offline','demonstration-target','demonstration-profile']){
  const f=await fixture();f.confirm();f.fire(event);f.publish(hand());f.start.click();
  assert.equal(f.requests.length,0,event);assert.equal(f.box.checked,false,event);
 }
});

test('preview never admits a hidden hardware start and does not require hardware readiness',async()=>{
 const f=await fixture(hand('position'));f.get('pe-mode-preview').click();
 f.start.onclick();assert.equal(f.requests.length,0);
 f.get('wb-program-preview').click();assert.equal(f.requests[0].command.mode,'preview');
 assert.equal(f.requests[0].command.workspace_clear,false);
 assert.equal('expected_control_mode' in f.requests[0].command,false);
});

test('late start responses cannot reacquire a lease or close the editor after disconnect or replacement',async()=>{
 for(const reason of ['offline','device','session','service','mode']){
  const f=await fixture(),next=hand();let switched=0;
  f.get('mode-hardware').onclick=()=>switched++;
  f.confirm();f.start.click();
  if(reason==='offline')f.fire('console-offline');
  if(reason==='device')next.device_id='other';
  if(reason==='session')next.session_generation++;
  if(reason==='service')next.csrf='other';
  if(reason==='mode')Object.assign(next,hand('mit'));
  next.program={run_id:'old',active:true,mode:'hardware'};f.publish(next);
  f.requests[0].reply({ok:true,program_lease:'secret',program_run_id:'old'});await settle();
  f.heartbeat();f.fire('pagehide');
  assert.equal(switched,0,reason);assert.equal(f.requests.length,1,reason);
  assert.equal(f.box.checked,false,reason);assert.equal(f.get('wb-program-stop').disabled,false,reason);
 }
});

test('active playback remains pausable and stoppable even with unavailable feedback and pending pause',async()=>{
 const s=hand('position');s.hardware.active=true;s.hardware.trial_ready=false;s.stale=true;
 s.program={run_id:'live',active:true,mode:'hardware'};
 const f=await fixture(s);
 f.get('wb-program-pause').click();f.get('wb-program-stop').click();
 assert.deepEqual(f.requests.map(r=>r.command),[{name:'program_pause',expected_run:'live'},{name:'program_stop',expected_run:'live'}]);
});

test('page exit stops only the known run',async()=>{
 const f=await fixture();f.confirm();f.start.click();
 const s=hand();s.program={run_id:'live',active:true,mode:'hardware'};s.hardware.active=true;s.hardware.trial_ready=false;
 f.publish(s);f.requests[0].reply({ok:true,program_run_id:'live',program_lease:'secret'});await settle();
 f.fire('pagehide');assert.deepEqual(f.requests[1].command,{name:'program_stop',expected_run:'live'});
});

test('an offline or superseded lease cannot cross reconnect, even for the same public run id',async()=>{
 for(const reason of ['offline','stale','mode','replacement']){
  const f=await fixture(),s=hand();f.confirm();f.start.click();
  s.program={run_id:'live',active:true,mode:'hardware'};s.hardware.active=true;s.hardware.trial_ready=false;
  f.publish(s);f.requests[0].reply({ok:true,program_run_id:'live',program_lease:'secret'});await settle();
  if(reason==='offline')f.fire('console-offline');
  if(reason==='stale')f.publish({...s,stale:true});
  if(reason==='mode')f.publish({...s,latest:{control_mode:'position'}});
  if(reason==='replacement')f.publish({...s,program:{...s.program,run_id:'other'}});
  f.publish(s);f.heartbeat();f.fire('pagehide');assert.equal(f.requests.length,1,reason);
 }
});

test('normal task-owner revalidation retains only the just-started run after a fresh state poll',async()=>{
 const f=await fixture(),s=hand();f.confirm();f.start.click();
 f.window.dispatchEvent(new CustomEvent('console-offline',{detail:{task_scope:true}}));
 s.program={run_id:'current',active:true,mode:'hardware'};s.hardware.active=true;s.hardware.trial_ready=false;f.publish(s);
 f.requests[0].reply({ok:true,program_run_id:'current',program_lease:'secret'});await settle();
 f.heartbeat();assert.deepEqual(f.requests[1].command,{name:'program_keepalive',lease:'secret'});
 assert.equal(f.box.checked,false);
});
