'use strict';
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const test=require('node:test'),assert=require('node:assert/strict');
function functions(file,start,end,context){
  const source=fs.readFileSync(path.join(__dirname,'web',file),'utf8');
  const i=source.indexOf(start),j=source.indexOf(end,i);
  assert.ok(i>=0&&j>i);
  vm.runInNewContext(source.slice(i,j),context);
}
function fixture(side){
  const members=['A','B','C'].map(id=>({id,key:id,side,serial:'SN-'+id,connected:true,generation:'hand2'}));
  const st={destination:'hardware',kind:'same',sel:new Set(['A','B']),
    snap:{workspaceKey:'main',run:{},members,actions:[{id:'wave',kind:'same'},{id:'duet',kind:'pair'}]}};
  const E={action:{value:'wave'},speed:{value:'1'},amp:{value:'0.5'},cycles:{value:'1'},clear:{checked:true}};
  const ctx={st,E};
  functions('group_panel.js','function evaluate()','function update()',ctx);
  return ctx;
}
for(const side of ['left','right'])test('only chosen '+side+' hands participate in synchronized playback',()=>{
  const {st,E,evaluate,clearance}=fixture(side);
  st.snap.members[2].busy=true;
  assert.deepEqual(Array.from(evaluate().sel,m=>m.id),['A','B']);
  assert.equal(evaluate().canHw,true);
  assert.ok(clearance());
  st.kind='pair';E.action.value='duet';
  assert.equal(evaluate().canPreview,false);assert.equal(clearance(),null);
  st.snap.members[0].side=side==='left'?'right':'left';
  assert.ok(clearance());assert.equal(evaluate().canPreview,true);
});
test('clearance is scoped to the actual hardware configuration',()=>{
  const {st,E,clearance,evaluate}=fixture('right');
  const key=clearance();
  assert.ok(key);
  for(const [target,name,value] of [
    [st,'destination','preview'],[st,'sel',new Set(['A','C'])],[st.snap,'workspaceKey','other'],
    [st.snap,'stale',true],[st.snap.run,'active',true],[st.snap.run,'phase','stop_unconfirmed'],
    [st.snap.members[0],'serial','replacement'],[st.snap.members[0],'connected',false],
    [E.speed,'value','2'],[E.amp,'value','1'],[E.cycles,'value','3'],[E.action,'value','unknown']
  ]){
    const before=target[name];target[name]=value;assert.notEqual(clearance(),key,name);target[name]=before;
  }
  st.snap.members[1].busy=true;
  assert.equal(clearance(),null);
  assert.equal(evaluate().canPreview,false);
  assert.equal(evaluate().canHw,false);
});
test('render requests stay in the visible hand slots and stop offscreen',()=>{
  const calls=[],rows=new Map(['a','b','c','d'].map(id=>[id,{id,card:{hidden:false}}]));
  const ctx={rows,pane:'stage',slots:['a','c'],document:{hidden:false},root:{getClientRects:()=>[{}]},dead:false,
    frame:row=>calls.push(row.id),setTimeout:()=>0,inView:true};
  functions('group_view.js','function tick()','let inView=',ctx);
  ctx.tick();assert.deepEqual(calls,['a','c']);calls.length=0;
  ctx.slots=['d'];ctx.tick();assert.deepEqual(calls,['d']);calls.length=0;
  ctx.pane='report';ctx.tick();ctx.pane='voltage';ctx.snapshot={stale:true};
  rows.get('d').member={connected:true};ctx.tick();assert.deepEqual(calls,[]);
  ctx.snapshot.stale=false;ctx.tick();assert.deepEqual(calls,['d']);calls.length=0;
  ctx.inView=false;ctx.tick();ctx.inView=true;ctx.document.hidden=true;ctx.tick();
  assert.deepEqual(calls,[]);
});
test('real hands require distinct nonempty serials for every selected member only',()=>{
  const {st,E,evaluate,clearance}=fixture('right');
  const [a,b,other]=st.snap.members;
  for(const kind of ['same','pair']){
    b.side=kind==='pair'?'left':'right';
    st.kind=kind;E.action.value=kind==='pair'?'duet':'wave';
    for(const bad of [undefined,null,'','   ',123,a.serial,' '+a.serial+' ']){
      b.serial=bad;
      assert.equal(clearance(),null);
      assert.equal(evaluate().canHw,false);
      assert.equal(evaluate().canPreview,true);
      assert.equal(evaluate().hint,'hSerial');
    }
    a.serial='WH2-A-1234';b.serial='WH2-B-1234';
    for(const unselected of [a.serial,null]){
      other.serial=unselected;
      assert.ok(clearance());
      assert.equal(evaluate().canHw,true);
    }
  }
});

test('one click docks the current demonstration and other pages keep their own viewer',()=>{
  let trigger=null;
  const events={},top={querySelector:()=>({append:b=>{trigger=b;}}),getBoundingClientRect:()=>({bottom:54})};
  const window={innerWidth:1023,addEventListener:(key,fn)=>{events[key]=fn;},dispatchEvent:()=>{}};
  window.self=window.top=window;
  const body={dataset:{page:'library'},style:{setProperty(){}}};
  const document={body,documentElement:{dataset:{}},readyState:'complete',
    createElement:tag=>{assert.equal(tag,'button');return {setAttribute(k,v){this[k]=v;}};},
    querySelector:s=>s==='body > .app'?{querySelector:()=>top}:s.includes('.wsx-views')||s.includes('#pose-console')?{}:null};
  const source=fs.readFileSync(path.join(__dirname,'web/group_view.js'),'utf8');
  vm.runInNewContext(source,{window,document,queueMicrotask:cb=>cb(),Event:class{},ResizeObserver:class{observe(){}}});
  assert.equal(body.dataset.inspector,'closed');
  trigger.onclick();assert.equal(body.dataset.inspector,'single');
  body.dataset.page='devices';events['workspace-page']();
  assert.equal(body.dataset.inspector,'group');assert.equal(trigger['aria-expanded'],'true');
  trigger.onclick();assert.equal(body.dataset.inspector,'closed');
  trigger.onclick();assert.equal(body.dataset.inspector,'group');
  body.dataset.page='glove';events['workspace-page']();
  assert.equal(body.dataset.inspector,'closed');assert.equal(trigger.hidden,true);
  body.dataset.page='library';events['workspace-page']();
  assert.equal(body.dataset.inspector,'closed');assert.equal(trigger.hidden,false);
});
