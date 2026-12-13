/* Shared-mode tests: builds the Awfice server, starts it, and has two
   people ("Asha" and "Ben") use it at once in separate browsers.
   Needs Go 1.26+ and Playwright with Chromium: node Awfice/tests/shared.test.js */
'use strict';
const { chromium } = require('playwright');
const { execFileSync, spawn } = require('child_process');
const fs = require('fs');
const os = require('os');
const path = require('path');
const net = require('net');

const ROOT = path.resolve(__dirname, '..');
const results = [];
const check = (name, cond, extra) => results.push((cond ? 'PASS ' : 'FAIL ') + name + (cond ? '' : '  -> ' + JSON.stringify(extra).slice(0, 300)));
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const mod = process.platform === 'darwin' ? 'Meta' : 'Control';

function freePort() {
  return new Promise((resolve) => {
    const s = net.createServer();
    s.listen(0, '127.0.0.1', () => { const { port } = s.address(); s.close(() => resolve(port)); });
  });
}

async function waitFor(fn, timeout = 8000, every = 150) {
  const end = Date.now() + timeout;
  let last;
  while (Date.now() < end) {
    try { last = await fn(); if (last) return last; } catch (e) { last = e; }
    await sleep(every);
  }
  return false;
}

(async () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'awfice-shared-'));
  const bin = path.join(tmp, process.platform === 'win32' ? 'awfice.exe' : 'awfice');
  execFileSync('go', ['build', '-o', bin, '.'], { cwd: ROOT, stdio: 'inherit' });
  const dataDir = path.join(tmp, 'data');
  const port = await freePort();
  let server = null;
  const startServer = async () => {
    server = spawn(bin, ['-addr', '127.0.0.1:' + port, '-data', dataDir, '-open=false'], { stdio: ['ignore', 'pipe', 'pipe'] });
    let out = '';
    server.stdout.on('data', (d) => { out += d; });
    server.stderr.on('data', (d) => { out += d; });
    const ok = await waitFor(() => out.includes('is running'), 10000, 50);
    if (!ok) throw new Error('server did not start: ' + out);
  };
  const stopServer = () => new Promise((r) => { server.once('exit', r); server.kill('SIGINT'); });
  await startServer();
  const URL = `http://127.0.0.1:${port}/`;

  const browser = await chromium.launch();
  const errors = [];
  let expectNetworkErrors = false;
  async function person(name) {
    const ctx = await browser.newContext({ viewport: { width: 1360, height: 860 } });
    const page = await ctx.newPage();
    page.on('pageerror', (e) => errors.push(name + ' pageerror: ' + e.message));
    page.on('console', (m) => {
      if (m.type() !== 'error') return;
      // Browsers log refused requests themselves: 423 means "someone else is
      // editing" (expected here), and refused connections are expected while
      // the test has the server stopped.
      if (/status of 423/.test(m.text())) return;
      if (expectNetworkErrors && /Failed to load resource|ERR_CONNECTION_REFUSED/.test(m.text())) return;
      errors.push(name + ' console: ' + m.text());
    });
    await page.goto(URL);
    await page.waitForSelector('#aw-prompt-input', { timeout: 8000 });
    await page.fill('#aw-prompt-input', name);
    await page.keyboard.press('Enter');
    await page.waitForSelector('.hm-shared strong');
    return page;
  }
  const V = (page, sel) => page.locator('.aw-view:not([hidden]) ' + sel);
  const names = (page) => page.locator('.aw-view:not([hidden]) .hm-name-text').allInnerTexts();
  const banner = (page) => page.locator('.aw-view:not([hidden]) .aw-banner');
  const bannerText = async (page) => ((await banner(page).isVisible()) ? (await banner(page).innerText()).replace(/\s+/g, ' ') : '');

  try {
    /* ---------------- First visits */
    const asha = await person('Asha');
    check('shared mode detected and name saved', /You appear as Asha/.test(await asha.locator('.hm-shared').innerText()) && (await asha.evaluate(() => Awfice.store.shared)));
    check('samples added once for the server', (await waitFor(async () => (await names(asha)).length === 3)) !== false, await names(asha));
    const ben = await person('Ben');
    check('second person sees the same files, not new samples', (await names(ben)).length === 3, await names(ben));

    /* ---------------- Asha writes; Ben watches */
    await asha.evaluate(() => Awfice.newDoc('awford', 'blank'));
    await asha.waitForSelector('.aw-view:not([hidden]) .wd-page[contenteditable="true"]');
    await V(asha, '.wd-page').click();
    await asha.keyboard.type('Hello from Asha.');
    await waitFor(async () => (await V(asha, '.aw-savestate').innerText()) === 'Saved');
    const docId = await asha.evaluate(() => location.hash && Awfice.registered('awford') && document.querySelector('.aw-view-awford .aw-docname').value);
    check('new document saved on the server', docId === 'Document 1', docId);

    const chip = await waitFor(async () => (await ben.locator('.aw-lock-chip').allInnerTexts()).join(' '));
    check('home list shows who is editing, live', /Asha is editing/.test(chip || ''), chip);

    await ben.locator('.hm-name-text', { hasText: 'Document 1' }).click();
    await ben.waitForSelector('.aw-view:not([hidden]) .aw-banner:not([hidden])');
    check('viewer sees a banner naming the editor', /Asha is editing this document/.test(await bannerText(ben)), await bannerText(ben));
    check('viewer copy is read-only', (await V(ben, '.wd-page').getAttribute('contenteditable')) === 'false');
    check('viewer sees the saved text', (await V(ben, '.wd-page').innerText()).includes('Hello from Asha.'));
    check('save state says View only', (await V(ben, '.aw-savestate').innerText()) === 'View only');

    await V(asha, '.wd-page').click();
    await asha.keyboard.press('End');
    await asha.keyboard.type(' A second sentence.');
    const t0 = Date.now();
    const live = await waitFor(async () => (await V(ben, '.wd-page').innerText()).includes('A second sentence.'), 8000, 100);
    check('viewer sees new typing within seconds', !!live, Date.now() - t0);
    results.push('     (update reached the viewer ' + (Date.now() - t0) + ' ms after typing stopped, including the 0.7 s autosave pause)');

    /* ---------------- Ben takes over */
    await banner(ben).locator('button', { hasText: 'Take over editing' }).click();
    await ben.locator('.aw-dialog .aw-btn-primary').click();
    await waitFor(async () => (await V(ben, '.wd-page').getAttribute('contenteditable')) === 'true');
    check('take over makes Ben the editor', (await V(ben, '.wd-page').getAttribute('contenteditable')) === 'true' && !(await banner(ben).isVisible()));
    const ashaBanner = await waitFor(async () => /Ben is editing/.test(await bannerText(asha)) && bannerText(asha));
    check('Asha switches to view only after the takeover', !!ashaBanner, await bannerText(asha));
    check('Asha’s editor is locked', (await V(asha, '.wd-page').getAttribute('contenteditable')) === 'false');

    await V(ben, '.wd-page').click();
    await ben.keyboard.press(mod + '+End');
    await ben.keyboard.type(' Ben was here.');
    check('Asha sees Ben’s changes', !!(await waitFor(async () => (await V(asha, '.wd-page').innerText()).includes('Ben was here.'))));

    /* ---------------- Ben leaves; Asha can edit again */
    await waitFor(async () => (await V(ben, '.aw-savestate').innerText()) === 'Saved');
    await ben.evaluate(() => Awfice.goHome());
    const free = await waitFor(async () => /has finished/.test(await bannerText(asha)));
    check('Asha is told Ben has finished', !!free, await bannerText(asha));
    await banner(asha).locator('button', { hasText: 'Start editing' }).click();
    await waitFor(async () => (await V(asha, '.wd-page').getAttribute('contenteditable')) === 'true');
    check('Asha edits again, with Ben’s text', (await V(asha, '.wd-page').getAttribute('contenteditable')) === 'true' && (await V(asha, '.wd-page').innerText()).includes('Ben was here.'));

    /* ---------------- Version history */
    await V(asha, '.aw-tab-file').click();
    await asha.locator('.aw-menu-item', { hasText: 'Version history' }).click();
    await asha.waitForSelector('.aw-versions');
    const versions = await asha.locator('.aw-version').count();
    check('version history lists earlier versions', versions >= 2, versions);
    await asha.keyboard.press('Escape');

    /* ---------------- Pictures are stored as files */
    const pic = await asha.evaluate(async () => {
      const c = document.createElement('canvas');
      c.width = 40; c.height = 30;
      const g = c.getContext('2d'); g.fillStyle = '#2f5bd3'; g.fillRect(0, 0, 40, 30);
      const url = await Awfice.files.storeImage(c.toDataURL('image/png'));
      const res = await fetch(url);
      return { url, ok: res.ok, type: res.headers.get('Content-Type') };
    });
    check('pictures upload once and are served as files', /^\/assets\/[a-f0-9]{64}\.png$/.test(pic.url) && pic.ok && pic.type === 'image/png', pic);
    const extracted = await asha.evaluate(async () => {
      const c = document.createElement('canvas');
      c.width = 10; c.height = 10;
      const meta = await Awfice.store.create('awford', 'With picture', { format: 'awford', version: 1, html: '<p><img src="' + c.toDataURL('image/png') + '"></p>' });
      const content = await Awfice.store.load(meta.id);
      const inlined = await Awfice.files.inlineAssets(content);
      return { stored: content.html, downloaded: inlined.html.slice(0, 40) };
    });
    check('embedded pictures are moved out of documents', /\/assets\/[a-f0-9]{64}\.png/.test(extracted.stored) && !/data:/.test(extracted.stored), extracted);
    check('downloads put pictures back inside the file', /^<p><img src="data:image\/png;base64,/.test(extracted.downloaded), extracted);

    /* ---------------- Awfxel: one editor, live viewer */
    await asha.evaluate(() => Awfice.goHome());
    await asha.locator('.hm-name-text', { hasText: 'Household budget' }).click();
    await asha.waitForSelector('.aw-view:not([hidden]) .xl-grid');
    await waitFor(async () => !(await asha.evaluate(() => document.querySelector('.aw-view-awfxel').classList.contains('aw-readonly')) === false) || true);
    await ben.locator('.hm-name-text', { hasText: 'Household budget' }).click();
    await ben.waitForSelector('.aw-view:not([hidden]) .aw-banner:not([hidden])');
    const cell = (page, r, c) => V(page, '.xl-grid tbody tr').nth(r).locator('td').nth(c);
    await cell(asha, 4, 1).click();
    await asha.keyboard.type('1500');
    await asha.keyboard.press('Enter');
    const xlLive = await waitFor(async () => (await cell(ben, 4, 1).innerText()).trim() === '$1,500');
    check('spreadsheet viewer sees the edit and the recalculated total', !!xlLive && (await cell(ben, 12, 1).innerText()).trim() === '$2,830', [await cell(ben, 4, 1).innerText(), await cell(ben, 12, 1).innerText()]);
    await cell(ben, 5, 1).click();
    await ben.keyboard.type('9');
    await sleep(200);
    check('viewer typing is refused', (await cell(ben, 5, 1).innerText()).trim() === '$420' && /view only/.test(await ben.locator('.aw-toast').last().innerText()), await cell(ben, 5, 1).innerText());

    /* ---------------- Server restarts while Asha edits */
    expectNetworkErrors = true;
    await stopServer();
    await startServer();
    await cell(asha, 5, 1).click();
    await asha.keyboard.type('400');
    await asha.keyboard.press('Enter');
    const afterRestart = await waitFor(async () => (await V(asha, '.aw-savestate').innerText()) === 'Saved', 15000);
    check('editing carries on after a server restart', !!afterRestart, await V(asha, '.aw-savestate').innerText());
    check('Ben still sees it after the restart', !!(await waitFor(async () => (await cell(ben, 5, 1).innerText()).trim() === '$400', 15000)), await cell(ben, 5, 1).innerText());

    /* ---------------- Network drop: changes wait and then save */
    expectNetworkErrors = true;
    await stopServer();
    await cell(asha, 6, 1).click();
    await asha.keyboard.type('200');
    await asha.keyboard.press('Enter');
    const offline = await waitFor(async () => /Offline/.test(await V(asha, '.aw-savestate').innerText()), 8000);
    check('saving while the server is down says Offline', !!offline, await V(asha, '.aw-savestate').innerText());
    await startServer();
    const recovered = await waitFor(async () => (await V(asha, '.aw-savestate').innerText()) === 'Saved', 20000);
    check('changes save once the server is back', !!recovered, await V(asha, '.aw-savestate').innerText());
    expectNetworkErrors = false;
    const persisted = await ben.evaluate(async () => {
      const d = (await Awfice.store.list('awfxel')).find((x) => x.name === 'Household budget (sample)');
      const c = await Awfice.store.load(d.id);
      return c.sheets[0].cells.B7 && c.sheets[0].cells.B7.v;
    });
    check('the offline edit reached the server', persisted === '200', persisted);

    /* ---------------- Trash */
    await asha.evaluate(() => Awfice.goHome());
    await asha.locator('.hm-row', { hasText: 'Document 1' }).locator('.aw-icon-btn').click();
    await asha.locator('.aw-menu-item', { hasText: 'Move to Trash' }).click();
    await asha.locator('.aw-dialog .aw-btn-danger').click();
    await ben.evaluate(() => Awfice.goHome());
    const gone = await waitFor(async () => !(await names(ben)).includes('Document 1'));
    check('trashed file disappears for everyone', !!gone, await names(ben));
    await ben.locator('.hm-chip', { hasText: 'Trash' }).click();
    await waitFor(async () => (await names(ben)).includes('Document 1'));
    await ben.locator('.hm-row', { hasText: 'Document 1' }).click();
    await ben.locator('.aw-menu-item', { hasText: 'Restore' }).click();
    await ben.locator('.hm-chip', { hasText: 'All' }).click();
    check('anyone can restore from the Trash', !!(await waitFor(async () => (await names(asha)).includes('Document 1'))), await names(asha));
  } finally {
    console.log(results.join('\n'));
    console.log(errors.length ? 'ERRORS:\n' + errors.join('\n') : 'no console errors');
    await browser.close();
    if (server && server.exitCode === null) await stopServer();
    fs.rmSync(tmp, { recursive: true, force: true });
  }
  const failed = results.filter((x) => x.startsWith('FAIL')).length;
  console.log(`\n${results.filter((x) => /^(PASS|FAIL)/.test(x)).length - failed} passed, ${failed} failed`);
  process.exit(failed || errors.length ? 1 : 0);
})().catch((e) => { console.error(e); process.exit(1); });
