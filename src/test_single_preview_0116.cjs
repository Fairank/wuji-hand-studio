/* Use the shipped preview formatter. No device, player or service is started. */
'use strict';
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const test=require('node:test'),assert=require('node:assert/strict');
const window={};
vm.runInNewContext(fs.readFileSync(path.join(__dirname,'web/action_picker.js'),'utf8'),{window});
const wave={action:'dance_wave',label:'逐指波浪 · 逐指波浪 / Finger wave',active:true,running:false,
  hardware_motion:false,cycles:3,cycle:3,elapsed_s:48,duration_s:16};
const info=(overrides={},lang='zh')=>window.WujiActionPicker.previewInfo({...wave,...overrides},(zh,en)=>lang==='zh'?zh:en);

test('completed preview has one localized title and replay, not resume',()=>{
  for(const [lang,label,phase,button] of [['zh','逐指波浪','已完成','重播'],['en','Finger wave','Completed','Replay']]){
    const p=info({},lang);
    assert.equal(p.label,label);
    assert.equal(p.phase,phase);
    assert.equal(p.button,button);
    assert.equal(p.percent,100);
  }
});
test('paused, looping and near-end previews do not announce completion',()=>{
  for(const change of [{cycles:0},{elapsed_s:47.999},{elapsed_s:16}]){
    const p=info(change);
    assert.equal(p.phase,'已暂停');
    assert.equal(p.button,'继续');
    assert.ok(p.percent>=0&&p.percent<100);
  }
  const p=info({running:true,elapsed_s:20});
  assert.equal(p.phase,'播放中');
  assert.equal(p.button,'暂停');
  assert.equal(p.percent,25);
});
test('retain distinct sequence stages and avoid stale or unverified status',()=>{
  for(const [action,label] of [['clock','报时 · 1'],['text_sequence','文字 · W'],['dance_wave','逐指波浪 · 第二节']])
    assert.equal(info({action,label}).label,label);
  for(const change of [{action:3},{active:false},{hardware_motion:true},{duration_s:0},{elapsed_s:NaN},{running:null}])
    assert.equal(info(change),null);
});
test('switching to preview keeps active hand warnings and never shows stale progress',()=>{
  class Element{
    constructor(){this.children=[];this.dataset={};}
    append(...n){this.children.push(...n);}
    replaceChildren(...n){this.children=n;}
    addEventListener(){}
    setAttribute(){}
    closest(){return null;}
    querySelectorAll(){return [];}
  }
  const nodes=new Map(),events={};
  const get=id=>{if(!nodes.has(id))nodes.set(id,new Element());return nodes.get(id);};
  const document={getElementById:get,createElement:()=>new Element(),body:new Element()};
  const scope={document,Option:Element,window:{addEventListener:(name,fn)=>events[name]=fn}};
  vm.runInNewContext(fs.readFileSync(path.join(__dirname,'web/action_picker.js'),'utf8'),scope);
  const picker=scope.window.WujiActionPicker.create({root:new Element(),text:zh=>zh,onSelect(){}});
  picker.setCatalog([{id:wave.action,group:'dance',zh:'逐指波浪',en:'Finger wave',hardware:true}]);
  const status=get('performance-status'),hardware={active:true,trial_phase:'核对动作'};
  picker.update({playback:wave,hardware});
  assert.equal(status.textContent,'核对动作');
  picker.setPreview(true);
  assert.equal(status.textContent,'实机任务 · 核对动作');
  picker.update({playback:wave,hardware:{...hardware,paused:true}});
  assert.equal(status.textContent,'实机已暂停 · 核对动作');
  picker.update({playback:wave});
  assert.equal(status.textContent,'本轮 100%');
  events['demonstration-profile']();
  assert.equal(status.textContent,'');
  picker.update({playback:wave});
  picker.setPreview(false);
  assert.equal(status.textContent,'');
  picker.setPreview(true);
  events['console-offline']();
  picker.render();
  assert.equal(status.textContent,'');
});
