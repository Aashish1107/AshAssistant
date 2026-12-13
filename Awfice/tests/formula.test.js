/* Unit tests for the Awfxel formula engine. Run: node Awfice/tests/formula.test.js */
'use strict';
const assert = require('assert');
const path = require('path');
const F = require(path.join(__dirname, '..', 'js', 'formula.js'));

let passed = 0, failed = 0;
function test(name, fn) {
  try { fn(); passed++; }
  catch (e) { failed++; console.error('✗ ' + name + '\n   ' + e.message); }
}

function book(cells, extraSheets) {
  const sheets = [{ name: 'Sheet1', cells: {} }];
  for (const [k, v] of Object.entries(cells)) sheets[0].cells[k] = { v };
  for (const [name, cs] of Object.entries(extraSheets || {})) {
    const s = { name, cells: {} };
    for (const [k, v] of Object.entries(cs)) s.cells[k] = { v };
    sheets.push(s);
  }
  return { sheets };
}
function val(cells, ref, extra) {
  const ev = F.createEvaluator(book(cells, extra));
  const p = F.parseCellName(ref);
  const v = ev.value(0, p.c, p.r);
  return F.isErr(v) ? v.code : v;
}
const near = (a, b) => assert.ok(Math.abs(a - b) < 1e-9, `${a} ≉ ${b}`);

// ---- Literals & arithmetic
test('number literal', () => assert.strictEqual(val({ A1: '42' }, 'A1'), 42));
test('text literal', () => assert.strictEqual(val({ A1: 'hello' }, 'A1'), 'hello'));
test('apostrophe forces text', () => assert.strictEqual(val({ A1: "'42" }, 'A1'), '42'));
test('thousands & currency & percent', () => {
  assert.strictEqual(val({ A1: '1,234.5' }, 'A1'), 1234.5);
  assert.strictEqual(val({ A1: '$12.50' }, 'A1'), 12.5);
  assert.strictEqual(val({ A1: '45%' }, 'A1'), 0.45);
});
test('precedence', () => assert.strictEqual(val({ A1: '=1+2*3^2' }, 'A1'), 19));
test('unary minus binds tighter than ^', () => assert.strictEqual(val({ A1: '=-2^2' }, 'A1'), 4));
test('left-assoc power', () => assert.strictEqual(val({ A1: '=2^3^2' }, 'A1'), 64));
test('percent postfix', () => near(val({ A1: '=50%*10' }, 'A1'), 5));
test('concat', () => assert.strictEqual(val({ A1: '="a"&1&TRUE' }, 'A1'), 'a1TRUE'));
test('comparison', () => {
  assert.strictEqual(val({ A1: '=2>1' }, 'A1'), true);
  assert.strictEqual(val({ A1: '="abc"="ABC"' }, 'A1'), true);
  assert.strictEqual(val({ A1: '=1<"a"' }, 'A1'), true);
});
test('division by zero', () => assert.strictEqual(val({ A1: '=1/0' }, 'A1'), '#DIV/0!'));
test('text in arithmetic', () => assert.strictEqual(val({ A1: 'x', B1: '=A1+1' }, 'B1'), '#VALUE!'));
test('numeric text in arithmetic', () => assert.strictEqual(val({ A1: '="3"+1' }, 'A1'), 4));
test('empty cell is zero', () => assert.strictEqual(val({ B1: '=A1+1' }, 'B1'), 1));
test('unknown function', () => assert.strictEqual(val({ A1: '=NOPE(1)' }, 'A1'), '#NAME?'));
test('syntax error', () => assert.strictEqual(val({ A1: '=1+' }, 'A1'), '#ERROR!'));
test('lower-case refs & functions', () => assert.strictEqual(val({ A1: '2', B1: '=sum(a1, 3)' }, 'B1'), 5));

// ---- References
test('refs and ranges', () => assert.strictEqual(val({ A1: '1', A2: '2', A3: '3', B1: '=SUM(A1:A3)*2' }, 'B1'), 12));
test('reverse range', () => assert.strictEqual(val({ A1: '1', A2: '2', B1: '=SUM(A2:A1)' }, 'B1'), 3));
test('absolute refs', () => assert.strictEqual(val({ A1: '5', B1: '=$A$1*2' }, 'B1'), 10));
test('chained formulas', () => assert.strictEqual(val({ A1: '=B1+1', B1: '=C1*2', C1: '4' }, 'A1'), 9));
test('circular reference', () => {
  assert.strictEqual(val({ A1: '=B1', B1: '=A1' }, 'A1'), '#CIRC!');
  assert.strictEqual(val({ A1: '=A1+1' }, 'A1'), '#CIRC!');
});
test('cross-sheet refs', () => {
  assert.strictEqual(val({ A1: '=Data!B2*2' }, 'A1', { Data: { B2: '21' } }), 42);
  assert.strictEqual(val({ A1: "=SUM('My Data'!A1:A2)" }, 'A1', { 'My Data': { A1: '1', A2: '2' } }), 3);
  assert.strictEqual(val({ A1: '=Missing!A1' }, 'A1'), '#REF!');
});
test('functions like LOG10 are not refs', () => assert.strictEqual(val({ A1: '=LOG10(1000)' }, 'A1'), 3));

// ---- Functions
test('SUM ignores text in ranges and refs', () => {
  assert.strictEqual(val({ A1: '1', A2: 'x', A3: '2', B1: '=SUM(A1:A3)' }, 'B1'), 3);
  assert.strictEqual(val({ A1: 'x', B1: '=SUM(A1, 2)' }, 'B1'), 2);
});
test('AVERAGE / MIN / MAX / COUNT / COUNTA', () => {
  const c = { A1: '2', A2: '4', A3: 'x', A4: '' };
  assert.strictEqual(val({ ...c, B1: '=AVERAGE(A1:A4)' }, 'B1'), 3);
  assert.strictEqual(val({ ...c, B1: '=MIN(A1:A4)' }, 'B1'), 2);
  assert.strictEqual(val({ ...c, B1: '=MAX(A1:A4)' }, 'B1'), 4);
  assert.strictEqual(val({ ...c, B1: '=COUNT(A1:A4)' }, 'B1'), 2);
  assert.strictEqual(val({ ...c, B1: '=COUNTA(A1:A4)' }, 'B1'), 3);
  assert.strictEqual(val({ B1: '=AVERAGE(A1:A2)' }, 'B1'), '#DIV/0!');
});
test('ROUND family', () => {
  assert.strictEqual(val({ A1: '=ROUND(2.345, 2)' }, 'A1'), 2.35);
  assert.strictEqual(val({ A1: '=ROUND(-2.5, 0)' }, 'A1'), -3);
  assert.strictEqual(val({ A1: '=ROUNDUP(2.341, 2)' }, 'A1'), 2.35);
  assert.strictEqual(val({ A1: '=ROUNDDOWN(2.349, 2)' }, 'A1'), 2.34);
  assert.strictEqual(val({ A1: '=ROUND(1234, -2)' }, 'A1'), 1200);
});
test('MOD sign follows divisor', () => assert.strictEqual(val({ A1: '=MOD(-3, 2)' }, 'A1'), 1));
test('IF is lazy', () => {
  assert.strictEqual(val({ A1: '=IF(TRUE, 1, 1/0)' }, 'A1'), 1);
  assert.strictEqual(val({ A1: '=IF(1>2, "yes")' }, 'A1'), false);
});
test('IFERROR', () => assert.strictEqual(val({ A1: '=IFERROR(1/0, "oops")' }, 'A1'), 'oops'));
test('AND / OR / NOT', () => {
  assert.strictEqual(val({ A1: '=AND(TRUE, 1>0)' }, 'A1'), true);
  assert.strictEqual(val({ A1: '=OR(FALSE, 0)' }, 'A1'), false);
  assert.strictEqual(val({ A1: '=NOT(0)' }, 'A1'), true);
});
test('text functions', () => {
  assert.strictEqual(val({ A1: '=UPPER("awfice")' }, 'A1'), 'AWFICE');
  assert.strictEqual(val({ A1: '=PROPER("hello wORLD")' }, 'A1'), 'Hello World');
  assert.strictEqual(val({ A1: '=LEFT("Awfxel", 3)&RIGHT("Awfxel", 3)' }, 'A1'), 'Awfxel');
  assert.strictEqual(val({ A1: '=MID("spreadsheet", 7, 5)' }, 'A1'), 'sheet');
  assert.strictEqual(val({ A1: '=TRIM("  a   b ")' }, 'A1'), 'a b');
  assert.strictEqual(val({ A1: '=SUBSTITUTE("a-b-c", "-", "+")' }, 'A1'), 'a+b+c');
  assert.strictEqual(val({ A1: '=LEN("four")' }, 'A1'), 4);
  assert.strictEqual(val({ A1: '=TEXTJOIN(", ", TRUE, "a", "", "b")' }, 'A1'), 'a, b');
  assert.strictEqual(val({ A1: '=TEXT(1234.5, "$#,##0.00")' }, 'A1'), '$1,234.50');
  assert.strictEqual(val({ A1: '=TEXT(0.256, "0.0%")' }, 'A1'), '25.6%');
  assert.strictEqual(val({ A1: '="He said ""hi"""' }, 'A1'), 'He said "hi"');
});
test('conditional aggregates', () => {
  const c = { A1: 'apple', A2: 'pear', A3: 'apple', B1: '3', B2: '5', B3: '7' };
  assert.strictEqual(val({ ...c, C1: '=SUMIF(A1:A3, "apple", B1:B3)' }, 'C1'), 10);
  assert.strictEqual(val({ ...c, C1: '=COUNTIF(B1:B3, ">4")' }, 'C1'), 2);
  assert.strictEqual(val({ ...c, C1: '=COUNTIF(A1:A3, "ap*")' }, 'C1'), 2);
  assert.strictEqual(val({ ...c, C1: '=AVERAGEIF(A1:A3, "<>pear", B1:B3)' }, 'C1'), 5);
  assert.strictEqual(val({ ...c, C1: '=SUMIFS(B1:B3, A1:A3, "apple", B1:B3, ">3")' }, 'C1'), 7);
  assert.strictEqual(val({ ...c, C1: '=COUNTIFS(A1:A3, "apple", B1:B3, "<5")' }, 'C1'), 1);
});
test('lookups', () => {
  const c = { A1: 'a', A2: 'b', A3: 'c', B1: '10', B2: '20', B3: '30' };
  assert.strictEqual(val({ ...c, C1: '=VLOOKUP("b", A1:B3, 2, FALSE)' }, 'C1'), 20);
  assert.strictEqual(val({ ...c, C1: '=VLOOKUP("z", A1:B3, 2, FALSE)' }, 'C1'), '#N/A');
  assert.strictEqual(val({ ...c, C1: '=XLOOKUP("c", A1:A3, B1:B3)' }, 'C1'), 30);
  assert.strictEqual(val({ ...c, C1: '=XLOOKUP("q", A1:A3, B1:B3, "none")' }, 'C1'), 'none');
  assert.strictEqual(val({ ...c, C1: '=INDEX(A1:B3, 3, 2)' }, 'C1'), 30);
  assert.strictEqual(val({ ...c, C1: '=MATCH("b", A1:A3, 0)' }, 'C1'), 2);
  assert.strictEqual(val({ ...c, C1: '=MATCH(25, B1:B3)' }, 'C1'), 2);
  assert.strictEqual(val({ ...c, C1: '=VLOOKUP(25, B1:B3, 1)' }, 'C1'), 20);
});
test('dates', () => {
  assert.strictEqual(val({ A1: '=DATE(2026, 11, 28)' }, 'A1'), 46354);
  assert.strictEqual(val({ A1: '=YEAR(DATE(2026,11,28))&"-"&MONTH(DATE(2026,11,28))&"-"&DAY(DATE(2026,11,28))' }, 'A1'), '2026-11-28');
  assert.strictEqual(val({ A1: '=WEEKDAY(DATE(2026,11,28))' }, 'A1'), 7); // Saturday
  assert.strictEqual(F.formatValue(46354, { fmt: 'date' }), 'Nov 28, 2026');
});
test('typed dates become serials', () => {
  assert.strictEqual(val({ A1: '2026-11-28' }, 'A1'), 46354);
  assert.strictEqual(val({ A1: '11/28/2026', B1: '=A1+2' }, 'B1'), 46356);
  assert.strictEqual(val({ A1: '2026-02-30' }, 'A1'), '2026-02-30');
  assert.strictEqual(F.literalHint('2026-11-28'), 'date');
});
test('finance', () => {
  near(val({ A1: '=PMT(0.05/12, 360, 300000)' }, 'A1'), -1610.4648690364);
});
test('statistics', () => {
  assert.strictEqual(val({ A1: '1', A2: '3', A3: '2', A4: '10', B1: '=MEDIAN(A1:A4)' }, 'B1'), 2.5);
  assert.strictEqual(val({ A1: '1', A2: '3', A3: '2', B1: '=LARGE(A1:A3, 2)' }, 'B1'), 2);
  assert.strictEqual(val({ A1: '1', A2: '3', A3: '2', B1: '=RANK(3, A1:A3)' }, 'B1'), 1);
  assert.strictEqual(val({ A1: '2', A2: '3', B1: '4', B2: '5', C1: '=SUMPRODUCT(A1:A2, B1:B2)' }, 'C1'), 23);
});
test('ROW / COLUMN', () => {
  assert.strictEqual(val({ C5: '=ROW()*10+COLUMN()' }, 'C5'), 53);
  assert.strictEqual(val({ A1: '=ROW(B7)' }, 'A1'), 7);
});

// ---- Rewriting
test('shiftFormula moves relative refs only', () => {
  assert.strictEqual(F.shiftFormula('=A1+$B$1+C$2+$D3', 2, 1), '=B3+$B$1+D$2+$D5');
  assert.strictEqual(F.shiftFormula('=SUM(A1:B2)*"A1"', 1, 0), '=SUM(A2:B3)*"A1"');
  assert.strictEqual(F.shiftFormula('=A1', -1, 0), '=#REF!');
  assert.strictEqual(F.shiftFormula("='My Data'!A1", 0, 2), "='My Data'!C1");
});
test('adjustFormula on row insert/delete', () => {
  const ins = { axis: 'row', index: 2, count: 1, kind: 'insert' };
  assert.strictEqual(F.adjustFormula('=A1+A3+$A$5', ins, 'Sheet1', 'Sheet1'), '=A1+A4+$A$6');
  assert.strictEqual(F.adjustFormula('=SUM(A1:A5)', ins, 'Sheet1', 'Sheet1'), '=SUM(A1:A6)');
  const del = { axis: 'row', index: 2, count: 1, kind: 'delete' };
  assert.strictEqual(F.adjustFormula('=A3+A4', del, 'Sheet1', 'Sheet1'), '=#REF!+A3');
  assert.strictEqual(F.adjustFormula('=SUM(A1:A5)', del, 'Sheet1', 'Sheet1'), '=SUM(A1:A4)');
  assert.strictEqual(F.adjustFormula('=SUM(A3:A3)', del, 'Sheet1', 'Sheet1'), '=SUM(#REF!)');
  assert.strictEqual(F.adjustFormula('=Other!A5', ins, 'Sheet1', 'Sheet1'), '=Other!A5');
  assert.strictEqual(F.adjustFormula('=Sheet1!A5', ins, 'Other', 'Sheet1'), '=Sheet1!A6');
});
test('adjustFormula on column delete', () => {
  const del = { axis: 'col', index: 1, count: 2, kind: 'delete' };
  assert.strictEqual(F.adjustFormula('=SUM(A1:E1)+D2', del, 'S', 'S'), '=SUM(A1:C1)+B2');
});
test('renameSheetInFormula', () => {
  assert.strictEqual(F.renameSheetInFormula('=Data!A1+data!B2+A1', 'Data', 'Q4 Numbers'), "='Q4 Numbers'!A1+'Q4 Numbers'!B2+A1");
});
test('formatValue', () => {
  assert.strictEqual(F.formatValue(1234.5, { fmt: 'currency' }), '$1,234.50');
  assert.strictEqual(F.formatValue(-3, { fmt: 'currency' }), '-$3.00');
  assert.strictEqual(F.formatValue(0.256, { fmt: 'percent', dec: 1 }), '25.6%');
  assert.strictEqual(F.formatValue(1 / 3, {}), '0.3333333333');
  assert.strictEqual(F.formatValue(0.1 + 0.2, {}), '0.3');
  assert.strictEqual(F.formatValue(1234567, { fmt: 'number', dec: 0 }), '1,234,567');
});
test('unsupported formulas are detected', () => {
  assert.strictEqual(F.unsupported('SUM(A1:A3)*2'), null);
  assert.strictEqual(F.unsupported('IF(TRUE(),1,FALSE())'), null);
  assert.strictEqual(F.unsupported('CONVERT(1,"km","m")'), 'CONVERT');
  assert.strictEqual(F.unsupported('SUM(C:C)'), 'syntax');
  assert.strictEqual(F.unsupported('TaxRate*2'), 'TAXRATE');
  assert.strictEqual(F.unsupported('Table1[Total]'), 'syntax');
});
test('replaceNames swaps defined names', () => {
  const names = { TAXRATE: 'Summary!$B$1', LIMIT: '500' };
  assert.strictEqual(F.replaceNames('F2*TaxRate+limit', (n) => names[n] || null), 'F2*Summary!$B$1+500');
  assert.strictEqual(F.replaceNames('SUM(A1:A3)+"TaxRate"', (n) => names[n] || null), 'SUM(A1:A3)+"TaxRate"');
  assert.strictEqual(F.replaceNames('Other*2', (n) => names[n] || null), 'Other*2');
});
test('time and currency symbols', () => {
  assert.strictEqual(F.formatValue(0.6041666666666666, { fmt: 'time' }), '2:30 PM');
  assert.strictEqual(F.formatValue(1234.5, { fmt: 'currency', sym: '€' }), '€1,234.50');
  assert.strictEqual(F.formatValue(-5, { fmt: 'currency', sym: 'CHF', dec: 0 }), '-5 CHF');
});
test('column names', () => {
  assert.strictEqual(F.indexToCol(0), 'A');
  assert.strictEqual(F.indexToCol(25), 'Z');
  assert.strictEqual(F.indexToCol(26), 'AA');
  assert.strictEqual(F.colToIndex('AB'), 27);
});

console.log(`\n${passed} passed, ${failed} failed`);
process.exit(failed ? 1 : 0);
