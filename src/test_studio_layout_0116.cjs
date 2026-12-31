'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const {join} = require('node:path');

const read = name => readFileSync(join(__dirname, 'web', name), 'utf8');
const tools = read('workbench_tools.css');
const polish = read('workspace_polish.css');

test('both glove modes split before 947px and respect explicit viewer sizes', () => {
  const rules = tools.split('@media (min-width: 760px) {')[1];
  assert.ok(rules, 'a 947px desktop must not stack the preview above the controls');
  assert.match(rules, /#page-glove\[data-teleop-mode\] \.glove-layout \{\s*grid-template-columns: minmax\(0, 1fr\) clamp\(/);
  for (const [part, area] of [['display','1 / 1 / 3 / 2'],['controls','1 / 2'],['actionbar','2 / 2']]) {
    const body = rules.split('.glove-' + part + ' {')[1].split('}')[0];
    assert.ok(body.includes('grid-area: ' + area), part);
  }
  assert.match(rules, /#pose-console \.pose-screen:not\(\[data-vp-sized\]\)/);
  assert.doesNotMatch(tools, /glove-source-fields\s*>\s*div[^{]*\{[^}]*display:\s*grid/);
});

test('narrow screens put actions before the viewer and keep priority stop order', () => {
  const narrow = tools.split('@media (max-width: 759px) {')[1]?.split('\n}')[0];
  assert.ok(narrow);
  assert.match(narrow, /\.glove-display \{ grid-row: 3/);
  assert.match(narrow, /\[data-action-first=true\] > \.glove-actionbar \{ grid-row: 1/);
  assert.match(narrow, /\[data-action-first=true\] > \.glove-controls \{ grid-row: 2/);
});

test('connection timings cannot increase the height of the glove form', () => {
  const progress = read('connection_progress.js');
  assert.match(progress, /panel\(document.querySelector\('#page-glove \.glove-display'\),'teleoperation'\)/);
  assert.doesNotMatch(progress, /#page-glove \.glove-controls/);
  assert.match(tools, /\.glove-display > \.cp-track \{[^}]*order: 6/);
});

test('connection toolbar shares one row outside focus and leaves calibration height alone', () => {
  assert.match(polish, /#page-connection:not\(\[hidden\]\) \{\s*display: grid/);
  assert.match(polish, /\.ov-root\[data-task\]:not\(\[data-focus=true\]\) > \.ov-display-actions \{\s*grid-area: 1 \/ 2/);
  assert.match(polish, /#ov-shared-stage\[data-task=view\]:not\(\[data-vp-sized\]\)/);
  assert.doesNotMatch(polish, /#ov-shared-stage\[data-task=calibration\][^{]*\{[^}]*height:/);
});

test('focus fills the flexible Viewer stage, without resizing a user-sized stage', () => {
  assert.match(polish, /\.ov-root\[data-focus=true\] #ov-shared-stage\[data-task=view\] > #ov-view-stage\s*\{\s*position: absolute;\s*inset: 0;\s*height: auto;/);
  assert.match(polish, /\.ov-root\[data-focus=true\] #ov-shared-stage\[data-task=view\]:not\(\[data-vp-sized\]\)/);
});
