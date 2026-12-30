const test = require('node:test');
const assert = require('node:assert/strict');
const {followPlan, current, validFrame, newRun, visibleSide} = require('./web/vision.js');

const run='9'.repeat(32);
const target=(side, generation=1)=>({side,serial:'SN_'+side,profile:'hand2_'+side,generation,mode:'MitV2',workspace:side==='left'?'main':'secondary',service:'7'.repeat(32)});
function snapshot(side='both') {
  const hands=['left','right'].map(name=>({side:name,score:.96,landmarks:Array.from({length:21},()=>[.4,.6]),q:Array(20).fill(.15)}));
  const stats={verified:side==='both'?['left','right']:[side],streak:5};
  const settings={amplitude:.5,sensitivity:1,smoothing:.4,adaptive:true,thumbScale:1,fingerScale:1,region:null};
  return {run,revision:5,seq:9,side,active:false,ready:true,status:'preview',hands,targets:[target('right'),target('left')],stats,settings};
}
test('vision consent selects only the requested side(s) and returns intact owner receipts',()=>{
  const v=snapshot();
  const both=followPlan(v);
  assert.deepEqual(both.targets,[target('left'),target('right')]);
  v.targets.reverse();
  assert.equal(followPlan(v).key,both.key);
  assert.deepEqual(followPlan(snapshot('right')).targets,[target('right')]);
  assert.equal(followPlan(snapshot('other')),null);
  v.hands[0].score=.8;v.hands[1].score=.8;
  v.hands[1].landmarks[20]=[.005,.995];assert.ok(followPlan(v));
  v.hands[1].landmarks[20]=[.005,.996];assert.equal(followPlan(v),null);
  assert.equal(visibleSide('both','left'),true);
  assert.equal(visibleSide('right','left'),false);
});
test('a newer camera image alone does not erase consent, changes to any owner field do',()=>{
  const original=snapshot(), {key}=followPlan(original);
  assert.equal(followPlan({...original,seq:10}).key,key);
  for (const patch of [{serial:'replacement'},{generation:4},{mode:'Position'},{workspace:'different'},{service:'b'.repeat(32)},{side:'left'},{profile:'hand1_right'}]){
    const v=snapshot(); Object.assign(v.targets[0],patch);
    assert.notEqual(followPlan(v)?.key,key);
  }
  for (const patch of [{revision:7},{side:'right'},{run:'0'.repeat(32)}]){
    assert.notEqual(followPlan({...original,...patch})?.key,key);
  }
});
test('incomplete, stale, already running or ambiguous targets never authorize follow',()=>{
  const v=snapshot();
  for (const patch of [{status:'starting'},{active:true},{active:null},{ready:false},{hands:[]},{revision:undefined},{seq:0},{targets:[target('left')]},{targets:[...v.targets,target('right')]},{targets:[v.targets[0],{...v.targets[1],serial:v.targets[0].serial}]}]){
    assert.equal(followPlan({...v,...patch}),null);
  }
  for(const name of ['service','profile','side','serial','generation','mode','workspace']){
    const w=snapshot();delete w.targets[0][name];assert.equal(followPlan(w),null);
  }
  for (const patch of [{q:null},{q:[1]},{q:Array(20).fill(NaN)},{landmarks:[[0,0]]},{score:NaN},{score:.79}]){
    const w=snapshot(); Object.assign(w.hands[1],patch);
    assert.equal(validFrame(w.hands[1]),false);assert.equal(followPlan(w),null);
  }
  for(const change of [{workspace:'main'},{mode:'Position'}]){
    const w=snapshot();Object.assign(w.targets[0],change);assert.equal(followPlan(w),null);
  }
});
test('late read or a reply from a previous camera run cannot overwrite a newer revision or frame',()=>{
  const prior=snapshot();
  assert.equal(current(run,prior,{...prior,seq:10}),true);
  assert.equal(current(run,prior,{...prior,revision:6}),true);
  assert.equal(followPlan({...prior,revision:6,status:'stopping',ready:false,hands:[]}),null);
  for(const patch of [{run:'8'.repeat(32)},{revision:4,seq:11},{seq:8},{revision:null},{seq:'10'}])
    assert.equal(current(run,prior,{...prior,...patch}),false);
  assert.equal(current('0'.repeat(32),null,prior),false);
  assert.match(newRun(),/^[a-f0-9]{32}$/);assert.notEqual(newRun(),newRun());
});
