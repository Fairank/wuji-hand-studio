/* Exercise the real picker with a small DOM and no network, player or workbench. */
'use strict';
const test=require('node:test'),assert=require('node:assert/strict');
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const source=fs.readFileSync(path.join(__dirname,'web/action_picker.js'),'utf8');
const catalog=[
  {id:'official_opposition',group:'official',zh:'官方对指',en:'Official opposition'},
  {id:'dance_wave',group:'dance',zh:'逐指波浪',en:'Finger wave'},
  {id:'thumb',group:'preview',zh:'拇指活动',en:'Thumb preview',hardware:false},
  {id:'fist',group:'basic',zh:'握拳',en:'Fist',hardware:false},
  {id:'text_sequence',group:'letters',zh:'文字顺序展示',en:'Text sequence'},
  {id:'digit_1',group:'numbers',zh:'数字 1',en:'Digit 1'}
];
function fixture(lang='zh'){
  const nodes=new Map(),changes=[],events={};
  class Element{
    constructor(tag){this.tag=tag;this.children=[];this.dataset={};this.textContent='';this.value='';this.listeners={};}
    set innerHTML(html){for(const [,id] of html.matchAll(/ id="([^"]+)"/g))nodes.set(id,new Element('div'));}
    append(...nodes){this.children.push(...nodes);}
    replaceChildren(...nodes){this.children=nodes;}
    setAttribute(key,value){this[key]=value;}
    contains(el){return this===el||this.children.some(child=>child.contains(el));}
    querySelectorAll(tag){return this.children.flatMap(n=>n.tag===tag?[n]:n.querySelectorAll(tag));}
    querySelector(tag){return this.querySelectorAll(tag)[0];}
    closest(){return null;}
    focus(){this.focused=true;}
    select(){}
    remove(){}
    showModal(){this.open=true;}
    close(){this.open=false;this.emit('close');}
    addEventListener(type,fn){(this.listeners[type]??=[]).push(fn);}
    emit(type,data={}){for(const fn of this.listeners[type]||[])fn({preventDefault(){},...data});}
    click(){if(!this.disabled){this.onclick?.();this.emit('click');}}
  }
  const get=id=>nodes.get(id),document={getElementById:get,body:new Element('body'),createElement:t=>new Element(t)};
  const window={addEventListener:(type,fn)=>events[type]=fn};
  vm.runInNewContext(source,{window,document,Option:function(label,value){return {textContent:label,value};}});
  const picker=window.WujiActionPicker.create({root:new Element('div'),text:(zh,en)=>lang==='zh'?zh:en,onSelect:id=>changes.push(id)});
  picker.setCatalog(catalog);
  const open=()=>{get('action-browse').click();return document.body.children.at(-1);};
  const search=value=>{get('ab-search').value=value;get('ab-search').emit('input');};
  const buttons=()=>get('ab-results').querySelectorAll('button');
  return {get,events,picker,changes,open,search,buttons};
}
test('library mirrors the native picker and commits a single eligible choice without playing',()=>{
  for(const lang of ['zh','en']){
    const f=fixture(lang),sheet=f.open();
    assert.equal(sheet.open,true);
    assert.equal(f.get('ab-search').focused,true);
    assert.deepEqual(f.buttons().map(b=>b.textContent),f.get('studio-action').children.flatMap(g=>g.children.map(o=>o.textContent)));
    assert.equal(f.buttons().find(b=>b['aria-pressed']==='true').textContent,catalog[0][lang]);
    const old=f.buttons()[0];
    f.get('ab-types').children[1].click();
    assert.equal(f.buttons().length,1);
    f.search('xyz');old.click();
    assert.equal(f.buttons().length,0);
    assert.deepEqual(f.changes,[]);
    f.search(lang==='zh'?'WAVE':'逐指');
    const input=f.get('ab-search');
    input.emit('keydown',{key:'Enter',isComposing:true});
    input.emit('keydown',{key:'Enter',repeat:true});
    assert.deepEqual(f.changes,[]);
    input.emit('keydown',{key:'Enter'});
    assert.equal(sheet.open,false);
    assert.equal(f.get('studio-action').value,'dance_wave');
    assert.deepEqual(f.changes,['dance_wave']);
  }
});
test('busy, stale and preview-only options cannot leak across modes, pages or catalog refresh',()=>{
  const f=fixture();
  f.picker.setPreview(true);
  const menu=f.open();
  f.search('thumb');
  const old=f.buttons()[0];
  f.picker.setPreview(false);
  assert.equal(menu.open,false);
  old.click();assert.deepEqual(f.changes,[]);
  for(const change of [()=>f.picker.setBusy(true),()=>f.picker.setCatalog(catalog),f.events['workspace-page'],f.events['console-offline'],f.events['demonstration-profile']]){
    const sheet=f.open(),item=f.buttons()[0];
    change();assert.equal(sheet.open,false);
    f.picker.setBusy(false);item.click();
    assert.deepEqual(f.changes,[]);
  }
  f.picker.setPreview(true);f.open();f.search('thumb');f.buttons()[0].click();
  assert.equal(f.picker.selected,'thumb');
  f.picker.setPreview(false);assert.equal(f.picker.selected,'official_opposition');
  assert.equal(f.get('choose-letter').disabled,false);
  assert.equal(f.get('choose-digit').disabled,false);
});
