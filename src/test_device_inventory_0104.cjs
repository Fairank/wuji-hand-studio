/* Drive the complete inventory module with in-memory discovery and no live timers. */
'use strict';
const fs = require('node:fs'), path = require('node:path'), vm = require('node:vm');
const test = require('node:test'), assert = require('node:assert/strict');
const source = fs.readFileSync(path.join(__dirname, 'web/device_inventory.js'), 'utf8');
const tick = () => new Promise(resolve => setImmediate(resolve));
function fixture({firmware=false, firmwareState={}, startCsrf='A', maintenanceSession=false, clock=Date}={}) {
  const elements = [], listeners = {}, reads = [], writes = [], events = [];
  function node() {
    const element = {
      children: [], dataset: {}, classList: {toggle() {}, add() {}, remove() {}}, hidden: false, textContent: '',
      addEventListener(name, callback) { this['on'+name] = callback; },
      removeAttribute(name) { delete this[name]; },
      get parentNode() { return this.parentElement; },
      setAttribute(key, value) { this[key] = value; }, matches: () => false,
      querySelector: () => null, closest: () => null, getClientRects: () => [{}],
      append(...items) { for (const item of items) this.insertBefore(item, null); },
      prepend(...items) { for (const item of items.reverse()) this.insertBefore(item, this.children[0]); },
      after(item) { this.parentElement.append(item); },
      remove() { if (this.parentElement) this.parentElement.children.splice(this.parentElement.children.indexOf(this), 1); },
      insertBefore(item, ref) {
        item.remove();item.parentElement = this;
        this.children.splice(ref ? this.children.indexOf(ref) : this.children.length, 0, item);
      },
      replaceChildren(...items) { this.children = [];this.append(...items); }
    };
    elements.push(element);
    return element;
  }
  const host = node(), find = key => elements.find(el => el.id === key || el.className === key);
  const state = {csrf: startCsrf, official_viz: {network_revision: 1}, connection: 'disconnected'};
  const document = {createElement: node, createComment: node, getElementById: id => id === 'hub-device' ? host : find(id), addEventListener() {}};
  const window = {
    WujiConnection: {state: () => state},
    WujiNetwork: {available: () => true, observe: async () => null, summary: () => ({code: 'no_ethernet'})},
    addEventListener(name, callback) {
      const previous = listeners[name];
      listeners[name] = event => { previous?.(event); callback(event); };
    },
    dispatchEvent(event) { events.push(event); listeners[event.type]?.(event); }
  };
  const firmwareReads = [];
  const fetch = (url,options) => new Promise(resolve => {
    const finish = body => resolve({ok: true, json: async () => body});
    if (url === '/api/device-inventory') reads.push(finish);
    else if (maintenanceSession && url === '/api/state')finish({csrf:'A'});
    else if (url === '/api/device-maintenance' && !options.method) {
      firmwareReads.push(url);
      finish({busy:false,phase:'idle',supported:true,...firmwareState});
    }
    else writes.push({url,body: JSON.parse(options.body),finish});
  });
  let timer = null;
  const sandbox = {
    Date:clock,
    document, window, fetch, AbortSignal, URLSearchParams, location:{search:''}, setTimeout(fn, delay) { timer={fn,delay}; return timer; }, clearTimeout(id) { if(id===timer)timer=null; },
    MutationObserver: class {observe() {}}, getComputedStyle: () => ({visibility: 'visible'}),
    CustomEvent: class { constructor(type, {detail}) { this.type = type;this.detail = detail; } }
  };
  vm.runInNewContext(source, sandbox);
  if (firmware) {
    window.crypto=require('node:crypto').webcrypto;
    window.parent = window;
    document.querySelector = selector => find(selector.split(' ').at(-1).slice(1));
    window.HandWorkbenchSheet = {create({id}){
      const trigger = node(), element = node(), body = node();
      element.id = id;
      return {element,body,trigger,setLabels({triggerLabel}) {trigger.textContent = triggerLabel;},
        open(){element.open=true;}, close(){element.open=false;}};
    }};
    vm.runInNewContext(fs.readFileSync(path.join(__dirname,'web/device_maintenance.js'),'utf8'),sandbox);
  }
  const api = window.WujiDeviceInventory;
  async function feed(devices = [], extra = {}) {
    const pending = api.refresh();
    reads.at(-1)({devices,scanned_at: Date.now()/1000,scan_allowed: true,...extra});
    await pending;
  }
  const publish = (csrf, revision) => listeners['console-state']({detail:{...state,csrf,official_viz:{network_revision:revision}}});
  return {find, api, feed, publish, reads, writes, events, listeners, elements, window, firmwareReads, document, timer:()=>timer};
}
const hand = sn => ({sn,kind:'hand',generation:'hand2',selectable:true,last_seen:Date.now()/1000});

async function planFixture(){
  const d={...hand('H-A'),source:'official_cli',official_available:true};
  const g={...d,sn:'G-B',kind:'glove',generation:'glove1'};
  const s={firmware_session:'e'.repeat(32),online_firmware_only:true,operation_generation:0,busy:false,phase:'idle',supported:true};
  const f=fixture({firmware:true,firmwareState:s,maintenanceSession:true});
  await f.feed([d,g,{...d,sn:'OTHER',generation:'hand1'},{...g,sn:'SDK',official_available:false}]);
  f.api.select(d.sn);
  await tick();assert.equal(f.writes.length,0);
  f.find('device-maintenance').open=true;
  f.find('dm-open').onclick({stopImmediatePropagation(){assert.fail('blocked')}});await tick();
  const finish=async change=>{
    const x=f.writes.at(-1);
    Object.assign(s,{operation_generation:s.operation_generation+1},change);
    x.finish({ok:true,device_maintenance:s});await tick();
  };
  const checked=async (device,available=true)=>{
    const x=f.writes.at(-1).body;
    assert.equal(x.name,'firmware_plan_check');assert.equal(x.serial,device.sn);
    assert.match(x.request_id,/^[a-f0-9]{32}$/);
    await finish({request_id:x.request_id,device,operation:'check',phase:available?'available':'up_to_date',busy:false,
      can_upgrade:available,can_guided_upgrade:available,can_rollback:device.kind==='hand',rollback_expires_at:Date.now()/1000+90,
      notification:{serial:device.sn,device_type:x.device_type,current:'3.1.0',latest:available?'3.2.0':'3.1.0',update_available:available},
      current_version:'3.1.0',target_version:available?'3.2.0':'3.1.0',
      preview:available?{sn:device.sn,token:'plan-'+device.sn,expires_at:Date.now()/1000+100,mode:'official_confirmation'}:null});
  };
  return {d,g,s,f,finish,checked};
}
test('110 maintenance checks on entry and queues only fresh official identities without answering a writer',async()=>{
  const {d,g,f,finish,checked}=await planFixture();
  await checked(d);assert.equal(f.writes.length,1);
  const start=f.find('dm-all');assert.equal(start.hidden,false);start.onclick();start.onclick();await tick();
  assert.equal(f.writes.length,2);
  assert.equal(f.writes[1].body.name,'firmware_guided_upgrade');
  assert.equal(f.writes[1].body.preview_token,'plan-H-A');
  await finish({phase:'verified',operation:'upgrade',guided:true,current_version:'3.2.0',preview:null,
    result:{sn:d.sn,verdict:'target_version_verified',version_verified:true,expected_version:'3.2.0',firmware_version:'3.2.0'}});
  await checked(g,false);
  assert.equal(f.writes.length,3);
  assert.ok(f.writes.every(x=>!('confirmed' in x.body)&&x.body.name!=='firmware_terminal_input'));
  assert.match(f.find('dm-queue-status').textContent,/完成/);
});
test('110 a changed service, failed readback, lost request or closed dialog never advances the queue',async()=>{
  for(const change of [{firmware_session:'1'.repeat(32)},{request_id:'2'.repeat(32)},{phase:'unknown',locked:true},{error:'offline'},{operation_generation:42},{close:true}]){
    const {d,f,finish,checked}=await planFixture();await checked(d);
    f.find('dm-all').onclick();await tick();
    if(change.close){f.find('device-maintenance').open=false;f.find('device-maintenance').onclose();}
    await finish({phase:'verified',operation:'upgrade',guided:true,current_version:'3.2.0',preview:null,
      result:{sn:d.sn,verdict:'target_version_verified',version_verified:true,expected_version:'3.2.0',firmware_version:'3.2.0'},...change});
    assert.equal(f.writes.length,2);
  }
});
test('110 rollback requests only a current single Hand 2 official prompt',async()=>{
  const {d,f,checked}=await planFixture();await checked(d,false);
  const button=f.find('dm-rollback');assert.equal(button.hidden,false);
  button.onclick();button.onclick();await tick();
  assert.deepEqual(f.writes[1].body,{name:'firmware_rollback',serial:d.sn,firmware_session:'e'.repeat(32),expected_generation:1,device_type:'wuji_hand_2'});
  assert.equal(f.writes.length,2);
});
test('110 never queues expired rows or stale CLI evidence hidden by recent SDK activity',async()=>{
  const {d,g,f,checked}=await planFixture();
  const stale={...g,last_seen:Date.now()/1000-55};
  await f.feed([d,stale,{...g,sn:'mixed',observations:[{...stale,sn:'mixed'},{...g,sn:'mixed',source:'controller_discovery'}]}],{ttl_s:30});
  await checked(d);
  assert.equal(f.find('dm-all').hidden,true);
  assert.equal(f.writes.length,1);
});
test('110 stop after this device does not write to the terminal or check the next serial',async()=>{
  const {d,f,finish,checked}=await planFixture();await checked(d);
  f.find('dm-all').onclick();await tick();
  f.find('dm-stop-next').onclick();
  await finish({phase:'verified',operation:'upgrade',guided:true,current_version:'3.2.0',preview:null,
    result:{sn:d.sn,verdict:'target_version_verified',version_verified:true,expected_version:'3.2.0',firmware_version:'3.2.0'}});
  assert.equal(f.writes.length,2);assert.match(f.find('dm-queue-status').textContent,/已取消/);
});

test('keyboard device search reveals and focuses the exact row without choosing it', async () => {
  const f=fixture(),glove={...hand('G'),kind:'glove',generation:'glove1'};
  await f.feed([hand('A'),hand('B'),glove]);
  const filters=f.elements.filter(el=>el.dataset.filter);
  assert.deepEqual(filters.map(el=>el.dataset.count),['3','2','1']);
  filters[1].onclick();assert.equal(f.api.select('A'),true);
  const events=f.events.length;
  const target=f.find('di-devices').children.find(el=>el.children[0].value==='B');
  let focused=false,scrolled=false;
  target.children[0].focus=()=>focused=true;
  target.scrollIntoView=()=>scrolled=true;
  assert.equal(f.api.locate('B'),true);
  assert.ok(focused && scrolled);
  assert.equal(f.api.locate('G'),true);
  assert.equal(filters[0]['aria-pressed'],'true');
  assert.equal(f.api.selection().sn,'A');
  assert.equal(f.events.length,events);
  assert.equal(f.api.locate('missing'),false);
  f.listeners['console-offline']();
  assert.equal(f.api.locate('A'),false);
  assert.equal(f.writes.length,0);
});

test('unavailable discovery is visibly distinct from a ready device',async()=>{
  const f=fixture();
  await f.feed([{...hand('A'),selectable:false}]);
  assert.equal(f.find('di-device-state').dataset.state,'muted');
  assert.equal(f.find('di-device-state').textContent,'暂不可用');
});

test('empty native inventory guides the dock check without treating an optional SDK as a failure', async () => {
  const f = fixture();
  await f.feed([], {sdk_optional_unavailable:true,sdk_error:'optional sdk missing'});
  assert.match(f.find('di-empty').children[1].textContent, /扩展坞/);
  assert.equal(f.find('di-notice').hidden, true);
  await f.feed([], {error:'real discovery failure',sdk_optional_unavailable:true});
  assert.equal(f.find('di-notice').textContent,'real discovery failure');
  assert.equal(f.writes.length, 0);
});
test('multiple hands require a deliberate serial selection, preserving device update and avoiding connection', async () => {
  const f = fixture();
  await f.feed([hand('A01'),hand('A02')]);
  assert.match(f.find('di-description').textContent,/序列号/);
  assert.equal(f.api.selection(),null);
  assert.equal(f.api.select('A02'),true);
  assert.equal(f.api.selection().sn,'A02');
  assert.equal(!!f.find('di-device-more'),false);
  assert.equal(f.writes.length,0);
});
test('new glove offers SDK preview first without selecting a hand or following',async()=>{
  const f=fixture();
  await f.feed([{...hand('G-TEST'),kind:'glove',generation:'glove1',official_available:true}]);
  f.api.select('G-TEST');
  assert.equal(f.find('di-selection-copy').children[1].hidden,true);
  const button=mode=>f.elements.find(el=>el.dataset.use===mode);
  assert.equal(button('official').textContent,'官方画面');
  assert.equal(button('preview').textContent,'接入遥操作');
  assert.match(button('preview').title,/仅.*预览/);
  assert.equal(f.writes.length,0);
});
test('glove and hand share one direct firmware action, with no write on selection or opening', async () => {
  const f = fixture({firmware:true});
  const official = {source:'official_cli',official_available:true};
  await f.feed([{...hand('G1'),kind:'glove',generation:'glove1',...official},{...hand('H2'),...official},hand('SDK')]);
  f.api.select('G1');
  const trigger = f.find('dm-open');
  assert.equal(trigger.textContent,'固件更新');
  assert.equal(trigger.disabled,false);
  assert.equal(trigger.parentElement,f.find('di-actions'));
  assert.equal(f.find('di-device-more'),undefined);
  assert.equal(f.find('dm-resume').hidden,true);
  trigger.onclick({stopImmediatePropagation(){assert.fail('unexpected rejection');}});
  await tick();
  assert.equal(f.find('dm-serial').textContent,'G1');
  assert.equal(f.firmwareReads.length,2);
  f.window.WujiLocale = {lang:'en'};
  f.listeners['wuji-language']();
  f.api.select('H2');
  assert.equal(trigger.textContent,'Firmware update');
  assert.equal(trigger.disabled,false);
  assert.equal(f.elements.find(el=>el.dataset.use==='official').hidden,false);
  f.api.select('SDK');
  assert.equal(trigger.disabled,true);
  for (const id of ['di-maintenance-actions','dm-open']) assert.equal(f.elements.filter(el=>el.id===id).length,1);
  assert.equal(f.writes.length,0);
});
test('Hand 1 retains feedback and omits the unsupported original view',async()=>{
  const f = fixture();
  await f.feed([{...hand('H1'),generation:'hand1'}]);
  f.api.select('H1');
  assert.equal(f.elements.find(el=>el.dataset.use==='official').hidden,true);
  assert.equal(f.elements.find(el=>el.dataset.use==='hand').hidden,false);
  assert.match(f.find('di-selection-copy').children[1].textContent,/反馈/);
  assert.equal(f.find('di-selection-copy').children[1].hidden,false);
});
test('new CLI limitation belongs only to the matching hand, with no automatic firmware operation', async () => {
  const d={...hand('HLEGACY'),source:'official_cli',official_available:true};
  const f=fixture({firmware:true,firmwareState:{device:d,phase:'failed',compatibility_issue:'hand2_legacy_firmware'}});
  await f.feed([d,{...d,sn:'HOTHER'}]); f.api.select(d.sn);
  f.find('dm-open').onclick({stopImmediatePropagation(){assert.fail('blocked')}});await tick();
  assert.match(f.find('dm-status').textContent,/2026\.11\.23/);
  f.api.select('HOTHER');f.find('dm-open').onclick({stopImmediatePropagation(){assert.fail('blocked')}});await tick();
  assert.doesNotMatch(f.find('dm-status').textContent,/2026\.11\.23/);
  assert.deepEqual(f.writes,[]);
});

test('firmware preflight and earlier failure details stay with the selected device', async () => {
  const d={...hand('H-1'),source:'official_cli',official_available:true};
  const previous={device:d,phase:'check_failed',operation:'check',error:'reboot',catalog_error:'reboot',
    check_observation:{serial:d.sn,device_type:'wuji_hand_2',status:'failed',reason:'last_update_failed',catalog_available:false,error:'reboot'}};
  const preflight={device:d,phase:'failed',operation:'upgrade',error:'Official preflight failed',
    preflight_report:{stdout:'would_update',stderr:'mismatched target'}};
  for(const [firmwareState,expected,detail] of [[previous,/上次升级/,/reboot/],[preflight,/预检/,/mismatched target/]]){
    const f=fixture({firmware:true,firmwareState});
    await f.feed([d,{...d,sn:'H-2'}]);
    f.api.select(d.sn);
    f.find('dm-open').onclick({stopImmediatePropagation(){assert.fail('blocked')}});await tick();
    assert.match(f.find('dm-status').textContent,expected);
    assert.match(f.find('dm-records').textContent,detail);
    assert.doesNotMatch(f.find('dm-start').textContent,/打开官方升级/);
    f.api.select('H-2');
    f.find('dm-open').onclick({stopImmediatePropagation(){assert.fail('blocked')}});await tick();
    assert.doesNotMatch(f.find('dm-status').textContent,expected);
    assert.doesNotMatch(f.find('dm-records').textContent,detail);
    assert.equal(f.writes.length,0);
  }
});
test('online CLI uses exact preview handoff and does not hide a failed check behind an old catalog', async () => {
  const d={...hand('GSN'),kind:'glove',generation:'glove1',source:'official_cli',official_available:true};
  const state={device:d,phase:'failed',operation:'check',online_firmware_only:true,official_catalog:{phase:'idle'},error:'test'};
  for(const active of [false,true]){
    const f=fixture({firmware:true,firmwareState:{...state,viewer:{active,serial:d.sn,phase:'running',session_id:'a'.repeat(32)}}});
    await f.feed([d]);f.api.select(d.sn);
    f.find('dm-open').onclick({stopImmediatePropagation(){assert.fail('blocked')}});await tick();
    assert.equal(f.find('device-maintenance').dataset.catalogPhase,undefined);
    if(active)assert.match(f.find('dm-start').textContent,/结束预览/);
    assert.equal(f.writes.length,0);
  }
});

test('an interrupted firmware task retains its exact recovery entry without discovery',async()=>{
  const f = fixture({firmware:true, firmwareState:{
    phase:'recovery_required', locked:true, recovery_required:true, device:hand('RETAINED')
  }});
  await tick();
  const resume = f.find('dm-resume');
  assert.equal(resume.hidden,false);
  assert.equal(resume.textContent,'返回固件更新');
  assert.equal(f.find('di-selected').hidden,true);
  resume.onclick();await tick();
  assert.equal(f.find('device-maintenance').open,true);
  assert.equal(f.find('dm-serial').textContent,'RETAINED');
  assert.equal(f.writes.length,0);
});
test('a topology change invalidates the old selectable hand before the list refresh finishes', async () => {
  const f = fixture();
  f.publish('A',1);
  await f.feed([hand('A01')]);assert.equal(f.api.select('A01'),true);
  f.publish('A',2);
  assert.equal(f.api.selection(),null);
  assert.equal(f.api.select('A01'),false);
  await f.feed([hand('A02')]);
  assert.equal(f.api.selection(),null);
  assert.equal(f.writes.length,0);
});
test('late inventory reads from the initial service cannot overwrite its replacement', async () => {
  const f = fixture();
  const old = f.api.refresh();
  f.publish('B',2);
  f.reads[0]({devices:[hand('OLD')],scan_allowed:true});
  await old;
  assert.equal(f.api.select('OLD'),false);
  await f.feed([hand('NEW')]);
  assert.equal(f.api.select('NEW'),true);
});
test('a failed status read can be retried explicitly without a device scan', async () => {
  const f = fixture();f.publish('A',1);
  const failed = f.api.refresh();f.reads[0](null);await failed;
  const button = f.find('di-scan');
  assert.equal(button.disabled,false);
  const retry = button.onclick();
  assert.equal(f.reads.length,2);
  f.reads[1]({devices:[hand('RETURN')],scan_allowed:true});
  await retry;
  assert.equal(f.api.select('RETURN'),true);
  assert.equal(f.writes.length,0);
});
test('a repeated manual discovery click sends one existing scan command only', async () => {
  const f = fixture();await f.feed();
  const button = f.find('di-scan'), first = button.onclick();
  await button.onclick();
  assert.equal(f.writes.length,1);
  assert.deepEqual(f.writes[0].body,{name:'device_inventory_scan',retry_network:true});
  f.writes[0].finish({ok:true});await tick();
  f.reads.at(-1)({devices:[],scan_allowed:true});await first;
  assert.equal(button.disabled,false);
});

test('firmware follows the effective selection after a fast scan, error or replacement', async () => {
  const f=fixture({firmware:true});
  const row=sn=>({...hand(sn),source:'official_cli',official_available:true});
  await f.feed([row('HAND2')]);
  f.api.select('HAND2');
  const trigger=f.find('dm-open');
  assert.equal(trigger.disabled,false);
  const request=f.api.scan();
  f.writes.at(-1).finish({ok:true});await tick();
  f.reads.at(-1)({devices:[row('HAND2')],scan_allowed:true,scanning:false});
  await request;
  assert.equal(f.api.selection().sn,'HAND2');
  assert.equal(trigger.disabled,false);
  const retry=f.api.scan();
  assert.equal(trigger.disabled,true);
  f.writes.at(-1).finish({ok:false,error:'unavailable'});await retry;
  assert.equal(trigger.disabled,false);
  await f.feed([row('NEW')]);
  assert.equal(f.api.selection(),null);
  assert.equal(trigger.disabled,true);
  assert.deepEqual(f.writes.map(w=>w.body.name),['device_inventory_scan','device_inventory_scan']);
});

test('late scan rejection cannot unlock a replacement scan or restore a prior selection', async () => {
  const f = fixture();
  await f.feed([hand('SAME')]);assert.equal(f.api.select('SAME'),true);
  const old = f.api.scan();
  f.listeners['console-offline']();
  f.publish('B',2);await f.feed([hand('SAME')]);
  assert.equal(f.api.selection(),null);
  const next = f.api.scan();
  f.writes[0].finish({ok:false,error:'retired rejection'});await old;
  assert.equal(f.find('di-scan').disabled,true);
  assert.equal(f.find('di-notice').hidden,true);
  f.writes[1].finish({ok:true});await tick();
  f.reads.at(-1)({devices:[],scan_allowed:true});await next;
  assert.equal(f.find('di-scan').disabled,false);
});

function signal(f, fields, glove={}, revision=1, csrf='A') {
  f.listeners['console-state']({detail:{csrf,official_viz:{network_revision:revision,...fields},glove,connection:'disconnected'}});
}
test('return to Devices immediately reveals an active Viewer hidden by a previous hand filter and reads once',async()=>{
  const f=fixture(),page=detail=>f.listeners['workspace-page']({detail});
  await f.feed([hand('H1')]);
  f.elements.find(x=>x.dataset.filter==='hand').onclick();
  page('connection');
  const owner={mode:'official',purpose:'cli_view',kind:'glove',serial:'WG1',session:'a'.repeat(32)};
  f.window.WujiDeviceUse={current:()=>owner};
  signal(f,{active:true,phase:'running',reported_device:{sn:owner.serial,side:'right'},session_id:owner.session});
  page('home');page('home');
  assert.equal(f.reads.length,2);
  assert.equal(f.find('di-devices').children.length,2);
  f.reads[1]({devices:[],scan_allowed:true});await tick();
  assert.equal(f.find('di-devices').children.length,1);
  assert.equal(f.api.selection(),null);
  assert.equal(f.api.select(owner.serial),true);
  const current=f.api.selection();
  assert.equal(current.view_only,true);assert.equal(current.selectable,false);assert.equal(current.last_seen,null);
  const calibration=f.elements.find(e=>e.dataset.use==='calibration');
  assert.equal(calibration.disabled,false);
  const opened=[];f.api.setUseHandler((mode,device)=>opened.push([mode,device.sn||device.serial]));
  calibration.onclick();await tick();assert.deepEqual(opened,[['calibration',owner.serial]]);
  await f.timer().fn();
  assert.equal(f.writes.length,0);
});
test('return after glove disconnect catches up once behind a pending read and never revives its expired session',async()=>{
  const f=fixture(),page=detail=>f.listeners['workspace-page']({detail});
  const glove={sn:'WG2',kind:'glove',in_use:true,identity_source:'glove_session_identity',stale:true,last_seen:null};
  const occupied={devices:[glove],scan_allowed:false};
  signal(f,{}, {connection:'receiving',busy:true,glove_serial:glove.sn,stream:{fresh:true}});
  await f.feed(occupied.devices,occupied);page('glove');
  const earlier=f.api.refresh();
  signal(f,{});
  page('home');page('home');
  assert.equal(f.reads.length,2);
  f.reads[1](occupied);await earlier;await tick();
  assert.equal(f.reads.length,3);assert.equal(f.api.select(glove.sn),false);
  f.reads[2]({devices:[hand('H2')],scan_allowed:true,scanned_at:Date.now()/1000});await tick();
  assert.equal(f.find('di-devices').children.length,1);assert.equal(f.api.select('H2'),true);
  assert.equal(f.writes.length,0);
});
test('targeted navigation keeps its requested kind, and switching suppresses background discovery',async()=>{
  const f=fixture(),page=detail=>f.listeners['workspace-page']({detail});
  f.window.WujiWorkspace={showPage:()=>page('home')};
  f.find('di-scan').focus=()=>{};
  await f.feed([hand('H3')]);
  page('glove');
  f.listeners['console-state']({detail:{csrf:'A',connection:'disconnected',connection_switch:{busy:true}}});
  f.api.show('glove');page('home');
  f.reads[1]({devices:[hand('H3')],scan_allowed:true});await tick();
  assert.equal(f.elements.find(x=>x.dataset.filter==='glove')['aria-pressed'],'true');
  assert.equal(f.find('di-devices').children.length,0);
  await f.timer().fn();
  assert.equal(f.writes.length,0);
});
test('first service state wakes a waiting device page and sends discovery only once',async()=>{
  const f=fixture({startCsrf:null});
  const first=f.timer().fn();
  f.reads[0]({devices:[],scan_allowed:true,scanning:false});
  await first;
  assert.equal(f.writes.length,0);
  assert.equal(f.timer().delay,1000);
  signal(f,{});
  assert.equal(f.timer().delay,0);
  const wake=f.timer().fn();
  assert.deepEqual(f.writes.map(w=>w.body),[{name:'device_inventory_scan'}]);
  signal(f,{});
  f.writes[0].finish({ok:true});await tick();
  f.reads.at(-1)({devices:[],scanning:true,scan_allowed:false});await wake;
  assert.equal(f.writes.length,1);
  assert.equal(f.timer().delay,300);
});
test('visible idle discovery wakes on its five-second deadline without rounding up to the next poll',async()=>{
  let now=Date.now();
  const f=fixture({clock:class extends Date{static now(){return now;}}});
  await f.feed([],{scan_completed_at:(now-4670)/1000,scanning:false});
  await f.timer().fn();assert.equal(f.timer().delay,330);assert.equal(f.writes.length,0);
  now+=329;await f.timer().fn();assert.equal(f.timer().delay,1);assert.equal(f.writes.length,0);
  now++;
  const due=f.timer().fn();
  assert.deepEqual(f.writes.map(w=>w.body),[{name:'device_inventory_scan'}]);
  f.writes[0].finish({ok:true});await tick();
  f.reads.at(-1)({devices:[],scan_allowed:false,scanning:true});await due;
  assert.equal(f.timer().delay,300);
});
test('network changes while an old GET is outstanding start one automatic scan after the authoritative read',async()=>{
  const f=fixture();
  await f.feed([hand('OLD')],{scan_allowed:false,scanning:true,scan_completed_at:Date.now()/1000});
  const old=f.api.refresh();
  signal(f,{}, {},2);signal(f,{}, {},2);
  const wake=f.timer().fn();
  f.reads[1]({devices:[hand('OLD')],scan_allowed:true,scanning:false});await old;
  assert.equal(f.reads.length,3);assert.equal(f.writes.length,0);assert.equal(f.api.select('OLD'),false);
  f.reads[2]({devices:[],scanning:false,scan_allowed:true,scan_completed_at:null});await tick();
  assert.deepEqual(f.writes.map(w=>w.body),[{name:'device_inventory_scan'}]);
  f.writes[0].finish({ok:true});await tick();
  f.reads.at(-1)({devices:[],scan_allowed:false,scanning:true});await wake;
  assert.equal(f.writes.length,1);
});
test('return to Devices waits for the current page read and reacts when the last scan was cancelled',async()=>{
  const f=fixture(),page=detail=>f.listeners['workspace-page']({detail});
  await f.feed([], {scanning:true,scan_allowed:false});
  page('glove');page('home');
  const wake=f.timer().fn();assert.equal(f.reads.length,2);
  f.reads[1]({devices:[],scan_allowed:true,scanning:false,scan_completed_at:null});await tick();
  assert.equal(f.writes.length,1);
  f.writes[0].finish({ok:true});await tick();
  f.reads.at(-1)({devices:[],scan_allowed:false,scanning:true});await wake;
  assert.equal(f.writes.length,1);
});
test('an old empty directory cannot trigger a scan while a new owner is connecting or discovery is paused',async()=>{
  for(const stop of ['switch','owner','hidden','hold','hardware']){
    const f=fixture();await f.feed([],{scanning:false,scan_completed_at:null});
    if(stop==='owner')signal(f,{}, {busy:true,connection:'connecting'});
    if(stop==='hardware')f.listeners['console-state']({detail:{csrf:'A',connection:'connecting'}});
    if(stop==='hold')f.api.pauseDiscovery('firmware');
    if(stop==='hidden')f.document.hidden=true;
    if(stop==='switch')f.window.WujiConnectionSwitch={busy:()=>true};
    const operation=f.timer().fn();await tick();
    assert.equal(f.writes.length,0,stop);
    await operation;
  }
});
test('leaving a device session rechecks availability immediately, with no scan if another owner took over',async()=>{
  for(const available of [true,false]){
    const f=fixture();
    signal(f,{}, {connection:'receiving',busy:true,glove_serial:'WG_TEST',stream:{fresh:true}});
    await f.feed([{...hand('WG_TEST'),kind:'glove',in_use:true}],{scan_allowed:false,scan_completed_at:null});
    await f.timer().fn();assert.equal(f.timer().delay,1000);
    signal(f,{});signal(f,{});
    assert.equal(f.timer().delay,0);
    const idle=f.timer().fn();
    assert.equal(f.reads.length,2);assert.equal(f.writes.length,0);
    f.reads[1]({devices:[],scan_allowed:available,scanning:false,scan_completed_at:null});await tick();
    assert.equal(f.writes.length,Number(available));
    if(available){
      f.writes[0].finish({ok:true});await tick();
      f.reads.at(-1)({devices:[],scan_allowed:false,scanning:true});
    }
    await idle;
  }
});
test('a replaced service cannot schedule discovery or postpone the new service wake',async()=>{
  const f=fixture(),first=f.timer().fn();
  f.publish('B',2);
  f.reads[0]({devices:[hand('OUTDATED')],scan_allowed:true});await first;
  assert.equal(f.timer().delay,0);assert.equal(f.writes.length,0);
  const next=f.timer().fn();assert.equal(f.reads.length,2);
  f.reads[1]({devices:[],scan_allowed:false});await next;
  assert.equal(f.writes.length,0);assert.equal(f.api.select('OUTDATED'),false);
});
test('only active visible discovery polls early and it never triggers another scan',async()=>{
  let now=Date.now();const f=fixture({clock:class extends Date{static now(){return now;}}});
  await f.feed([],{scanning:true,scan_allowed:false});
  await f.timer().fn();assert.equal(f.timer().delay,300);
  now+=300;const update=f.timer().fn();assert.equal(f.reads.length,2);
  f.reads[1]({devices:[hand('H2')],scanning:false,scan_allowed:true,scan_completed_at:now/1000});await update;
  assert.equal(f.api.select('H2'),true);assert.equal(f.timer().delay,1000);
  await f.feed([],{scanning:true,scan_allowed:false});
  f.document.hidden=true;now+=300;await f.timer().fn();
  assert.equal(f.timer().delay,1000);
  f.document.hidden=false;f.api.pauseDiscovery('test');await f.timer().fn();
  assert.equal(f.timer().delay,1000);
  assert.equal(f.reads.length,3);assert.equal(f.writes.length,0);
});
test('native results and completion each wake one authoritative list read without any connection',async()=>{
  const f=fixture();
  await f.feed([], {scanned_at:1,scanning:true,scan_allowed:false});
  const status={scanned_at:2,scanning:true,devices:[hand('UNVERIFIED')]};
  signal(f,status);signal(f,status);
  assert.equal(f.reads.length,2);assert.equal(f.api.selection(),null);
  assert.equal(f.api.select('UNVERIFIED'),false);
  f.reads[1]({devices:[hand('H2')],scanned_at:2,scan_allowed:false,scanning:true,discovery_interruptible:true});await tick();
  signal(f,status);assert.equal(f.reads.length,2);
  assert.equal(f.api.selection(),null);assert.equal(f.api.select('H2'),true);
  signal(f,{...status,scanning:false,scan_completed_at:3});
  assert.equal(f.reads.length,3);
  f.reads[2]({devices:[hand('H2')],scanned_at:2,scan_completed_at:3,scan_allowed:true,scanning:false});await tick();
  assert.equal(f.api.selection().sn,'H2');assert.equal(f.writes.length,0);
});
test('glove discovery ignores hidden and old status, wakes on a newer report, and retires late reads',async()=>{
  const f=fixture();await f.feed([], {scanning:true,scanned_at:5,scan_allowed:false});
  f.document.hidden=true;signal(f,{}, {hands_at:6,hand_scanning:true});
  f.document.hidden=false;signal(f,{}, {hands_at:4,hand_scanning:true});
  assert.equal(f.reads.length,1);
  signal(f,{}, {hands_at:7,hand_scanning:false});
  assert.equal(f.reads.length,2);
  f.listeners['console-offline']();
  f.reads[1]({devices:[hand('OLD')],scan_allowed:true});await tick();
  assert.equal(f.api.snapshot(),null);assert.equal(f.writes.length,0);
});
test('choosing a device reveals controls, filtering its kind out retires its active actions',async()=>{
  const f=fixture({firmware:true});
  await f.feed([{...hand('H1'),official_available:true},{...hand('G1'),kind:'glove'}]);
  const area=f.find('di-selected');let shown=0;
  area.scrollIntoView=opts=>{assert.equal(opts.block,'nearest');shown++};
  f.elements.find(x=>x.value==='H1').onchange();
  assert.equal(shown,1);assert.equal(f.api.selection().sn,'H1');
  f.elements.find(x=>x.dataset.filter==='glove').onclick();
  assert.equal(f.api.selection(),null);assert.equal(area.hidden,true);
  assert.equal(f.api.selection('hand').sn,'H1');
  assert.equal(f.writes.length,0);
});

test('one completion arriving during a GET triggers only a single catch-up read, even on repeated frames',async()=>{
  const f=fixture();await f.feed([],{scanned_at:1,scanning:true,scan_allowed:false});
  signal(f,{scanned_at:2});signal(f,{scanned_at:2,scan_completed_at:3});
  signal(f,{scanned_at:2,scan_completed_at:3});assert.equal(f.reads.length,2);
  f.reads[1]({devices:[],scanned_at:2,scanning:true,scan_allowed:false});await tick();
  assert.equal(f.reads.length,3);
  f.reads[2]({devices:[hand('FRESH')],scanned_at:2,scan_completed_at:3,scanning:false,scan_allowed:true});await tick();
  assert.equal(f.api.snapshot().devices[0].sn,'FRESH');
  assert.equal(f.writes.length,0);assert.equal(f.api.selection(),null);
});
test('progress overtaken by a completed list, offline, hidden page or replacement service never repeats a read',async()=>{
  for (const why of ['completed','offline','hidden','replacement']){
    const f=fixture();await f.feed([],{scanned_at:1,scanning:true,scan_allowed:false});
    signal(f,{scanned_at:2});signal(f,{scanned_at:2,scan_completed_at:3});
    if(why==='offline')f.listeners['console-offline']();
    if(why==='hidden')f.document.hidden=true;
    if(why==='replacement')f.publish('B',2);
    f.reads[1]({devices:[],scanned_at:2,scanning:why!=='completed',scan_allowed:false});await tick();
    assert.equal(f.reads.length,2,why);assert.equal(f.writes.length,0);
  }
});
test('a serial reported as another kind retires the prior choice, even if it later comes back',async()=>{
  const f=fixture({firmware:true});await f.feed([hand('SAME')]);
  f.elements.find(x=>x.dataset.filter==='hand').onclick();f.api.select('SAME');
  await f.feed([{...hand('SAME'),kind:'glove',generation:'glove1'}]);
  assert.equal(f.api.selection('hand'),null);assert.equal(f.api.selection(),null);
  assert.equal(f.find('di-selected').hidden,true);await f.feed([hand('SAME')]);
  assert.equal(f.api.selection(),null);assert.equal(f.writes.length,0);
});

test('missing identity can be filled, but a change to known generation or confirmed side needs a fresh selection',async()=>{
  for(const different of [{generation:'hand1'},{side:'left'}]){
    const f=fixture(),row={...hand('SAME'),side:'right',side_source:'device'};
    await f.feed([{...row,generation:null,side:'left',side_source:'serial_hint'}]);f.api.select('SAME');
    await f.feed([row]);assert.equal(f.api.selection().sn,'SAME');
    await f.feed([]);await f.feed([{...row,...different}]);
    assert.equal(f.api.selection(),null);assert.equal(f.api.selection('hand'),null);
    assert.equal(f.find('di-selected').hidden,true);assert.equal(f.writes.length,0);
  }
});

const testGlove='WG1_SYNTHETIC',testSession='a'.repeat(32);
const runForGlove=(change={})=>({serial:testGlove,id:testSession,side:'right',source:'official_jsonl_native',interface:'guided',running:true,status:'collecting',...change});
function scene(f,data={}){
  f.listeners['console-state']({detail:{connection:'disconnected',csrf:'A',official_viz:{network_revision:1},...data}});
}
function checkReadOnly(f,match,sn=testGlove){
  const list=f.find('di-devices');
  assert.equal(list.children.length,1);
  const card=list.children[0];
  assert.equal(card.children[0].value,sn);
  assert.equal(card.children[0].disabled,true);
  assert.match(card.children[3].textContent,match);
  assert.equal(f.api.selection(),null);
  assert.equal(f.api.select(sn),false);
  assert.equal(f.api.canLocate(sn),false);
  assert.equal(f.find('di-empty').hidden,true);
  assert.equal(f.writes.length,0);
}
test('116 a long calibration returns immediately as a read-only glove until discovery actually finishes',async()=>{
  for(const finish of ['same','empty','other','error']){
    const f=fixture(),page=detail=>f.listeners['workspace-page']({detail});
    const advert={...hand(testGlove),kind:'glove',generation:'glove1',side:'right',source:'controller_discovery'};
    const old=Date.now()/1000-180;
    await f.feed([advert],{scan_completed_at:old});
    assert.equal(f.api.select(testGlove),true);
    page('connection');scene(f,{calibration:runForGlove()});
    await f.feed([{...advert,in_use:true,stale:true,selectable:false,last_seen:old}],{scan_completed_at:old,scan_allowed:false});
    checkReadOnly(f,/标定中/);
    f.document.hidden=true;
    scene(f,{calibration:runForGlove({running:false,status:'completed',cleanup_confirmed:true})});
    f.document.hidden=false;page('home');page('home');
    checkReadOnly(f,/待复查|复查中/);
    f.reads.at(-1)({devices:[{...advert,stale:true,last_seen:old}],scan_completed_at:old,scan_allowed:true});await tick();
    checkReadOnly(f,/待复查|复查中/);
    await f.feed([],{scan_completed_at:old,scanning:true,scan_allowed:false,discovery_interruptible:true});
    checkReadOnly(f,/复查中/);
    await f.feed(finish==='same'?[advert]:finish==='other'?[{...advert,sn:'WG_OTHER'}]:[],
      {scanning:false,scan_completed_at:Date.now()/1000,error:finish==='error'?'No response':null});
    assert.equal(f.find('di-devices').children.length,Number(['same','other'].includes(finish)));
    assert.equal(f.api.selection()?.sn||null,finish==='same'?testGlove:null);
    assert.equal(f.writes.length,0);
  }
});
test('116 losing a directory response does not lose an authenticated active glove task or unlock actions',async()=>{
  for(const mode of ['calibration','teleoperation','official']){
    const f=fixture();
    const owner={serial:testGlove,kind:'glove',mode,session:mode==='official'?testSession:7,user_id:'one',profile:'hand2_right'};
    f.window.WujiDeviceUse={current:()=>owner};
    const data=mode==='calibration'?{calibration:runForGlove()}:
      {connection_switch:{current_owner:owner},device_profile:{id:owner.profile},...(mode==='official'?
        {official_viz:{session_id:testSession,active:true,phase:'running',reported_device:{sn:testGlove,device_type:'wuji_glove'}}}:
        {glove:{busy:true,connection:'receiving',session_id:7,glove_serial:testGlove,user:{user_id:'one'},profile:owner.profile}})};
    scene(f,data);
    await f.feed([]);
    const read=f.api.refresh();f.reads.at(-1)({});await read;
    checkReadOnly(f,/标定中|遥操作|官方画面/);
    f.listeners['console-offline']({});
    assert.equal(f.find('di-devices').children.length,0);
    scene(f,{csrf:'B'});await f.feed([]);
    assert.equal(f.find('di-devices').children.length,0);
  }
});
test('116 switching, active sibling task and handover are never new connection authority',async()=>{
  const f=fixture();
  await f.feed([],{scan_allowed:false});
  scene(f,{connection_switch:{busy:true,phase:'connecting',attempt_id:testSession,request_id:'b'.repeat(32),target:{mode:'teleoperation',serial:testGlove}}});
  checkReadOnly(f,/接入中/);
  scene(f,{calibration_connection:{busy:true,phase:'validating',request_id:testSession,serial:testGlove,interface:'guided'}});
  checkReadOnly(f,/标定准备中/);
  scene(f,{official_viz:{active:true,phase:'starting',session_id:testSession,device:{sn:testGlove,device_type:'wuji_glove'}}});
  checkReadOnly(f,/接入中/);
  scene(f);
  const shared={sn:testGlove,kind:'glove',in_use:true,stale:true,last_seen:null,workspace_owners:[{id:'other',label:'task'}]};
  await f.feed([shared]);checkReadOnly(f,/其他.*占用/);
  await f.feed([shared],{workspace_errors:['other']});
  assert.equal(f.find('di-devices').children.length,0);
});
test('116 pending glove review is bounded and never follows a replacement service, adapter, session or restore',async()=>{
  for(const reason of ['service','link','timeout','restore','different','conflict']){
    let now=Date.now();const f=fixture({clock:class extends Date{static now(){return now;}}});
    await f.feed([],{scan_allowed:false,scan_completed_at:now/1000-60});
    scene(f,{calibration:runForGlove()});
    scene(f,{calibration:runForGlove({running:false,status:'completed',cleanup_confirmed:true})});
    checkReadOnly(f,/待复查/);
    if(reason==='service')scene(f,{csrf:'B'});
    if(reason==='link')scene(f,{official_viz:{network_revision:2}});
    if(reason==='timeout'){now+=30000;scene(f);}
    if(reason==='restore')scene(f,{calibration:runForGlove({source:'official_user_import_native',interface:'restore'})});
    if(reason==='different')scene(f,{calibration:runForGlove({serial:'WG_REPLACEMENT',id:'c'.repeat(32)})});
    if(reason==='conflict')await f.feed([],{conflicts:[{serial:testGlove}]});
    const list=f.find('di-devices');
    assert.equal(list.children.length,Number(reason==='different'),reason);
    assert.equal(f.api.select(testGlove),false);
    if(reason==='different')checkReadOnly(f,/标定中/,'WG_REPLACEMENT');
    assert.equal(f.writes.length,0);
  }
});

test('116 completed calibration to teleoperation stays visible only for matching run and SDK session',async()=>{
  for(const reason of ['valid','exporting','attempt','serial','run','session','cancel','error']){
    const f=fixture();
    await f.feed([],{scan_allowed:false});
    const running={busy:true,phase:'connecting',run_id:testSession,attempt_id:'b'.repeat(32),sdk_session:8,serial:testGlove};
    if(reason==='exporting')Object.assign(running,{phase:'exporting',sdk_session:null});
    if(reason==='attempt')running.attempt_id=null;
    if(reason==='serial')running.serial='WRONG';
    if(reason==='run')running.run_id='d'.repeat(32);
    if(reason==='session')running.sdk_session=9;
    if(reason==='cancel')running.cancel_requested=true;
    if(reason==='error')running.cleanup_error='not confirmed';
    scene(f,{calibration:runForGlove({running:false,status:'completed',cleanup_confirmed:true}),
      calibrated_teleoperation:running,glove:{busy:true,connection:'connecting',session_id:8},
      connection_switch:{busy:false,current_owner:null,owner_error:'in progress'}});
    if(['valid','exporting'].includes(reason))checkReadOnly(f,/接入中/);
    else assert.equal(f.find('di-devices').children.length,0,reason);
  }
});
test('116 another workspace never lends connection permission through a fresh advertisement',async()=>{
  const f=fixture();
  const shared={...hand(testGlove),kind:'glove',in_use:true,official_available:true,workspace_owners:[{id:'other'}]};
  await f.feed([shared]);
  checkReadOnly(f,/其他.*占用/);
  await f.feed([{...shared,in_use:false,workspace_owners:[]}]);
  assert.equal(f.api.select(testGlove),true);
});
test('116 on reopening with a completed run only the last matching scan can bridge an expired directory',async()=>{
  for(const reason of ['match','other','older','network','empty','restore']){
    const f=fixture(),completed=Date.now()/1000-100;
    const state={calibration:runForGlove({running:false,status:'completed',cleanup_confirmed:true})};
    if(reason==='restore')state.calibration.interface='restore';
    scene(f,state);
    if(reason==='network')scene(f,{...state,official_viz:{network_revision:2}});
    const old={sn:reason==='other'?'WG_OTHER':testGlove,kind:'glove',in_use:false,stale:true,last_seen:completed-(reason==='older'?25:.1),source:'controller_discovery'};
    await f.feed(reason==='empty'?[]:[old],{scan_completed_at:completed});
    if(reason==='match')checkReadOnly(f,/待复查/);
    else assert.equal(f.find('di-devices').children.length,0,reason);
    await f.feed([],{scan_completed_at:Date.now()/1000});
    assert.equal(f.find('di-devices').children.length,0);
  }
});

test('116 a quick exit before TTL, then a long absence, still bridges exactly one scan on return',async()=>{
  let now=Date.now();const f=fixture({clock:class extends Date{static now(){return now;}}});
  const page=detail=>f.listeners['workspace-page']({detail});
  const row={...hand(testGlove),kind:'glove',source:'official_cli',in_use:false,last_seen:now/1000};
  await f.feed([row],{scan_completed_at:now/1000});
  const finished=runForGlove({running:false,status:'completed',cleanup_confirmed:true});
  f.document.hidden=true;page('connection');
  scene(f,{calibration:runForGlove()});
  scene(f,{calibration:finished});
  now+=60000;f.document.hidden=false;page('home');
  checkReadOnly(f,/待复查/);
  f.reads.at(-1)({devices:[],scan_completed_at:now/1000,scan_allowed:true});await tick();
  assert.equal(f.find('di-devices').children.length,0);
});
test('116 the first status can arrive after the first directory without restoring a connection',async()=>{
  const f=fixture({startCsrf:null}),completed=Date.now()/1000-180;
  await f.feed([{sn:testGlove,kind:'glove',in_use:false,stale:true,last_seen:completed-.2,source:'controller_discovery'}],
     {scan_completed_at:completed});
  assert.equal(f.find('di-devices').children.length,0);
  scene(f,{calibration:runForGlove({running:false,status:'completed',cleanup_confirmed:true})});
  checkReadOnly(f,/待复查/);
});

test('116 an in-progress calibration handoff masks even a fresh advertisement without discarding selection',async()=>{
  const f=fixture();
  const advertisement={...hand(testGlove),kind:'glove',source:'official_cli',official_available:true};
  await f.feed([advertisement]);
  f.api.select(testGlove);
  const busy={calibration:runForGlove({running:false,status:'completed',cleanup_confirmed:true}),
    calibrated_teleoperation:{phase:'connecting',busy:true,serial:testGlove,run_id:testSession,attempt_id:'c'.repeat(32),sdk_session:7},
    glove:{busy:true,connection:'connecting',session_id:7},connection_switch:{busy:false,owner_error:'in progress'}};
  scene(f,busy);
  checkReadOnly(f,/接入中/);
  assert.equal(f.elements.find(e=>e.dataset.use==='preview').disabled,true);
  assert.equal(f.elements.find(e=>e.dataset.use==='calibration').disabled,true);
  scene(f);
  assert.equal(f.api.selection().sn,testGlove);
  assert.equal(f.find('di-devices').children.length,1);
});
