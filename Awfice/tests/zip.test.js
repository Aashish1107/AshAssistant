/* Unit tests for the ZIP reader and DEFLATE decoder. Run: node Awfice/tests/zip.test.js */
'use strict';
const assert = require('assert');
const zlib = require('zlib');
const fs = require('fs');
const path = require('path');
const Z = require(path.join(__dirname, '..', 'js', 'zip.js'));

let passed = 0, failed = 0;
function test(name, fn) {
  try { fn(); passed++; } catch (e) { failed++; console.error('✗ ' + name + '\n   ' + e.message); }
}
const same = (a, b) => Buffer.compare(Buffer.from(a), Buffer.from(b)) === 0;

// Deterministic pseudo-random bytes.
function noise(n, seed) {
  const out = Buffer.alloc(n);
  let x = seed || 1;
  for (let i = 0; i < n; i++) { x = (x * 1103515245 + 12345) & 0x7fffffff; out[i] = x >> 16; }
  return out;
}
const prose = Buffer.from('Awfice reads .docx and .xlsx files. '.repeat(2000) + 'The quick brown fox jumps over the lazy dog. '.repeat(500));
const samples = {
  empty: Buffer.alloc(0),
  oneByte: Buffer.from('A'),
  prose,
  noise: noise(70000, 7),
  mixed: Buffer.concat([noise(5000, 3), prose, noise(300, 9), Buffer.alloc(40000, 0x20)]),
  longRuns: Buffer.alloc(300000, 0x61),
};

for (const [name, data] of Object.entries(samples)) {
  for (const level of [0, 1, 6, 9]) {
    test(`inflate ${name} at level ${level}`, () => {
      const packed = zlib.deflateRawSync(data, { level });
      assert.ok(same(Z.inflate(packed, data.length), data), 'output differs');
      assert.ok(same(Z.inflate(packed), data), 'output differs without a size hint');
    });
  }
}
test('fixed Huffman blocks (Z_FIXED strategy)', () => {
  const packed = zlib.deflateRawSync(prose, { strategy: zlib.constants.Z_FIXED });
  assert.ok(same(Z.inflate(packed), prose));
});
test('truncated data throws', () => {
  const packed = zlib.deflateRawSync(prose);
  assert.throws(() => Z.inflate(packed.subarray(0, 50)), /ended early|damaged/);
});
test('compound-file signature is detected', () => {
  const cfb = Buffer.from([0xd0, 0xcf, 0x11, 0xe0, 0xa1, 0xb1, 0x1a, 0xe1, 0, 0, 0, 0]);
  assert.ok(Z.isCompoundFile(cfb));
  assert.throws(() => Z.read(cfb), (e) => e.code === 'cfb');
});
test('non-zip input is rejected', () => {
  assert.throws(() => Z.read(Buffer.from('hello, this is plain text and not a zip file')), (e) => e.code === 'notzip');
});

const fixtures = path.join(__dirname, 'fixtures');
for (const f of fs.existsSync(fixtures) ? fs.readdirSync(fixtures).filter((n) => /\.(docx|xlsx|zip)$/.test(n)) : []) {
  test(`reads fixture ${f}`, () => {
    const zip = Z.read(fs.readFileSync(path.join(fixtures, f)));
    assert.ok(zip.has('[Content_Types].xml'), 'missing [Content_Types].xml');
    assert.ok(zip.text('[Content_Types].xml').includes('<Types'));
    for (const n of zip.names()) if (!n.endsWith('/')) assert.ok(zip.bytes(n));
  });
}

console.log(`\n${passed} passed, ${failed} failed`);
process.exit(failed ? 1 : 0);
