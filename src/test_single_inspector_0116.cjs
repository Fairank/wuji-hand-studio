/* One accepted renderer frame and the production helpers. No network or device. */
'use strict';
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const test=require('node:test'),assert=require('node:assert/strict');
const read=file=>fs.readFileSync(path.join(__dirname,'web',file+'.js'),'utf8');
const source=read('visual');
function section(first,last){
  const start=source.indexOf(first),end=source.indexOf(last,start);
  assert(start>=0&&end>start);
  return source.slice(start,end);
}
function setup(){
  const profile='hand2_right',serial='TEST_HAND';
  const state={csrf:'test',connection:'connected',device_profile:{id:profile},device_id:serial,stale:false};
  const bus_voltage={age_ms:1800,sampled_at_ms:10000,device_id:serial,
    samples:Array.from({length:20},(_,i)=>({nid:i+1+Math.floor(i/4),vbus_V:24+i/100}))};
  const meta={mode:'live',ready:true,device_profile:profile,view_source:'feedback',demonstration_display:'feedback',
    demonstration_profile:profile,device_id:serial,source_seq:8,active_joints:20,
    feedback:{device_id:serial,stale:false,latest:{seq:8},metrics:{bus_voltage}}};
  const frame={kind:'ready',service:'test',started:100,expires:2600,meta};
  const window={WujiDemonstration:{selectedHand:()=>serial}};
  const ctx={window,state,serviceOffline:false,hasImage:true,sourceScope:'unit',Date:{now:()=>10001},
    text:(zh,en)=>en,sourceKind:m=>m,demonstrationProfile:()=>profile,demonstrationMode:()=>'feedback'};
  vm.createContext(ctx);
  vm.runInContext(read('action_picker'),ctx);
  vm.runInContext(read('group_view'),ctx);
  vm.runInContext(section('  function payloadMatches(','  function discardImage(')+
    section('  const fmt=','  const singlePanel='),ctx);
  ctx.lastImageScope=ctx.imageScope(meta);
  return {ctx,meta,frame,state,profile,bus_voltage,inspect:(tab='voltage',elapsed=10)=>ctx.inspectSingle(tab,frame,100+elapsed)};
}
test('only the displayed verified frame supplies bus readings, including request delay in expiry',()=>{
  const f=setup(),values=f.inspect();
  assert.equal(values.ttl,190);
  assert.equal(values.rows.length,20);
  assert.equal(values.rows[0][1],'24.00 V');
  assert.equal(values.rows.at(-1)[0],'NID 24');
  assert.equal(f.inspect('voltage',200),null);
  assert.equal(f.inspect('report').rows[0][1],'TEST_HAND');
  for(const change of [
    x=>x.state.stale=true,x=>x.ctx.serviceOffline=true,x=>x.ctx.hasImage=false,
    x=>x.frame.kind='loading',x=>x.frame.service='old',x=>x.frame.expires=110,
    x=>x.ctx.lastImageScope='different',x=>x.meta.source_seq++,x=>x.meta.device_profile='hand2_left',
    x=>x.ctx.window.WujiDemonstration.selectedHand=()=>'other',x=>x.ctx.demonstrationMode=()=>'preview',
    x=>x.meta.feedback.device_id='other',x=>x.meta.feedback.stale=true,
    x=>x.bus_voltage.device_id='other',x=>x.bus_voltage.samples.pop(),x=>x.bus_voltage.samples[7].vbus_V=NaN,
    x=>x.bus_voltage.sampled_at_ms=5000,x=>x.bus_voltage.sampled_at_ms=12000
  ]){
    const x=setup();change(x);assert.equal(x.inspect(),null,String(change));
  }
});
test('report follows actual preview identity and progress, never cached voltage or another run',()=>{
  const f=setup(),p={run_id:'r1',display_profile:f.profile,action:'dance_wave',label:'Finger wave',
    active:true,hardware_motion:false,running:true,cycles:3,duration_s:16,elapsed_s:8};
  f.ctx.demonstrationMode=()=>'preview';
  const run={...p};f.state.demonstration_playback={[f.profile]:run};
  Object.assign(f.meta,{mode:'demo',playback:p,view_source:'preview',demonstration_display:'preview'});
  f.ctx.lastImageScope=f.ctx.imageScope(f.meta);
  assert.equal(f.inspect(),null);
  assert.equal(f.inspect('report').rows[2][1],'50%');
  assert.equal(f.inspect('report',750),null);
  run.running=p.running=false;run.elapsed_s=p.elapsed_s=48;
  assert.equal(f.inspect('report').rows[1][1],'Completed');
  run.action='other';assert.equal(f.inspect('report'),null);
  run.action=p.action;run.run_id='r2';assert.equal(f.inspect('report'),null);
});
