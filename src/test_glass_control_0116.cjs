'use strict';
const {test} = require('node:test');
const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const {join} = require('node:path');
const vm = require('node:vm');
const js = readFileSync(join(__dirname, 'web', 'settings.js'), 'utf8');
const key = 'wuji-glassTransparency';

function mount(saved, denied = false) {
  const start = js.indexOf('function installGlassControl(');
  const end = js.indexOf('installGlassControl(appearance);');
  assert.ok(start >= 0 && end > start, 'settings must mount the glass control');
  const events = {}, media = {}, nodes = {}, writes = [];
  const el = (tag, zh) => ({
    tag, textContent: zh, setAttribute(k,v) { this[k] = v; },
    append(...children) { for (const child of children) if (child.id) nodes[child.id] = child; }
  });
  const root = {dataset:{}, style:{setProperty(k,v) {this[k]=v;}}};
  const window = {
    addEventListener(k,fn) {events[k]=fn;},
    matchMedia(query) {
      return media[query] = {matches:false,addEventListener(k,fn){this[k]=fn;}};
    }
  };
  const localStorage = {
    getItem(k) {if (denied) throw Error('denied'); return k === key ? saved : null;},
    setItem(k,v) {if (denied) throw Error('denied'); writes.push([k,v]);}
  };
  class MutationObserver {
    constructor(fn){events.observe=fn;}
    observe(target, options) {
      assert.equal(target,root);
      assert.ok(options.attributeFilter.includes('data-reduce-transparency'));
    }
  }
  vm.runInNewContext(js.slice(start,end)+'installGlassControl(appearance);', {
    window, document:{documentElement:root}, el, t:zh=>zh, appearance:el('div'),
    MutationObserver, localStorage
  });
  return {root, events, media, writes, range:nodes['settings-glass'], reset:nodes['settings-glass-reset']};
}

test('glass previews immediately, persists only on commit, and resets without reload', () => {
  const {root, range, reset, writes} = mount(null);
  assert.equal(range.type, 'range');
  assert.equal(range.value, '65');
  assert.equal(root.style['--wb-glass'], '0.65');
  assert.equal(reset.disabled, true);
  range.value = '87';
  range.oninput();
  assert.equal(root.style['--wb-glass'], '0.87');
  assert.equal(range['aria-valuetext'],'87%');
  assert.deepEqual(writes,[]);
  range.onchange();
  assert.deepEqual(writes,[[key,'87']]);
  assert.equal(reset.disabled,false);
  reset.onclick();
  assert.equal(root.style['--wb-glass'],'0.65');
  assert.deepEqual(writes[1],[key,'65']);
});

test('glass accepts both endpoints and survives missing, corrupt or blocked storage', () => {
  for (const value of ['0','100','74']) assert.equal(mount(value).range.value,value);
  for (const bad of [null,'',' ','99x','-1','101','0.1','Infinity']) {
    assert.equal(mount(bad).range.value,'65');
  }
  const {range,root}=mount('99',true);
  range.value='95';
  range.onchange();
  assert.equal(root.style['--wb-glass'],'0.95');
});

test('app and system accessibility settings take priority without losing the chosen level', () => {
  const {root,events,media,range,reset,writes}=mount('73');
  root.dataset.reduceTransparency='true';
  events.observe();
  assert.equal(range.disabled,true);
  assert.equal(reset.disabled,true);
  for (const pref of ['(prefers-reduced-transparency: reduce)','(forced-colors: active)']) {
    media[pref].matches=true;
    root.dataset.reduceTransparency='false';
    events.observe();
    assert.equal(range.disabled,true);
    media[pref].matches=false;
    media[pref].change();
    assert.equal(range.disabled,false);
    assert.equal(reset.disabled,false);
  }
  assert.equal(range.value,'73');
  assert.deepEqual(writes,[]);
});
