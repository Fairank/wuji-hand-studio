'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const {join} = require('node:path');
const read = name => readFileSync(join(__dirname, 'web', name), 'utf8');
const css = read('workspace_polish.css');

test('the final workspace layer exposes the backdrop across all three panes', () => {
  const html = read('index.html');
  assert.ok(html.indexOf('/workspace_polish.css') > html.indexOf('/workbench_visual.css'));
  const glass = css.match(/@media not \(forced-colors: active\)\s*\{\s*@media not \(prefers-reduced-transparency: reduce\)\s*\{([\s\S]*?)\n  \}/);
  assert.ok(glass, 'honor both system preferences');
  for (const pane of ['.top', '.directory', '.page-area']) {
    const selector = ':not([data-reduce-transparency=true]):not([data-embedded=true]) body > .app > ' + pane;
    const rule = glass[1].split(selector + ' {')[1]?.split('}')[0];
    assert.ok(rule, pane);
    assert.match(rule, /background:\s*linear-gradient\([^;]*color-mix\([^;]*transparent\)/);
    assert.doesNotMatch(rule, /backdrop-filter/, 'do not double-blur native acrylic');
  }
  // A later, more specific native-only fill previously hid the compositor.
  assert.doesNotMatch(css, /html\[data-external-backdrop=true\][^{]*> \.(?:directory|page-area)\s*\{[^}]*background:\s*var\(--wb-(?:rail|workspace)\)/);
});

test('readouts remain solid and the navigation palette stays neutral in both themes', () => {
  assert.match(css, /#page-home #device-inventory,[^{]*\{[^}]*background:\s*var\(--wb-surface\)/);
  assert.match(css, /--wb-surface:\s*var\(--ui-card\)/);
  for (const name of ['rail', 'current']) {
    const colors = [...css.matchAll(new RegExp('--wb-' + name + ':\\s*#([a-f0-9]{6});', 'gi'))];
    assert.equal(colors.length, 2);
    for (const [,hex] of colors) assert.equal(hex, hex.slice(0, 2).repeat(3));
  }
});
