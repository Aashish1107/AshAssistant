/* Awford: the Awfice word processor.
   A page-styled rich-text editor with fonts, paragraph styles, lists,
   tables, pictures, links, find & replace, page setup and exports. */
(function () {
  'use strict';
  const { h, icon, store, ui, files, DocSession, modKey, kbd, escapeHTML } = Awfice;

  const PAGE = { letter: { w: 816, h: 1056, css: 'letter', label: 'Letter (8.5 × 11 in)' }, a4: { w: 794, h: 1123, css: 'A4', label: 'A4 (210 × 297 mm)' }, legal: { w: 816, h: 1344, css: 'legal', label: 'Legal (8.5 × 14 in)' } };
  const MARGINS = {
    normal: { label: 'Normal (1 in)', v: 96, hz: 96 },
    narrow: { label: 'Narrow (0.5 in)', v: 48, hz: 48 },
    moderate: { label: 'Moderate (1 × 0.75 in)', v: 96, hz: 72 },
    wide: { label: 'Wide (1 × 2 in)', v: 96, hz: 192 },
  };
  const FONTS = [
    ['Calibri', 'Calibri, Carlito, "Segoe UI", "Helvetica Neue", Arial, sans-serif'],
    ['Arial', 'Arial, Helvetica, sans-serif'],
    ['Cambria', 'Cambria, Caladea, Georgia, serif'],
    ['Comic Sans MS', '"Comic Sans MS", "Comic Neue", "Chalkboard SE", cursive'],
    ['Courier New', '"Courier New", Courier, monospace'],
    ['Garamond', 'Garamond, "EB Garamond", "Times New Roman", serif'],
    ['Georgia', 'Georgia, serif'],
    ['Helvetica', '"Helvetica Neue", Helvetica, Arial, sans-serif'],
    ['Segoe UI', '"Segoe UI", system-ui, -apple-system, sans-serif'],
    ['Times New Roman', '"Times New Roman", Times, serif'],
    ['Trebuchet MS', '"Trebuchet MS", "Lucida Grande", sans-serif'],
    ['Verdana', 'Verdana, Geneva, sans-serif'],
  ];
  const SIZES = ['8', '9', '10', '10.5', '11', '12', '14', '16', '18', '20', '24', '28', '36', '48', '72'];
  const STYLES = [
    { id: 'p', label: 'Normal' },
    { id: 'h1', label: 'Title' },
    { id: 'h2', label: 'Heading 1' },
    { id: 'h3', label: 'Heading 2' },
    { id: 'h4', label: 'Heading 3' },
    { id: 'blockquote', label: 'Quote' },
    { id: 'pre', label: 'Code' },
  ];
  const ZOOMS = [50, 67, 75, 90, 100, 110, 125, 150, 175, 200];

  let fr = null;
  let session = null;
  let doc = null;
  const dom = {};
  let savedRange = null;
  let pendingPt = 11;
  let selectedImg = null;
  let findState = { open: false, matches: [], index: -1 };
  let readOnly = false; // someone else is editing (shared mode)
  let appApi = null;

  function blankDoc(html) {
    return { format: 'awford', version: 1, html: html || '<p><br></p>', page: { size: 'letter', orientation: 'portrait', margins: 'normal' }, zoom: 100, font: FONTS[0][1], fontSize: 11 };
  }

  /* ================================================================ Selection helpers */

  function inPage(node) { return node && dom.page && (node === dom.page || dom.page.contains(node)); }

  function restoreSel() {
    if (document.activeElement !== dom.page) dom.page.focus({ preventScroll: true });
    if (savedRange && inPage(savedRange.startContainer)) {
      const s = window.getSelection();
      s.removeAllRanges();
      s.addRange(savedRange);
    }
  }

  function exec(cmd, value) {
    restoreSel();
    try { document.execCommand(cmd, false, value == null ? null : value); } catch (e) { /* unsupported */ }
    afterChange();
  }

  function afterChange() {
    const s = window.getSelection();
    if (s.rangeCount && inPage(s.anchorNode)) savedRange = s.getRangeAt(0).cloneRange();
    session.changed();
    syncRibbon();
    statusSoon();
  }

  function anchorElement() {
    const s = window.getSelection();
    let n = s.rangeCount && inPage(s.anchorNode) ? s.anchorNode : savedRange ? savedRange.startContainer : null;
    if (!n) return null;
    if (n.nodeType === 3) n = n.parentNode;
    return inPage(n) ? n : null;
  }

  const BLOCK_RE = /^(P|H1|H2|H3|H4|H5|H6|LI|BLOCKQUOTE|PRE|DIV|TD|TH)$/;
  function closestBlock(n) {
    while (n && n !== dom.page) {
      if (n.nodeType === 1 && BLOCK_RE.test(n.tagName)) return n;
      n = n.parentNode;
    }
    return null;
  }

  function selectedBlocks() {
    const s = window.getSelection();
    const range = s.rangeCount && inPage(s.anchorNode) ? s.getRangeAt(0) : savedRange;
    if (!range) return [];
    const out = new Set();
    const first = closestBlock(range.startContainer.nodeType === 3 ? range.startContainer.parentNode : range.startContainer);
    if (first) out.add(first);
    dom.page.querySelectorAll('p,h1,h2,h3,h4,h5,h6,li,blockquote,pre').forEach((b) => {
      if (range.intersectsNode(b) && !b.querySelector('p,h1,h2,h3,h4,li,blockquote,pre')) out.add(b);
    });
    return [...out];
  }

  function closestTag(tag) {
    let n = anchorElement();
    while (n && n !== dom.page) {
      if (n.nodeType === 1 && tag.includes(n.tagName)) return n;
      n = n.parentNode;
    }
    return null;
  }

  function placeCaret(el, atEnd) {
    const r = document.createRange();
    r.selectNodeContents(el);
    r.collapse(!atEnd);
    const s = window.getSelection();
    s.removeAllRanges();
    s.addRange(r);
    savedRange = r.cloneRange();
  }

  /* ================================================================ Formatting */

  function applyFontSize(pt) {
    pendingPt = pt;
    restoreSel();
    document.execCommand('styleWithCSS', false, false);
    document.execCommand('fontSize', false, '7');
    document.execCommand('styleWithCSS', false, true);
    convertFontTags();
    afterChange();
  }

  function convertFontTags() {
    dom.page.querySelectorAll('font[size="7"]').forEach((f) => {
      f.removeAttribute('size');
      f.style.fontSize = pendingPt + 'pt';
    });
  }

  function applyFontFamily(stack) {
    exec('fontName', stack);
  }

  function setBlockStyle(tag) {
    const cur = currentBlockTag();
    const target = cur === tag && tag !== 'p' ? 'p' : tag;
    exec('formatBlock', '<' + target + '>');
  }

  function currentBlockTag() {
    let n = anchorElement();
    while (n && n !== dom.page) {
      if (n.nodeType === 1 && /^(P|H1|H2|H3|H4|BLOCKQUOTE|PRE)$/.test(n.tagName)) return n.tagName.toLowerCase();
      n = n.parentNode;
    }
    return 'p';
  }

  function setLineSpacing(v) {
    restoreSel();
    for (const b of selectedBlocks()) b.style.lineHeight = v;
    afterChange();
  }

  function clearFormatting() {
    restoreSel();
    document.execCommand('removeFormat');
    if (currentBlockTag() !== 'p') document.execCommand('formatBlock', false, '<p>');
    for (const b of selectedBlocks()) { b.style.lineHeight = ''; b.style.textAlign = ''; if (!b.getAttribute('style')) b.removeAttribute('style'); }
    afterChange();
  }

  /* ================================================================ Insert */

  function insertHTML(html) {
    restoreSel();
    document.execCommand('insertHTML', false, html);
    afterChange();
  }

  function insertTable(rows, cols) {
    let html = '<table class="wd-table"><tbody>';
    for (let r = 0; r < rows; r++) {
      html += '<tr>';
      for (let c = 0; c < cols; c++) html += '<td><br></td>';
      html += '</tr>';
    }
    html += '</tbody></table><p><br></p>';
    insertHTML(html);
    const tables = dom.page.querySelectorAll('table.wd-table');
    // Put the caret in the first cell of the table that was just added.
    const s = window.getSelection();
    const near = s.rangeCount ? s.anchorNode : null;
    let target = null;
    for (const t of tables) if (near && (t.compareDocumentPosition(near) & Node.DOCUMENT_POSITION_FOLLOWING)) target = t;
    if (target) placeCaret(target.querySelector('td'), false);
  }

  function tablePicker() {
    const label = h('div', { class: 'wd-tlabel' }, 'Insert table');
    const grid = h('div', { class: 'wd-tgrid' });
    const cells = [];
    for (let r = 0; r < 8; r++) {
      for (let c = 0; c < 10; c++) {
        const b = h('button', { type: 'button', class: 'wd-tcell', 'aria-label': `${c + 1} by ${r + 1} table` });
        b.addEventListener('mousedown', (e) => e.preventDefault());
        b.addEventListener('mouseenter', () => {
          label.textContent = `${c + 1} × ${r + 1} table`;
          cells.forEach((x) => x.el.classList.toggle('wd-ton', x.r <= r && x.c <= c));
        });
        b.addEventListener('click', () => { ui.closeMenu(); insertTable(r + 1, c + 1); });
        cells.push({ el: b, r, c });
        grid.append(b);
      }
    }
    const custom = h('button', { type: 'button', class: 'aw-menu-item' }, h('span', { class: 'aw-menu-lead' }, icon('table', 16)), h('span', { class: 'aw-menu-label' }, 'Custom size…'));
    custom.addEventListener('mousedown', (e) => e.preventDefault());
    custom.addEventListener('click', async () => {
      ui.closeMenu();
      const rowsIn = h('input', { class: 'aw-input', type: 'number', min: '1', max: '100', value: '4', id: 'wd-trows' });
      const colsIn = h('input', { class: 'aw-input', type: 'number', min: '1', max: '20', value: '3', id: 'wd-tcols' });
      const res = await ui.dialog({
        title: 'Insert table',
        body: h('div', { class: 'aw-row' },
          h('div', { class: 'aw-field', style: { flex: 1 } }, h('label', { class: 'aw-label', for: 'wd-tcols' }, 'Columns'), colsIn),
          h('div', { class: 'aw-field', style: { flex: 1, marginTop: 0 } }, h('label', { class: 'aw-label', for: 'wd-trows' }, 'Rows'), rowsIn)),
        buttons: [{ label: 'Cancel', value: null }, { label: 'Insert', primary: true, value: () => [Math.min(100, Math.max(1, +rowsIn.value || 1)), Math.min(20, Math.max(1, +colsIn.value || 1))] }],
        initialFocus: colsIn,
      });
      if (res) insertTable(res[0], res[1]);
    });
    return h('div', { class: 'wd-tpick' }, label, grid, custom);
  }

  function currentCell() { return closestTag(['TD', 'TH']); }

  function tableOp(op) {
    const cell = currentCell();
    if (!cell) { ui.toast('Click inside a table first.'); return; }
    const row = cell.parentNode;
    const table = cell.closest('table');
    const index = [...row.children].indexOf(cell);
    const makeCell = () => { const td = document.createElement('td'); td.innerHTML = '<br>'; return td; };
    if (op === 'rowAbove' || op === 'rowBelow') {
      const tr = document.createElement('tr');
      for (let i = 0; i < row.children.length; i++) tr.append(makeCell());
      row.parentNode.insertBefore(tr, op === 'rowAbove' ? row : row.nextSibling);
    } else if (op === 'colLeft' || op === 'colRight') {
      for (const tr of table.rows) {
        const ref = tr.children[index];
        const td = makeCell();
        if (!ref) tr.append(td);
        else tr.insertBefore(td, op === 'colLeft' ? ref : ref.nextSibling);
      }
    } else if (op === 'delRow') {
      if (table.rows.length === 1) { table.remove(); }
      else { const next = row.nextElementSibling || row.previousElementSibling; row.remove(); placeCaret(next.children[Math.min(index, next.children.length - 1)], false); }
    } else if (op === 'delCol') {
      if (row.children.length === 1) table.remove();
      else {
        for (const tr of table.rows) if (tr.children[index]) tr.children[index].remove();
        placeCaret(row.children[Math.min(index, row.children.length - 1)], false);
      }
    } else if (op === 'delTable') {
      const p = document.createElement('p');
      p.innerHTML = '<br>';
      table.replaceWith(p);
      placeCaret(p, false);
    }
    afterChange();
  }

  function moveInTable(cell, back) {
    const table = cell.closest('table');
    const all = [...table.querySelectorAll('td,th')];
    const i = all.indexOf(cell);
    let next = all[i + (back ? -1 : 1)];
    if (!next && !back) {
      const tr = document.createElement('tr');
      for (let k = 0; k < cell.parentNode.children.length; k++) { const td = document.createElement('td'); td.innerHTML = '<br>'; tr.append(td); }
      table.querySelector('tbody, table').append(tr);
      next = tr.firstChild;
      afterChange();
    }
    if (next) {
      const r = document.createRange();
      r.selectNodeContents(next);
      const s = window.getSelection();
      s.removeAllRanges();
      s.addRange(r);
    }
  }

  async function insertPicture() {
    const res = await files.pickFile('image/*', { dataURL: true });
    if (!res) return;
    const img = await files.shrinkImage(res.data, 1600);
    if (!img) { ui.toast('That picture couldn’t be read.', { kind: 'error' }); return; }
    const contentW = PAGE[doc.page.size].w - MARGINS[doc.page.margins].hz * 2;
    const pct = Math.min(100, Math.round((img.w / contentW) * 100));
    const src = await files.storeImage(img.src);
    insertHTML(`<img src="${src}" alt="${escapeHTML(res.name.replace(/\.[^.]+$/, ''))}" style="width:${pct}%">`);
  }

  function normalizeUrl(u) {
    const t = u.trim();
    if (!t) return '';
    if (/^(javascript|vbscript|data):/i.test(t)) return '';
    if (/^[a-z][a-z0-9+.-]*:/i.test(t)) return t;
    if (/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(t)) return 'mailto:' + t;
    if (t.startsWith('#')) return t;
    return 'https://' + t;
  }

  async function editLink() {
    restoreSel();
    const existing = closestTag(['A']);
    const s = window.getSelection();
    const text = s.toString();
    const urlIn = h('input', { class: 'aw-input', type: 'text', id: 'wd-link-url', placeholder: 'https://example.com', value: existing ? existing.getAttribute('href') || '' : '' });
    const textIn = h('input', { class: 'aw-input', type: 'text', id: 'wd-link-text', value: existing ? existing.textContent : text });
    const showText = !existing && !text;
    const buttons = [{ label: 'Cancel', value: null }];
    if (existing) buttons.unshift({ label: 'Remove link', value: 'remove' });
    buttons.push({ label: existing ? 'Update' : 'Insert link', primary: true, value: () => ({ url: urlIn.value, text: textIn.value }) });
    const keep = savedRange && savedRange.cloneRange();
    const res = await ui.dialog({
      title: existing ? 'Edit link' : 'Insert link',
      body: [
        showText ? h('div', { class: 'aw-field' }, h('label', { class: 'aw-label', for: 'wd-link-text' }, 'Text to show'), textIn) : null,
        h('div', { class: 'aw-field' }, h('label', { class: 'aw-label', for: 'wd-link-url' }, 'Web address or email'), urlIn),
      ],
      buttons,
      initialFocus: urlIn,
    });
    savedRange = keep;
    if (!res) { restoreSel(); return; }
    if (res === 'remove') {
      const r = document.createRange();
      r.selectNodeContents(existing);
      savedRange = r;
      exec('unlink');
      return;
    }
    const url = normalizeUrl(res.url);
    if (!url) { ui.toast('Enter a web address such as example.com.', { kind: 'error' }); restoreSel(); return; }
    if (existing) { existing.setAttribute('href', url); afterChange(); return; }
    if (showText) insertHTML(`<a href="${escapeHTML(url)}">${escapeHTML(res.text || url)}</a>&nbsp;`);
    else exec('createLink', url);
  }

  function insertDate(fmt) {
    const d = new Date();
    const map = {
      long: d.toLocaleDateString(undefined, { year: 'numeric', month: 'long', day: 'numeric' }),
      full: d.toLocaleDateString(undefined, { weekday: 'long', year: 'numeric', month: 'long', day: 'numeric' }),
      short: d.toLocaleDateString(),
      iso: d.toISOString().slice(0, 10),
      time: d.toLocaleTimeString(undefined, { hour: 'numeric', minute: '2-digit' }),
    };
    exec('insertText', map[fmt]);
  }

  function symbolPicker() {
    const syms = '© ® ™ € £ ¥ ¢ § ¶ † ‡ • … — – ° ± × ÷ ≈ ≠ ≤ ≥ ∞ √ ∑ π µ Ω α β γ Δ ← → ↑ ↓ ↔ ✓ ✗ ★ ☆ ♥ ☺ ½ ¼ ¾ ¹ ² ³ « » “ ” ‘ ’'.split(' ');
    const grid = h('div', { class: 'wd-syms' });
    for (const s of syms) {
      const b = h('button', { type: 'button', class: 'wd-sym', title: s, 'aria-label': 'Insert ' + s }, s);
      b.addEventListener('mousedown', (e) => e.preventDefault());
      b.addEventListener('click', () => { ui.closeMenu(); exec('insertText', s); });
      grid.append(b);
    }
    return grid;
  }

  /* ================================================================ Images */

  function selectImage(img) {
    if (readOnly) img = null;
    if (selectedImg) selectedImg.classList.remove('wd-img-on');
    selectedImg = img;
    if (!img) { dom.imgBar.hidden = true; return; }
    img.classList.add('wd-img-on');
    dom.imgBar.hidden = false;
    positionImgBar();
  }

  function positionImgBar() {
    if (!selectedImg) return;
    const c = dom.canvas.getBoundingClientRect();
    const r = selectedImg.getBoundingClientRect();
    const barW = dom.imgBar.offsetWidth;
    let left = r.left - c.left + dom.canvas.scrollLeft + r.width / 2 - barW / 2;
    left = Math.max(dom.canvas.scrollLeft + 8, Math.min(left, dom.canvas.scrollLeft + c.width - barW - 8));
    let top = r.top - c.top + dom.canvas.scrollTop - dom.imgBar.offsetHeight - 8;
    if (top < dom.canvas.scrollTop + 4) top = r.bottom - c.top + dom.canvas.scrollTop + 8;
    dom.imgBar.style.left = left + 'px';
    dom.imgBar.style.top = top + 'px';
  }

  function imageAction(kind, v) {
    const img = selectedImg;
    if (!img) return;
    if (kind === 'size') img.style.width = v + '%';
    if (kind === 'align') {
      img.style.float = v === 'left' || v === 'right' ? v : '';
      img.style.display = v === 'center' ? 'block' : '';
      img.style.margin = v === 'center' ? '6pt auto' : v === 'left' ? '2pt 12pt 6pt 0' : v === 'right' ? '2pt 0 6pt 12pt' : '';
    }
    if (kind === 'delete') { img.remove(); selectImage(null); }
    if (kind === 'alt') {
      ui.prompt('Describe this picture for people who can’t see it', img.getAttribute('alt') || '', { title: 'Alt text', okLabel: 'Save', allowEmpty: true }).then((t) => {
        if (t != null) { img.setAttribute('alt', t); session.changed(); }
      });
      return;
    }
    session.changed();
    requestAnimationFrame(positionImgBar);
  }

  /* ================================================================ Find & replace */

  function collectText() {
    const walker = document.createTreeWalker(dom.page, NodeFilter.SHOW_TEXT);
    const nodes = [];
    let text = '';
    let lastBlock = null;
    while (walker.nextNode()) {
      const n = walker.currentNode;
      const b = closestBlock(n.parentNode);
      if (lastBlock && b !== lastBlock) text += '\u0000';
      lastBlock = b;
      nodes.push({ n, start: text.length });
      text += n.data;
    }
    return { nodes, text };
  }

  function rangeAt(nodes, start, end) {
    const locate = (idx, isEnd) => {
      for (let i = nodes.length - 1; i >= 0; i--) {
        const { n, start: s } = nodes[i];
        if (isEnd ? idx > s : idx >= s) return { node: n, offset: Math.min(idx - s, n.data.length) };
      }
      return { node: nodes[0].n, offset: 0 };
    };
    const a = locate(start, false), b = locate(end, true);
    const r = document.createRange();
    r.setStart(a.node, a.offset);
    r.setEnd(b.node, b.offset);
    return r;
  }

  function runFind(keepIndex) {
    const q = dom.findInput.value;
    const caseSensitive = dom.findCase.checked;
    findState.matches = [];
    if (q) {
      const { nodes, text } = collectText();
      const hay = caseSensitive ? text : text.toLowerCase();
      const needle = caseSensitive ? q : q.toLowerCase();
      let i = 0;
      while (nodes.length && (i = hay.indexOf(needle, i)) !== -1) {
        findState.matches.push(rangeAt(nodes, i, i + needle.length));
        i += Math.max(1, needle.length);
      }
    }
    if (!keepIndex) findState.index = findState.matches.length ? 0 : -1;
    else findState.index = Math.min(findState.index, findState.matches.length - 1);
    if (findState.index < 0 && findState.matches.length) findState.index = 0;
    paintFind();
  }

  function paintFind() {
    const { matches, index } = findState;
    dom.findCount.textContent = dom.findInput.value ? (matches.length ? `${index + 1} of ${matches.length}` : 'No results') : '';
    if (window.CSS && CSS.highlights && window.Highlight) {
      CSS.highlights.set('aw-find', new Highlight(...matches));
      CSS.highlights.set('aw-find-current', new Highlight(...(index >= 0 ? [matches[index]] : [])));
    }
    if (index >= 0) {
      const r = matches[index].getBoundingClientRect();
      const c = dom.canvas.getBoundingClientRect();
      if (r.top < c.top + 40 || r.bottom > c.bottom - 20) dom.canvas.scrollTop += r.top - c.top - c.height / 3;
      if (!(window.CSS && CSS.highlights)) {
        const s = window.getSelection();
        s.removeAllRanges();
        s.addRange(matches[index]);
      }
    }
  }

  function findStep(d) {
    if (!findState.matches.length) return;
    findState.index = (findState.index + d + findState.matches.length) % findState.matches.length;
    paintFind();
  }

  function replaceOne() {
    if (readOnly) return;
    const m = findState.matches[findState.index];
    if (!m) return;
    dom.page.focus({ preventScroll: true });
    const s = window.getSelection();
    s.removeAllRanges();
    s.addRange(m);
    document.execCommand('insertText', false, dom.replaceInput.value);
    session.changed();
    runFind(true);
    dom.replaceInput.focus();
  }

  function replaceAll() {
    if (readOnly) return;
    const ms = findState.matches.slice();
    if (!ms.length) return;
    dom.page.focus({ preventScroll: true });
    const s = window.getSelection();
    for (let i = ms.length - 1; i >= 0; i--) {
      s.removeAllRanges();
      s.addRange(ms[i]);
      document.execCommand('insertText', false, dom.replaceInput.value);
    }
    session.changed();
    ui.toast(`Replaced ${ms.length} ${ms.length === 1 ? 'match' : 'matches'}`);
    runFind(false);
    dom.replaceInput.focus();
  }

  function openFind(replace) {
    findState.open = true;
    dom.find.hidden = false;
    dom.find.classList.toggle('wd-find-replace', !!replace);
    const s = window.getSelection();
    const t = s.rangeCount && inPage(s.anchorNode) ? s.toString() : '';
    if (t && t.length < 80 && !t.includes('\n')) dom.findInput.value = t;
    dom.findInput.focus();
    dom.findInput.select();
    runFind(false);
  }

  function closeFind() {
    findState.open = false;
    dom.find.hidden = true;
    if (window.CSS && CSS.highlights) { CSS.highlights.delete('aw-find'); CSS.highlights.delete('aw-find-current'); }
    const m = findState.matches[findState.index];
    dom.page.focus({ preventScroll: true });
    if (m) { const s = window.getSelection(); s.removeAllRanges(); s.addRange(m); }
  }

  /* ================================================================ Page setup & zoom */

  function applyPage() {
    const p = PAGE[doc.page.size] || PAGE.letter;
    const landscape = doc.page.orientation === 'landscape';
    const w = landscape ? p.h : p.w, hgt = landscape ? p.w : p.h;
    const m = MARGINS[doc.page.margins] || MARGINS.normal;
    const st = dom.page.style;
    st.width = w + 'px';
    st.minHeight = hgt + 'px';
    st.padding = `${m.v}px ${m.hz}px`;
    st.setProperty('--page-h', hgt + 'px');
    st.fontFamily = doc.font || FONTS[0][1];
    st.fontSize = (doc.fontSize || 11) + 'pt';
    dom.page.style.zoom = String(doc.zoom / 100);
    dom.zoomVal.textContent = doc.zoom + '%';
    fr.ribbon.setValue('pageSize', doc.page.size);
    fr.ribbon.setValue('margins', doc.page.margins);
    fr.ribbon.setValue('orientation', doc.page.orientation);
    statusSoon();
  }

  function setZoom(z) {
    doc.zoom = Math.max(30, Math.min(300, Math.round(z)));
    applyPage();
    positionImgBar();
  }

  function zoomStep(d) {
    const i = ZOOMS.findIndex((z) => z >= doc.zoom);
    const cur = i < 0 ? ZOOMS.length - 1 : i;
    const next = d > 0 ? ZOOMS.find((z) => z > doc.zoom) : [...ZOOMS].reverse().find((z) => z < doc.zoom);
    setZoom(next || ZOOMS[cur]);
  }

  function fitWidth() {
    const p = PAGE[doc.page.size];
    const w = doc.page.orientation === 'landscape' ? p.h : p.w;
    setZoom(Math.min(200, ((dom.canvas.clientWidth - 40) / w) * 100));
  }

  /* ================================================================ Status */

  let statusTimer = null;
  function statusSoon() { clearTimeout(statusTimer); statusTimer = setTimeout(updateStatus, 120); }

  function counts() {
    const text = dom.page.innerText || '';
    const words = (text.match(/[^\s ]+/g) || []).length;
    const chars = text.replace(/\n/g, '').length;
    return { words, chars, charsNoSpaces: text.replace(/\s/g, '').length, paragraphs: dom.page.querySelectorAll('p,h1,h2,h3,h4,li,blockquote,pre').length };
  }

  function updateStatus() {
    if (!dom.page) return;
    const p = PAGE[doc.page.size];
    const pageH = doc.page.orientation === 'landscape' ? p.w : p.h;
    const total = Math.max(1, Math.ceil(dom.page.scrollHeight / pageH - 0.02) + dom.page.querySelectorAll('hr.wd-pagebreak').length);
    let current = 1;
    const s = window.getSelection();
    if (s.rangeCount && inPage(s.anchorNode)) {
      const r = s.getRangeAt(0).getBoundingClientRect();
      const top = dom.page.getBoundingClientRect().top;
      const z = doc.zoom / 100;
      if (r.top || r.bottom) current = Math.min(total, Math.max(1, Math.floor((r.top - top) / z / pageH) + 1));
    }
    const c = counts();
    dom.pageInfo.textContent = `Page ${current} of ${total}`;
    dom.wordInfo.textContent = `${c.words.toLocaleString()} ${c.words === 1 ? 'word' : 'words'}`;
  }

  function wordCountDialog() {
    const c = counts();
    const row = (k, v) => h('div', { class: 'wd-wc-row' }, h('span', null, k), h('strong', null, v.toLocaleString()));
    ui.dialog({
      title: 'Word count',
      body: h('div', { class: 'wd-wc' }, row('Words', c.words), row('Characters (with spaces)', c.chars), row('Characters (no spaces)', c.charsNoSpaces), row('Paragraphs', c.paragraphs), row('Reading time', Math.max(1, Math.round(c.words / 230)) + ' min')),
      buttons: [{ label: 'Close', value: true, primary: true }],
    });
  }

  /* ================================================================ Ribbon */

  const STATE_CMDS = ['bold', 'italic', 'underline', 'strikeThrough', 'subscript', 'superscript', 'insertUnorderedList', 'insertOrderedList', 'justifyLeft', 'justifyCenter', 'justifyRight', 'justifyFull'];
  let syncTimer = null;
  function syncSoon() { clearTimeout(syncTimer); syncTimer = setTimeout(syncRibbon, 60); }

  function syncRibbon() {
    if (!fr || !dom.page) return;
    const rb = fr.ribbon;
    const inside = !!anchorElement();
    for (const c of STATE_CMDS) {
      let on = false;
      try { on = inside && document.queryCommandState(c); } catch (e) { on = false; }
      rb.setActive(c, on);
    }
    const tag = currentBlockTag();
    dom.styleBtns.forEach((b) => b.classList.toggle('aw-on', b.dataset.tag === tag));
    const el = anchorElement();
    if (el) {
      const cs = getComputedStyle(el);
      const pt = Math.round(parseFloat(cs.fontSize) * 0.75 * 2) / 2;
      rb.setValue('fontSize', String(pt));
      const first = cs.fontFamily.split(',')[0].replace(/["']/g, '').trim();
      const match = FONTS.find((f) => f[0].toLowerCase() === first.toLowerCase() || f[1].split(',')[0].replace(/["']/g, '').trim().toLowerCase() === first.toLowerCase());
      rb.setValue('fontName', match ? match[1] : first);
    }
    const inTable = !!currentCell();
    ['rowAbove', 'rowBelow', 'colLeft', 'colRight', 'delRow', 'delCol', 'delTable'].forEach((id) => rb.setDisabled('t_' + id, !inTable));
    rb.setActive('link', !!closestTag(['A']));
  }

  function styleGallery() {
    const wrap = h('div', { class: 'wd-styles', role: 'group', 'aria-label': 'Paragraph styles' });
    dom.styleBtns = STYLES.map((s) => {
      const b = h('button', { type: 'button', class: 'wd-style wd-style-' + s.id, 'data-tag': s.id, title: s.label + ' style' }, h('span', { class: 'wd-style-prev' }, s.id === 'pre' ? 'Code' : 'AaBb'), h('span', { class: 'wd-style-name' }, s.label));
      b.addEventListener('mousedown', (e) => e.preventDefault());
      b.addEventListener('click', () => setBlockStyle(s.id));
      wrap.append(b);
      return b;
    });
    return wrap;
  }

  function buildTabs() {
    const fontOpts = FONTS.map(([name, stack]) => ({ value: stack, label: name, style: 'font-family:' + stack }));
    return [
      { id: 'home', label: 'Home', groups: [
        { label: 'Font', className: 'aw-group-rows', items: [
          { type: 'select', id: 'fontName', title: 'Font', options: fontOpts, width: '150px', onChange: (v) => applyFontFamily(v) },
          { type: 'select', id: 'fontSize', title: 'Font size (pt)', options: SIZES, width: '60px', onChange: (v) => applyFontSize(parseFloat(v)) },
          { icon: 'clear', title: 'Clear formatting', onClick: clearFormatting },
          { type: 'break' },
          { id: 'bold', icon: 'bold', title: 'Bold (' + kbd('Ctrl+B') + ')', toggle: true, onClick: () => exec('bold') },
          { id: 'italic', icon: 'italic', title: 'Italic (' + kbd('Ctrl+I') + ')', toggle: true, onClick: () => exec('italic') },
          { id: 'underline', icon: 'underline', title: 'Underline (' + kbd('Ctrl+U') + ')', toggle: true, onClick: () => exec('underline') },
          { id: 'strikeThrough', icon: 'strike', title: 'Strikethrough', toggle: true, onClick: () => exec('strikeThrough') },
          { id: 'subscript', icon: 'sub', title: 'Subscript', toggle: true, onClick: () => exec('subscript') },
          { id: 'superscript', icon: 'sup', title: 'Superscript', toggle: true, onClick: () => exec('superscript') },
          { type: 'color', id: 'foreColor', icon: 'textColor', title: 'Text colour', value: '#c62828', noneLabel: 'Automatic', onPick: (c) => exec('foreColor', c || '#1d2230') },
          { type: 'color', id: 'hilite', icon: 'highlight', title: 'Highlight', value: '#fff59d', noneLabel: 'No highlight', onPick: (c) => { restoreSel(); if (!document.execCommand('hiliteColor', false, c || 'transparent')) document.execCommand('backColor', false, c || 'transparent'); afterChange(); } },
        ] },
        { label: 'Paragraph', className: 'aw-group-rows', items: [
          { id: 'insertUnorderedList', icon: 'listBullet', title: 'Bullets', toggle: true, onClick: () => exec('insertUnorderedList') },
          { id: 'insertOrderedList', icon: 'listNumber', title: 'Numbering', toggle: true, onClick: () => exec('insertOrderedList') },
          { icon: 'outdent', title: 'Decrease indent', onClick: () => exec('outdent') },
          { icon: 'indent', title: 'Increase indent', onClick: () => exec('indent') },
          { type: 'select', id: 'lineHeight', title: 'Line spacing', width: '74px', options: [{ value: '', label: 'Spacing' }, { value: '1', label: '1.0' }, { value: '1.15', label: '1.15' }, { value: '1.5', label: '1.5' }, { value: '2', label: '2.0' }, { value: '2.5', label: '2.5' }], onChange: (v) => { if (v) setLineSpacing(v); fr.ribbon.setValue('lineHeight', ''); } },
          { type: 'break' },
          { id: 'justifyLeft', icon: 'alignLeft', title: 'Align left (' + kbd('Ctrl+L') + ')', toggle: true, onClick: () => exec('justifyLeft') },
          { id: 'justifyCenter', icon: 'alignCenter', title: 'Center (' + kbd('Ctrl+E') + ')', toggle: true, onClick: () => exec('justifyCenter') },
          { id: 'justifyRight', icon: 'alignRight', title: 'Align right (' + kbd('Ctrl+R') + ')', toggle: true, onClick: () => exec('justifyRight') },
          { id: 'justifyFull', icon: 'alignJustify', title: 'Justify (' + kbd('Ctrl+J') + ')', toggle: true, onClick: () => exec('justifyFull') },
        ] },
        { label: 'Styles', className: 'aw-group-wide wd-styles-group', items: [{ type: 'custom', el: styleGallery() }] },
        { label: 'Editing', items: [
          { size: 'lg', icon: 'search', label: 'Find', title: 'Find (' + kbd('Ctrl+F') + ')', onClick: () => openFind(false) },
          { size: 'lg', icon: 'replace', label: 'Replace', title: 'Replace (' + kbd('Ctrl+H') + ')', onClick: () => openFind(true) },
        ] },
      ] },
      { id: 'insert', label: 'Insert', groups: [
        { label: 'Tables', items: [{ size: 'lg', icon: 'table', label: 'Table', menu: () => tablePicker(), menuClass: 'wd-tmenu' }] },
        { label: 'Illustrations', items: [{ size: 'lg', icon: 'image', label: 'Picture', onClick: insertPicture }] },
        { label: 'Links', items: [{ size: 'lg', id: 'link', icon: 'link', label: 'Link', title: 'Link (' + kbd('Ctrl+K') + ')', onClick: editLink }] },
        { label: 'Pages', items: [
          { size: 'lg', icon: 'pageBreak', label: 'Page break', onClick: () => insertHTML('<hr class="wd-pagebreak"><p><br></p>') },
          { size: 'lg', icon: 'hr', label: 'Line', title: 'Horizontal line', onClick: () => exec('insertHorizontalRule') },
        ] },
        { label: 'Text', items: [
          { size: 'lg', icon: 'calendar', label: 'Date & time', menu: () => [
            { label: new Date().toLocaleDateString(undefined, { year: 'numeric', month: 'long', day: 'numeric' }), action: () => insertDate('long') },
            { label: new Date().toLocaleDateString(undefined, { weekday: 'long', year: 'numeric', month: 'long', day: 'numeric' }), action: () => insertDate('full') },
            { label: new Date().toLocaleDateString(), action: () => insertDate('short') },
            { label: new Date().toISOString().slice(0, 10), action: () => insertDate('iso') },
            { label: new Date().toLocaleTimeString(undefined, { hour: 'numeric', minute: '2-digit' }), action: () => insertDate('time') },
          ] },
          { size: 'lg', icon: 'omega', label: 'Symbol', menu: () => symbolPicker() },
        ] },
        { label: 'Table tools', items: [
          { id: 't_rowAbove', icon: 'rowAdd', title: 'Insert row above', onClick: () => tableOp('rowAbove') },
          { id: 't_rowBelow', icon: 'rowAdd', title: 'Insert row below', onClick: () => tableOp('rowBelow'), className: 'wd-flip' },
          { id: 't_colLeft', icon: 'colAdd', title: 'Insert column left', onClick: () => tableOp('colLeft'), className: 'wd-mirror' },
          { id: 't_colRight', icon: 'colAdd', title: 'Insert column right', onClick: () => tableOp('colRight') },
          { id: 't_delRow', icon: 'rowDel', title: 'Delete row', onClick: () => tableOp('delRow') },
          { id: 't_delCol', icon: 'colDel', title: 'Delete column', onClick: () => tableOp('delCol') },
          { id: 't_delTable', icon: 'trash', title: 'Delete table', onClick: () => tableOp('delTable') },
        ] },
      ] },
      { id: 'layout', label: 'Layout', groups: [
        { label: 'Page setup', className: 'aw-group-wide', items: [
          { type: 'select', id: 'pageSize', title: 'Paper size', width: '170px', options: Object.entries(PAGE).map(([k, v]) => ({ value: k, label: v.label })), onChange: (v) => { doc.page.size = v; applyPage(); session.changed(); } },
          { type: 'select', id: 'orientation', title: 'Orientation', width: '104px', options: [{ value: 'portrait', label: 'Portrait' }, { value: 'landscape', label: 'Landscape' }], onChange: (v) => { doc.page.orientation = v; applyPage(); session.changed(); } },
          { type: 'select', id: 'margins', title: 'Margins', width: '170px', options: Object.entries(MARGINS).map(([k, v]) => ({ value: k, label: v.label })), onChange: (v) => { doc.page.margins = v; applyPage(); session.changed(); } },
        ] },
        { label: 'Document font', items: [
          { type: 'select', id: 'docFont', title: 'Default font for this document', width: '150px', options: FONTS.map(([name, stack]) => ({ value: stack, label: name })), onChange: (v) => { doc.font = v; applyPage(); session.changed(); } },
        ] },
      ] },
      { id: 'review', label: 'Review', groups: [
        { label: 'Proofing', items: [
          { size: 'lg', icon: 'notes', label: 'Word count', onClick: wordCountDialog },
          { size: 'lg', id: 'spell', icon: 'check', label: 'Spelling', title: 'Underline spelling mistakes', toggle: true, onClick: () => {
            const on = dom.page.spellcheck = !dom.page.spellcheck;
            fr.ribbon.setActive('spell', on);
            dom.page.focus();
          } },
        ] },
        { label: 'Find', items: [
          { size: 'lg', icon: 'search', label: 'Find', onClick: () => openFind(false) },
          { size: 'lg', icon: 'replace', label: 'Replace', onClick: () => openFind(true) },
        ] },
      ] },
      { id: 'view', label: 'View', groups: [
        { label: 'Zoom', items: [
          { size: 'lg', icon: 'zoomOut', label: 'Zoom out', onClick: () => zoomStep(-1) },
          { size: 'lg', icon: 'search', label: '100%', onClick: () => setZoom(100) },
          { size: 'lg', icon: 'zoomIn', label: 'Zoom in', onClick: () => zoomStep(1) },
          { size: 'lg', icon: 'alignJustify', label: 'Page width', onClick: fitWidth },
        ] },
      ] },
    ];
  }

  /* ================================================================ Files */

  const CONTENT_CSS = `
    body{font-family:${FONTS[0][1]};font-size:11pt;line-height:1.4;color:#1d2230;}
    p{margin:0 0 8pt;} h1{font-size:26pt;font-weight:600;margin:0 0 10pt;letter-spacing:-0.01em;line-height:1.15;}
    h2{font-size:16pt;font-weight:600;color:#1f4fbf;margin:14pt 0 6pt;} h3{font-size:13pt;font-weight:600;color:#1f4fbf;margin:12pt 0 4pt;}
    h4{font-size:11pt;font-weight:700;margin:10pt 0 4pt;} blockquote{margin:8pt 0;padding:2pt 12pt;border-left:3px solid #c9d3ea;color:#4a5469;font-style:italic;}
    pre{font-family:Consolas,"Courier New",monospace;background:#f4f5f8;padding:8pt 10pt;border-radius:4px;white-space:pre-wrap;font-size:10pt;}
    ul,ol{margin:0 0 8pt;padding-left:24pt;} table{border-collapse:collapse;width:100%;margin:6pt 0 10pt;}
    td,th{border:1px solid #b8c0cf;padding:4pt 6pt;vertical-align:top;} img{max-width:100%;height:auto;} a{color:#1f4fbf;}
    hr{border:0;border-top:1px solid #c9ced8;margin:12pt 0;} hr.wd-pagebreak{border:0;page-break-after:always;break-after:page;margin:0;}`;

  function exportHTML(forWord) {
    const p = PAGE[doc.page.size];
    const m = MARGINS[doc.page.margins];
    const clean = Awfice.sanitizeHTML(dom.page.innerHTML).replace(/ class="wd-img-on"/g, '');
    const title = escapeHTML(session.meta.name);
    const page = `@page{size:${p.css} ${doc.page.orientation};margin:${m.v / 96}in ${m.hz / 96}in;}`;
    const fontCss = `body{font-family:${doc.font || FONTS[0][1]};font-size:${doc.fontSize || 11}pt;}`;
    if (forWord) {
      return `<html xmlns:o="urn:schemas-microsoft-com:office:office" xmlns:w="urn:schemas-microsoft-com:office:word" xmlns="http://www.w3.org/TR/REC-html40"><head><meta charset="utf-8"><title>${title}</title><!--[if gte mso 9]><xml><w:WordDocument><w:View>Print</w:View><w:Zoom>100</w:Zoom></w:WordDocument></xml><![endif]--><style>${CONTENT_CSS}${fontCss}${page}</style></head><body>${clean}</body></html>`;
    }
    return `<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>${title}</title><style>${CONTENT_CSS}${fontCss}body{max-width:${p.w - m.hz * 2}px;margin:48px auto;padding:0 16px;}${page}</style></head><body>${clean}</body></html>`;
  }

  async function downloadNative(name, content) {
    const full = await files.inlineAssets(content);
    files.download(files.safeFileName(name) + '.awfd', JSON.stringify(full), 'application/json');
  }

  function textToHTML(text) {
    return text.replace(/\r\n?/g, '\n').split(/\n{2,}/).map((para) => '<p>' + escapeHTML(para).replace(/\n/g, '<br>') + '</p>').join('') || '<p><br></p>';
  }

  function markdownToHTML(md) {
    const inline = (s) => escapeHTML(s)
      .replace(/`([^`]+)`/g, '<code>$1</code>')
      .replace(/\*\*([^*]+)\*\*/g, '<b>$1</b>')
      .replace(/(^|[^*])\*([^*]+)\*/g, '$1<i>$2</i>')
      .replace(/\[([^\]]+)\]\((https?:[^)\s]+)\)/g, '<a href="$2">$1</a>');
    const lines = md.replace(/\r\n?/g, '\n').split('\n');
    let out = '', list = null, para = [], code = null;
    const flush = () => { if (para.length) { out += '<p>' + inline(para.join(' ')) + '</p>'; para = []; } };
    const endList = () => { if (list) { out += `</${list}>`; list = null; } };
    for (const line of lines) {
      if (code !== null) { if (/^```/.test(line)) { out += '<pre>' + escapeHTML(code.join('\n')) + '</pre>'; code = null; } else code.push(line); continue; }
      if (/^```/.test(line)) { flush(); endList(); code = []; continue; }
      let m;
      if ((m = /^(#{1,4})\s+(.*)$/.exec(line))) { flush(); endList(); const tag = ['h1', 'h2', 'h3', 'h4'][m[1].length - 1]; out += `<${tag}>${inline(m[2])}</${tag}>`; continue; }
      if ((m = /^\s*[-*+]\s+(.*)$/.exec(line))) { flush(); if (list !== 'ul') { endList(); out += '<ul>'; list = 'ul'; } out += '<li>' + inline(m[1]) + '</li>'; continue; }
      if ((m = /^\s*\d+[.)]\s+(.*)$/.exec(line))) { flush(); if (list !== 'ol') { endList(); out += '<ol>'; list = 'ol'; } out += '<li>' + inline(m[1]) + '</li>'; continue; }
      if ((m = /^>\s?(.*)$/.exec(line))) { flush(); endList(); out += '<blockquote>' + inline(m[1]) + '</blockquote>'; continue; }
      if (/^\s*(---|\*\*\*)\s*$/.test(line)) { flush(); endList(); out += '<hr>'; continue; }
      if (!line.trim()) { flush(); endList(); continue; }
      endList();
      para.push(line.trim());
    }
    flush(); endList();
    if (code !== null) out += '<pre>' + escapeHTML(code.join('\n')) + '</pre>';
    return out || '<p><br></p>';
  }

  /* Picks Awford's stack for a font it knows, or builds one for others. */
  function fontFromName(name) {
    if (!name) return FONTS[0][1];
    const known = FONTS.find((f) => f[0].toLowerCase() === name.toLowerCase());
    if (known) return known[1];
    const generic = /courier|consolas|mono/i.test(name) ? 'monospace' : /times|cambria|georgia|garamond|palatino|serif/i.test(name) ? 'serif' : '"Segoe UI", system-ui, sans-serif';
    return `"${name.replace(/"/g, '')}", ${generic}`;
  }
  const fontLabel = (stack) => (FONTS.find((f) => f[1] === stack) || [String(stack).split(',')[0].replace(/["']/g, '')])[0];

  async function importData(name, input) {
    const base = name.replace(/\.[^.]+$/, '');
    let ext = (name.split('.').pop() || '').toLowerCase();
    let text = input;
    if (input instanceof ArrayBuffer) {
      const bytes = new Uint8Array(input);
      const zipped = bytes[0] === 0x50 && bytes[1] === 0x4b;
      if (zipped || window.AwfZip.isCompoundFile(bytes)) {
        const r = await window.AwfOOXML.docxToAwford(input, { shrinkImage: files.shrinkImage });
        const out = blankDoc(Awfice.sanitizeHTML(r.html));
        out.page = Object.assign(out.page, r.page);
        out.font = fontFromName(r.font);
        out.fontSize = r.fontSize && r.fontSize >= 6 && r.fontSize <= 36 ? r.fontSize : 11;
        return { name: base, content: out, notes: r.notes };
      }
      // A ".doc" that is really HTML or text (Awford's own .doc downloads are HTML).
      text = new TextDecoder().decode(bytes);
      ext = /<(html|body|p|div|table|h1)[\s>]/i.test(text) ? 'html' : 'txt';
    }
    if (ext === 'awfd' || ext === 'json') {
      try {
        const d = JSON.parse(text);
        if (!d || typeof d.html !== 'string') return null;
        const out = blankDoc(Awfice.sanitizeHTML(d.html));
        if (d.page) out.page = Object.assign(out.page, d.page);
        if (d.font) out.font = d.font;
        if (d.fontSize) out.fontSize = d.fontSize;
        return { name: base, content: out };
      } catch (e) { return null; }
    }
    if (ext === 'html' || ext === 'htm') {
      const parsed = new DOMParser().parseFromString(String(text), 'text/html');
      const title = parsed.title && parsed.title.trim();
      return { name: title || base, content: blankDoc(Awfice.sanitizeHTML(parsed.body ? parsed.body.innerHTML : text) || '<p><br></p>') };
    }
    if (ext === 'md') return { name: base, content: blankDoc(markdownToHTML(String(text))) };
    return { name: base, content: blankDoc(textToHTML(String(text))) };
  }

  async function importIntoApp() {
    const res = await files.pickFile(Awfice.IMPORT_ACCEPT.awford, { raw: true });
    if (res) Awfice.importFile(res.file);
  }

  function printDoc() {
    selectImage(null);
    const p = PAGE[doc.page.size];
    const m = MARGINS[doc.page.margins];
    files.printWith(`@page { size: ${p.css} ${doc.page.orientation}; margin: ${m.v / 96}in ${m.hz / 96}in; }`);
  }

  function openFileMenu() {
    ui.fileMenu(fr.ribbon.fileButton, 'awford', {
      session,
      app: appApi,
      onNew: () => Awfice.newDoc('awford', 'blank'),
      onImport: importIntoApp,
      onRename: (n) => { session.rename(n); fr.setName(n); },
      onPrint: printDoc,
      exports: [
        { label: 'Awford document (.awfd)', action: async () => { await session.flush(); await downloadNative(session.meta.name, getContent()); } },
        { label: 'Word-compatible document (.doc)', action: async () => files.download(files.safeFileName(session.meta.name) + '.doc', '\ufeff' + (await files.inlineAssets(exportHTML(true))), 'application/msword') },
        { label: 'Web page (.html)', action: async () => files.download(files.safeFileName(session.meta.name) + '.html', await files.inlineAssets(exportHTML(false)), 'text/html') },
        { label: 'Plain text (.txt)', action: () => files.download(files.safeFileName(session.meta.name) + '.txt', dom.page.innerText, 'text/plain;charset=utf-8') },
      ],
    });
  }

  /* ================================================================ Keyboard */

  function onKey(e) {
    if (ui.modalOpen()) return;
    const mod = modKey(e);
    if (readOnly) {
      const k = e.key.toLowerCase();
      if (mod && k === 'f') { e.preventDefault(); openFind(false); }
      else if (mod && k === 'p') { e.preventDefault(); printDoc(); }
      else if (mod && k === 'o') { e.preventDefault(); openFileMenu(); }
      else if (e.key === 'Escape' && findState.open) closeFind();
      return;
    }
    if (e.key === 'Tab' && !mod) {
      const cell = currentCell();
      if (cell) { e.preventDefault(); moveInTable(cell, e.shiftKey); return; }
      if (closestTag(['LI'])) { e.preventDefault(); exec(e.shiftKey ? 'outdent' : 'indent'); return; }
      e.preventDefault();
      if (!e.shiftKey) insertHTML('<span style="white-space:pre">\t</span>');
      return;
    }
    if (e.key === 'Escape' && findState.open) { closeFind(); return; }
    if ((e.key === 'Delete' || e.key === 'Backspace') && selectedImg) { e.preventDefault(); imageAction('delete'); return; }
    if (!mod) return;
    const k = e.key.toLowerCase();
    const map = {
      s: () => { session.saveNow(); ui.toast('Saved'); },
      p: printDoc,
      f: () => openFind(false),
      h: () => openFind(true),
      k: editLink,
      e: () => exec('justifyCenter'),
      l: () => exec('justifyLeft'),
      r: () => exec('justifyRight'),
      j: () => exec('justifyFull'),
      o: openFileMenu,
    };
    if (e.altKey && ['1', '2', '3'].includes(e.key)) { e.preventDefault(); setBlockStyle('h' + (+e.key + 1)); return; }
    if (e.shiftKey && k === 'n') { e.preventDefault(); setBlockStyle('p'); return; }
    if (!e.shiftKey && !e.altKey && ['1', '2', '5'].includes(e.key)) { e.preventDefault(); setLineSpacing({ 1: '1', 2: '2', 5: '1.5' }[e.key]); return; }
    if (e.shiftKey && (e.key === '>' || e.key === '<' || e.key === '.' || e.key === ',')) {
      e.preventDefault();
      const cur = parseFloat(fr.ribbon.controls.fontSize.value) || 11;
      const up = e.key === '>' || e.key === '.';
      const next = up ? SIZES.map(Number).find((s) => s > cur) : SIZES.map(Number).reverse().find((s) => s < cur);
      if (next) applyFontSize(next);
      return;
    }
    if (map[k] && !e.altKey) { e.preventDefault(); map[k](); }
  }

  /* ================================================================ Mount */

  function getContent() {
    if (!dom.page) return doc;
    const html = dom.page.innerHTML.replace(/ class="wd-img-on"/g, '').replace(/\s*wd-img-on/g, '');
    return Object.assign({}, doc, { html });
  }

  function mount(el) {
    fr = ui.frame('awford', {
      tabs: buildTabs(),
      onUndo: () => { dom.page.focus(); document.execCommand('undo'); afterChange(); },
      onRedo: () => { dom.page.focus(); document.execCommand('redo'); afterChange(); },
      onRename: (n) => { session.rename(n); fr.setName(n); },
      onFile: openFileMenu,
    });
    el.append(fr.root);
    session = new DocSession('awford', { getContent, onState: (s) => fr.setSaveState(s) });
    appApi = { type: 'awford', session, frame: fr, blank: () => blankDoc(), load, reload, setReadOnly };

    dom.page = h('div', { class: 'wd-page', contenteditable: 'true', spellcheck: 'true', role: 'textbox', 'aria-multiline': 'true', 'aria-label': 'Document' });
    dom.canvas = h('div', { class: 'wd-canvas' }, dom.page);

    // Image toolbar
    const ib = (label, fn, title) => {
      const b = h('button', { type: 'button', class: 'wd-imgbtn', title: title || label }, label);
      b.addEventListener('mousedown', (e) => e.preventDefault());
      b.addEventListener('click', fn);
      return b;
    };
    const ibIcon = (name, fn, title) => {
      const b = h('button', { type: 'button', class: 'wd-imgbtn', title, 'aria-label': title }, icon(name, 16));
      b.addEventListener('mousedown', (e) => e.preventDefault());
      b.addEventListener('click', fn);
      return b;
    };
    dom.imgBar = h('div', { class: 'wd-imgbar', hidden: true, role: 'toolbar', 'aria-label': 'Picture' },
      ...[25, 50, 75, 100].map((p) => ib(p + '%', () => imageAction('size', p), 'Width ' + p + '%')),
      h('span', { class: 'wd-imgsep' }),
      ibIcon('alignLeft', () => imageAction('align', 'left'), 'Wrap text, picture on the left'),
      ibIcon('alignCenter', () => imageAction('align', 'center'), 'Centre on its own line'),
      ibIcon('alignRight', () => imageAction('align', 'right'), 'Wrap text, picture on the right'),
      ib('Inline', () => imageAction('align', 'inline'), 'In line with text'),
      h('span', { class: 'wd-imgsep' }),
      ib('Alt text', () => imageAction('alt')),
      ibIcon('trash', () => imageAction('delete'), 'Delete picture'));
    dom.canvas.append(dom.imgBar);

    // Find panel
    dom.findInput = h('input', { class: 'aw-input wd-find-in', type: 'text', id: 'wd-find', placeholder: 'Find in document', 'aria-label': 'Find' });
    dom.replaceInput = h('input', { class: 'aw-input wd-find-in', type: 'text', id: 'wd-replace', placeholder: 'Replace with', 'aria-label': 'Replace with' });
    dom.findCount = h('span', { class: 'wd-find-count', 'aria-live': 'polite' });
    dom.findCase = h('input', { type: 'checkbox', id: 'wd-find-case' });
    const prev = h('button', { type: 'button', class: 'aw-icon-btn', title: 'Previous (Shift+Enter)', 'aria-label': 'Previous match' }, icon('up', 16));
    const next = h('button', { type: 'button', class: 'aw-icon-btn', title: 'Next (Enter)', 'aria-label': 'Next match' }, icon('down', 16));
    const close = h('button', { type: 'button', class: 'aw-icon-btn', title: 'Close (Esc)', 'aria-label': 'Close find' }, icon('close', 16));
    const toggleReplace = h('button', { type: 'button', class: 'aw-icon-btn', title: 'Show replace', 'aria-label': 'Show replace' }, icon('replace', 16));
    const rOne = h('button', { type: 'button', class: 'aw-btn wd-find-btn' }, 'Replace');
    const rAll = h('button', { type: 'button', class: 'aw-btn wd-find-btn' }, 'Replace all');
    prev.addEventListener('click', () => findStep(-1));
    next.addEventListener('click', () => findStep(1));
    close.addEventListener('click', closeFind);
    toggleReplace.addEventListener('click', () => dom.find.classList.toggle('wd-find-replace'));
    rOne.addEventListener('click', replaceOne);
    rAll.addEventListener('click', replaceAll);
    dom.findInput.addEventListener('input', () => runFind(false));
    dom.findCase.addEventListener('change', () => runFind(false));
    const findKeys = (e) => {
      if (e.key === 'Escape') { e.preventDefault(); closeFind(); }
      else if (e.key === 'Enter' && e.target === dom.findInput) { e.preventDefault(); findStep(e.shiftKey ? -1 : 1); }
      else if (e.key === 'Enter' && e.target === dom.replaceInput) { e.preventDefault(); replaceOne(); }
    };
    dom.findInput.addEventListener('keydown', findKeys);
    dom.replaceInput.addEventListener('keydown', findKeys);
    dom.find = h('div', { class: 'wd-find', hidden: true, role: 'search' },
      h('div', { class: 'wd-find-row' }, toggleReplace, dom.findInput, dom.findCount, prev, next, close),
      h('div', { class: 'wd-find-row wd-find-rrow' }, h('span', { style: { width: '30px', flexShrink: 0 } }), dom.replaceInput, rOne, rAll),
      h('label', { class: 'aw-check wd-find-case', for: 'wd-find-case' }, dom.findCase, 'Match case'));

    fr.work.append(dom.canvas, dom.find);

    // Status bar
    dom.pageInfo = h('span');
    dom.wordInfo = h('button', { type: 'button', title: 'Word count' });
    dom.wordInfo.addEventListener('click', wordCountDialog);
    dom.zoomVal = h('button', { type: 'button', class: 'aw-zoom-val', title: 'Reset zoom to 100%' }, '100%');
    dom.zoomVal.addEventListener('click', () => setZoom(100));
    const zOut = h('button', { type: 'button', 'aria-label': 'Zoom out', title: 'Zoom out' }, icon('minus', 14));
    const zIn = h('button', { type: 'button', 'aria-label': 'Zoom in', title: 'Zoom in' }, icon('plus', 14));
    zOut.addEventListener('click', () => zoomStep(-1));
    zIn.addEventListener('click', () => zoomStep(1));
    fr.status.append(dom.pageInfo, dom.wordInfo, h('span', { class: 'aw-spacer' }), h('span', { class: 'aw-zoom' }, zOut, dom.zoomVal, zIn));

    // Editor events
    const page = dom.page;
    page.addEventListener('input', () => {
      if (page.querySelector('font[size="7"]')) convertFontTags();
      if (!page.firstChild) page.innerHTML = '<p><br></p>';
      session.changed();
      statusSoon();
      if (findState.open) runFind(true);
    });
    page.addEventListener('keydown', onKey);
    page.addEventListener('focus', () => {
      try {
        document.execCommand('defaultParagraphSeparator', false, 'p');
        document.execCommand('styleWithCSS', false, true);
      } catch (e) { /* ignore */ }
    });
    page.addEventListener('click', (e) => {
      const img = e.target.closest('img');
      selectImage(img && inPage(img) ? img : null);
      const a = e.target.closest('a');
      if (a && modKey(e)) { e.preventDefault(); window.open(a.href, '_blank', 'noopener'); }
    });
    page.addEventListener('mouseover', (e) => {
      const a = e.target.closest('a');
      if (a && !a.title) a.title = (Awfice.isMac ? '⌘' : 'Ctrl') + '+click to open ' + a.getAttribute('href');
    });
    page.addEventListener('paste', (e) => {
      const dt = e.clipboardData;
      if (!dt) return;
      const imgItem = [...dt.items].find((it) => it.kind === 'file' && it.type.startsWith('image/'));
      if (imgItem) {
        e.preventDefault();
        const f = imgItem.getAsFile();
        const r = new FileReader();
        r.onload = async () => {
          const img = await files.shrinkImage(r.result, 1600);
          if (img) insertHTML(`<img src="${await files.storeImage(img.src)}" alt="" style="width:${Math.min(100, Math.round(img.w / 6.24))}%">`);
        };
        r.readAsDataURL(f);
        return;
      }
      const html = dt.getData('text/html');
      if (html) {
        e.preventDefault();
        const clean = Awfice.sanitizeHTML(html.replace(/<!--StartFragment-->|<!--EndFragment-->/g, ''));
        document.execCommand('insertHTML', false, clean);
      }
    });
    page.addEventListener('drop', (e) => {
      const f = e.dataTransfer && e.dataTransfer.files[0];
      if (!f || !f.type.startsWith('image/')) return;
      e.preventDefault();
      const pos = document.caretRangeFromPoint ? document.caretRangeFromPoint(e.clientX, e.clientY) : null;
      if (pos) savedRange = pos;
      const r = new FileReader();
      r.onload = async () => {
        const img = await files.shrinkImage(r.result, 1600);
        if (img) insertHTML(`<img src="${await files.storeImage(img.src)}" alt="${escapeHTML(f.name.replace(/\.[^.]+$/, ''))}" style="width:${Math.min(100, Math.round(img.w / 6.24))}%">`);
      };
      r.readAsDataURL(f);
    });
    dom.canvas.addEventListener('scroll', () => positionImgBar(), { passive: true });
    dom.canvas.addEventListener('mousedown', (e) => {
      if (e.target === dom.canvas) { e.preventDefault(); placeCaret(dom.page, true); dom.page.focus(); }
    });
    document.addEventListener('selectionchange', () => {
      if (Awfice.currentView !== 'awford') return;
      const s = window.getSelection();
      if (s.rangeCount && inPage(s.anchorNode)) {
        savedRange = s.getRangeAt(0).cloneRange();
        syncSoon();
        statusSoon();
      }
    });
    window.addEventListener('resize', () => { if (Awfice.currentView === 'awford') positionImgBar(); });
    window.addEventListener('beforeprint', () => {
      if (Awfice.currentView === 'awford') selectImage(null);
    });
  }

  function load(content) {
    doc = Object.assign(blankDoc(), content);
    doc.page = Object.assign(blankDoc().page, content.page || {});
    dom.page.innerHTML = Awfice.sanitizeHTML(doc.html) || '<p><br></p>';
    selectImage(null);
    savedRange = null;
    if (findState.open) closeFind();
    fr.setName(session.meta.name);
    fr.setSaveState('saved');
    fr.ribbon.setValue('docFont', doc.font || FONTS[0][1], fontLabel(doc.font || FONTS[0][1]));
    fr.ribbon.setActive('spell', true);
    dom.page.spellcheck = true;
    applyPage();
    dom.canvas.scrollTop = 0;
    // Shrink the page on narrow screens so the whole width is visible.
    requestAnimationFrame(() => {
      const p = PAGE[doc.page.size];
      const w = doc.page.orientation === 'landscape' ? p.h : p.w;
      if (dom.canvas.clientWidth && dom.canvas.clientWidth < w * (doc.zoom / 100) + 40) fitWidth();
    });
  }

  async function activate(docId) {
    if (!(await Awfice.activateDoc(appApi, docId))) return;
    if (readOnly) { updateStatus(); return; }
    dom.page.focus({ preventScroll: true });
    if (!savedRange) placeCaret(dom.page.firstElementChild || dom.page, false);
    else restoreSel();
    syncRibbon();
    updateStatus();
  }

  /* Someone else is editing: the page can be read, searched and printed. */
  function setReadOnly(on) {
    readOnly = !!on;
    dom.page.contentEditable = readOnly ? 'false' : 'true';
    if (readOnly) { selectImage(null); dom.find.classList.remove('wd-find-replace'); }
  }

  /* Shows a newer copy of the document without losing the reader's place. */
  function reload(content) {
    const top = dom.canvas.scrollTop;
    load(content);
    dom.canvas.scrollTop = top;
    requestAnimationFrame(() => { dom.canvas.scrollTop = top; });
    updateStatus();
  }

  /* ================================================================ Templates */

  const today = () => new Date().toLocaleDateString(undefined, { year: 'numeric', month: 'long', day: 'numeric' });

  const WELCOME = () => `
    <h1>Welcome to Awfice</h1>
    <p>Awfice is a small office suite that runs entirely in your browser. This sample document is yours to edit, so try things out: everything saves automatically.</p>
    <h2>Three apps, one place</h2>
    <table class="wd-table"><tbody>
      <tr><th>App</th><th>What it’s for</th><th>Try this</th></tr>
      <tr><td><b>Awford</b></td><td>Letters, reports and notes</td><td>Select a word and press ${Awfice.isMac ? '⌘' : 'Ctrl'}+B</td></tr>
      <tr><td><b>Awfxel</b></td><td>Budgets, lists and formulas</td><td>Type <code>=SUM(B5:B11)</code> in a cell</td></tr>
      <tr><td><b>AwferPoint</b></td><td>Slides and slide shows</td><td>Press Present to play the sample deck</td></tr>
    </tbody></table>
    <h2>Things to try in Awford</h2>
    <ul>
      <li>Pick a <b>style</b> on the Home tab, such as Heading 1 or Quote.</li>
      <li>Insert a <b>table</b>, <b>picture</b> or <b>link</b> from the Insert tab.</li>
      <li>Press ${Awfice.isMac ? '⌘' : 'Ctrl'}+F to <b>find and replace</b> text.</li>
      <li>Change the paper size and margins on the <b>Layout</b> tab.</li>
      <li>Download a <b>.doc</b> copy from the File menu to open in other word processors.</li>
    </ul>
    <blockquote>Good writing is rewriting. The undo button is in the top bar.</blockquote>
    <h3>Keyboard shortcuts</h3>
    <ol>
      <li><b>${kbd('Ctrl+Alt+1')}</b> to <b>${kbd('Ctrl+Alt+3')}</b>: headings 1 to 3</li>
      <li><b>${kbd('Ctrl+E')}</b>, <b>${kbd('Ctrl+L')}</b>, <b>${kbd('Ctrl+R')}</b>, <b>${kbd('Ctrl+J')}</b>: centre, left, right, justify</li>
      <li><b>${kbd('Ctrl+Shift+>')}</b>: make the text bigger</li>
    </ol>`;

  const LETTER = () => `
    <p>[Your name]<br>[Street address]<br>[City, postcode]<br>[Email] · [Phone]</p>
    <p>${today()}</p>
    <p>[Recipient name]<br>[Title]<br>[Company]<br>[Address]</p>
    <p>Dear [Recipient name],</p>
    <p>I’m writing to apply for the [job title] role at [Company]. In my current position at [Current employer], I [one result you’re proud of, with a number if you have one].</p>
    <p>What draws me to [Company] is [something specific about the team, product or mission]. I’d bring [two or three strengths that match the role], and I’m keen to [what you’d like to work on].</p>
    <p>Thank you for considering my application. I’d welcome the chance to talk about how I could help, and I’m available at your convenience.</p>
    <p>Yours sincerely,</p>
    <p><br></p>
    <p>[Your name]</p>`;

  const NOTES = () => `
    <h1>Team meeting</h1>
    <p><b>Date:</b> ${today()} &nbsp; <b>Time:</b> 10:00–10:45 &nbsp; <b>Location:</b> Room 3 / video call</p>
    <p><b>Attendees:</b> [Names]</p>
    <h2>Agenda</h2>
    <ol><li>Updates since last week</li><li>Decisions needed</li><li>Next steps</li></ol>
    <h2>Notes</h2>
    <ul><li>[Key point]</li><li>[Key point]</li></ul>
    <h2>Decisions</h2>
    <ul><li>[What was decided and why]</li></ul>
    <h2>Action items</h2>
    <table class="wd-table"><tbody>
      <tr><th>Action</th><th>Owner</th><th>Due</th></tr>
      <tr><td>[Task]</td><td>[Name]</td><td>[Date]</td></tr>
      <tr><td>[Task]</td><td>[Name]</td><td>[Date]</td></tr>
    </tbody></table>`;

  const pageThumb = (body) => `<svg viewBox="0 0 120 90" xmlns="http://www.w3.org/2000/svg"><rect width="120" height="90" fill="var(--canvas)"/><rect x="30" y="6" width="60" height="84" rx="1.5" fill="#ffffff" stroke="#d9dde6"/>${body}</svg>`;
  const lines = (y0, n, step, widths, color) => Array.from({ length: n }, (_, i) => `<rect x="38" y="${y0 + i * step}" width="${widths[i % widths.length]}" height="2" rx="1" fill="${color || '#c6ccd8'}"/>`).join('');

  const templates = [
    { id: 'blank', name: 'Blank document', thumb: pageThumb(''), build: () => blankDoc() },
    { id: 'letter', name: 'Cover letter', docName: 'Cover letter', description: 'A one-page job application letter',
      thumb: pageThumb(lines(13, 3, 4, [20, 24, 18]) + lines(30, 2, 4, [22, 18]) + lines(42, 7, 4.5, [44, 42, 44, 40, 44, 30, 44]) + lines(78, 1, 4, [16])),
      build: () => blankDoc(LETTER().replace(/\n\s+/g, '')) },
    { id: 'notes', name: 'Meeting notes', docName: 'Meeting notes', description: 'Agenda, decisions and action items',
      thumb: pageThumb('<rect x="38" y="13" width="30" height="4" rx="1.5" fill="#1a2030"/>' + lines(21, 1, 4, [40]) + '<rect x="38" y="29" width="18" height="2.5" rx="1" fill="#2f5bd3"/>' + lines(34, 3, 4, [30, 26, 22]) + '<rect x="38" y="50" width="18" height="2.5" rx="1" fill="#2f5bd3"/>' + lines(55, 2, 4, [34, 28]) + '<rect x="38" y="66" width="44" height="13" fill="none" stroke="#b8c0cf" stroke-width="0.8"/><path d="M38 70.3h44M38 74.6h44M60 66v13M71 66v13" stroke="#b8c0cf" stroke-width="0.8"/>'),
      build: () => blankDoc(NOTES().replace(/\n\s+/g, '')) },
    { id: 'welcome', name: 'Welcome tour', docName: 'Welcome to Awfice', sample: true, sampleName: 'Welcome to Awfice', description: 'A short tour of what Awfice can do',
      thumb: pageThumb('<rect x="38" y="14" width="34" height="4" rx="1.5" fill="#1a2030"/>' + lines(23, 3, 5, [44, 40, 30]) + '<rect x="38" y="41" width="22" height="3" rx="1" fill="#2f5bd3"/><rect x="38" y="47" width="44" height="14" fill="none" stroke="#b8c0cf" stroke-width="0.8"/><path d="M38 51.7h44M38 56.3h44M53 47v14M67 47v14" stroke="#b8c0cf" stroke-width="0.8"/>' + lines(66, 3, 5, [40, 44, 36])),
      build: () => blankDoc(WELCOME().replace(/\n\s+/g, '')) },
  ];

  Awfice.register('awford', {
    mount,
    activate,
    deactivate() { if (findState.open) closeFind(); selectImage(null); Awfice.deactivateDoc(appApi); },
    flush() { if (session) session.flush(); },
    unsaved: () => !!(session && session.unsaved),
    blank: () => blankDoc(),
    templates,
    importData,
    downloadNative,
  });
})();
