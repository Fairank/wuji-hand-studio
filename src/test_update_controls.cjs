const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const tick = () => new Promise(resolve => setImmediate(resolve));

async function mount(script, initialCsrf = null) {
  const nodes = {}, events = {}, requests = [], calls = [], gates = new Map();
  const el = id => nodes[id] ??= {
    id, dataset: {}, textContent: '', parentElement: id === 'ot-sdk' ? {} : null,
    append() {}, prepend() {}, after() {}, setAttribute() {}, removeAttribute() {},
    querySelector(selector) { return el(selector.replace(/^#/, '')); },
    getClientRects() { return []; }
  };
  const document = {
    getElementById: id => id === 'workbench-update' ? null : el(id),
    createElement: () => el(Symbol()), addEventListener() {}
  };
  const window = {
    WujiWorkspace: {}, WujiConnection: {state: () => initialCsrf && {csrf: initialCsrf}},
    addEventListener(name, callback) {
      assert.equal(events[name], undefined, 'duplicate listener: ' + name);
      events[name] = callback;
    }
  };
  const cli = {
    current: {version: '2026.9.1'}, previous: {version: '2026.11.23'},
    update: {update_method: 'managed_native', phase: 'ready', available: false,
             latest_version: '2026.12.7', upstream_version: '2026.12.7'}
  };
  const app = {
    source: 'Fairank/wuji-hand-studio', current_version: '0.2.1', latest_version: '0.2.2',
    phase: 'ready', busy: false, available: true, supported: true, can_apply: true,
    prepared: {version: '0.2.2', sha256: 'a'.repeat(64)}
  };
  const state = {csrf: 'synthetic'};
  const tools = {runtime: {}, check: {}, target: {}};
  const reply = {ok: false, error: 'Application updater is missing from this installation'};
  function hold(...urls) {
    let release;
    const wait = new Promise(resolve => { release = resolve; });
    for (const url of urls) gates.set(url, wait);
    return release;
  }
  async function fetch(url, options) {
    calls.push(url);
    if (url === '/api/action') requests.push(JSON.parse(options.body));
    const data = {
      '/api/workbench-update': app, '/api/official-cli': cli,
      '/api/control-tools': tools,
      '/api/state': state, '/api/action': reply
    }[url];
    assert.ok(data, url);
    const snapshot = structuredClone(data);
    const gate = gates.get(url);
    if (gate) { gates.delete(url); await gate; }
    return {ok: snapshot.ok !== false, json: async () => snapshot};
  }
  const source = fs.readFileSync(path.join(__dirname, 'web', script + '.js'), 'utf8');
  vm.runInNewContext(source, {
    document, window, fetch, AbortSignal, URLSearchParams, location: {search: ''},
    MutationObserver: class {observe() {}}, setInterval() {}
  });
  await tick();
  return {el, events, window, requests, cli, app, state, reply, tools, calls, hold};
}

test('component details distinguish the host executable and checked Linux paths, clearing on service loss', async () => {
  const {el, window, events, cli, tools, requests} = await mount('official_tools','synthetic');
  cli.current={version:'2026.12.21',validated:true,binary:'C:/managed/wuji.exe'};
  tools.runtime={installed:true,ready:true,supported:true};
  tools.check={status:'ready',available:true,compatible:true,cli_path:'/selected/wuji',sdk_path:'/python/wuji_sdk/__init__.py',
    cli_version:'2026.12.21',sdk_version:'2026.12.21',checked_at:1};
  await window.WujiOfficialTools.refresh();
  assert.match(el('ot-cli-release-details').textContent,/C:\/managed\/wuji.exe/);
  assert.equal(el('ot-sdk').parentElement.hidden,false);
  assert.match(el('ot-checked-at').textContent,/\/selected\/wuji/);
  assert.match(el('ot-checked-at').textContent,/\/python\/wuji_sdk/);
  cli.current.validated=false;
  await window.WujiOfficialTools.refresh();
  assert.doesNotMatch(el('ot-cli-release-details').textContent,/managed\/wuji/);
  cli.update.update_method='bundled_macos';
  delete cli.current.validated;
  await window.WujiOfficialTools.refresh();
  assert.doesNotMatch(el('ot-cli-release-details').textContent,/managed\/wuji/);
  events['console-offline']();
  assert.doesNotMatch(el('ot-checked-at').textContent,/selected|wuji_sdk/);
  cli.current.validated=true;
  await window.WujiOfficialTools.refresh();
  assert.doesNotMatch(el('ot-checked-at').textContent,/selected|wuji_sdk/);
  assert.doesNotMatch(el('ot-cli-release-details').textContent,/managed\/wuji/);
  events['console-state']({detail:{csrf:'synthetic'}});
  await tick();
  assert.match(el('ot-checked-at').textContent,/selected\/wuji/);
  assert.equal(requests.length,0);
});

test('CLI keeps one offline restore action when an online update targets the same version', async () => {
  const {el, window, requests, cli} = await mount('official_tools');
  const rollback = el('ot-cli-rollback'), update = el('ot-cli-update');
  assert.equal(el('ot-cli-latest-row').hidden, true);
  assert.equal(rollback.textContent, '恢复至 2026.11.23');
  assert.equal(rollback.hidden, false);
  cli.update.latest_version = cli.previous.version;
  cli.update.available = true;
  cli.update.phase = 'available';
  await window.WujiOfficialTools.refresh();
  assert.equal(update.hidden, true);
  assert.equal(rollback.disabled, false);
  await update.onclick();
  await Promise.all([rollback.onclick(), rollback.onclick()]);
  assert.deepEqual(requests, [{
    name: 'official_cli_rollback', expected_current: '2026.9.1', expected_previous: '2026.11.23'
  }]);
  cli.previous.version = '2026.8.1';
  await window.WujiOfficialTools.refresh();
  assert.equal(update.hidden, false);
  assert.equal(rollback.textContent, '回滚至 2026.8.1');
  cli.previous.version = cli.current.version;
  await window.WujiOfficialTools.refresh();
  assert.equal(rollback.hidden, true);
  await rollback.onclick();
  assert.equal(requests.length, 1);
});

test('CLI keeps a newer cached version available without an online candidate', async () => {
  const {el, window, cli} = await mount('official_tools');
  cli.update.latest_version = null;
  window.WujiLocale = {lang: 'en'};
  await window.WujiOfficialTools.refresh();
  assert.equal(el('ot-cli-rollback').textContent, 'Restore to 2026.11.23');
  assert.equal(el('ot-cli-rollback').disabled, false);
  assert.equal(el('ot-cli-update').hidden, true);
  assert.equal(el('ot-cli-latest-row').hidden, true);
  assert.match(el('ot-cli-release-details').textContent, /2026\.12\.7/);
});

test('install rejection survives ready polls until the package changes or the user retries', async () => {
  const {el, window, app, reply} = await mount('workbench_update');
  await el('wbu-apply').onclick();
  await window.WujiWorkbenchUpdate.refresh();
  assert.equal(el('wbu-error').hidden, false);
  assert.equal(el('wbu-error-details-text').textContent, reply.error);
  assert.equal(el('wbu-apply').disabled, false);
  app.prepared.sha256 = 'b'.repeat(64);
  await window.WujiWorkbenchUpdate.refresh();
  assert.equal(el('wbu-error').hidden, true);
  await el('wbu-apply').onclick();
  reply.ok = true;
  reply.workbench_update = {...app, phase: 'applying', busy: true};
  await el('wbu-apply').onclick();
  assert.equal(el('wbu-error').hidden, true);
  assert.equal(el('wbu-apply').disabled, true);
});

test('replaced and offline services discard installation errors', async () => {
  const {el, events, state, reply} = await mount('workbench_update');
  await el('wbu-apply').onclick();
  assert.equal(el('wbu-error-details-text').textContent, reply.error);
  state.csrf = 'replacement';
  events['console-state']({detail: state});
  await tick();
  assert.equal(el('wbu-error').hidden, true);
  await el('wbu-apply').onclick();
  events['console-offline']();
  assert.match(el('wbu-error-details-text').textContent, /离线/);
  assert.equal(el('wbu-apply').disabled, true);
});

test('install action cannot cross a service replacement during preflight', async () => {
  const {el, events, state, requests} = await mount('workbench_update');
  events['console-state']({detail: state});
  state.csrf = 'replacement';
  await el('wbu-apply').onclick();
  await tick();
  assert.equal(requests.length, 0);
  assert.equal(el('wbu-apply').disabled, false);
});

for (const button of ['ot-cli-update', 'ot-cli-auto', 'ot-cli-rollback', 'ot-check', 'wbu-apply']) {
  test(button + ' verifies the active service before the next console poll', async () => {
    const script = button.startsWith('ot-') ? 'official_tools' : 'workbench_update';
    const {el, window, cli, state, requests} = await mount(script, 'synthetic');
    if (button === 'ot-cli-update') {
      Object.assign(cli.update, {available: true, latest_version: '2026.11.20'});
      await window.WujiOfficialTools.refresh();
    }
    assert.ok(!el(button).hidden && !el(button).disabled);
    state.csrf = 'replacement';
    cli.current.version = '2026.10.1';
    await el(button).onclick();
    await tick();
    assert.deepEqual(requests, []);
    if (script === 'official_tools') assert.equal(el('ot-cli-current').textContent, cli.current.version);
    await el(button).onclick();
    assert.equal(requests.length, 1);
  });
}

test('both component panels ignore late reads and refresh once per service change', async () => {
  const {events, window, state, calls, hold, cli, tools, el} = await mount('official_tools');
  const announce = () => events['console-state']?.({detail: state});
  announce();
  announce();
  assert.equal(calls.length, 2);
  const release = hold('/api/official-cli', '/api/control-tools');
  const old = window.WujiOfficialTools.refresh();
  state.csrf = 'replacement';
  cli.current.version = '2026.10.1';
  tools.check.cli_version = '2026.10.2';
  announce();
  announce();
  await tick();
  release();
  await old;
  assert.equal(calls.length, 6);
  assert.equal(el('ot-cli-current').textContent, cli.current.version);
  assert.equal(el('ot-cli').textContent, tools.check.cli_version);
});

test('offline followed by a new service discards a late component rejection', async () => {
  const {events, state, hold, requests, tools, el} = await mount('official_tools', 'synthetic');
  const release = hold('/api/action');
  const action = el('ot-check').onclick();
  await tick();
  assert.equal(requests.length, 1);
  events['console-offline']();
  state.csrf = 'replacement';
  tools.check.cli_version = '2026.10.2';
  events['console-state']?.({detail: state});
  await tick();
  release();
  await action;
  assert.equal(el('ot-error').textContent, '');
  assert.equal(el('ot-cli').textContent, tools.check.cli_version);
});

test('service change invalidates a pending CLI preflight even when its old token arrives late', async () => {
  const {events, state, hold, requests, el} = await mount('official_tools', 'synthetic');
  const release = hold('/api/state');
  const action = el('ot-cli-auto').onclick();
  state.csrf = 'replacement';
  events['console-state']?.({detail: state});
  release();
  await action;
  await tick();
  assert.equal(requests.length, 0);
  assert.equal(el('ot-cli-auto').disabled, false);
});

test('a late rejected CLI setting does not overwrite a new service or trigger another read', async () => {
  const {events, state, cli, el, requests, calls, hold} = await mount('official_tools');
  const release = hold('/api/action');
  const action = el('ot-cli-auto').onclick();
  await tick();
  assert.deepEqual(requests, [{name: 'official_cli_auto_update', enabled: true}]);
  state.csrf = 'replacement';
  cli.update.auto_update = true;
  events['console-state']({detail: state});
  await tick();
  release();
  await action;
  assert.equal(el('ot-cli-release-error').textContent, '');
  assert.equal(calls.filter(url => url === '/api/official-cli').length, 2);
});

test('a reconnect to the same service reloads each component once', async () => {
  const {events, state, calls, el} = await mount('official_tools', 'synthetic');
  events['console-offline']();
  assert.equal(el('ot-cli-auto').disabled, true);
  events['console-state']({detail: state});
  await tick();
  events['console-state']({detail: state});
  assert.equal(el('ot-cli-auto').disabled, false);
  assert.equal(calls.length, 4);
});
