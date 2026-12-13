/* Browser tests for opening Word (.docx) and Excel (.xlsx) files.
   Needs Playwright with Chromium: run `node Awfice/tests/import.test.js`.
   Fixtures are built by tests/fixtures/make_fixtures.py. */
'use strict';
const { chromium } = require('playwright');
const fs = require('fs');
const path = require('path');
const INDEX = 'file://' + path.resolve(__dirname, '..', 'index.html');
const FIX = path.join(__dirname, 'fixtures');
const results = [];
const check = (name, cond, extra) => results.push((cond ? 'PASS ' : 'FAIL ') + name + (cond ? '' : '  -> ' + JSON.stringify(extra).slice(0, 400)));

(async () => {
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 1360, height: 900 } });
  const errors = [];
  page.on('pageerror', (e) => errors.push('pageerror: ' + e.message));
  page.on('console', (m) => { if (m.type() === 'error') errors.push('console: ' + m.text()); });
  await page.goto(INDEX);
  await page.waitForTimeout(300);

  /* Opens bytes as a file through Awfice's import path; returns the stored doc and the toast text. */
  async function open(name, bytes) {
    return page.evaluate(async ([name, b64]) => {
      document.querySelectorAll('.aw-toast').forEach((t) => t.remove());
      const data = Uint8Array.from(atob(b64), (c) => c.charCodeAt(0));
      const meta = await Awfice.importFile(new File([data], name));
      const toast = [...document.querySelectorAll('.aw-toast')].map((t) => t.textContent).join(' | ');
      return { meta, toast, content: meta ? await Awfice.store.load(meta.id) : null };
    }, [name, Buffer.from(bytes).toString('base64')]);
  }
  const fixture = (f) => fs.readFileSync(path.join(FIX, f));
  const cellText = (ref) => page.evaluate((ref) => {
    const m = /^([A-Z]+)(\d+)$/.exec(ref);
    const view = document.querySelector('.aw-view:not([hidden])');
    const tr = view.querySelectorAll('.xl-grid tbody tr')[+m[2] - 1];
    return tr.querySelectorAll('td')[m[1].charCodeAt(0) - 65].innerText.trim();
  }, ref);

  /* ---------------- Word ---------------- */
  let r = await open('sample.docx', fixture('sample.docx'));
  let html = r.content && r.content.html;
  check('docx opens in Awford', r.meta && r.meta.type === 'awford' && /Opened sample\.docx in Awford/.test(r.toast), r.toast);
  check('docx title and headings', /<h1>Quarterly report<\/h1>/.test(html) && /<h2>Summary<\/h2>/.test(html) && /<h3>Next steps<\/h3>/.test(html));
  check('docx run formatting', /<b>twelve percent<\/b>/.test(html) && /<i>third quarter<\/i>/.test(html) && /<u>the north region<\/u>/.test(html)
    && /color:#c00000/.test(html) && /background-color:#ffff00/.test(html) && /<sup>2<\/sup>/.test(html), html.slice(0, 600));
  check('docx nested bullets and numbering', /<ul><li>First bullet<\/li><li>Second bullet<ul><li>Nested bullet<\/li><\/ul><\/li><\/ul><ol><li>Step one<\/li><li>Step two<\/li><\/ol>/.test(html));
  check('docx quote style', /<blockquote>Numbers beat adjectives\.<\/blockquote>/.test(html));
  check('docx table with merged cell and shading', /<table class="wd-table">/.test(html) && /colspan="2"/.test(html) && /background-color:#D9E2F3/i.test(html));
  check('docx hyperlink', /<a href="https:\/\/example\.com\/report">project site<\/a>/.test(html));
  check('docx picture embedded and sized', /<img src="data:image\/png;base64,/.test(html) && /width:28%/.test(html));
  check('docx page break', /<hr class="wd-pagebreak">/.test(html));
  check('docx page setup and font', r.content.page.size === 'a4' && r.content.page.margins === 'narrow' && /Cambria/.test(r.content.font), [r.content.page, r.content.font]);
  await page.waitForTimeout(300);
  const pageText = await page.locator('.aw-view:not([hidden]) .wd-page').innerText();
  check('docx shows in the editor', pageText.includes('Quarterly report') && pageText.includes('Total (merged)'));
  check('page break survives loading into the editor', (await page.locator('.aw-view:not([hidden]) .wd-page hr.wd-pagebreak').count()) === 1);

  r = await open('libre.docx', fixture('libre.docx'));
  html = r.content.html;
  check('LibreOffice-written docx', /<h1>Quarterly report<\/h1>/.test(html) && /<ul><li>First bullet<\/li><li>Second bullet<ul><li>Nested bullet/.test(html) && /<td colspan="2"[^>]*>Total \(merged\)<\/td>/.test(html), html.slice(0, 300));

  r = await open('footnotes.docx', fixture('footnotes.docx'));
  html = r.content.html;
  check('numbered heading stays a heading', /^<h2>Field notes<\/h2>/.test(html), html.slice(0, 120));
  check('footnotes become numbered notes', /degrees<sup>1<\/sup>/.test(html) && /<b>zero<\/b><sup>2<\/sup>/.test(html) && /<li><span> ?At sea level\.<\/span><\/li><li><span> ?Also at sea level\.<\/span><\/li>/.test(html), html);
  check('multi-level list', /<ul><li>Outer item<ul><li>Inner item<\/li><\/ul><\/li><li>Second outer item<\/li><\/ul>/.test(html));

  /* ---------------- Excel ---------------- */
  r = await open('budget.xlsx', fixture('budget.xlsx'));
  check('xlsx opens in Awfxel with notes', r.meta && r.meta.type === 'awfxel' && /2 formulas use features/.test(r.toast) && /Merged cells/.test(r.toast), r.toast);
  check('xlsx keeps both sheets', r.content.sheets.map((s) => s.name).join(',') === 'Budget,Data Sheet');
  await page.waitForTimeout(300);
  const want = { A1: 'Team budget', D4: '$3,600.00', D8: '$6,300.00', D9: '550', D10: 'Yes', D11: '57.1%', D12: '1200', D13: '16', D14: '1000', D15: '42', D16: '#DIV/0!', D17: 'Mar 14, 2026', D18: '2:30 PM', D19: '00123', D20: '€1,234.50', D21: 'TRUE', B4: '$1,200.00' };
  const got = {};
  for (const ref of Object.keys(want)) got[ref] = await cellText(ref);
  const wrong = Object.keys(want).filter((k) => got[k] !== want[k]);
  check('xlsx values, formats and formulas display correctly', !wrong.length, wrong.map((k) => `${k}: ${got[k]} ≠ ${want[k]}`));
  const budget = r.content.sheets[0].cells;
  check('xlsx keeps live formulas', budget.D8.v === '=SUM(D4:D6)' && budget.D15.v === "='Data Sheet'!B2*2" && budget.D19.v === "'00123", [budget.D8, budget.D15, budget.D19]);
  check('xlsx styles: bold, white text on theme fill, bottom border', budget.A3.s.b && budget.A3.s.color === '#ffffff' && /^#[0-9a-f]{6}$/.test(budget.A3.s.bg) && budget.A3.s.border === 'bottom' && budget.A3.s.align === 'center', budget.A3);

  r = await open('edge.xlsx', fixture('edge.xlsx'));
  const edge = r.content.sheets[0].cells;
  check('shared formulas are expanded', edge.B3.v === '=A3*10' && edge.B4.v === '=A4*10', [edge.B3, edge.B4]);
  check('_xlfn prefixes are removed', edge.C2.v === '=XLOOKUP(3,A2:A4,B2:B4)', edge.C2);
  check('rich text and formula-looking strings', edge.B1.v === 'Rich text' && edge.C1.v === "'=not a formula", [edge.B1, edge.C1]);
  check('1904 dates are shifted', edge.B5.v === '46462' && edge.B5.s.fmt === 'date', edge.B5);
  check('theme tints and indexed colours', edge.A6.s.bg === '#dae3f3' && edge.A6.s.color === '#2f5597' && edge.A1.s.color === '#ff0000', [edge.A6, edge.A1]);
  check('unknown syntax keeps the cached value', edge.C6.v === '99', edge.C6);
  check('fallback note counts unsupported formulas', /2 formulas use features/.test(r.toast), r.toast);
  check('cells without an r attribute', edge.A7.v === 'No r attribute' && edge.B7.v === '7', [edge.A7, edge.B7]);
  check('sheet name with ampersand', r.content.sheets[0].name === 'Edge & cases');
  check('named ranges become references', edge.A8.v === "='Edge & cases'!$A$4*5" && edge.B8.v === '2', [edge.A8, edge.B8]);
  check('drawing note', /Charts and pictures weren’t imported/.test(r.toast), r.toast);
  await page.waitForTimeout(300);
  check('edge workbook computes', (await cellText('B4')) === '30' && (await cellText('C2')) === '30' && (await cellText('C4')) === '#N/A' && (await cellText('B6')) === '12.34%' && (await cellText('A8')) === '15',
    [await cellText('B4'), await cellText('C2'), await cellText('C4'), await cellText('B6'), await cellText('A8')]);

  /* ---------------- Older formats and bad files ---------------- */
  const cfb = Buffer.concat([Buffer.from([0xd0, 0xcf, 0x11, 0xe0, 0xa1, 0xb1, 0x1a, 0xe1]), Buffer.alloc(504)]);
  r = await open('old.doc', cfb);
  check('old .doc explains how to convert', !r.meta && /older \.doc file/.test(r.toast), r.toast);
  r = await open('old.xls', cfb);
  check('old .xls explains how to convert', !r.meta && /older \.xls file/.test(r.toast), r.toast);
  r = await open('broken.docx', Buffer.concat([Buffer.from('PK\u0003\u0004'), Buffer.alloc(200, 7)]));
  check('damaged .docx gives a clear error', !r.meta && /couldn’t be read/.test(r.toast), r.toast);
  r = await open('deck.pptx', Buffer.from('PK'));
  check('.pptx says it is not supported yet', !r.meta && /PowerPoint files yet/.test(r.toast), r.toast);
  r = await open('awford-export.doc', Buffer.from('﻿<html xmlns:w="urn:schemas-microsoft-com:office:word"><head><title>x</title></head><body><h2>From a .doc</h2><p>Hello</p></body></html>'));
  check('HTML-based .doc opens in Awford', r.meta && r.meta.type === 'awford' && /<h2>From a \.doc<\/h2>/.test(r.content.html), r.toast);
  r = await open('table.xls', Buffer.from('<html><body><table><tr><td>Name</td><td>Score</td></tr><tr><td>Ada</td><td>91</td></tr></table></body></html>'));
  check('HTML-table .xls opens in Awfxel', r.meta && r.meta.type === 'awfxel' && r.content.sheets[0].cells.B2.v === '91', r.toast);

  /* ---------------- The real file picker ---------------- */
  await page.evaluate(() => { location.hash = 'home'; });
  await page.waitForTimeout(200);
  const [chooser] = await Promise.all([page.waitForEvent('filechooser'), page.locator('.hm-top-actions .aw-btn').click()]);
  check('file picker offers Word and Excel types', /\.docx/.test(await page.evaluate(() => Awfice.IMPORT_ACCEPT.all)) && /\.xlsx/.test(await page.evaluate(() => Awfice.IMPORT_ACCEPT.all)));
  await chooser.setFiles(path.join(FIX, 'sample.docx'));
  await page.waitForTimeout(800);
  check('picking a .docx opens Awford', (await page.evaluate(() => Awfice.currentView)) === 'awford');

  console.log(results.join('\n'));
  console.log(errors.length ? 'ERRORS:\n' + errors.join('\n') : 'no console errors');
  await browser.close();
  const failed = results.filter((x) => x.startsWith('FAIL')).length;
  console.log(`\n${results.length - failed} passed, ${failed} failed`);
  process.exit(failed || errors.length ? 1 : 0);
})();
