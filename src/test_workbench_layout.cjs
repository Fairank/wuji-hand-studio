'use strict';
const {test}=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const file=name=>fs.readFileSync(path.join(__dirname,'web',name),'utf8');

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
 const ctx={document,addEventListener:(k,fn)=>{handlers[k]=fn},
  HandWorkbenchSheet:{create({id}){
   const element=node();return sheets[id]={body:node(),element,setLabels(){},open(){element.open=true},close(){element.open=false;element.close()}};
  }},
  WujiDeviceInventory:{snapshot:()=>inventory,pauseDiscovery(){held++},resumeDiscovery(){held--},
   refresh(){refreshes++;return new Promise(resolve=>{finish=()=>{emit('device-inventory-update');resolve()}})}}
 };
 ctx.window=ctx.parent=ctx;vm.runInNewContext(file('workbench_tools.js'),ctx);
 const update=(change={})=>emit('console-state',{...state,...change});
 update();emit('workspace-page','records');
 return {emit,update,inventory,open:nodes['offline-open'],lab:sheets['offline-sheet'],finish:()=>finish(),held:()=>held,reads:()=>refreshes};
}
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
