/* Workbench window and keyboard navigation. */
(() => {
  'use strict';
  // Search only routes to existing views. No device command, connection or action
  // belongs in this list. Use live labels so changes of language stay in sync.
  const pages = {
    home: '设备 devices 查找 诊断 固件 firmware',
    connection: '连接 校准 标定 connection calibration',
    library: '灵巧手 展示 姿态 动作 演示 3d hand showcase pose actions',
    glove: '手套 遥操作 跟随 映射 glove teleoperation follow',
    records: '记录 录制 回放 历史 导入 replay recordings mcap jsonl',
    settings: '设置 settings',
  };
  const advanced = {
    devices: '多手 工作区 workspaces multi-hand',
    feedback: '实时 反馈 关节 电流 力矩 feedback torque current',
    parameters: '参数 调节 parameters',
    doctor: '诊断 doctor',
  };
  const settings = {
    appearance: '外观 透明 主题 语言 深色 appearance language theme dark',
    devices: '设备连接 connections',
    updates: '更新 检查 升级 版本 updates upgrade version',
    tools: '关于 工具 about tools',
  };
  function available(s) {
    const g = s?.glove;
    // No hand feedback is expected in a disconnected, idle workspace.
    return Boolean(s?.csrf && (s.connection === 'disconnected' || (s.connection === 'connected' && !s.stale)) &&
      s.hardware?.active === false &&
      !s.group?.active && !s.program?.active && !s.connection_switch?.busy &&
      !g?.hardware?.active && g?.hardware?.active !== null &&
      !g?.follow_pending && !g?.follow_unconfirmed && !s.unconfirmed_devices?.length &&
      !s.calibration?.run?.running && !s.official_calibration?.run?.running);
  }
  function find(query, full, labels, devices) {
    const terms = query.trim().toLowerCase().split(/\s+/);
    const matches = text => terms.every(term => text.toLowerCase().includes(term));
    const results = [];
    function add(kind, entries) {
      for (const [key, words] of Object.entries(entries)) {
        const label = labels(kind, key);
        if (label && matches(label + ' ' + words)) results.push({kind, key, label});
      }
    }
    add('page', pages);
    if (full) add('page', advanced);
    if (!terms[0]) return results;
    add('tab', settings);
    const seen = new Set();
    for (const row of devices) {
      const key = row?.sn || row?.serial;
      if (typeof key !== 'string' || !key.trim() || row.stale || seen.has(key)) continue;
      seen.add(key);
      const label = [row.model || row.generation || row.kind, key].filter(Boolean).join(' · ');
      if (matches(label)) results.push({kind:'device', key, label});
    }
    return results;
  }
  if (typeof window === 'undefined') {
    module.exports = {available, find};
    return;
  }
  const root = document.documentElement;
  const stop = document.getElementById('global-motion-stop');
  if (!stop || !window.HandWorkbenchSheet || root.dataset.embedded === 'true' ||
      window.self !== window.top || !document.createElement('dialog').showModal) return;
  const t = (zh, en) => window.WujiLocale?.lang === 'en' ? en : zh;
  const button = document.createElement('button');
  button.type = 'button';
  button.id = 'wb-find';
  button.disabled = true;
  button.setAttribute('aria-haspopup','dialog');
  button.setAttribute('aria-controls','wb-jump');
  button.setAttribute('aria-keyshortcuts','Control+k Meta+k');
  button.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="10" cy="10" r="7"/><path d="M15 15l6 6"/></svg>';
  stop.before(button);
  const sheet = window.HandWorkbenchSheet.create({id:'wb-jump', title:'快速前往'});
  const input = document.createElement('input');
  input.id = 'wb-query';
  input.autocomplete = 'off';
  input.spellcheck = false;
  input.setAttribute('role','combobox');
  input.setAttribute('aria-autocomplete','list');
  input.setAttribute('aria-controls','wb-finder-options');
  input.setAttribute('aria-expanded','true');
  const list = document.createElement('div');
  list.id = 'wb-finder-options';
  list.setAttribute('role','listbox');
  const empty = document.createElement('p');
  empty.id = 'wb-finder-empty';
  empty.setAttribute('role','status');
  const hint = document.createElement('footer');
  sheet.body.append(input, list, empty, hint);
  function translate() {
    const name = t('快速前往','Go to');
    const shortcut = /Mac/.test(navigator.platform) ? '⌘ K' : 'Ctrl+K';
    button.title = name + '  ' + shortcut;
    button.setAttribute('aria-label', button.title);
    sheet.setLabels({title:name, closeLabel:t('关闭','Close')});
    input.placeholder = t('查找页面、设置或设备序列号','Find a page, setting or device serial number');
    input.setAttribute('aria-label', input.placeholder);
    list.setAttribute('aria-label',t('匹配结果','Results'));
    empty.textContent = t('没有匹配项，试试其他关键词。','No results. Try another search.');
    hint.textContent = t('↑ ↓ 选择　 ↵ 前往　 Esc 取消','↑ ↓ Select　 ↵ Go　 Esc Cancel');
  }
  function labelFor(kind, key) {
    const node = kind === 'tab' ? document.getElementById('settings-tab-' + key) :
      document.querySelector('.directory a[data-page="' + key + '"]');
    return node && !node.hidden ? node.textContent.trim() : '';
  }
  function matches() {
    const inventory = window.WujiDeviceInventory;
    const rows = input.value.trim() ? inventory?.snapshot()?.devices : [];
    return find(input.value, root.dataset.experience === 'full', labelFor, Array.isArray(rows) ? rows : [])
      .filter(item => item.kind !== 'device' || inventory.canLocate(item.key));
  }
  let results = [], index = -1, owner = '';
  function highlight(next) {
    list.children[index]?.setAttribute('aria-selected','false');
    index = next;
    const item = list.children[index];
    if (!item) return input.removeAttribute('aria-activedescendant');
    item.setAttribute('aria-selected','true');
    input.setAttribute('aria-activedescendant',item.id);
    item.scrollIntoView({block:'nearest'});
  }
  function render() {
    results = matches();
    const types = {page:t('页面','Page'),tab:t('设置','Settings'),device:t('定位设备','Locate device')};
    list.replaceChildren();
    results.forEach(({label,kind}, i) => {
      const option = document.createElement('div'), type = document.createElement('small');
      option.id = 'wb-option-' + i;
      option.setAttribute('role','option');
      option.setAttribute('aria-selected','false');
      option.textContent = label;
      type.textContent = types[kind];
      option.append(type);
      option.onclick = () => go(i);
      list.append(option);
    });
    empty.hidden = results.length > 0;
    highlight(results.length ? 0 : -1);
  }
  function go(i) {
    const pick = results[i];
    if (!pick || !sheet.element.open || button.disabled || !stop.disabled) return;
    if (!matches().some(item => item.kind === pick.kind && item.key === pick.key && item.label === pick.label)) {
      render();
      return;
    }
    sheet.close();
    if (pick.kind === 'tab') return window.WujiSettings.reveal(pick.key);
    const page = pick.kind === 'device' ? 'home' : pick.key;
    // The teleoperation link defaults to preview unless it owns a real session.
    const route = page === 'glove' && document.querySelector('.directory [data-page=glove]')?.hash === '#virtual-glove'
      ? '#virtual-glove' : '#' + page;
    const atOpen = owner;
    function focus() {
      if (location.hash !== route || sheet.element.open || button.disabled || !stop.disabled || owner !== atOpen) return;
      if (pick.kind === 'device') return window.WujiDeviceInventory?.locate(pick.key);
      const heading = document.querySelector('#page-' + page + ' .page-heading h2');
      if (heading) {
        heading.tabIndex = -1;
        heading.focus();
      }
    }
    if (location.hash === route) focus();
    else {
      window.addEventListener('hashchange', focus, {once:true});
      location.hash = route;
    }
  }
  function open() {
    if (button.disabled || !stop.disabled || document.querySelector('dialog[open]') ||
        document.body.classList.contains('presentation') || root.dataset.embedded === 'true') return;
    input.value = '';
    sheet.open();
    render();
    input.focus();
  }
  button.addEventListener('click', open);
  document.addEventListener('keydown', e => {
    if (e.defaultPrevented || e.repeat || e.isComposing || e.shiftKey || e.altKey ||
        !(e.ctrlKey || e.metaKey) || e.key.toLowerCase() !== 'k' || e.target.isContentEditable ||
        e.target.closest?.('input:not([type=radio],[type=checkbox],[type=button]),textarea,select,[role=textbox]')) return;
    e.preventDefault();
    open();
  });
  input.addEventListener('input', render);
  input.addEventListener('keydown', e => {
    if (e.isComposing || e.keyCode === 229 || !results.length) return;
    if (e.key === 'Enter') {
      e.preventDefault();
      if (!e.repeat) go(index);
    } else if (e.key === 'ArrowUp' || e.key === 'ArrowDown') {
      e.preventDefault();
      highlight((index + (e.key === 'ArrowUp' ? -1 : 1) + results.length) % results.length);
    }
  });
  // Never put a modal in front of the stop control when motion is active.
  // A local playback request can enable Stop before the next server update.
  new MutationObserver(() => {
    if (!stop.disabled) {
      button.disabled = true;
      sheet.close();
    }
  }).observe(stop, {attributes:true, attributeFilter:['disabled']});
  window.addEventListener('console-state', ({detail:s}) => {
    const next = JSON.stringify([s?.csrf,s?.official_viz?.network_revision,s?.connection_switch?.current_owner]);
    const disabled = !available(s) || !stop.disabled;
    if (disabled || owner !== next) sheet.close();
    owner = next;
    if (button.disabled !== disabled) button.disabled = disabled;
  });
  window.addEventListener('console-offline', () => {
    owner = '';
    button.disabled = true;
    sheet.close();
  });
  for (const event of ['workspace-page','experience-mode','wuji-language']) window.addEventListener(event,sheet.close);
  window.addEventListener('wuji-language',translate);
  translate();
})();
