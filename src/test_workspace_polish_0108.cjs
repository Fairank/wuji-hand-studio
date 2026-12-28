'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const {available,find} = require('./web/workspace_polish.js');
const labels = (kind,key) => key;
const idle = {csrf:'unit', connection:'disconnected', stale:true, hardware:{active:false}};

test('navigation is available without a hand even though hand feedback is absent', () => {
  assert.equal(available(idle),true);
  assert.equal(available({...idle,connection:'connected',stale:false}),true);
  for (const update of [
    {csrf:''}, {connection:'connected'}, {connection:'connecting'}, {hardware:{}},
    {hardware:{active:null}}, {hardware:{active:true}}, {glove:{hardware:{active:true}}},
    {glove:{hardware:{active:null}}}, {glove:{follow_unconfirmed:true}}, {glove:{follow_pending:true}},
    {group:{active:true}}, {program:{active:true}}, {unconfirmed_devices:['one']},
    {connection_switch:{busy:true}}, {official_calibration:{run:{running:true}}},
  ]) assert.equal(available({...idle,...update}),false,JSON.stringify(update));
  assert.equal(available(null),false);
});

test('simple mode only suggests visible destinations and accepts bilingual queries', () => {
  const devices = [{sn:'test',kind:'hand'}];
  assert.deepEqual(find('',false,labels,devices).map(x=>x.key),
    ['home','connection','library','glove','records','settings']);
  assert.deepEqual(find('  mCaP  回放 ',false,labels,devices),[{kind:'page',key:'records',label:'records'}]);
  assert.deepEqual(find('主题',false,labels,[]),[{kind:'tab',key:'appearance',label:'appearance'}]);
  assert.deepEqual(find('固件',false,()=>'',[]),[]);
  assert.deepEqual(find('feedback',false,labels,[]),[]);
  assert.equal(find('feedback',true,labels,[])[0].key,'feedback');
});

test('device result is a location only and excludes missing, stale and duplicate serials', () => {
  const devices = [{sn:'sim1',model:'Hand 2'}, {sn:'sim2',stale:true}, {}, null,
    {serial:'sim1',kind:'hand'}, {sn:'sim3',kind:'glove'}];
  assert.deepEqual(find('SIM',true,labels,devices),[
    {kind:'device',key:'sim1',label:'Hand 2 · sim1'},
    {kind:'device',key:'sim3',label:'glove · sim3'}
  ]);
  assert.deepEqual(find('sim1 hand',false,labels,devices).map(x=>x.key),['sim1']);
  assert.deepEqual(find('sim2',false,labels,devices),[]);
});
