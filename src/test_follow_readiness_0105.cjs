'use strict';
// Exercise the production state listener, render path and click handlers with a local transport.
const fs = require('node:fs'), path = require('node:path'), vm = require('node:vm');
const assert = require('node:assert/strict'), test = require('node:test');
const source = fs.readFileSync(path.join(__dirname, 'web/glove.js'), 'utf8');
const drain = () => new Promise(resolve => setImmediate(resolve));

test('opening feedback directly inserts the glove link before the navigation anchor, never the active body',()=>{
  const body={dataset:{page:'feedback'}},anchor={dataset:{page:'feedback'}};
  let inserted=false;
  const directory={
    querySelector:()=>anchor,
    insertBefore(link,reference){
      assert.equal(reference,anchor);
      assert.equal(link.dataset.page,'glove');
      inserted=true;
    },
  };
  const document={createElement:()=>({dataset:{}}),querySelector:selector=>
    selector==='.directory'?directory:selector==='[data-page="feedback"]'?body:anchor};
  vm.runInNewContext(source.slice(source.indexOf("const link=document.createElement('a')"),source.indexOf('const virtualMode=')),{document});
  assert.ok(inserted);
});

async function fixture() {
  const nodes = new Map(), listeners = {}, calls = [];
  function node(id) {
    if (!nodes.has(id)) nodes.set(id, {
      value:'', checked:false, options:[], dataset:{}, parentElement:{}, lastElementChild:{},
      querySelector:node, closest:node, append(){}, after(){}, insertBefore(){}, addEventListener(){},
      replaceChildren(...items){this.options=items;}, setAttribute(){}, getAttribute(){return this.href;},
    });
    return nodes.get(id);
  }
  const binding = {generation:'hand2', side:'right', glove_serial:'test-G', hand_serial:'test-H', sdk_user:'test-user'};
  const state = {
    csrf:'first', connection:'disconnected', hardware:{active:false}, retarget_binding:binding,
    device_profile:{id:'hand2_right', generation:'hand2', side:'right'},
    glove:{
      busy:true, connection:'receiving', session_id:7, action_revision:2, profile:'hand2_right',
      glove_serial:'test-G', user:{user_id:'test-user'}, users:[{user_id:'test-user'}],
      follow_pending:false, follow_unconfirmed:false, sdk_release:{expired:true}, stream:{fresh:true},
      hardware:{active:false, probe_ready:true, stop_confirmed:true},
      feedback:{device_id:'test-H', connection:'connected', stale:false,latest:{control_mode:'mit'},
        identified_device:{serial:'test-H', source:'sdk_identity', profile:'hand2_right'}},
    },
  };
  const document = {body:{dataset:{page:'glove'}}, createElement:node, querySelector:node,
    getElementById:node, addEventListener(){}};
  const window = {WujiWorkspace:{showPage(){}, views:{}}, WujiLocale:{lang:'en'}, innerWidth:1280,
    addEventListener(name, fn){listeners[name]=fn;}};
  const location={hash:'#glove',search:''};
  const visual=fs.readFileSync(path.join(__dirname,'web/visual.js'),'utf8');
  vm.runInNewContext(visual.slice(visual.indexOf('  window.WujiJointFeedback='),visual.indexOf('  function labelEffort(')),{window,text:(_zh,en)=>en});
  let reply = async () => ({ok:false, error:'SDK release check failed. Check the network and retry.'});
  const fetch = async (url, options) => {
    if(url==='/api/retarget/context')return {ok:true, json:async()=>({binding})};
    calls.push({url, body:JSON.parse(options.body)});
    const result=await reply();
    return {ok:result.ok,json:async()=>result};
  };
  vm.runInNewContext(source, {document,window,location,fetch,AbortSignal,URLSearchParams,navigator:{platform:''},
    Option:class {constructor(text,value){Object.assign(this,{text,value});}},setInterval(){}});
  const publish = async () => {listeners['console-state']({detail:structuredClone(state)}); await drain();};
  const confirm = () => {node('glove-clear').checked=true; node('glove-clear').onchange();};
  await publish();
  return {node, state, publish, confirm, calls, location, window, listeners,
    start:node('glove-follow'), clear:node('glove-clear'), status:node('glove-status'), respond:fn=>{reply=fn;}};
}

test('calibration shortcut checks the displayed glove and passes the exact clicked serial',async()=>{
  const f=await fixture(),routes=[];
  const choice={kind:'glove',sn:'G1'};
  const window=f.window;
  vm.runInNewContext(fs.readFileSync(path.join(__dirname,'web/connection_guide.js'),'utf8'),{window});
  window.WujiDeviceUse={selected:()=>choice,current:()=>null,snapshot:()=>({}),
    open:async(purpose,device)=>routes.push([purpose,device.kind,device.serial])};
  f.state.glove={connection:'disconnected',busy:false};
  f.state.connection_switch={can_switch:true};
  await f.publish();
  const button=f.node('cg-calibrate');
  assert.equal(button.hidden,false);
  choice.sn='G2';button.onclick();
  assert.deepEqual(routes,[]);
  await f.publish();button.onclick();
  choice.sn='G3';
  assert.deepEqual(routes,[['calibration','glove','G2']]);
  f.state.calibration={running:true};await f.publish();
  assert.equal(button.hidden,true);
  assert.deepEqual(f.calls,[]);
});

test('catalog notice is passive and only appears for prepared real follow',async()=>{
  const f=await fixture();
  assert.match(f.status.textContent,/SDK.*online/i);
  assert.equal(f.start.disabled,true);
  f.confirm();
  assert.equal(f.start.disabled,false);
  f.location.hash='#virtual-glove';
  await f.publish();
  assert.doesNotMatch(f.status.textContent,/SDK/);
  f.location.hash='#glove';
  f.state.glove.sdk_release.expired=false;
  await f.publish();
  assert.doesNotMatch(f.status.textContent,/SDK/);
  assert.deepEqual(f.calls,[]);
});

test('a disconnected hand, service change or interrupted feedback retires consent',async()=>{
  for(const kind of ['disconnected','service','stale','session','unconfirmed','pending']){
    const f=await fixture(), g=f.state.glove;
    f.confirm();
    assert.equal(f.start.disabled,false,kind);
    if(kind==='disconnected')g.feedback.connection='disconnected';
    if(kind==='service')f.state.csrf='replacement';
    if(kind==='stale')g.stream.fresh=false;
    if(kind==='session')g.session_id++;
    if(kind==='unconfirmed')g.follow_unconfirmed=true;
    if(kind==='pending')g.follow_pending=true;
    await f.publish();
    assert.equal(f.clear.checked,false,kind);
    assert.equal(f.start.disabled,true,kind);
    g.feedback.connection='connected'; g.stream.fresh=true; g.follow_unconfirmed=false; g.follow_pending=false;
    await f.publish();
    assert.equal(f.start.disabled,true,kind);
    assert.deepEqual(f.calls,[],kind);
  }
});

test('failed catalog check allows explicit retry only, duplicate click sends one command',async()=>{
  const f=await fixture();
  f.confirm();
  f.start.onclick(); f.start.onclick();
  await drain();
  assert.match(f.status.textContent,/check the network/i);
  assert.equal(f.calls.length,1);
  assert.equal(f.calls[0].body.name,'glove_follow');
  assert.equal(f.calls[0].body.expected_session,7);
  await f.publish();
  assert.equal(f.calls.length,1);
  f.confirm();
  f.respond(async()=>({ok:true, lease:'a'.repeat(32), lease_session:7, lease_revision:3}));
  f.start.onclick();
  await drain();
  assert.equal(f.calls.length,2);
  assert.equal(f.start.disabled,true);
  assert.doesNotMatch(f.status.textContent,/SDK/);
});

test('offline and replacement service ignore a late rejected start',async()=>{
  const f=await fixture();
  let finish;
  f.respond(()=>new Promise(resolve=>{finish=resolve;}));
  f.confirm(); f.start.onclick();
  f.listeners['console-offline']({});
  f.state.csrf='another';
  await f.publish();
  finish({ok:false,error:'obsolete error'});
  await drain();
  assert.equal(f.clear.checked,false);
  assert.equal(f.start.disabled,true);
  assert.doesNotMatch(f.status.textContent,/obsolete/);
  assert.equal(f.calls.length,1);
});

test('catalog errors expose a localized retry message and preserve the technical detail',async()=>{
  const f=await fixture();
  const error='[SDK_CATALOG_NETWORK] 请检查网络后重试 / Check the network and retry\nTimeoutError: synthetic';
  f.window.WujiLocale.notice=(value='')=>value.includes('\n')?value:value.split(' / ').at(-1);
  f.respond(async()=>({ok:false,error}));
  f.confirm(); f.start.onclick();
  await drain();
  assert.equal(f.status.textContent,'Check the network and retry');
  assert.equal(f.node('glove-command-status').textContent,error);
});

test('current incompatible control mode takes precedence over the version notice',async()=>{
  const f=await fixture();
  f.state.glove.feedback.latest={control_mode:'position'};
  f.confirm(); await f.publish();
  assert.match(f.status.textContent,/Position.*unavailable/);
  assert.equal(f.start.disabled,true);
  f.state.glove.feedback.stale=true;
  await f.publish();
  assert.doesNotMatch(f.status.textContent,/Position.*unavailable/);
  assert.deepEqual(f.calls,[]);
});

test('follow uses fixed MIT_V2 policy and needs fresh consent on mode changes, expiry or incomplete proof',async()=>{
  const f=await fixture(),g=f.state.glove;
  f.confirm();assert.equal(f.start.disabled,false);
  g.parameters={kp:5,kd:.01,current_limit_A:.5};
  g.feedback.latest.control_mode='mit_v2';
  Object.assign(g.hardware,{control_mode:'MitV2',effort_unit:'N·m',torque_limit_Nm:.08,
    commissioning_policy:{kp:1,kd:.02,torque_limit_Nm:.08}});
  await f.publish();
  assert.equal(f.clear.checked,false);
  assert.match(f.node('glove-parameters').textContent,/MIT_V2.*1.*0\.02.*0\.08.*N·m/);
  assert.doesNotMatch(f.node('glove-parameters').textContent,/0\.50 A/);
  f.confirm();assert.equal(f.start.disabled,false);
  g.hardware.effort_unit='A';await f.publish();
  assert.equal(f.start.disabled,true);assert.equal(f.clear.checked,false);
  g.hardware.effort_unit='N·m';await f.publish();f.confirm();
  g.feedback.stale=true;await f.publish();
  assert.equal(f.clear.checked,false);assert.doesNotMatch(f.node('glove-parameters').textContent,/N·m|0\.50 A/);
  assert.deepEqual(f.calls,[]);
});
