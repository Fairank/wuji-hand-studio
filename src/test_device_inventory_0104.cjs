/* Drive the complete inventory module with in-memory discovery and no live timers. */
'use strict';
const fs = require('node:fs'), path = require('node:path'), vm = require('node:vm');
const test = require('node:test'), assert = require('node:assert/strict');
const source = fs.readFileSync(path.join(__dirname, 'web/device_inventory.js'), 'utf8');
const tick = () => new Promise(resolve => setImmediate(resolve));
function fixture({firmware=false, firmwareState={}}={}) {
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
  const state = {csrf: 'A', official_viz: {network_revision: 1}, connection: 'disconnected'};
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
    else if (url === '/api/device-maintenance' && !options.method) {
      firmwareReads.push(url);
      finish({busy:false,phase:'idle',supported:true,...firmwareState});
    }
    else writes.push({url,body: JSON.parse(options.body),finish});
  });
  const sandbox = {
    document, window, fetch, AbortSignal, URLSearchParams, location:{search:''}, setTimeout() {}, clearTimeout() {},
    MutationObserver: class {observe() {}}, getComputedStyle: () => ({visibility: 'visible'}),
    CustomEvent: class { constructor(type, {detail}) { this.type = type;this.detail = detail; } }
  };
  vm.runInNewContext(source, sandbox);
  if (firmware) {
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
  return {find, api, feed, publish, reads, writes, events, listeners, elements, window, firmwareReads};
}
const hand = sn => ({sn,kind:'hand',generation:'hand2',selectable:true,last_seen:Date.now()/1000});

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
