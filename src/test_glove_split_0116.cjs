'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const {join} = require('node:path');
const vm = require('node:vm');
const source = readFileSync(join(__dirname, 'web', 'viewport_resize.js'), 'utf8');

function mount(saved, deny=false) {
  const start=source.indexOf('function mountSplit(');
  const end=source.indexOf('function mount(id,');
  assert.ok(start>=0 && end>start,'glove view must expose a column divider');
  const storage=[], nodes=[];
  let side=294, captured;
  function element(){
    const el={
      dataset:{},listeners:{},attributes:{},
      addEventListener(k,fn,capture){this.listeners[k]=fn;if(capture)this.capture=k;},
      fire(k,e={}){this.listeners[k]({preventDefault(){},pointerId:7,button:0,isPrimary:true,...e});},
      setAttribute(k,v){this.attributes[k]=v;},
      append(){},before(){},getClientRects(){return [1];},
      setPointerCapture(id){captured=id;},hasPointerCapture(id){return id===captured;},
      releasePointerCapture(){captured=null;}
    };
    nodes.push(el);return el;
  }
  const panel={getBoundingClientRect:()=>({width:side})};
  const layout={clientWidth:734,dataset:{},querySelector:()=>panel,style:{
    setProperty(k,v){assert.equal(k,'--glove-panel-width');side=parseFloat(v);},
    removeProperty(){side=294;}
  }};
  const display={closest:()=>layout,getBoundingClientRect:()=>({width:716-side}),before(){}};
  const control={querySelector:()=>({before(){}})};
  const window=element(),localStorage={
    getItem(){if(deny)throw Error();return saved;},
    setItem(key,v){if(deny)throw Error();storage.push(v);},
    removeItem(){if(deny)throw Error();storage.push(null);}
  };
  const ctx={window,localStorage,display,control,document:{createElement:element},t:z=>z,
    getComputedStyle:()=>({columnGap:'18px'}),ResizeObserver:class{observe(){}},
    clamp:(v,a,b)=>Math.max(a,Math.min(b,v))};
  const split=vm.runInNewContext(source.slice(start,end)+'mountSplit(display,control)',ctx);
  return {divider:nodes.find(x=>x.id==='glove-splitter'),window,split,storage,width:()=>side};
}

test('drag changes only the layout, persists on release and rolls back on interruption',()=>{
  const {divider:d,width,storage,window}=mount('318');
  assert.equal(width(),318);
  assert.equal(d.attributes['aria-orientation'],'vertical');
  d.fire('pointerdown',{clientX:500});d.fire('pointermove',{clientX:410});
  assert.equal(width(),396);
  assert.equal(storage.length,0);
  d.fire('pointercancel');
  assert.equal(width(),318);
  d.fire('pointerdown',{clientX:500});d.fire('pointermove',{clientX:550});
  d.fire('pointerup',{pointerId:8});assert.equal(storage.length,0);
  d.fire('pointerup');assert.deepEqual(storage,['280']);
  d.fire('pointerdown',{clientX:500});d.fire('pointermove',{clientX:475});
  assert.equal(window.capture,'keydown','cancel before a focused size panel consumes Escape');
  window.fire('keydown',{key:'Escape'});assert.equal(width(),280);
  d.fire('dblclick');assert.equal(width(),294);assert.equal(storage[1],null);
});

test('keyboard width bounds, reset and invalid or unavailable storage',()=>{
  for(const seed of ['-5','5000','null','bad','false','285.1']){
    const {divider:d,width,split}=mount(seed);
    assert.equal(split.custom(),false);
    d.fire('keydown',{key:'ArrowLeft'});assert.equal(width(),304);
    d.fire('keydown',{key:'ArrowRight'});assert.equal(width(),294);
    d.fire('keydown',{key:'Home'});assert.equal(width(),396);
    d.fire('keydown',{key:'End'});assert.equal(width(),280);
    d.fire('keydown',{key:'Enter'});assert.equal(split.custom(),false);
  }
  const blocked=mount('390',true);
  blocked.divider.fire('keydown',{key:'ArrowLeft'});assert.equal(blocked.width(),304);
  blocked.split.reset();assert.equal(blocked.width(),294);
});
