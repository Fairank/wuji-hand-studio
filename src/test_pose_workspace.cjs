/* Exercise the display-only panel with accepted joint-table snapshots. */
'use strict';
const test=require('node:test'),assert=require('node:assert/strict'),vm=require('node:vm');
const source=require('node:fs').readFileSync(require('node:path').join(__dirname,'web/pose_workspace.js'),'utf8');

function fixture(){
  const window={WujiLocale:{lang:'en'},addEventListener(k,fn){this[k]=fn;}};
  const element=()=>({
    textContent:'',dataset:{},events:{},nodes:{},children:[],isConnected:true,classList:new Set(),
    querySelector(q){return this.nodes[q]??=element();},
    querySelectorAll(q){return this.nodes[q]??=Array.from({length:q==='dt'||q==='dd'?3:5},element);},
    setAttribute(k,v){this[k]=v;},append(n){this.children.push(n);},before(n){this.previous=n;},
    addEventListener(k,fn){this.events[k]=fn;},
    focus(){document.active=this;},scrollIntoView(){this.scrolled=true;}
  });
  const root=element(),document={
    body:{dataset:{page:'feedback'}},getElementById:id=>root.querySelector(id),
    createElement(tag){const el=element();if(tag==='div')el.children=[element(),element()];return el;}
  };
  const grid=document.getElementById('joint-grid'),buttons=grid.nodes['.joint-tile']=Array.from({length:20},element);
  vm.runInNewContext(source,{window,document,getComputedStyle:()=>({display:'grid'})});
  const panel=grid.previous,row=element();
  row.classList.remove=row.classList.delete;
  const marker={index:4,nid:6,status:'provisional',hz:121};
  const frame={selected:4,meta:{mode:'live',device_profile:'hand2_left',joints:[marker],source_seq:23},
    latest:{seq:23},rates:new Map([[6,{status:'fresh'}]]),detailRows:new Map([[6,row]]),
    readings:new Map([[6,{position_rad:.125,velocity_rad_s:-.25}]]),
    effort:{unit:'N·m',field:'effort_Nm',delay:37},effortByNid:new Map([[6,{effort_Nm:.052}]])};
  return {api:window.WujiPoseWorkspace,panel,row,buttons,document,window,grid,marker,frame,
    link:panel.querySelector('button'),metric:document.getElementById('pose-console').querySelector('.joint-legend').children[0],
    values:()=>panel.querySelectorAll('dd').map(d=>d.textContent)};
}

test('selected joint links one model index to the mapped device ID and its verified effort sample',()=>{
  const f=fixture();
  f.api.frame(f.frame);
  assert.equal(f.panel.querySelector('strong').textContent,'Index J0');
  assert.match(f.panel.querySelector('span').textContent,/ID 6.*unverified.*37 ms/);
  assert.deepEqual(f.values(),['0.125 rad','-0.250 rad/s','0.052 N·m']);
  f.link.events.click();
  assert.ok(f.document.getElementById('joint-detail').open&&f.row.scrolled);
  assert.equal(f.document.active,f.row);
  f.frame.effort={field:'effort_A',unit:'A'};
  f.api.frame(f.frame);
  assert.equal(f.values()[2],'—');
  f.frame.effortByNid.set(6,{effort_A:0});
  f.api.frame(f.frame);
  assert.equal(f.values()[2],'0.000 A');
  f.frame.effort={field:'effort_raw',unit:''};f.frame.effortByNid.set(6,{effort_raw:.004});
  f.api.frame(f.frame);
  assert.equal(f.values()[2],'0.004');
  assert.match(f.panel.querySelectorAll('dt')[2].textContent,/unknown/);
  f.window.WujiLocale.lang='zh';f.window['wuji-language']();
  assert.equal(f.panel.querySelector('strong').textContent,'食指 J0');
  assert.equal(f.values()[2],'0.004');
});

test('no measured values carry over from previews, incomplete mappings or stale and unrelated frames',()=>{
  for(const invalidate of [
    f=>{f.frame.meta.mode='demo';}, f=>{f.frame.latest=null;},f=>{f.frame.meta.source_seq=24;},
    f=>{f.frame.meta.source_seq=f.frame.latest.seq=undefined;},f=>{f.frame.rates.get(6).status='stale';},
    f=>{f.marker.status='out_of_range';},f=>{f.marker.status='unmapped';},f=>{f.marker.nid=7;},
    f=>{f.document.body.dataset.page='library';},f=>{f.frame.selected=null;}
  ]){
    const f=fixture();f.api.frame(f.frame);
    assert.equal(f.link.disabled,false);
    invalidate(f);f.api.frame(f.frame);
    assert.deepEqual(f.values(),['—','—','—']);
    assert.ok(f.link.disabled&&!f.row.classList.has('pw-selected'));
    f.link.events.click();assert.equal(f.document.active,undefined);
  }
});

test('metric changes use the accepted snapshot and arrow navigation never sends an action',()=>{
  const f=fixture();f.api.frame(f.frame);
  const value=f.buttons[4].querySelector('strong');
  f.metric.children[1].events.click();assert.equal(value.textContent,'0.125 rad');
  f.frame.rates.clear();f.api.frame(f.frame);assert.equal(value.textContent,'—');
  f.metric.children[0].events.click();assert.equal(value.textContent,'121 Hz');
  f.grid.events.keydown({target:f.buttons[0],key:'ArrowRight',preventDefault(){}});
  assert.equal(f.document.active,f.buttons[4]);
  assert.equal(f.buttons.filter(b=>b.tabIndex===0).length,1);
  f.api.clear();f.api.select(4);
  assert.deepEqual(f.values(),['—','—','—']);
  assert.ok(f.link.disabled);
});
