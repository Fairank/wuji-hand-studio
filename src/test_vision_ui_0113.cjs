const test = require('node:test');
const assert = require('node:assert/strict');
const {framePoint, regionFrom, stepRegion, followPlan, sameSettings} = require('./web/vision.js');

test('region uses mirrored image coordinates without including letterboxing or reversing twice',()=>{
  const box={left:50,top:10,width:500,height:250};
  assert.deepEqual(framePoint(box,300,300,175,10),[0,0]);
  assert.deepEqual(framePoint(box,300,300,425,260),[1,1]);
  assert.equal(framePoint(box,300,300,120,100),null);
  assert.equal(framePoint(box,300,300,450,200),null);
  assert.deepEqual(framePoint(box,300,300,450,200,true),[1,.76]);
  assert.deepEqual(framePoint(box,1000,250,175,135),[.25,.5]);
  assert.equal(framePoint(box,1000,250,175,60),null);
  assert.equal(framePoint(box,0,0,300,135),null);
  assert.equal(framePoint(box,200,200,NaN,80),null);
  assert.deepEqual(regionFrom([.8,.9],[.42,.1]),[.42,.1,.8,.9]);
  assert.equal(regionFrom([.1,.2],[.15,.5]),null);
  assert.equal(regionFrom([.1,.2],[.9,.21]),null);
});
test('keyboard region always stays within the frame and preserves minimum span',()=>{
  const r=[.15,.2,.8,.9];
  assert.deepEqual(stepRegion(r,'ArrowLeft',false),[.1,.2,.75,.9]);
  assert.deepEqual(stepRegion(r,'ArrowRight',true),[.15,.2,.85,.9]);
  assert.deepEqual(stepRegion([0,.1,.2,.5],'ArrowLeft',true),[0,.1,.2,.5]);
  assert.deepEqual(stepRegion([.2,.5,.8,1],'ArrowDown',false),[.2,.5,.8,1]);
});
const settings={amplitude:.5,sensitivity:1,smoothing:.4,thumbScale:1,fingerScale:1,adaptive:true,region:[.1,.15,.86,.9]};
const target={side:'right',profile:'hand2_right',serial:'WH2-SIM-R',generation:3,mode:'MitV2',service:'a'.repeat(32),workspace:'main'};
const state={run:'b'.repeat(32),revision:1,seq:12,status:'preview',side:'right',targets:[target],active:false,ready:true,
  hands:[{side:'right',score:.93,q:Array(20).fill(0),landmarks:Array.from({length:21},()=>[.4,.35])}],
  settings,stats:{streak:5,verified:['right'],reason:''}};
test('operator proof and a full stable streak are required, invalidating changes require fresh consent',()=>{
  const first=followPlan(state);
  assert.ok(first);
  assert.equal(followPlan({...state,settings:undefined,stats:undefined}),null);
  assert.equal(followPlan({...state,settings:null}),null);
  assert.equal(followPlan({...state,settings:{amplitude:.5,sensitivity:1,smoothing:.4}}),null);
  for(const stats of [null,{}, {streak:4,verified:['right']},{streak:5,verified:['left']},{streak:5,verified:'right'}]){
    assert.equal(followPlan({...state,stats}),null);
  }
  const wrong=structuredClone(state);
  wrong.hands[0].landmarks[18][1]=.915;
  assert.equal(followPlan(wrong),null);
  assert.equal(sameSettings(settings,structuredClone(settings)),true);
  for(const patch of [{region:null},{region:[.05,.15,.86,.9]},{thumbScale:1.04},{fingerScale:.92},{adaptive:false}]){
    const changed={...settings,...patch};
    assert.equal(sameSettings(settings,changed),false);
    assert.notEqual(followPlan({...state,settings:changed})?.key,first.key);
  }
});
