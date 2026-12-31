'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const sheet = name => fs.readFileSync(path.join(__dirname, 'web', name + '.css'), 'utf8');

test('the glove divider has a larger grab area than the gap, clear of the bottom height control', () => {
  const css = sheet('workbench_tools');
  const gap = Number(css.match(/--glove-gap:\s*(\d+)px/)[1]);
  const grip = css.match(/\n  #glove-splitter \{([^}]+)\}/)[1];
  assert.ok(gap > 0 && gap <= 10);
  assert.ok(Number(grip.match(/\bwidth:\s*(\d+)px/)[1]) >= 18);
  assert.match(grip, /inset:\s*5\dpx auto 5\dpx calc\(100% \+ var\(--glove-gap\) \/ 2 - 9px\)/);
  assert.match(css, /gap: 12px var\(--glove-gap\)/);
  assert.match(fs.readFileSync(path.join(__dirname, 'web', 'viewport_resize.js'), 'utf8'), /getComputedStyle\(layout\).columnGap/);
});

test('work area groupings do not override the visibility of hidden controls or the floating and full screen viewer', () => {
  const group = sheet('workspace_polish').split('/* Work areas:')[1];
  assert.ok(group);
  for (const page of ['home','library','devices','records','settings','parameters','doctor','feedback','capture','interaction']) {
    assert.ok(group.includes('#page-' + page), page);
  }
  const hidden = group.split('\n').filter(line => /display:\s*none/.test(line));
  assert.deepEqual(hidden,['html body:not(.presentation) .app #page-feedback .feedback-heading > h2 { display: none; }']);
  assert.doesNotMatch(group, /pointer-events:|visibility:\s*hidden|overflow:\s*(hidden|clip)|\btransform:/);
  for (const rule of group.split('}').filter(x=>x.includes('#pose-console'))) {
    assert.ok(rule.includes('body:not(.presentation)') && rule.includes(':not([data-floating=true])'));
  }
});

test('an empty or hidden multi-hand view does not reserve a separate preview column', () => {
  const css=sheet('workspace_polish');
  assert.match(css, /\.wsx-group-card:has\(> \.wsx-views:is\(\[hidden\],:empty\)\) \{\s*grid-template-columns: minmax\(0,1fr\)/);
  assert.match(css, /\.wsx-group-card > \.wsx-views:empty \{\s*grid-area: 1 \/ 1/);
  assert.match(css, /\.wsx-group-card:has\(> \.wsx-views:not\(\[hidden\]\):not\(:empty\)\) \{\s*grid-template-columns: clamp\(/);
});
