'use strict';
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const test=require('node:test'),assert=require('node:assert/strict');
function guide(lang='zh'){
  const window={WujiLocale:{lang}};
  vm.runInNewContext(fs.readFileSync(path.join(__dirname,'web/connection_guide.js'),'utf8'),{window});
  return window.WujiConnectionGuide;
}
test('the guide only directs setup when a glove is selected, and preserves blocking messages',()=>{
  const {teleoperation}=guide(),input={phase:'idle',selected:true};
  assert.match(teleoperation({...input,selected:false}).reason,/选择手套/);
  assert.equal(teleoperation({...input,selected:false}).calibrate,false);
  assert.equal(teleoperation(input).calibrate,true);
  assert.match(teleoperation({...input,startDisabled:true,blocked:'测试阻断'}).reason,/测试阻断/);
  for(const phase of ['idle','ready','prepared','preview','following','handover','offline']){
    assert.equal(teleoperation({...input,phase,reason:'必须停用'}).reason,'必须停用');
    assert.equal(teleoperation({...input,phase,reason:'必须停用'}).calibrate,false);
  }
});
test('preview is distinct from physical follow and paused or unavailable sessions stay gated',()=>{
  const {teleoperation}=guide('en'),view={phase:'preview'};
  assert.match(teleoperation(view).reason,/hand/i);
  assert.match(teleoperation({...view,canPrepare:true,target:'H2'}).reason,/serial/i);
  assert.doesNotMatch(teleoperation({...view,virtual:true}).reason,/physical|follow|connect/i);
  assert.equal(teleoperation({phase:'prepared',followReady:false}).reason,'');
  assert.match(teleoperation({phase:'prepared',followReady:true}).reason,/clear/i);
  assert.match(teleoperation({phase:'prepared',followReady:true,confirmed:true}).reason,/start/i);
});
test('selection guidance distinguishes stale feedback, calibration and device identity',()=>{
  const {selection}=guide();
  assert.match(selection({kind:'hand',staleFeedback:true}),/反馈/);
  assert.match(selection({kind:'glove',canConnect:true}),/标定/);
  assert.match(selection({kind:'hand',canConnect:true}),/序列号/);
  assert.equal(selection({kind:'hand',canConnect:false}),'');
  assert.equal(selection({kind:'glove',canConnect:true,owner:true}),'');
});
