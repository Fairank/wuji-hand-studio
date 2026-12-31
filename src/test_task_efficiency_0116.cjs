'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

// Exercise the real task UI and frame host in memory. Frames never navigate,
// timers do not run, and the only simulated request is the task registry.
function hand(id, serial, side='右') {
  const origin='http://127.0.0.1:12000';
  return {task_id:id, endpoint_id:id, revision:1, kind:'hand', label_zh:'灵巧手 · '+side,
    label_en:side==='右'?'Hand · right':'Hand · left', devices:{hand:serial},
    status:'connected', observed:{hardware_active:false}, capabilities:{can_stop:true},
    view:{origin,url:origin+'/?task_id='+id,page:'library'}};
}
const initial=()=>[hand('a','H1234'),hand('b','H5678'),hand('c','H9999','左')];
function group(id='g') {
  const view={...hand('a','H1234').view,page:'devices'};
  return {task_id:id,endpoint_id:'main',kind:'ensemble',revision:1,status:'connected',label:'组合 '+id,
    devices:{hands:['H1234','H5678']},intent:{group_id:id,members:['a','b']},observed:{hardware_active:false},
    capabilities:{can_pause:false,can_resume:false},view:{...view,url:view.origin+'/?task_id='+id}};
}

async function workspace(rows=initial(),search='',layout={}) {
  const elements=[],requests=[],frames=new Map(),timers=[];
  class Element extends EventTarget {
    constructor(tag) {
      super();this.tag=tag;elements.push(this);this.hidden=false;
      this.children=[];this.style={};this.dataset={};this.attributes={};
      this.classList={add(){},toggle(){}};
      if(tag==='iframe')this.contentWindow={postMessage(){}};
    }
    append(...nodes){this.children.push(...nodes);for(const node of nodes)node.parentElement=this;}
    insertBefore(node){this.append(node);}
    setAttribute(name,value){this.attributes[name]=value;}
    querySelector(){return null;}
    focus(){}
    scrollIntoView(){}
    remove(){this.removed=true;}
  }
  const area=new Element('main'),directory=new Element('nav'),body=new Element('body');
  const byId=id=>elements.find(e=>e.id===id&&!e.removed);
  const document=Object.assign(new EventTarget(),{body,documentElement:new Element('html'),
    querySelector:s=>s==='.page-area'?area:directory,createElement:tag=>new Element(tag),getElementById:byId});
  body.dataset.page='home';
  const location=new URL('http://127.0.0.1:12000/'+search);
  const window=Object.assign(new EventTarget(),{WujiLocale:{lang:'zh'}});
  const emit=(name,id)=>window.dispatchEvent(new CustomEvent(name,{detail:{task_id:id}}));
  const page=name=>{body.dataset.page=name;emit('workspace-page');};
  window.WujiWorkspace={views:{},showPage:()=>page(location.hash.slice(1))};
  window.HandWorkbenchSheet={create({id}){
    const element=new Element('dialog'),body=new Element('div');
    element.id=id;element.append(body);
    return {element,body,setLabels(){},open(){element.open=true;},close(){element.open=false;}};
  }};
  window.FloatingPanel={create(options){
    let floating=false;
    return {isFloating:()=>floating,float(){floating=true;options.onChange();},
      dock(){floating=false;options.onChange();},destroy(){}};
  }};
  const Observer=class{observe(){}};
  let online=true;
  const context=vm.createContext({window,document,location,URL,URLSearchParams,CustomEvent,
    innerWidth:1200,innerHeight:800,ResizeObserver:Observer,MutationObserver:Observer,
    matchMedia:()=>new EventTarget(),localStorage:{getItem(){return JSON.stringify(layout);},setItem(){}},
    requestAnimationFrame(){},setInterval(fn){timers.push(fn);},AbortSignal:{timeout(){}},
    fetch:async(url,opts)=>{requests.push([url,opts.method||'GET']);return {ok:online,json:async()=>({revision:1,tasks:rows})};}});
  const load=name=>vm.runInContext(fs.readFileSync(path.join(__dirname,'web',name+'.js'),'utf8'),context);
  load('task_frame_host');
  window.HandSessions={taskFrames:window.WujiTaskFrames.create({frames})};
  load('task_workspace');
  await new Promise(resolve=>setImmediate(resolve));
  assert.deepEqual(requests,[['/api/task-sessions','GET']]);
  const api=window.TaskWorkspace;
  const verify=id=>{
    const item=frames.get(id);
    window.dispatchEvent(Object.assign(new Event('message'),{source:item.frame.contentWindow,origin:item.origin,
      data:{type:'wb-task-scope',task_id:id,owner_revision:item.revision,current:true,owner_context:'a'.repeat(64)}}));
  };
  return {api,byId,frames,page,emit,requests,verify,window,timers,location,
    count:()=>elements.filter(e=>e.tag==='iframe').length,offline(){online=false;}};
}

test('tabs are cheap until displayed, split and repeated visits preserve the original pages',async()=>{
  const {api,frames,page,count,requests,verify}=await workspace();
  assert.equal(count(),0);
  page('tasks');
  assert.deepEqual([...frames.keys()],['a']);
  const first=frames.get('a').frame;
  assert.equal(first.hidden,true);
  verify('a');
  assert.equal(first.hidden,false);
  first.draft='unsaved';
  api.setLayout('split');
  assert.deepEqual([...frames.keys()],['a','b']);
  api.setLayout('single');
  api.select('b');
  assert.equal(first.hidden,true);
  api.closeView('a');
  api.reopen('a');
  assert.equal(frames.get('a').frame,first);
  assert.equal(first.draft,'unsaved');
  assert.equal(first.hidden,false);
  page('home');
  assert.equal(first.hidden,true);
  api.float('c');
  assert.equal(frames.get('c').visible,true);
  api.dock('c');
  assert.equal(frames.get('c').visible,false);
  assert.equal(count(),3);
  assert.equal(requests.length,1);
});

test('hidden active pages keep ownership updates and fail closed on stale or lost status',async()=>{
  const rows=initial();
  Object.assign(rows[0],{status:'playing',observed:{hardware_active:true}});
  const {api,frames,byId,verify,offline,requests}=await workspace(rows);
  api.select('a');verify('a');
  const item=frames.get('a');
  api.select('b');
  assert.equal(item.allowed,true);
  assert.equal(item.scopeVerified,true);
  assert.equal(byId('task-tab-a').children[1].textContent,'灵巧手 · 右 · 1234');
  api.render({revision:2,tasks:[{...rows[0],revision:2},...rows.slice(1)]});
  assert.equal(item.revision,2);
  assert.equal(item.scopeVerified,false);
  verify('a');
  assert.equal(item.frame.hidden,true);
  api.render({revision:3,tasks:[{...rows[0],revision:3,status:'conflict'},...rows.slice(1)]});
  assert.equal(item.allowed,false);
  api.select('a');
  assert.equal(item.frame.hidden,true);
  offline();await api.refresh();
  assert.equal(api.snapshot().fresh,false);
  assert.equal(frames.get('b').allowed,false);
  assert.equal(frames.size,2);
  assert.equal(requests.every(([url,method])=>url==='/api/task-sessions'&&method==='GET'),true);
});

test('external and unverified tasks do not create duplicate or unauthorized local views',async()=>{
  const rows=initial();rows[2].status='unconfirmed';
  const {api,emit,frames,page,count}=await workspace(rows);
  emit('task-window-opened','a');page('tasks');
  assert.equal(count(),0);
  api.select('c');
  assert.equal(count(),0);
  api.select('a');emit('task-window-closed','a');
  assert.deepEqual([...frames.keys()],['a']);
  const child=await workspace(initial(),'?task_window=b#tasks');
  assert.deepEqual([...child.frames.keys()],['b']);
  assert.match(child.byId('task-tab-b').title,/5678/);
  assert.equal(child.timers.some(fn=>fn.name==='windowState'),false);
});

test('same-side labels use serial suffixes, with collision fallback and stable language changes',async()=>{
  const rows=initial();rows[1].devices.hand={serial:'A1234'};
  const {byId,window,api,emit}=await workspace(rows);
  const name=id=>byId('task-tab-'+id).children[1].textContent;
  assert.equal(name('a'),'灵巧手 · 右 · H1234');
  assert.equal(name('b'),'灵巧手 · 右 · A1234');
  assert.equal(name('c'),'灵巧手 · 左');
  window.WujiLocale.lang='en';emit('wuji-language');
  api.render({revision:2,tasks:initial()});
  assert.equal(name('a'),'Hand · right · 1234');
  assert.equal(name('b'),'Hand · right · 5678');
  assert.equal(api.snapshot().tasks[0].devices.hand,'H1234');
});

test('scope reports, page visibility and unchanged native window state do not refresh unrelated panes',async()=>{
  const {api,window,timers,verify,page}=await workspace();
  api.show();api.setLayout('split');
  const host=window.HandSessions.taskFrames,update=host.update;
  let updates=0;
  host.update=task=>{updates++;return update(task);};
  for(let i=0;i<10;i++)verify('a');
  page('home');page('tasks');
  window.pywebview={api:{task_window_state:async()=>({ok:true,task_ids:[]})}};
  await timers.find(fn=>fn.name==='windowState')();
  assert.equal(updates,0);
});

test('a closed view remains mounted until the registry explicitly reports a disconnect',async()=>{
  const {api,frames,count}=await workspace();
  api.select('b');api.closeView('b');
  const frame=frames.get('b').frame;
  const rows=initial();rows[1].status='disconnected';
  api.render({revision:2,tasks:rows});
  assert.equal(frame.removed,true);
  assert.deepEqual([...frames.keys()],['a']);
  assert.equal(count(),2);
});

test('an eligible idle ensemble stays in the task list and never takes either saved pane',async()=>{
  const {api,byId,frames}=await workspace([group(),...initial()],'#tasks',{layout:'split',order:['g','a','b','c']});
  assert.equal(api.snapshot().layout,'split');
  assert.equal(api.snapshot().selected,'a');
  assert.equal(api.snapshot().secondary,'b');
  assert.equal(byId('task-tab-g').parentElement.hidden,true);
  assert.equal(byId('task-pane-g').hidden,true);
  assert.deepEqual([...frames.keys()],['a','b']);
  assert.equal(api.openEndpoint('main'),false);
  api.closeView('b');api.closeView('c');
  assert.equal(api.snapshot().secondary,'');
  assert.equal(frames.has('g'),false);
  byId('tw-session-list').onclick();
  const listRows=byId('tw-task-list').children[0].children[0].children;
  listRows.find(row=>row.dataset.taskId==='g').children[1].onclick();
  assert.equal(api.snapshot().selected,'g');
  assert.equal(frames.has('g'),true);
  assert.equal(byId('task-tab-g').parentElement.hidden,false);
  api.closeView('g');
  assert.equal(api.snapshot().selected,'a');
  assert.equal(frames.get('g').visible,false);
});

test('group demo button only navigates on request and never guesses among several groups',async()=>{
  const {api,byId,window,location,requests,frames}=await workspace([...initial(),group()],'#tasks');
  const choices=[];
  window.WujiEnsemble={select:id=>choices.push(id)};
  assert.equal(location.hash,'#tasks');
  const button=byId('tw-ensemble');
  assert.equal(button.textContent,'组合演示');
  button.onclick();
  assert.equal(location.hash,'#devices');
  assert.deepEqual(choices,['g']);
  api.render({revision:2,tasks:[...initial(),group(),group('g2')]});
  api.show();button.onclick();
  assert.deepEqual(choices,['g']);
  assert.deepEqual([...frames.keys()],['a']);
  assert.deepEqual(requests,[['/api/task-sessions','GET']]);
});

test('an active group exposes controls without taking a pane, and a dedicated window still hosts it',async()=>{
  const running={...group(),status:'running',observed:{hardware_active:true},capabilities:{can_pause:true}};
  const {api,byId,frames}=await workspace([running,...initial()],'#tasks');
  const tab=byId('task-tab-g').parentElement;
  assert.equal(tab.hidden,false);
  assert.equal(tab.children[1].disabled,false);
  assert.equal(tab.children[1].textContent,'Ⅱ');
  assert.equal(api.snapshot().selected,'a');
  assert.equal(frames.has('g'),false);
  api.render({revision:2,tasks:[{...running,capabilities:{can_resume:true}},...initial()]});
  assert.equal(tab.children[1].textContent,'▶');
  api.render({revision:3,tasks:[group(),...initial()]});
  assert.equal(tab.hidden,true);
  const child=await workspace([group(),...initial()],'?task_window=g#tasks');
  assert.deepEqual([...child.frames.keys()],['g']);
  assert.equal(child.byId('tw-ensemble'),undefined);
});
