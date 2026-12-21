'use strict';
// Real renderer with a local DOM substitute. No network or device setup.
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const {test}=require('node:test'),assert=require('node:assert/strict');
const read=name=>fs.readFileSync(path.join(__dirname,'web',name),'utf8');
const code=read('live_physics_view.js');
class Element {
 constructor(tag){this.tag=tag;this.children=[];this.dataset={};this.attrs={};this.listeners={};this.textContent='';}
 append(...items){for(const i of items){i.parent=this;this.children.push(i);}}
 remove(){this.parent.children=this.parent.children.filter(x=>x!==this);}
 addEventListener(event,fn){(this.listeners[event]??=new Set()).add(fn);}
 removeEventListener(event,fn){this.listeners[event]?.delete(fn);}
 setAttribute(key,value){this.attrs[key]=String(value);}
 removeAttribute(key){delete this.attrs[key];delete this[key];}
 setPointerCapture(id){this.capture=id;}
 hasPointerCapture(id){return this.capture===id;}
 releasePointerCapture(id){if(this.capture===id)this.capture=null;}
 fire(type='click',opts={}){
  const e={type,button:0,pointerId:7,clientX:20,clientY:20,preventDefault(){this.prevented=true;},...opts};
  for(const fn of this.listeners[type]||[])fn(e);
  return e;
 }
 all(){return [this,...this.children.flatMap(c=>c.all())];}
 text(){return this.hidden?'':[this.textContent,...this.children.map(c=>c.text())].join(' ');}
}
const defaults={mode:'auto',amount:0,azimuth:0,elevation:0,zoom:1};
const frame=(over={})=>({jpeg:'/9j/2Q==',time:1.52,amount:.4,travel:4.85,contact:true,
 target:Array(20).fill(Math.PI/4),position:Array(20).fill(Math.PI/6),...over});
function setup(){
 const window=new Element('window'),root=new Element('body'),changes=[];
 window.WujiLocale={lang:'en'};
 vm.runInNewContext(code,{window,document:{createElement:tag=>new Element(tag)}});
 const view=window.WujiPhysicsView.create(root,e=>changes.push({...e}));
 const get=cls=>{const found=root.all().find(n=>n.className?.split(' ').includes('lp-'+cls));assert.ok(found,cls);return found;};
 return {root,get,changes,view,window,values:()=>({...view.values()}),ready(){view.status('ready');view.frame(frame(),37);}};
}
test('loading, first scene, contact, fps and a locale switch do not issue input',()=>{
 const f=setup();assert.deepEqual(f.values(),defaults);
 f.get('manual').fire();f.get('side-left').fire();assert.deepEqual(f.changes,[]);
 f.view.frame(frame(),37);f.view.status('ready');
 assert.equal(f.get('image').src,'data:image/jpeg;base64,/9j/2Q==');
 assert.match(f.root.text(),/37 FPS/i);assert.match(f.root.text(),/4\.85/);assert.match(f.root.text(),/Contact/);
 f.window.WujiLocale.lang='zh';f.window.fire('wuji-language');assert.match(f.root.text(),/按键位移/);
 f.view.frame(frame({contact:false,travel:0}),0);assert.match(f.root.text(),/未接触/);
 assert.deepEqual(f.changes,[]);
});
test('manual takeover starts at displayed amount, clamps and resumes in the same mode',()=>{
 const f=setup();f.ready();f.get('manual').fire();f.get('manual').fire();
 assert.deepEqual(f.values(),{...defaults,mode:'manual',amount:.4});assert.equal(f.changes.length,1);
 const input=f.get('amount');input.value='87';input.fire('input');assert.equal(f.values().amount,.87);
 input.value='127';input.fire('input');assert.equal(f.values().amount,1);
 f.get('pause').fire();assert.equal(f.values().mode,'paused');
 input.value='15';input.fire('input');assert.equal(f.values().amount,1);
 f.get('pause').fire();assert.equal(f.values().mode,'manual');
 f.get('auto').fire();assert.equal(f.values().mode,'auto');
 assert.ok(f.changes.every(e=>e.action==='input'));
});
test('scene rotation, zoom, keyboard navigation and camera restore stay bounded',()=>{
 const f=setup();f.ready();
 const scene=f.get('scene');scene.fire('pointerdown');scene.fire('pointermove',{pointerId:9,clientX:450});
 assert.equal(f.changes.length,0);
 scene.fire('pointermove',{clientX:-1200,clientY:1600});assert.equal(Math.abs(f.values().elevation),50);
 assert.ok(Math.abs(f.values().azimuth)<=180);
 scene.fire('pointercancel');const end=f.values();scene.fire('pointermove');assert.deepEqual(f.values(),end);
 scene.fire('wheel',{deltaY:-1e4});assert.equal(f.values().zoom,1.6);
 scene.fire('wheel',{deltaY:1e4});assert.equal(f.values().zoom,.7);
 f.get('home').fire();assert.deepEqual(f.values(),defaults);
 scene.fire('keydown',{key:'ArrowRight'});assert.notEqual(f.values().azimuth,0);
 scene.fire('keydown',{key:'Home'});assert.deepEqual(f.values(),defaults);
 f.get('flip').fire();assert.equal(Math.abs(f.values().azimuth),180);f.get('flip').fire();assert.equal(f.values().azimuth,0);
});
test('side switch removes old frames, rejects duplicate input, reset has one distinct action',()=>{
 const f=setup();f.ready();f.get('side-right').fire();f.get('side-left').fire();f.get('side-left').fire();
 assert.deepEqual(f.changes,[{action:'side',side:'left'}]);assert.ok(!f.get('image').src);
 assert.doesNotMatch(f.root.text(),/4\.85/);
 f.ready();f.get('manual').fire();f.get('flip').fire();f.get('reset').fire();
 assert.deepEqual(f.values(),defaults);assert.deepEqual(f.changes.at(-1),{action:'reset'});
 assert.equal(f.get('side-left').attrs['aria-pressed'],'true');
});
test('hidden-page pause preserves user pause and error messages are literal text',()=>{
 const f=setup();f.ready();f.get('pause').fire();
 f.view.status('paused');f.get('pause').fire();f.get('scene').fire('wheel',{deltaY:120});
 assert.deepEqual(f.values(),{...defaults,mode:'paused'});assert.equal(f.changes.length,1);
 f.view.status('ready');assert.equal(f.values().mode,'paused');
 f.view.status('error','<b>renderer stopped</b>');f.view.frame(frame(),45);
 assert.ok(!f.get('image').src);assert.match(f.root.text(),/<b>renderer stopped<\/b>/);
 f.get('retry').fire();f.get('retry').fire();assert.deepEqual(f.changes.at(-1),{action:'retry'});assert.equal(f.changes.length,2);
});
test('the 20 angle pairs are optional, in radians on input and degrees in the UI',()=>{
 const f=setup();f.ready();const detail=f.get('angles');detail.open=true;detail.fire('toggle');
 assert.match(detail.text(),/45\.0°/);assert.match(detail.text(),/30\.0°/);
 f.view.frame(frame({target:null,position:Array(20).fill(NaN)}),null);
 assert.doesNotMatch(detail.text(),/NaN|30\.0°|45\.0°/);
});
test('destroy is idempotent and retires a captured drag, locale, late frames and clicks',()=>{
 const f=setup();f.ready();const scene=f.get('scene'),manual=f.get('manual'),img=f.get('image');
 scene.fire('pointerdown');f.view.destroy();f.view.destroy();
 f.window.fire('wuji-language');manual.fire();scene.fire('pointermove',{clientX:455});f.view.frame(frame(),30);f.view.status('ready');
 assert.equal(f.root.children.length,0);assert.ok(!scene.capture);assert.ok(!img.src);
 assert.equal(f.window.listeners['wuji-language']?.size||0,0);assert.deepEqual(f.changes,[]);
});
test('the view only renders, has no transport, inline HTML, persistent storage or render timers',()=>{
 assert.doesNotMatch(code,/innerHTML|setTimeout|setInterval|requestAnimationFrame|fetch\(|WebSocket|\/api\/|postMessage|localStorage|pywebview/);
 assert.match(read('live_physics.css'),/#physics-sheet/);
});
