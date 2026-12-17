const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

function setup() {
  const window = {WujiSettings:{}, WujiLocale:{lang:'zh'}, addEventListener(){}};
  const host = {contains:node=>node.inSettings, prepend(bar){this.bar=bar;}};
  const document = {
    getElementById:id=>id==='settings-updates'?host:null,
    createElement:()=>({append(node){this.child=node;}}),
  };
  vm.runInNewContext(fs.readFileSync(path.join(__dirname,'web','update_checks.js'),'utf8'),{window,document});
  return {register:window.WujiSettings.setCheck, all:host.bar.child, bar:host.bar};
}

test('one release check per card despite duplicate input or an isolated failure',async()=>{
  const {register,all}=setup(), calls=[];
  for(const name of ['workbench','cli','sdk']){
    const button={inSettings:true};
    register(button,async()=>{calls.push(name);if(name==='cli')throw Error('offline');});
    assert.equal(button.hidden,true);
  }
  assert.equal(all.textContent,'检查全部更新');
  await Promise.all([all.onclick(),all.onclick()]);
  assert.deepEqual(calls,['workbench','cli','sdk']);
  assert.equal(all.disabled,false);
  await all.onclick();
  assert.equal(calls.length,6);
});

test('standalone cards, pending work and explicit recovery are excluded',async()=>{
  const {register,all,bar}=setup(), calls=[];
  const sheet={inSettings:false}, busy={inSettings:true,disabled:true};
  const recovery={inSettings:true,onclick:()=>calls.push('recovery')};
  register(sheet,()=>calls.push('sheet'));
  register(busy,()=>calls.push('busy'));
  register(recovery,null);
  assert.equal(sheet.hidden,false);
  assert.equal(recovery.hidden,false);
  assert.equal(all.disabled,true);
  await all.onclick();
  const active={inSettings:true};
  register(active,()=>calls.push('check'));
  await all.onclick();
  assert.deepEqual(calls,['check']);
  register(active,null);register(busy,null);
  assert.equal(bar.hidden,true);
  recovery.onclick();
  assert.deepEqual(calls,['check','recovery']);
});

test('a stale release check cannot run after a card changes to recovery',async()=>{
  const {register,all}=setup(), second={inSettings:true};
  const calls=[];
  register({inSettings:true},()=>{calls.push('first');register(second,null);});
  register(second,()=>calls.push('stale'));
  await all.onclick();
  assert.deepEqual(calls,['first']);
  assert.equal(second.hidden,false);
});
