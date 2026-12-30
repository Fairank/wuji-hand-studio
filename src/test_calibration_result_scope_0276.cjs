/* Actual preparation renderer; no SDK, device, native process or network. */
'use strict';
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm'),assert=require('node:assert/strict'),{test}=require('node:test');
const source=fs.readFileSync(path.join(__dirname,'web/connection_hub.js'),'utf8');
const start=source.indexOf(' function renderGuidedCalibration(c){'),end=source.indexOf(' function renderCalibration(){',start);assert(start>=0&&end>start);
const SN='WG_SYNTHETIC_RESULT_SCOPE',ID='a'.repeat(32),PROFILE='Morgan';
function fixture(){
 const fields=new Map(),parts=new Map();let viewer={fresh:true,state:{active:false,phase:'idle',session_id:null}},lastGuide,lastMeta;
 const node=()=>({hidden:false,disabled:false,checked:false,value:'',dataset:{},textContent:'',options:[{},{}],append(child){child.parentElement=this;},closest(){return this;}});
 const field=id=>{if(!fields.has(id))fields.set(id,node());return fields.get(id);};
 const calib=node(),preparation=node(),previous=node(),guideHost=node(),advanced=node(),calibrationPanel=node();
 calib.querySelector=selector=>{if(selector==='.hub-calibration-preparation')return preparation;if(!parts.has(selector))parts.set(selector,node());return parts.get(selector);};
 field('hub-profile').value=PROFILE;field('hub-side').value='right';field('hub-calib-interface').value='guided';
 const device={sn:SN,device_type:'wuji_glove',side:'right'};
 const person={name:PROFILE,right_hand:{calibrated:true},left_hand:{calibrated:false}};
 const data={available:true,calibration_supported:true,guided_native:true,metadata_current:true,current:person,users:[person],run:{id:ID,serial:SN,user:PROFILE,side:'right',running:false,status:'completed',source:'official_jsonl_native',interface:'guided',exit_code:0,cleanup_confirmed:true}};
 const ctx={consoleState:{csrf:'A',calibrated_teleoperation:{run_id:ID,can_continue:true}},calibrationFresh:true,busy:false,cancelStartPending:false,calibrationStartPending:false,startCancelRequested:false,refreshPending:false,actionError:'',refreshError:'',replacementContext:'',lastStartedRunId:ID,lastStartedContext:null,previousResultRunId:'',nextAction:null,
  object:v=>!!v&&typeof v==='object'&&!Array.isArray(v),t:(zh,en)=>en,noticeText:value=>value??'',window:{WujiDeviceUse:{}},$:field,calib,previous,guideHost,advanced,calibrationPanel,
  officialViz:{snapshot:()=>viewer,selection:()=>({serial:SN,device}),setCalibrationState:value=>lastMeta=value},
  sideOf:row=>row?.side||row?.handedness||'',calibrationSdkOwner:()=>false,gloveFresh:()=>true,sessionBlock:()=>'',calibrationVisible:()=>true,
  write:(id,value)=>field(id).textContent=value,options:(element,items,value)=>element.value=value,
  guide:{render:(value,context)=>lastGuide={data:value,context}}};
 ctx.wantedGlove=SN;
 vm.createContext(ctx);vm.runInContext(source.slice(source.indexOf(' const milliseconds='),source.indexOf(' function gloveFresh('))+source.slice(source.indexOf(' function calibrationDiscovery('),source.indexOf(' function sessionBlock('))+source.slice(start,end)+'\nthis.render=renderGuidedCalibration;',ctx);
 return {ctx,data,field,calib,preparation,previous,guideHost,parts,render:()=>ctx.render(data),viewer:value=>viewer=value,guide:()=>lastGuide,meta:()=>lastMeta,newViewer:()=>viewer={fresh:true,state:{active:true,phase:'running',session_id:'b'.repeat(32),reported_device:device}}};
}
function setupDiscovery(){
 const f=fixture(),device=f.ctx.officialViz.selection().device;
 const row={...device,last_seen:Date.now(),kind:'glove',conflict:false,selectable:true};
 const inventory={devices:[row],backend:'windows_native',scanning:true,discovery_interruptible:true};
 const state={devices:[device],active:false,phase:'idle',reserved:false,scanning:true,busy:true,scan_cleanup_required:false};
 const view={fresh:true,state};
 f.viewer(view);f.ctx.window.WujiDeviceInventory={snapshot:()=>inventory};
 Object.assign(f.ctx.consoleState,{connection:'disconnected',hardware:{active:false}});
 f.data.run={running:false};device.last_seen=Date.now();
 vm.runInContext(source.slice(source.indexOf(' function gloveFresh('),source.indexOf(' const sideOf='))+source.slice(source.indexOf(' function sessionBlock('),source.indexOf(' async function refresh(force=false)')),f.ctx);
 f.render();f.field('hub-replace').checked=true;f.render();
 return {f,state,view,device,inventory,row};
}
test('only the explicit native Start may take priority over confirmed read-only discovery',()=>{
 const {f,view,state,inventory}=setupDiscovery();
 assert.equal(f.meta().ready,true);assert.match(f.field('hub-calib-ready-note').textContent,/verify/);
 assert.ok(f.ctx.sessionBlock()); // legacy commands cannot take over
 for(const [owner,changes] of [[inventory,{discovery_interruptible:false}],[inventory,{workspace_errors:['busy']}],[view,{pending:'official_viz_start'}],[state,{phase:'starting'}],[state,{active:true}],[state,{reserved:true}],[state,{session_id:ID}],[state,{scan_cleanup_required:true}],[state,{error:'unconfirmed'}]]){
  const old={...owner};Object.assign(owner,changes);f.render();assert.equal(f.meta().ready,false,JSON.stringify(changes));
  for(const key of Object.keys(changes))owner[key]=old[key];
 }
 state.scanning=state.busy=false;f.render();
 assert.equal(f.field('hub-replace').checked,false); // session changes invalidate consent
 f.field('hub-replace').checked=true;f.render();assert.equal(f.meta().ready,true);
 f.field('hub-replace').checked=false;f.render();assert.equal(f.meta().ready,false);
});
test('elapsed time retains only the selected native glove as a re-discovery intent',()=>{
 const {f,device,row,inventory,state}=setupDiscovery();
 state.scanning=state.busy=inventory.scanning=false;
 row.last_seen=device.last_seen=Date.now()-46000;row.stale=true;row.selectable=false;
 f.render();assert.equal(f.meta().ready,true);assert.match(f.field('hub-calib-ready-note').textContent,/verify/);
 for(const [owner,changes] of [[row,{conflict:true}],[row,{side:'left'}],[row,{kind:'hand'}],[row,{in_use:true}],[device,{last_seen:0}],[device,{selectable:false}],[state,{devices:[device,device]}],[inventory,{devices:[]}],[inventory,{backend:'sdk_session'}],[f.ctx,{wantedGlove:'WG_OTHER'}]]){
  const old={...owner};Object.assign(owner,changes);f.render();assert.equal(f.meta().ready,false,JSON.stringify(changes));
  for(const key of Object.keys(changes))owner[key]=old[key];
 }
 assert.equal(row.selectable,false);assert.equal(row.stale,true);
});
// Run the same transition sequence on both sides of the discovery TTL.
// Each blocker must clear without a new selection, scan, or action.
for(const expired of [false,true])for(const scanning of [false,true]){
 test(`calibration readiness and recovery: expired=${expired}, scanning=${scanning}`,()=>{
  const {f,state,view,device,inventory,row}=setupDiscovery();
  const c=f.ctx.consoleState;
  state.scanning=state.busy=inventory.scanning=inventory.discovery_interruptible=scanning;
  if(expired){row.last_seen=device.last_seen=Date.now()-45000;row.stale=true;row.selectable=false;}
  function verify(expected,reason){
   f.render();
   assert.equal(f.meta().ready,expected,reason);
   assert.equal(f.field('hub-calib-start').disabled,!expected,reason);
   assert.equal(f.field('hub-profile').value,PROFILE);
   if(!expected)assert.ok(f.field('hub-calib-ready-note').textContent,reason);
  }
  verify(true,'initial');
  for(const [subject,key,block] of [
   [view,'fresh',false],[view,'pending','official_viz_stop'],[state,'scan_cleanup_required',true],
   [state,'native_release','unconfirmed'],[state,'reserved',true],[row,'conflict',true],
   [row,'side','left'],[inventory,'devices',[row,row]],[c,'connection_switch',{busy:true}],
   [c,'connection_switch',{cleanup_error:'pending'}],[c,'connection_switch',{user_catalog:{busy:true}}],
   [c,'unconfirmed_devices',['WG_OTHER']],[c,'glove',{busy:true,glove_serial:'WG_OTHER'}],
   [c,'hardware',{active:true}],[c,'connection','connecting'],[c,'recording',{active:true}],
   [c,'parameter_sync',{busy:true}],[f.data,'metadata_current',false],[f.data,'cleanup_required',true]
  ]){
   const previous=subject[key];subject[key]=block;verify(false,key);subject[key]=previous;verify(true,'after '+key);
  }
 });
}
test('a merged directory conflict supersedes cached discovery and an exact Viewer, for that serial only',()=>{
 for(const mode of ['idle','scanning','viewer','sdk']){
  const {f,state,inventory,device}=setupDiscovery();
  state.busy=state.scanning=inventory.scanning=mode==='scanning';
  if(mode==='viewer')Object.assign(state,{active:true,phase:'running',session_id:ID,reported_device:device});
  if(mode==='sdk')f.ctx.calibrationSdkOwner=()=>true;
  f.render();f.field('hub-replace').checked=true;
  inventory.devices=[];inventory.conflicts=[{serial:SN,fields:['side']}];
  f.render();assert.equal(f.meta().ready,false,mode);assert.match(f.field('hub-calib-ready-note').textContent,/conflict/);
  inventory.conflicts=[{serial:'WG_OTHER',fields:['side']}];f.render();assert.equal(f.meta().ready,true,mode);
 }
});
test('a running Viewer before the first ever calibration has no prior run or handover receipt',()=>{
 for(const run of [{running:false},{id:null,running:false},{id:'',running:false}]){
  const {f,device}=setupDiscovery();
  f.ctx.lastStartedContext=null;f.ctx.lastStartedRunId='';f.data.run=run;
  f.viewer({fresh:true,state:{busy:false,scanning:false,active:true,reserved:true,phase:'running',session_id:ID,reported_device:device}});
  f.render();assert.equal(f.meta().ready,false);assert.equal(f.field('hub-replace').checked,false);
  f.field('hub-replace').checked=true;f.render();assert.equal(f.meta().ready,true);
  assert.equal(f.calib.dataset.currentResult,'false');
 }
});
test('replacement consent is never carried over to a different glove or wearer',()=>{
 const {f,device,state,row}=setupDiscovery();
 const serial='WG_OTHER';
 f.ctx.wantedGlove=serial;device.sn=row.sn=serial;
 f.ctx.officialViz.selection=()=>({serial,device});f.render();
 assert.equal(f.field('hub-replace').checked,false);assert.equal(f.meta().ready,false);
 f.field('hub-replace').checked=true;f.render();assert.equal(f.meta().ready,true);
 f.data.users.push({...f.data.current,name:'Another'});f.field('hub-profile').value='Another';f.render();
 assert.equal(f.field('hub-replace').checked,false);assert.equal(f.meta().ready,false);
 assert.equal(state.scanning,true);
});
test('stale glove recovery only opens the glove list. A fresh choice restores normal gates',()=>{
 const f=fixture(),choices=[];
 f.data.run={running:false};f.ctx.gloveFresh=()=>false;
 f.ctx.window.WujiDeviceUse.choose=kind=>choices.push(kind);
 f.render();
 assert.match(f.field('hub-calib-ready-note').textContent,/stale/);
 assert.equal(f.field('hub-calib-next').hidden,false);
 assert.equal(f.meta().ready,false);assert.deepEqual(choices,[]);
 f.ctx.nextAction();assert.deepEqual(choices,['glove']);
 f.ctx.gloveFresh=()=>true;f.render();
 assert.equal(f.ctx.nextAction,null);assert.equal(f.field('hub-calib-next').hidden,true);
 assert.equal(f.meta().ready,false);
 assert.match(f.field('hub-calib-ready-note').textContent,/Confirm replacement/);
 f.field('hub-replace').checked=true;f.render();
 assert.equal(f.meta().ready,true);
 assert.match(f.field('hub-calib-ready-note').textContent,/Morgan.+right.+Start calibration/i);
});
test('same service complete then stale SDK then a new exact CLI session moves the old result into history',()=>{
 const f=fixture();f.render();assert.equal(f.calib.dataset.currentResult,'true');assert.equal(f.previous.hidden,true);
 f.ctx.consoleState.calibrated_teleoperation={run_id:ID,connected:true,busy:false};f.render();assert.equal(f.calib.dataset.currentResult,'true');
 f.ctx.consoleState.calibrated_teleoperation={run_id:ID,connected:false,busy:false,phase:'connecting'};f.render();
 f.newViewer();f.render();assert.equal(f.calib.dataset.currentResult,'false');assert.equal(f.previous.hidden,false);assert.equal(f.guideHost.parentElement,f.previous);assert.equal(f.preparation.hidden,false);
 assert.equal(f.field('hub-profile').value,PROFILE);assert.equal(f.field('hub-calib-interface').value,'guided');assert.match(f.field('hub-calib-ready-note').textContent,/Confirm replacement/);
});
test('a continuation offer cannot attribute an old run to a new Viewer even without a local start receipt',()=>{
 const f=fixture();f.ctx.lastStartedRunId='';f.newViewer();f.render();assert.equal(f.calib.dataset.currentResult,'false');assert.equal(f.guide().context.previous,true);
});
test('current guided completion without a replacement Viewer remains in the result area',()=>{
 const f=fixture();f.render();assert.equal(f.calib.dataset.currentResult,'true');assert.equal(f.previous.hidden,true);assert.equal(f.guideHost.parentElement,f.calib);assert.equal(f.guide().context.previous,false);
});
test('running original terminal and unconfirmed cleanup stay current and keep the chosen interface',()=>{
 for(const cleanup of [false,true]){const f=fixture();f.field('hub-calib-interface').value='terminal';Object.assign(f.data.run,{source:'official_tty',interface:'terminal',running:!cleanup,status:cleanup?'session_ended':'terminal',user:null});f.data.cleanup_required=cleanup;f.render();assert.equal(f.previous.hidden,true);assert.equal(f.guide().context.previous,false);assert.equal(f.preparation.hidden,true);assert.equal(f.field('hub-calib-interface').value,'terminal');assert.equal(f.parts.get('.hub-calib-profile-field').hidden,true);}
});
test('terminal completion followed by exact CLI reconnect preserves terminal choice and wearer while keeping the old terminal historical',()=>{
 const f=fixture();f.field('hub-calib-interface').value='terminal';Object.assign(f.data.run,{source:'official_tty',interface:'terminal',status:'session_ended',user:null});f.newViewer();f.render();assert.equal(f.previous.hidden,false);assert.equal(f.preparation.hidden,false);assert.equal(f.field('hub-calib-interface').value,'terminal');assert.equal(f.field('hub-profile').value,PROFILE);assert.equal(f.meta().human,true);
});
test('late old run reads remain historical after new CLI preparation, while the next real run becomes current',()=>{
 const f=fixture();f.newViewer();f.render();f.render();assert.equal(f.guide().context.previous,true);
 Object.assign(f.data.run,{id:'c'.repeat(32),running:true,status:'collecting'});f.viewer({fresh:true,state:{active:false,phase:'idle',session_id:null}});f.render();assert.equal(f.previous.hidden,true);assert.equal(f.guide().context.previous,false);assert.equal(f.preparation.hidden,true);
});
test('a successor Viewer closing or becoming unknown cannot revive the prior completed result',()=>{
 const f=fixture();f.newViewer();f.render();assert.equal(f.guide().context.previous,true);
 for(const viewer of [{fresh:true,state:{active:false,phase:'idle',session_id:null}},{fresh:false,state:{active:true,phase:'running',session_id:'b'.repeat(32)}},{fresh:true,state:{active:false,phase:'error',session_id:null}}]){f.viewer(viewer);f.render();assert.equal(f.calib.dataset.currentResult,'false');assert.equal(f.previous.hidden,false);assert.equal(f.guide().context.previous,true);}
 f.newViewer();f.render();assert.equal(f.guide().context.previous,true);assert.equal(f.field('hub-profile').value,PROFILE);
});
test('missing shared selection presents one entry point, while cleanup remains visible',()=>{
 const f=fixture();
 f.ctx.officialViz.selection=()=>({serial:'',device:null});
 f.ctx.calibrationFresh=false;
 f.ctx.refreshError='Synthetic metadata unavailable';
 f.render();
 assert.equal(f.field('hub-calib-ready-note').textContent,'');
 assert.equal(f.field('hub-calib-next').hidden,true);
 assert.equal(f.field('hub-calib-start').disabled,true);
 assert.equal(f.ctx.calibrationPanel.dataset.waitingForSelection,'false','previous result still has a stage');
 f.data.cleanup_required=true;
 f.render();
 assert.match(f.field('hub-calib-ready-note').textContent,/End and verify/);
 assert.equal(f.guideHost.hidden,false);
});
test('the empty calibration stage is suppressed only until selection, history or a session appears',()=>{
 const f=fixture(),select=f.ctx.officialViz.selection,absent=()=>({serial:'',device:null});
 f.data.run={status:'idle',running:false};f.ctx.officialViz.selection=absent;
 f.render();assert.equal(f.ctx.calibrationPanel.dataset.waitingForSelection,'true');
 f.ctx.officialViz.selection=select;
 f.render();assert.equal(f.ctx.calibrationPanel.dataset.waitingForSelection,'false');
 f.ctx.officialViz.selection=absent;f.ctx.calibrationStartPending=true;
 f.render();assert.equal(f.ctx.calibrationPanel.dataset.waitingForSelection,'false');
 f.ctx.calibrationStartPending=false;f.data.run={status:'running',running:true};
 f.render();assert.equal(f.ctx.calibrationPanel.dataset.waitingForSelection,'false');
 f.data.run={status:'idle',running:false};f.data.cleanup_required=true;
 f.render();assert.equal(f.ctx.calibrationPanel.dataset.waitingForSelection,'false');
 f.data.cleanup_required=false;f.data.run={status:'completed',running:false,result:{type:'result'}};
 f.render();assert.equal(f.ctx.calibrationPanel.dataset.waitingForSelection,'false');
});
test('retiring an old result does not retire a different new run or hide its cleanup',()=>{
 const f=fixture();f.newViewer();f.render();f.viewer({fresh:true,state:{active:false,phase:'idle',session_id:null}});
 Object.assign(f.data.run,{id:'c'.repeat(32),running:true,status:'collecting'});f.ctx.lastStartedRunId=f.data.run.id;f.render();assert.equal(f.guide().context.previous,false);
 f.data.run.running=false;f.data.run.status='completed';f.render();assert.equal(f.calib.dataset.currentResult,'true');assert.equal(f.guide().context.previous,false);
 f.data.cleanup_required=true;f.data.run.id=ID;f.render();assert.equal(f.guide().context.previous,false);assert.equal(f.preparation.hidden,true);
});
