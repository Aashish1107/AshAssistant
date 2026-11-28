/* End-to-end checks for Awfice in a real browser.
   Needs Playwright with Chromium: run `node Awfice/tests/e2e.test.js`. */
const { chromium } = require('playwright');
const path = require('path');
const INDEX = 'file://' + path.resolve(__dirname, '..', 'index.html');
const results = [];
const check = (name, cond, extra) => results.push((cond ? 'PASS ' : 'FAIL ') + name + (cond ? '' : '  -> ' + JSON.stringify(extra)));
const mod = process.platform === 'darwin' ? 'Meta' : 'Control';

(async () => {
  const browser = await chromium.launch();
  const ctx = await browser.newContext({ viewport: { width: 1360, height: 860 } });
  await ctx.grantPermissions(['clipboard-read', 'clipboard-write']);
  const page = await ctx.newPage();
  const errors = [];
  page.on('pageerror', (e) => errors.push('pageerror: ' + e.message + ' @ ' + (e.stack || '').split('\n')[1]));
  page.on('console', (m) => { if (m.type() === 'error') errors.push('console: ' + m.text()); });
  await page.goto(INDEX);
  await page.waitForTimeout(400);

  /* ---------------- Awfxel ---------------- */
  await page.evaluate(() => Awfice.newDoc('awfxel', 'blank'));
  await page.waitForTimeout(400);
  const cell = (ref) => {
    const m = /^([A-Z]+)(\d+)$/.exec(ref);
    const c = m[1].charCodeAt(0) - 65, r = +m[2] - 1;
    return page.locator('.xl-grid tbody tr').nth(r).locator('td').nth(c);
  };
  const text = async (ref) => (await cell(ref).innerText()).trim();
  await cell('A1').click();
  for (const v of ['10', '20', '30']) { await page.keyboard.type(v); await page.keyboard.press('Enter'); }
  await page.keyboard.type('=sum(a1:a3');
  await page.keyboard.press('Enter');
  check('SUM with auto-closed paren', (await text('A4')) === '60', await text('A4'));
  await cell('A4').click();
  check('formula normalised to upper case', (await page.inputValue('#xl-formula')) === '=SUM(A1:A3)', await page.inputValue('#xl-formula'));

  // Point mode: =A1+A2 by clicking
  await cell('D1').click();
  await page.keyboard.type('=');
  await cell('A1').click();
  await page.keyboard.type('+');
  await cell('A2').click();
  await page.keyboard.press('Enter');
  check('point-mode formula', (await text('D1')) === '30', await text('D1'));

  // Copy B1 formula down with relative refs
  await cell('B1').click();
  await page.keyboard.type('=A1*2');
  await page.keyboard.press('Enter');
  await cell('B1').click();
  await page.keyboard.press(mod + '+c');
  await cell('B2').click();
  await cell('B3').click({ modifiers: ['Shift'] });
  await page.keyboard.press(mod + '+v');
  await page.waitForTimeout(100);
  check('paste shifts relative refs', (await text('B2')) === '40' && (await text('B3')) === '60', [await text('B2'), await text('B3')]);

  // Series fill with the fill handle
  await cell('C1').click(); await page.keyboard.type('5'); await page.keyboard.press('Enter');
  await page.keyboard.type('10'); await page.keyboard.press('Enter');
  await cell('C1').click(); await cell('C2').click({ modifiers: ['Shift'] });
  const hb = await page.locator('.xl-fill').boundingBox();
  const tb = await cell('C5').boundingBox();
  await page.mouse.move(hb.x + 4, hb.y + 4);
  await page.mouse.down();
  await page.mouse.move(tb.x + 10, tb.y + 10, { steps: 6 });
  await page.mouse.up();
  check('fill handle continues series', (await text('C5')) === '25', await text('C5'));

  // Month list fill via Ctrl+D
  await cell('E1').click(); await page.keyboard.type('Jan'); await page.keyboard.press('Enter');
  await cell('E1').click(); await cell('E3').click({ modifiers: ['Shift'] });
  await page.keyboard.press(mod + '+d');
  check('fill down continues month names', (await text('E3')) === 'Mar', await text('E3'));

  // Insert a row above row 1: A5 should still sum the same cells
  await cell('A1').click({ button: 'right' });
  await page.locator('.aw-menu-item', { hasText: 'Insert row above' }).first().click();
  await cell('A5').click();
  check('insert row adjusts refs', (await page.inputValue('#xl-formula')) === '=SUM(A2:A4)' && (await text('A5')) === '60', await page.inputValue('#xl-formula'));
  await page.keyboard.press(mod + '+z');
  await page.waitForTimeout(80);
  check('undo restores row', (await text('A4')) === '60', await text('A4'));

  // Errors and circular refs
  await cell('F1').click(); await page.keyboard.type('=1/0'); await page.keyboard.press('Enter');
  await page.keyboard.type('=F2'); await page.keyboard.press('Enter');
  check('#DIV/0! shown', (await text('F1')) === '#DIV/0!', await text('F1'));
  check('#CIRC! shown', (await text('F2')) === '#CIRC!', await text('F2'));

  // Currency auto-format and status bar sum
  await cell('G1').click(); await page.keyboard.type('$1,234.5'); await page.keyboard.press('Enter');
  check('typed currency formats', (await text('G1')) === '$1,234.50', await text('G1'));
  await cell('A1').click(); await cell('A3').click({ modifiers: ['Shift'] });
  const stats = await page.locator('.xl-stats').innerText();
  check('status bar sum', /Sum: 60/.test(stats), stats);

  // Chart
  await page.locator('.aw-view:not([hidden]) .aw-tab', { hasText: 'Insert' }).click();
  await page.locator('.aw-view:not([hidden]) .aw-rb', { hasText: 'Column' }).click();
  check('chart inserted', (await page.locator('.xl-chart').count()) === 1);

  // Second sheet + cross-sheet ref
  await page.locator('.xl-sheetbar .aw-icon-btn').first().click();
  await page.waitForTimeout(100);
  await cell('A1').click(); await page.keyboard.type('=Sheet1!A4*10'); await page.keyboard.press('Enter');
  check('cross-sheet reference', (await text('A1')) === '600', await text('A1'));

  /* ---------------- Awford ---------------- */
  await page.evaluate(() => Awfice.newDoc('awford', 'blank'));
  await page.waitForTimeout(400);
  await page.locator('.wd-page').click();
  await page.keyboard.type('Hello world. This is a world of words.');
  await page.keyboard.press(mod + '+a');
  await page.keyboard.press(mod + '+b');
  let html = await page.locator('.wd-page').innerHTML();
  check('bold applied', /<b>|font-weight/.test(html), html.slice(0, 200));
  await page.keyboard.press('End');
  await page.keyboard.press('Enter');
  await page.locator('.aw-view:not([hidden]) .aw-tab', { hasText: 'Insert' }).click();
  await page.locator('.aw-view:not([hidden]) .aw-rb', { hasText: 'Table' }).click();
  await page.locator('.wd-tcell').nth(12).click(); // 3 x 2
  check('table inserted (3 cols, 2 rows)', (await page.locator('.wd-page table tr').count()) === 2 && (await page.locator('.wd-page table tr').first().locator('td').count()) === 3);
  await page.keyboard.type('A');
  await page.keyboard.press('Tab');
  await page.keyboard.type('B');
  const cells = await page.locator('.wd-page td').allInnerTexts();
  check('tab moves between table cells', cells[0].trim() === 'A' && cells[1].trim() === 'B', cells);
  await page.keyboard.press(mod + '+h');
  await page.fill('#wd-find', 'world');
  check('find counts matches', (await page.locator('.wd-find-count').innerText()) === '1 of 2', await page.locator('.wd-find-count').innerText());
  await page.fill('#wd-replace', 'Awfice');
  await page.locator('.wd-find-btn', { hasText: 'Replace all' }).click();
  const t = await page.locator('.wd-page').innerText();
  check('replace all', t.includes('Hello Awfice') && t.includes('a Awfice of') && !t.includes('world'), t);
  await page.keyboard.press('Escape');
  const words = await page.locator('.aw-view:not([hidden]) .aw-status').innerText();
  check('word count in status', /\d+ words/.test(words), words);

  /* ---------------- AwferPoint ---------------- */
  await page.evaluate(() => Awfice.newDoc('awferpoint', 'blank'));
  await page.waitForTimeout(500);
  const title = page.locator('.pp-frame .pp-role-title');
  await title.dblclick();
  await page.keyboard.type('My big talk');
  await page.keyboard.press('Escape');
  check('title typed', (await title.innerText()).trim() === 'My big talk', await title.innerText());
  await page.keyboard.press(mod + '+m');
  await page.waitForTimeout(200);
  check('new slide added', (await page.locator('.pp-thumb').count()) === 2);
  await page.locator('.aw-view:not([hidden]) .aw-tab', { hasText: 'Insert' }).click();
  await page.locator('.aw-view:not([hidden]) .aw-rb[title="Star"]').click();
  const star = page.locator('.pp-frame .pp-shape');
  check('shape inserted', (await star.count()) === 1);
  const before = await star.boundingBox();
  await page.mouse.move(before.x + before.width / 2, before.y + before.height / 2);
  await page.mouse.down();
  await page.mouse.move(before.x + before.width / 2 + 120, before.y + before.height / 2 + 40, { steps: 8 });
  await page.mouse.up();
  const after = await star.boundingBox();
  check('shape dragged', after.x > before.x + 80, [before.x, after.x]);
  await page.keyboard.type('Hi');
  await page.keyboard.press('Escape');
  check('typing into selected shape', (await star.innerText()).trim() === 'Hi', await star.innerText());
  await page.locator('.pp-present-btn').click();
  await page.waitForTimeout(300);
  check('show opens', (await page.locator('.pp-show').count()) === 1);
  check('show starts at current slide', (await page.locator('.pp-show-count').innerText()) === '2 / 2', await page.locator('.pp-show-count').innerText());
  await page.keyboard.press('ArrowLeft');
  await page.waitForTimeout(100);
  check('show goes back', (await page.locator('.pp-show-count').innerText()) === '1 / 2');
  await page.keyboard.press('Escape');
  await page.waitForTimeout(150);
  check('show closes', (await page.locator('.pp-show').count()) === 0);
  await page.keyboard.press(mod + '+z');
  await page.waitForTimeout(100);

  /* ---------------- persistence ---------------- */
  await page.waitForTimeout(900);
  await page.evaluate(() => { location.hash = 'home'; });
  await page.reload();
  await page.waitForTimeout(400);
  const names = await page.locator('.hm-name-text').allInnerTexts();
  check('documents persist after reload', names.length === 6, names);

  console.log(results.join('\n'));
  console.log(errors.length ? 'ERRORS:\n' + errors.join('\n') : 'no console errors');
  await browser.close();
  const failed = results.filter((r) => r.startsWith('FAIL')).length;
  console.log(`\n${results.length - failed} passed, ${failed} failed`);
  process.exit(failed || errors.length ? 1 : 0);
})();
