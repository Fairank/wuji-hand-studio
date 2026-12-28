'use strict';
const {test}=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const file=name=>fs.readFileSync(path.join(__dirname,'web',name),'utf8');

test('the original 3° probe stays under the real motion panel and out of the hidden connection hub',()=>{
 const real=[],hidden=[],probeFold={};
 const line=file('workspace.js').split('\n').find(s=>s.includes("get('probe-joint').closest('details')"));
 assert.ok(line);
 vm.runInNewContext(line,{real:{append:node=>real.push(node)},views:{connection:{append:node=>hidden.push(node)}},
  get:id=>{assert.equal(id,'probe-joint');return {closest:selector=>{assert.equal(selector,'details');return probeFold;}};}});
 assert.deepEqual(real,[probeFold]);assert.deepEqual(hidden,[]);
});

test('host check uses the current service and never passes device parameters',async()=>{
 const script=file('workbench_tools.js');
 for(const cancel of ['none','network','service','close','version','abort']){
  const lines=[],token='local',version='2026.12.21',request=new AbortController();
  let finish;
  const ctx={health:{element:{open:true}},state:{csrf:token},epoch:1,t:(_,en)=>en,
   line:(...s)=>lines.push(s),fetch:async(path,options)=>{
    assert.equal(path,'/api/action');assert.equal(options.method,'POST');
    assert.equal(options.headers['X-Console-Token'],token);
    assert.deepEqual(JSON.parse(options.body),{name:'official_system_check'});
    return {ok:true,json:()=>new Promise(resolve=>{finish=resolve})};
   }};
  vm.runInNewContext(script.slice(script.indexOf(' async function hostCheck('),script.indexOf(' async function diagnose(')),ctx);
  const job=ctx.hostCheck(1,token,version,request.signal);
  await new Promise(resolve=>setImmediate(resolve));
  if(cancel==='network')ctx.epoch++;
  if(cancel==='service')ctx.state.csrf='new';
  if(cancel==='close')ctx.health.element.open=false;
  if(cancel==='abort')request.abort();
  finish({host_check:{version:cancel==='version'?'2026.12.7':version,verdict:'warn'}});
  await job;
  assert.deepEqual(lines,cancel==='none'?[['Windows host check','Warning · wuji system check']]:[]);
 }
});

test('diagnostics only offer fresh selectable devices during interruptible scans',()=>{
 const ctx={};vm.runInNewContext(file('health_snapshot.js'),ctx);
 const now=Date.now(),row={sn:'D',selectable:true,last_seen:now-10};
 const selectable=(scan,overrides={})=>ctx.WujiHealth.read({devices:[{...row,...overrides}],...scan},null,now).rows[0].selectable;
 const scan={scanning:true,discovery_interruptible:true};
 assert.equal(selectable({scanning:true}),false);
 assert.equal(selectable(scan),true);
 assert.equal(selectable(scan,{stale:true}),false);
 assert.equal(selectable(scan,{selectable:false}),false);
});
test('the teleoperation link is passive and keeps physical follow and recovery reachable',()=>{
 const source=file('glove.js'),ctx={state:{},pendingName:'',lease:null};
 vm.runInNewContext(source.slice(source.indexOf(' function teleoperationRoute('),source.indexOf(' function render(){')),ctx);
 assert.doesNotMatch(file('device_workflows.js'),/enterTeleoperation|data-page="glove"/);
 for(const glove of [{},{busy:true,connection:'receiving',hardware:{}},
  {hardware:{active:false,stop_confirmed:false},session_cleanup:{readonly_hand_released:true}}]){
  ctx.state={glove,unconfirmed_devices:[{source:'hand'}]};assert.equal(ctx.teleoperationRoute(),'#virtual-glove');
 }
 for(const glove of [{feedback:{stale:true,device_id:'H'}},{hardware:{active:true}},{hardware:{active:null}},
  {hardware:{active:false,stop_confirmed:false}},{follow_pending:true},{follow_unconfirmed:true},{hand_unpairing:true}]){
  ctx.state={glove};assert.equal(ctx.teleoperationRoute(),'#glove');
 }
 ctx.state={unconfirmed_devices:[{source:'glove'}]};assert.equal(ctx.teleoperationRoute(),'#glove');
 ctx.state={connection_switch:{busy:true,target:{mode:'teleoperation',serial:'G'}}};
 assert.equal(ctx.teleoperationRoute(),'#virtual-glove');
 ctx.state.connection_switch.target.hand_serial='H';assert.equal(ctx.teleoperationRoute(),'#glove');
 ctx.state.connection_switch.busy=false;assert.equal(ctx.teleoperationRoute(),'#virtual-glove');
 ctx.state={};ctx.lease='held';assert.equal(ctx.teleoperationRoute(),'#glove');
 ctx.lease=null;ctx.pendingName='glove_prepare';assert.equal(ctx.teleoperationRoute(),'#glove');
});
function fixture(){
 const nodes={},handlers={},sheets={};
 const node=()=>({set id(k){nodes[k]=this},setAttribute(){},append(){},before(){},prepend(){},
  querySelector:node,replaceChildren(...children){this.children=children},addEventListener(k,fn){this[k]=fn}});
 nodes['page-records']=node();nodes['di-scan']={...node(),parentElement:node()};
 const document={getElementById:id=>nodes[id],createElement:node,documentElement:{dataset:{}}};
 const emit=(name,detail)=>handlers[name]({detail});
 const state={csrf:'test',connection:'disconnected',connection_switch:{busy:false},official_viz:{network_revision:1}};
 let held=0,refreshes=0,finish;
 const inventory={devices:[]};
 const requests=[];
 const ctx={document,addEventListener:(k,fn)=>{handlers[k]=fn},AbortController,setTimeout,clearTimeout,Blob,
  fetch:(url,opts)=>new Promise(resolve=>requests.push({url,opts,resolve:(status,body)=>resolve({status,ok:status===200,json:async()=>body})})),
  HandWorkbenchSheet:{create({id}){
   const element=node();return sheets[id]={body:node(),element,setLabels(){},open(){element.open=true},close(){element.open=false;element.close()}};
  }},
  WujiDeviceInventory:{snapshot:()=>inventory,pauseDiscovery(){held++},resumeDiscovery(){held--},
   refresh(){refreshes++;return new Promise(resolve=>{finish=()=>{emit('device-inventory-update');resolve()}})}}
 };
 ctx.window=ctx.parent=ctx;vm.runInNewContext(file('workbench_tools.js'),ctx);
 const update=(change={})=>emit('console-state',{...state,...change});
 update();emit('workspace-page','records');
 return {emit,update,inventory,nodes,ctx,requests,open:nodes['offline-open'],lab:sheets['offline-sheet'],finish:()=>finish(),held:()=>held,reads:()=>refreshes};
}
test('the single file picker keeps JSONL local and never forwards old data after cancel or replacement',async()=>{
 const f=fixture(),opening=f.open.onclick();f.finish();await opening;
 const input=f.nodes['mcap-file'];assert.equal(input.accept,'.mcap,.jsonl');
 const output=[],load=(frame)=>{frame.contentWindow={postMessage:data=>output.push(data)};frame.load();};
 const select=name=>{input.files=[Object.assign(new Blob(['nonempty']),{name})];return input.onchange();};
 await select('old.jsonl');const first=f.lab.body.children.at(-1);
 await select('fresh.JSONL');load(first);assert.equal(output.length,0);
 load(f.lab.body.children.at(-1));assert.equal(output.length,1);assert.equal(output[0].type,'wuji-jsonl.v1');
 assert.equal(await output[0].blob.text(),'nonempty');assert.equal(f.requests.length,0);
 await select('retired.jsonl');const previous=f.lab.body.children.at(-1);
 f.emit('console-offline');load(previous);assert.equal(output.length,1);
});
test('MCAP import stays scoped to the original sheet and drops late responses after replacement',async()=>{
 for(const invalidate of [f=>f.emit('workspace-page','home'),f=>f.update({csrf:'new'}),f=>f.update({connection:'connected'}),f=>f.nodes['mcap-cancel'].onclick()]){
  const f=fixture(),opening=f.open.onclick();f.finish();await opening;
  const input=f.nodes['mcap-file'];assert.ok(input);
  input.files=[{name:'sample.mcap',size:5,arrayBuffer:async()=>new ArrayBuffer(5)}];
  const promise=input.onchange();await new Promise(resolve=>setImmediate(resolve));
  assert.equal(f.requests.length,1);
  const request=f.requests[0];assert.equal(request.url,'/api/offline-recording');
  assert.equal(request.opts.headers['X-Console-Token'],'test');
  invalidate(f);assert.equal(request.opts.signal.aborted,true);
  const children=f.lab.body.children;request.resolve(200,{serial:'OLD',frames:[],nids:[]});await promise;
  assert.equal(f.lab.body.children,children);
 }
});
test('replay rechecks stale occupancy only on the visible records page, then releases on exit',async()=>{
 const f=fixture();f.inventory.devices=[{in_use:true}];
 f.update({connection:'connected'});assert.equal(f.reads(),0);
 for(let i=0;i<12;i++)f.update();
 assert.equal(f.reads(),1);assert.equal(f.open.disabled,true);
 f.inventory.devices=[];f.finish();assert.equal(f.open.disabled,false);
 const pending=f.open.onclick();f.finish();await pending;
 assert.equal(f.lab.element.open,true);assert.equal(f.held(),1);
 f.emit('workspace-page','home');assert.equal(f.held(),0);assert.equal(f.lab.body.children.length,0);
});
test('a pending replay never reopens after disconnect, service change, network change or navigation',async()=>{
 for(const invalidate of [f=>f.emit('console-offline'),f=>f.update({csrf:'replacement'}),
  f=>f.update({official_viz:{network_revision:2}}),f=>f.emit('workspace-page','home')]){
  const f=fixture(),pending=f.open.onclick();
  invalidate(f);f.update();f.emit('device-inventory-update');f.finish();await pending;
  assert.ok(!f.lab.element.open);assert.equal(f.held(),0);
 }
});
