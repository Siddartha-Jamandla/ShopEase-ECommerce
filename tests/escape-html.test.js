const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const test = require('node:test');

// Extract only the escapeHtml helper from js/main.js so the test does
// not need a browser DOM. The helper guards every catalog card that
// renders API/admin text through innerHTML (stored-XSS guard).
const mainSource = fs.readFileSync(path.join(__dirname, '..', 'js', 'main.js'), 'utf8');
const start = mainSource.indexOf('function escapeHtml(');
assert.notEqual(start, -1, 'main.js should define escapeHtml');
const end = mainSource.indexOf('\n}', start) + 2;
assert.ok(end > start, 'escapeHtml should be a complete function');
const escapeHtml = vm.runInNewContext(
  `${mainSource.slice(start, end)}\nescapeHtml;`,
  {},
);

test('escapeHtml neutralises markup in catalog text', () => {
  assert.equal(
    escapeHtml('<script>alert(1)</script>'),
    '&lt;script&gt;alert(1)&lt;/script&gt;',
  );
  assert.equal(escapeHtml('Fish & Chips'), 'Fish &amp; Chips');
});

test('escapeHtml escapes quotes for attribute contexts', () => {
  assert.equal(escapeHtml('a "quoted" name'), 'a &quot;quoted&quot; name');
  assert.equal(escapeHtml("it's"), 'it&#39;s');
});

test('escapeHtml handles empty and non-string values', () => {
  assert.equal(escapeHtml(null), '');
  assert.equal(escapeHtml(undefined), '');
  assert.equal(escapeHtml(42), '42');
  assert.equal(escapeHtml('plain name'), 'plain name');
});
