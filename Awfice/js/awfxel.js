/* Awfxel: the Awfice spreadsheet.
   Grid with formulas (see formula.js), formatting, multiple sheets,
   fill handle, copy/paste, sorting, charts, CSV import/export. */
(function () {
  'use strict';
  const { h, icon, store, ui, files, History, DocSession, modKey, kbd } = Awfice;
  const F = window.AwfFormula;

  const COL_W = 100;
  const HEAD_W = 46;
  const MIN_ROWS = 100;
  const MIN_COLS = 26;
  const TALL_ROWS = 2000;
  // Validated categorical order (dataviz reference palette, light steps:
  // charts always sit on a white chart surface).
  const SERIES = ['#257de0', '#f47230', '#00b894', '#f2a600', '#ee7fac', '#008a17', '#6a4ce2', '#ec4647'];
  const CHART_INK = '#191919';
  const CHART_INK_2 = '#666666';
  const CHART_GRID = '#ebebeb';
  const CHART_BASE = '#bdbdbd';
  const CHART_FONT = '"Segoe UI", system-ui, -apple-system, Roboto, Arial, sans-serif';

  let book = null;
  let fr = null;
  let session = null;
  const history = new History(60);
  let evaluator = null;
  const sel = { r: 0, c: 0, ar: 0, ac: 0 }; // (ar,ac) active cell, (r,c) far corner
  let editing = null;
  let clip = null;
  let tds = [];
  let colHeads = [];
  let rowHeads = [];
  const dom = {};
  let mounted = false;
  let chartViews = new Map();
  let selectedChart = null;
  const EMPTY = {};

  const sheet = () => book.sheets[book.active];
  let readOnly = false; // someone else is editing (shared mode)
  let appApi = null;

  /* In view-only mode, changes are refused with a gentle reminder. */
  function editable() {
    if (!readOnly) return true;
    if (!editable.warned || Date.now() - editable.warned > 4000) {
      editable.warned = Date.now();
      ui.toast('Someone else is editing this workbook, so it’s view only for you.');
    }
    return false;
  }

  /* ================================================================ Model */

  function blankSheet(name) { return { name, rows: MIN_ROWS, cols: MIN_COLS, cells: {}, colW: {}, charts: [] }; }
  function blankBook() { return { format: 'awfxel', version: 1, sheets: [blankSheet('Sheet1')], active: 0, view: { gridlines: true, formulas: false } }; }

  function normalizeBook(b) {
    if (!b || !Array.isArray(b.sheets) || !b.sheets.length) return null;
    b.format = 'awfxel';
    b.version = 1;
    b.view = Object.assign({ gridlines: true, formulas: false }, b.view || {});
    b.sheets.forEach((s, i) => {
      s.name = String(s.name || 'Sheet' + (i + 1));
      s.cells = s.cells || {};
      s.colW = s.colW || {};
      s.charts = s.charts || [];
      let maxR = 0, maxC = 0;
      for (const k of Object.keys(s.cells)) {
        const p = F.parseCellName(k);
        if (!p) { delete s.cells[k]; continue; }
        maxR = Math.max(maxR, p.r); maxC = Math.max(maxC, p.c);
      }
      s.rows = Math.max(s.rows || 0, MIN_ROWS, maxR + 20);
      // Tall sheets (big imports) skip the empty padding columns so the
      // grid stays quick to draw; Insert › Columns adds more.
      const minCols = s.rows > TALL_ROWS ? Math.max(8, maxC + 3) : MIN_COLS;
      s.cols = Math.max(s.cols || 0, minCols, maxC + 2);
    });
    b.active = Math.min(Math.max(0, b.active || 0), b.sheets.length - 1);
    return b;
  }

  const keyOf = (r, c) => F.cellName(c, r);
  function getCell(r, c, s) { return (s || sheet()).cells[keyOf(r, c)]; }
  function ensureCell(r, c) {
    const cells = sheet().cells;
    const k = keyOf(r, c);
    return cells[k] || (cells[k] = {});
  }
  function tidy(r, c, s) {
    const sh = s || sheet();
    const k = keyOf(r, c);
    const cell = sh.cells[k];
    if (!cell) return;
    if (cell.s) {
      for (const p of Object.keys(cell.s)) if (cell.s[p] == null || cell.s[p] === false || cell.s[p] === '') delete cell.s[p];
      if (!Object.keys(cell.s).length) delete cell.s;
    }
    if (cell.v == null || cell.v === '') delete cell.v;
    if (cell.v == null && !cell.s) delete sh.cells[k];
  }
  function rawOf(r, c) { const cell = getCell(r, c); return cell && cell.v != null ? String(cell.v) : ''; }
  function setRaw(r, c, v) { ensureSize(r, c); const cell = ensureCell(r, c); cell.v = v; tidy(r, c); }
  function styleOf(r, c) { const cell = getCell(r, c); return (cell && cell.s) || EMPTY; }
  function valueAt(r, c) { return evaluator.value(book.active, c, r); }
  function range() {
    return { r1: Math.min(sel.ar, sel.r), c1: Math.min(sel.ac, sel.c), r2: Math.max(sel.ar, sel.r), c2: Math.max(sel.ac, sel.c) };
  }
  function colWidth(c, s) { return (s || sheet()).colW[c] || COL_W; }
  function ensureSize(r, c) {
    const s = sheet();
    let grew = false;
    if (r >= s.rows) { s.rows = r + 20; grew = true; }
    if (c >= s.cols) { s.cols = c + 1; grew = true; }
    if (grew) dom.needsRebuild = true;
  }
  function usedRange(s) {
    const sh = s || sheet();
    let r2 = -1, c2 = -1;
    for (const [k, cell] of Object.entries(sh.cells)) {
      if (cell.v == null || cell.v === '') continue;
      const p = F.parseCellName(k);
      if (p.r > r2) r2 = p.r;
      if (p.c > c2) c2 = p.c;
    }
    return r2 < 0 ? null : { r1: 0, c1: 0, r2, c2 };
  }

  function snapshot() { history.push(JSON.stringify(book)); updateUndo(); }

  /* ================================================================ Rendering */

  function buildGrid() {
    const s = sheet();
    const table = document.createElement('table');
    table.className = 'xl-grid' + (book.view.gridlines ? '' : ' xl-nogrid');
    const colgroup = document.createElement('colgroup');
    const headCol = document.createElement('col');
    headCol.style.width = HEAD_W + 'px';
    colgroup.append(headCol);
    let total = HEAD_W;
    for (let c = 0; c < s.cols; c++) {
      const col = document.createElement('col');
      const w = colWidth(c);
      col.style.width = w + 'px';
      total += w;
      colgroup.append(col);
    }
    table.style.width = total + 'px';
    table.append(colgroup);

    const thead = document.createElement('thead');
    const hr = document.createElement('tr');
    const corner = document.createElement('th');
    corner.className = 'xl-corner';
    corner.title = 'Select all';
    hr.append(corner);
    colHeads = [];
    for (let c = 0; c < s.cols; c++) {
      const th = document.createElement('th');
      th.className = 'xl-colh';
      th._c = c;
      th.textContent = F.indexToCol(c);
      const grip = document.createElement('span');
      grip.className = 'xl-resize';
      grip._c = c;
      th.append(grip);
      hr.append(th);
      colHeads.push(th);
    }
    thead.append(hr);
    table.append(thead);

    // One HTML string is much faster than creating each cell separately,
    // which matters for big imported sheets.
    const tbody = document.createElement('tbody');
    // Cells get their inner box only once they have something to show.
    const cellsHTML = '<td></td>'.repeat(s.cols);
    const parts = new Array(s.rows);
    for (let r = 0; r < s.rows; r++) parts[r] = '<tr><th class="xl-rowh">' + (r + 1) + '</th>' + cellsHTML + '</tr>';
    tbody.innerHTML = parts.join('');
    tds = [];
    rowHeads = [];
    let r = 0;
    for (let tr = tbody.firstElementChild; tr; tr = tr.nextElementSibling, r++) {
      const th = tr.firstElementChild;
      th._r = r;
      rowHeads.push(th);
      const row = new Array(s.cols);
      let c = 0;
      for (let td = th.nextElementSibling; td; td = td.nextElementSibling, c++) { td._r = r; td._c = c; row[c] = td; }
      tds.push(row);
    }
    table.append(tbody);

    dom.table && dom.table.remove();
    dom.table = table;
    dom.thead = thead;
    dom.colgroup = colgroup;
    dom.sheetEl.prepend(table);
    dom.moreRows.style.top = '';
    dom.needsRebuild = false;
    selectedChart = null;
    rebuildCharts();
  }

  function displayFor(r, c, cell) {
    const v = valueAt(r, c);
    if (book.view.formulas && cell && F.isFormula(cell.v)) return { v, text: cell.v };
    const s = (cell && cell.s) || EMPTY;
    let hint = null;
    if (cell && cell.v != null) {
      if (F.isFormula(cell.v)) { const e = F.getAst(cell.v.slice(1)); hint = e.ast ? F.resultHint(e.ast) : null; }
      else hint = F.literalHint(cell.v);
    }
    return { v, text: F.formatValue(v, s, hint) };
  }

  function renderAll() {
    if (dom.needsRebuild) buildGrid();
    const s = sheet();
    const rows = s.rows, cols = s.cols;
    const disp = new Array(rows);
    for (let r = 0; r < rows; r++) {
      const row = new Array(cols);
      for (let c = 0; c < cols; c++) {
        const cell = s.cells[keyOf(r, c)];
        row[c] = cell ? { cell, ...displayFor(r, c, cell) } : null;
      }
      disp[r] = row;
    }
    for (let r = 0; r < rows; r++) {
      for (let c = 0; c < cols; c++) {
        const d = disp[r][c];
        let spill = 0;
        if (d && d.text && !book.view.formulas) {
          const st = (d.cell.s) || EMPTY;
          const align = st.align || autoAlign(d.v);
          if (align === 'left' && !st.wrap && typeof d.v === 'string') {
            let w = colWidth(c);
            for (let k = c + 1; k < cols && k < c + 12; k++) {
              const n = disp[r][k];
              if (n && n.cell.v != null && n.cell.v !== '') break;
              w += colWidth(k);
            }
            if (w > colWidth(c)) spill = w;
          }
        }
        paintCell(r, c, d, spill);
      }
    }
  }

  function autoAlign(v) {
    if (typeof v === 'number') return 'right';
    if (typeof v === 'boolean' || F.isErr(v)) return 'center';
    return 'left';
  }

  function paintCell(r, c, d, spill) {
    const td = tds[r][c];
    const s = d && d.cell.s ? d.cell.s : EMPTY;
    const text = d ? d.text : '';
    const sig = d ? text + '\u0001' + (d.cell.s ? JSON.stringify(s) : '') + '\u0001' + typeof d.v + (F.isErr(d.v) ? 'e' : '') + '\u0001' + spill : '';
    if (td._sig === sig) return;
    // A brand-new cell that stays empty needs no styling at all.
    if (td._sig === undefined && sig === '') { td._sig = ''; return; }
    td._sig = sig;
    let div = td.firstChild;
    if (!div) { div = document.createElement('div'); div.className = 'xl-c'; td.append(div); }
    div.textContent = text;
    const st = td.style;
    st.fontWeight = s.b ? '700' : '';
    st.fontStyle = s.i ? 'italic' : '';
    st.textDecoration = [s.u ? 'underline' : '', s.st ? 'line-through' : ''].join(' ').trim();
    st.color = s.color || '';
    st.backgroundColor = s.bg || '';
    st.fontSize = s.fs ? s.fs + 'px' : '';
    st.textAlign = s.align || (d ? autoAlign(d.v) : '');
    td.classList.toggle('xl-wrap', !!s.wrap);
    td.classList.toggle('xl-b-all', s.border === 'all');
    td.classList.toggle('xl-b-bottom', s.border === 'bottom');
    td.classList.toggle('xl-b-outline', s.border === 'outline');
    td.classList.toggle('xl-err', !!(d && F.isErr(d.v)));
    td.classList.toggle('xl-spill', spill > 0);
    div.style.width = spill > 0 ? spill - 8 + 'px' : '';
  }

  function rectOf(r1, c1, r2, c2) {
    const s = sheet();
    r1 = Math.max(0, Math.min(r1, s.rows - 1)); r2 = Math.max(0, Math.min(r2, s.rows - 1));
    c1 = Math.max(0, Math.min(c1, s.cols - 1)); c2 = Math.max(0, Math.min(c2, s.cols - 1));
    const a = tds[r1][c1], b = tds[r2][c2];
    return { left: a.offsetLeft, top: a.offsetTop, width: b.offsetLeft + b.offsetWidth - a.offsetLeft, height: b.offsetTop + b.offsetHeight - a.offsetTop };
  }
  function place(el, rc) {
    el.style.left = rc.left + 'px';
    el.style.top = rc.top + 'px';
    el.style.width = rc.width + 'px';
    el.style.height = rc.height + 'px';
  }

  let lastHl = { r1: -1, r2: -1, c1: -1, c2: -1 };
  function drawSelection() {
    const { r1, c1, r2, c2 } = range();
    place(dom.selBox, rectOf(r1, c1, r2, c2));
    place(dom.activeBox, rectOf(sel.ar, sel.ac, sel.ar, sel.ac));
    dom.selBox.classList.toggle('xl-multi', r1 !== r2 || c1 !== c2);
    if (lastHl.r1 !== r1 || lastHl.r2 !== r2 || lastHl.c1 !== c1 || lastHl.c2 !== c2) {
      for (let c = Math.max(0, lastHl.c1); c <= lastHl.c2 && c < colHeads.length; c++) colHeads[c].classList.remove('xl-hl');
      for (let r = Math.max(0, lastHl.r1); r <= lastHl.r2 && r < rowHeads.length; r++) rowHeads[r].classList.remove('xl-hl');
      for (let c = c1; c <= c2 && c < colHeads.length; c++) colHeads[c].classList.add('xl-hl');
      for (let r = r1; r <= r2 && r < rowHeads.length; r++) rowHeads[r].classList.add('xl-hl');
      lastHl = { r1, r2, c1, c2 };
    }
    if (clip && clip.si === book.active) { dom.clipBox.hidden = false; place(dom.clipBox, rectOf(clip.r1, clip.c1, clip.r2, clip.c2)); }
    else dom.clipBox.hidden = true;
  }

  function afterSelect() {
    drawSelection();
    const { r1, c1, r2, c2 } = range();
    dom.nameBox.value = F.rangeName(c1, r1, c2, r2);
    if (!editing) dom.fx.value = rawOf(sel.ar, sel.ac);
    syncRibbon();
    updateStatus();
  }

  function scrollToCell(r, c) {
    const td = tds[r] && tds[r][c];
    if (!td) return;
    const wrap = dom.wrap;
    const headH = dom.thead.offsetHeight;
    const left = td.offsetLeft, top = td.offsetTop;
    const right = left + td.offsetWidth, bottom = top + td.offsetHeight;
    if (left - HEAD_W < wrap.scrollLeft) wrap.scrollLeft = left - HEAD_W;
    else if (right > wrap.scrollLeft + wrap.clientWidth) wrap.scrollLeft = right - wrap.clientWidth;
    if (top - headH < wrap.scrollTop) wrap.scrollTop = top - headH;
    else if (bottom > wrap.scrollTop + wrap.clientHeight) wrap.scrollTop = bottom - wrap.clientHeight;
  }

  function select(r, c, extend) {
    const s = sheet();
    r = Math.max(0, Math.min(r, s.rows - 1));
    c = Math.max(0, Math.min(c, s.cols - 1));
    if (extend) { sel.r = r; sel.c = c; }
    else { sel.ar = sel.r = r; sel.ac = sel.c = c; }
    afterSelect();
    scrollToCell(r, c);
  }

  function changed() {
    evaluator = F.createEvaluator(book);
    renderAll();
    drawCharts();
    afterSelect();
    session.changed();
    updateUndo();
    renderSheetTabs();
  }

  function updateUndo() { if (fr) fr.setUndo(history.canUndo, history.canRedo); }

  /* ================================================================ Status bar */

  function updateStatus() {
    const { r1, c1, r2, c2 } = range();
    dom.mode.textContent = editing ? (pointable() ? 'Point' : editing.mode === 'edit' ? 'Edit' : 'Enter') : 'Ready';
    let sum = 0, count = 0, nonEmpty = 0;
    if (r1 !== r2 || c1 !== c2) {
      const cells = (r2 - r1 + 1) * (c2 - c1 + 1);
      if (cells <= 20000) {
        for (let r = r1; r <= r2; r++) for (let c = c1; c <= c2; c++) {
          const cell = getCell(r, c);
          if (!cell || cell.v == null) continue;
          nonEmpty++;
          const v = valueAt(r, c);
          if (typeof v === 'number') { sum += v; count++; }
        }
      }
    }
    const fmt = (n) => F.formatValue(n, { fmt: 'number', dec: Math.abs(n) >= 1000 || Number.isInteger(n) ? (Number.isInteger(n) ? 0 : 2) : 2 });
    dom.stats.textContent = count ? `Average: ${fmt(sum / count)}    Count: ${nonEmpty}    Sum: ${fmt(sum)}` : nonEmpty > 1 ? `Count: ${nonEmpty}` : '';
  }

  /* ================================================================ Editing */

  function activeInput() { return editing && editing.input === 'fx' ? dom.fx : dom.editor; }

  function startEdit(initial, mode, fromBar) {
    if (!editable()) return;
    if (editing) return;
    const r = sel.ar, c = sel.ac;
    scrollToCell(r, c);
    const raw = rawOf(r, c);
    editing = { r, c, mode: mode || 'edit', original: raw, si: book.active, input: fromBar ? 'fx' : 'cell', point: null };
    const ed = dom.editor;
    const value = initial != null ? initial : raw;
    ed.value = value;
    dom.fx.value = value;
    const s = styleOf(r, c);
    ed.style.fontWeight = s.b ? '700' : '';
    ed.style.fontStyle = s.i ? 'italic' : '';
    ed.style.fontSize = s.fs ? s.fs + 'px' : '';
    ed.style.textAlign = F.isFormula(value) ? 'left' : (s.align || 'left');
    ed.hidden = false;
    positionEditor();
    if (!fromBar) {
      ed.focus({ preventScroll: true });
      const end = ed.value.length;
      ed.setSelectionRange(end, end);
    }
    dom.clipBox.hidden = true;
    refreshEditDecor();
    updateStatus();
  }

  const measureCtx = document.createElement('canvas').getContext('2d');
  function textWidth(text, font) { measureCtx.font = font; return measureCtx.measureText(text).width; }

  function positionEditor() {
    if (!editing) return;
    const rc = rectOf(editing.r, editing.c, editing.r, editing.c);
    const ed = dom.editor;
    const cs = getComputedStyle(ed);
    const need = textWidth(ed.value + 'MM', cs.font) + 8;
    const maxW = Math.max(rc.width, dom.wrap.scrollLeft + dom.wrap.clientWidth - rc.left - 4);
    ed.style.left = rc.left + 'px';
    ed.style.top = rc.top + 'px';
    ed.style.height = rc.height + 'px';
    ed.style.width = Math.min(maxW, Math.max(rc.width, need)) + 'px';
  }

  function endEdit() {
    editing = null;
    dom.editor.hidden = true;
    dom.refLayer.textContent = '';
    dom.fx.value = rawOf(sel.ar, sel.ac);
    updateStatus();
  }

  function normalizeFormula(v) {
    let toks;
    try { toks = F.tokenize(v.slice(1)); } catch (e) { return v; }
    // Close unbalanced parentheses.
    let depth = 0;
    for (const t of toks) { if (t.t === 'lp' || t.t === 'func') depth += t.t === 'lp' ? 1 : 0; if (t.t === 'rp') depth--; }
    let body = v.slice(1);
    // Upper-case function names and references.
    let out = '', last = 0;
    for (const t of toks) {
      if (t.t === 'func' || t.t === 'bool' || ((t.t === 'ref' || t.t === 'range') && !t.sheetText)) {
        out += body.slice(last, t.s) + body.slice(t.s, t.e).toUpperCase();
        last = t.e;
      } else if (t.t === 'ref' || t.t === 'range') {
        out += body.slice(last, t.s + t.sheetText.length) + body.slice(t.s + t.sheetText.length, t.e).toUpperCase();
        last = t.e;
      }
    }
    body = out + body.slice(last);
    if (depth > 0) body += ')'.repeat(depth);
    return '=' + body;
  }

  function commitEdit(dr, dc) {
    if (!editing) return;
    const { r, c, original, si } = editing;
    let v = activeInput().value;
    endEdit();
    if (book.active !== si) switchSheet(si);
    if (v !== original) {
      snapshot();
      if (F.isFormula(v)) v = normalizeFormula(v);
      setRaw(r, c, v);
      // Typed "$12" or "45%" picks up a matching number format.
      const cell = getCell(r, c);
      if (cell && cell.v && !F.isFormula(cell.v) && (!cell.s || !cell.s.fmt)) {
        const t = String(cell.v).trim();
        if (/^-?[$€£¥]/.test(t) && F.parseNumberText(t) != null) { cell.s = Object.assign({}, cell.s, { fmt: 'currency' }); }
        else if (/%$/.test(t) && F.parseNumberText(t) != null) { cell.s = Object.assign({}, cell.s, { fmt: 'percent' }); }
      }
      changed();
    }
    if (dr || dc) select(sel.ar + (dr || 0), sel.ac + (dc || 0));
    focusGrid();
  }

  function cancelEdit() {
    if (!editing) return;
    endEdit();
    focusGrid();
  }

  function pointable() {
    if (!editing) return false;
    const ed = activeInput();
    const v = ed.value;
    if (v[0] !== '=') return false;
    const pos = ed.selectionStart;
    if (editing.point && editing.point.end === pos && ed.selectionEnd === pos) return true;
    const before = v.slice(0, pos).replace(/\s+$/, '');
    return /[=(,;+\-*/^&<>:]$/.test(before);
  }

  function insertRef(text) {
    const ed = activeInput();
    const v = ed.value;
    let s = ed.selectionStart;
    const e = ed.selectionEnd;
    if (editing.point && editing.point.end === s && s === e) s = editing.point.start;
    ed.value = v.slice(0, s) + text + v.slice(e);
    const end = s + text.length;
    ed.setSelectionRange(end, end);
    editing.point = { start: s, end };
    (ed === dom.editor ? dom.fx : dom.editor).value = ed.value;
    positionEditor();
    refreshEditDecor();
  }

  function refreshEditDecor() {
    dom.refLayer.textContent = '';
    if (!editing) return;
    const v = activeInput().value;
    const refs = F.references(v);
    const name = sheet().name.toLowerCase();
    let i = 0;
    for (const ref of refs) {
      const color = SERIES[i++ % SERIES.length];
      if (ref.sheet && ref.sheet.toLowerCase() !== name) continue;
      if (ref.r1 >= sheet().rows || ref.c1 >= sheet().cols) continue;
      const box = h('div', { class: 'xl-refbox', style: { borderColor: color, background: color + '14' } });
      place(box, rectOf(ref.r1, ref.c1, ref.r2, ref.c2));
      dom.refLayer.append(box);
    }
    updateStatus();
  }

  function onEditorKey(e) {
    if (!editing) return;
    const input = e.target;
    if (e.key === 'Enter' && !e.isComposing) { e.preventDefault(); commitEdit(e.shiftKey ? -1 : 1, 0); return; }
    if (e.key === 'Tab') { e.preventDefault(); commitEdit(0, e.shiftKey ? -1 : 1); return; }
    if (e.key === 'Escape') { e.preventDefault(); cancelEdit(); return; }
    if (e.key.startsWith('Arrow') && editing.mode === 'enter' && input === dom.editor && !e.shiftKey) {
      if (input.value[0] === '=') {
        if (pointable()) {
          e.preventDefault();
          const p = editing.point ? F.parseCellName(input.value.slice(editing.point.start, editing.point.end).split(':')[0]) : { r: editing.r, c: editing.c };
          const base = p || { r: editing.r, c: editing.c };
          const d = { ArrowUp: [-1, 0], ArrowDown: [1, 0], ArrowLeft: [0, -1], ArrowRight: [0, 1] }[e.key];
          const nr = Math.max(0, base.r + d[0]), nc = Math.max(0, base.c + d[1]);
          insertRef(F.cellName(nc, nr));
        }
        return;
      }
      e.preventDefault();
      const d = { ArrowUp: [-1, 0], ArrowDown: [1, 0], ArrowLeft: [0, -1], ArrowRight: [0, 1] }[e.key];
      commitEdit(d[0], d[1]);
      return;
    }
    if (e.key === 'F2') { e.preventDefault(); editing.mode = editing.mode === 'edit' ? 'enter' : 'edit'; updateStatus(); }
  }

  function onEditorInput(e) {
    if (!editing) return;
    editing.point = null;
    const other = e.target === dom.editor ? dom.fx : dom.editor;
    other.value = e.target.value;
    if (e.target === dom.editor) positionEditor();
    refreshEditDecor();
  }

  function focusGrid() { if (dom.wrap && document.activeElement !== dom.wrap) dom.wrap.focus({ preventScroll: true }); }

  /* ================================================================ Mutations */

  function forEachSelected(fn) {
    const { r1, c1, r2, c2 } = range();
    for (let r = r1; r <= r2; r++) for (let c = c1; c <= c2; c++) fn(r, c);
  }

  function setStyle(patch) {
    if (!editable()) return;
    if (editing) commitEdit();
    snapshot();
    forEachSelected((r, c) => {
      const cell = ensureCell(r, c);
      cell.s = Object.assign({}, cell.s, patch);
      tidy(r, c);
    });
    changed();
    focusGrid();
  }

  function toggleStyle(key) { setStyle({ [key]: !styleOf(sel.ar, sel.ac)[key] }); }

  function clearRange(what) {
    if (!editable()) return;
    if (editing) cancelEdit();
    snapshot();
    forEachSelected((r, c) => {
      const cell = getCell(r, c);
      if (!cell) return;
      if (what === 'contents' || what === 'all') delete cell.v;
      if (what === 'formats' || what === 'all') delete cell.s;
      tidy(r, c);
    });
    changed();
  }

  function stepDecimals(delta) {
    if (!editable()) return;
    const cell = getCell(sel.ar, sel.ac);
    const s = styleOf(sel.ar, sel.ac);
    let dec = s.dec;
    if (dec == null) {
      const fmt = s.fmt || 'general';
      if (fmt === 'number' || fmt === 'currency') dec = 2;
      else if (fmt === 'percent') dec = 0;
      else {
        const v = cell ? valueAt(sel.ar, sel.ac) : 0;
        const t = typeof v === 'number' ? F.formatValue(v, {}) : '0';
        dec = t.includes('.') ? t.split('.')[1].length : 0;
      }
    }
    setStyle({ dec: Math.max(0, Math.min(10, dec + delta)) });
  }

  /* ---------- structure: rows & columns */

  function adjustAll(op) {
    const target = sheet().name;
    for (const s of book.sheets) {
      for (const cell of Object.values(s.cells)) {
        if (F.isFormula(cell.v)) cell.v = F.adjustFormula(cell.v, op, s.name, target);
      }
      if (s.name === target) {
        for (const ch of s.charts) {
          const adj = F.adjustFormula('=' + ch.range, op, s.name, target);
          ch.range = adj.includes('#REF!') ? ch.range : adj.slice(1);
        }
      }
    }
  }

  function insertRows(at, count) {
    if (!editable()) return;
    if (editing) commitEdit();
    snapshot();
    adjustAll({ axis: 'row', index: at, count, kind: 'insert' });
    const s = sheet();
    const next = {};
    for (const [k, cell] of Object.entries(s.cells)) {
      const p = F.parseCellName(k);
      next[F.cellName(p.c, p.r >= at ? p.r + count : p.r)] = cell;
    }
    s.cells = next;
    s.rows += count;
    dom.needsRebuild = true;
    changed();
  }

  function deleteRows(at, count) {
    if (!editable()) return;
    if (editing) cancelEdit();
    snapshot();
    adjustAll({ axis: 'row', index: at, count, kind: 'delete' });
    const s = sheet();
    const next = {};
    for (const [k, cell] of Object.entries(s.cells)) {
      const p = F.parseCellName(k);
      if (p.r >= at && p.r < at + count) continue;
      next[F.cellName(p.c, p.r >= at + count ? p.r - count : p.r)] = cell;
    }
    s.cells = next;
    s.rows = Math.max(MIN_ROWS, s.rows - count);
    dom.needsRebuild = true;
    sel.r = sel.ar = Math.min(sel.ar, s.rows - 1);
    sel.c = sel.ac;
    changed();
  }

  function insertCols(at, count) {
    if (!editable()) return;
    if (editing) commitEdit();
    snapshot();
    adjustAll({ axis: 'col', index: at, count, kind: 'insert' });
    const s = sheet();
    const next = {};
    for (const [k, cell] of Object.entries(s.cells)) {
      const p = F.parseCellName(k);
      next[F.cellName(p.c >= at ? p.c + count : p.c, p.r)] = cell;
    }
    s.cells = next;
    const w = {};
    for (const [c, v] of Object.entries(s.colW)) w[+c >= at ? +c + count : c] = v;
    s.colW = w;
    s.cols += count;
    dom.needsRebuild = true;
    changed();
  }

  function deleteCols(at, count) {
    if (!editable()) return;
    if (editing) cancelEdit();
    snapshot();
    adjustAll({ axis: 'col', index: at, count, kind: 'delete' });
    const s = sheet();
    const next = {};
    for (const [k, cell] of Object.entries(s.cells)) {
      const p = F.parseCellName(k);
      if (p.c >= at && p.c < at + count) continue;
      next[F.cellName(p.c >= at + count ? p.c - count : p.c, p.r)] = cell;
    }
    s.cells = next;
    const w = {};
    for (const [c, v] of Object.entries(s.colW)) {
      const ci = +c;
      if (ci >= at && ci < at + count) continue;
      w[ci >= at + count ? ci - count : ci] = v;
    }
    s.colW = w;
    s.cols = Math.max(MIN_COLS, s.cols - count);
    dom.needsRebuild = true;
    sel.c = sel.ac = Math.min(sel.ac, s.cols - 1);
    sel.r = sel.ar;
    changed();
  }

  /* ---------- fill */

  const SERIES_LISTS = [
    ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'],
    ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'],
    ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'],
    ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'],
    ['Q1', 'Q2', 'Q3', 'Q4'],
  ];

  /* Fills `dst` (which contains `src` along one axis) from `src`. */
  function fill(src, dst, vertical) {
    const len = vertical ? src.r2 - src.r1 + 1 : src.c2 - src.c1 + 1;
    const lines = vertical ? [src.c1, src.c2] : [src.r1, src.r2];
    const start = vertical ? src.r1 : src.c1;
    const tFrom = vertical ? dst.r1 : dst.c1, tTo = vertical ? dst.r2 : dst.c2;
    const srcEnd = start + len - 1;
    for (let line = lines[0]; line <= lines[1]; line++) {
      const at = (i) => (vertical ? [i, line] : [line, i]);
      const items = [];
      for (let i = 0; i < len; i++) { const [r, c] = at(start + i); items.push({ cell: getCell(r, c), r, c }); }
      const raws = items.map((x) => (x.cell && x.cell.v != null ? String(x.cell.v) : ''));
      // Arithmetic series of plain numbers.
      const numsArr = raws.map((x) => (x !== '' && !F.isFormula(x) ? F.parseNumberText(x) : null));
      let step = null;
      if (len >= 2 && numsArr.every((n) => n != null)) {
        step = numsArr[1] - numsArr[0];
        for (let i = 2; i < len; i++) if (Math.abs(numsArr[i] - numsArr[i - 1] - step) > 1e-9) step = null;
      }
      // Named lists (months, weekdays) and "Item 1" style text.
      let listInfo = null;
      if (step == null && raws[0] && !F.isFormula(raws[0])) {
        for (const list of SERIES_LISTS) {
          const idx = list.findIndex((x) => x.toLowerCase() === raws[0].toLowerCase());
          if (idx >= 0 && raws.every((x, i) => x.toLowerCase() === list[(idx + i) % list.length].toLowerCase())) { listInfo = { list, idx }; break; }
        }
      }
      const textNum = len === 1 && raws[0] && !F.isFormula(raws[0]) && F.parseNumberText(raws[0]) == null ? /^(.*?)(\d+)$/.exec(raws[0]) : null;

      for (let t = tFrom; t <= tTo; t++) {
        if (t >= start && t <= srcEnd) continue;
        const offset = t - start;
        const k = ((offset % len) + len) % len;
        const srcItem = items[k];
        const [r, c] = at(t);
        ensureSize(r, c);
        let v;
        if (step != null) v = String(+(numsArr[0] + step * offset).toPrecision(15));
        else if (listInfo) {
          const L = listInfo.list;
          let word = L[(((listInfo.idx + offset) % L.length) + L.length) % L.length];
          if (raws[0] === raws[0].toUpperCase()) word = word.toUpperCase();
          v = word;
        } else if (textNum) v = textNum[1] + Math.max(0, parseInt(textNum[2], 10) + offset);
        else if (F.isFormula(raws[k])) {
          const shift = t - (start + k);
          v = vertical ? F.shiftFormula(raws[k], shift, 0) : F.shiftFormula(raws[k], 0, shift);
        } else v = raws[k];
        const cell = ensureCell(r, c);
        cell.v = v;
        if (srcItem.cell && srcItem.cell.s) cell.s = Object.assign({}, srcItem.cell.s); else delete cell.s;
        tidy(r, c);
      }
    }
  }

  function fillDirection(dir) {
    if (!editable()) return;
    if (editing) commitEdit();
    const { r1, c1, r2, c2 } = range();
    snapshot();
    if (dir === 'down') {
      if (r1 === r2) { if (r1 === 0) return; fill({ r1: r1 - 1, c1, r2: r1 - 1, c2 }, { r1: r1 - 1, c1, r2, c2 }, true); }
      else fill({ r1, c1, r2: r1, c2 }, { r1, c1, r2, c2 }, true);
    } else {
      if (c1 === c2) { if (c1 === 0) return; fill({ r1, c1: c1 - 1, r2, c2: c1 - 1 }, { r1, c1: c1 - 1, r2, c2 }, false); }
      else fill({ r1, c1, r2, c2: c1 }, { r1, c1, r2, c2 }, false);
    }
    changed();
  }

  /* ---------- sorting */

  function currentRegion(r, c) {
    const s = sheet();
    const filled = (rr, cc) => rr >= 0 && cc >= 0 && rr < s.rows && cc < s.cols && rawOf(rr, cc) !== '';
    let r1 = r, r2 = r, c1 = c, c2 = c;
    let grown = true;
    while (grown) {
      grown = false;
      for (let cc = c1 - 1; cc <= c2 + 1; cc++) {
        if (filled(r1 - 1, cc)) { r1--; grown = true; break; }
      }
      for (let cc = c1 - 1; cc <= c2 + 1; cc++) {
        if (filled(r2 + 1, cc)) { r2++; grown = true; break; }
      }
      for (let rr = r1 - 1; rr <= r2 + 1; rr++) {
        if (filled(rr, c1 - 1)) { c1--; grown = true; break; }
      }
      for (let rr = r1 - 1; rr <= r2 + 1; rr++) {
        if (filled(rr, c2 + 1)) { c2++; grown = true; break; }
      }
    }
    return { r1: Math.max(0, r1), c1: Math.max(0, c1), r2, c2 };
  }

  function sortSelection(desc) {
    if (!editable()) return;
    if (editing) commitEdit();
    let rg = range();
    if (rg.r1 === rg.r2 && rg.c1 === rg.c2) rg = currentRegion(sel.ar, sel.ac);
    if (rg.r2 <= rg.r1) { ui.toast('Select at least two rows to sort.'); return; }
    // Header row: first row is all text while the key column has numbers or text below.
    const keyC = Math.min(Math.max(sel.ac, rg.c1), rg.c2);
    let first = rg.r1;
    const headerLike = (() => {
      for (let c = rg.c1; c <= rg.c2; c++) { const v = valueAt(rg.r1, c); if (v != null && typeof v !== 'string') return false; }
      const below = valueAt(rg.r1 + 1, keyC);
      return typeof below === 'number' || (styleOf(rg.r1, keyC).b && !styleOf(rg.r1 + 1, keyC).b);
    })();
    if (headerLike) first++;
    const rows = [];
    for (let r = first; r <= rg.r2; r++) {
      const cells = [];
      for (let c = rg.c1; c <= rg.c2; c++) { const cell = getCell(r, c); cells.push(cell ? JSON.parse(JSON.stringify(cell)) : null); }
      rows.push({ r, cells, key: valueAt(r, keyC) });
    }
    rows.sort((a, b) => {
      const ae = a.key == null || a.key === '', be = b.key == null || b.key === '';
      if (ae || be) return ae === be ? a.r - b.r : ae ? 1 : -1;
      const cmp = F.compare(a.key, b.key);
      return (desc ? -cmp : cmp) || a.r - b.r;
    });
    snapshot();
    rows.forEach((row, i) => {
      const r = first + i;
      row.cells.forEach((cell, j) => {
        const c = rg.c1 + j;
        const k = keyOf(r, c);
        if (!cell) { delete sheet().cells[k]; return; }
        if (F.isFormula(cell.v)) cell.v = F.shiftFormula(cell.v, r - row.r, 0);
        sheet().cells[k] = cell;
      });
    });
    sel.ar = rg.r1; sel.ac = rg.c1; sel.r = rg.r2; sel.c = rg.c2;
    changed();
    ui.toast('Sorted by column ' + F.indexToCol(keyC) + (desc ? ' (Z → A)' : ' (A → Z)') + (headerLike ? ', keeping the header row' : ''));
  }

  /* ---------- AutoSum */

  function autoSum(fn) {
    if (!editable()) return;
    const name = fn || 'SUM';
    if (editing) commitEdit();
    const { r1, c1, r2, c2 } = range();
    const isNum = (r, c) => r >= 0 && c >= 0 && typeof valueAt(r, c) === 'number' && rawOf(r, c) !== '';
    if (r1 === r2 && c1 === c2) {
      let text = null;
      if (isNum(r1 - 1, c1)) {
        let top = r1 - 1;
        while (top - 1 >= 0 && isNum(top - 1, c1)) top--;
        text = F.rangeName(c1, top, c1, r1 - 1);
      } else if (isNum(r1, c1 - 1)) {
        let left = c1 - 1;
        while (left - 1 >= 0 && isNum(r1, left - 1)) left--;
        text = F.rangeName(left, r1, c1 - 1, r1);
      }
      startEdit(`=${name}(${text || ''})`, 'edit');
      if (!text) { const ed = dom.editor; ed.setSelectionRange(ed.value.length - 1, ed.value.length - 1); }
      return;
    }
    snapshot();
    if (r2 > r1) {
      for (let c = c1; c <= c2; c++) setRaw(r2 + 1, c, `=${name}(${F.rangeName(c, r1, c, r2)})`);
    } else {
      setRaw(r1, c2 + 1, `=${name}(${F.rangeName(c1, r1, c2, r1)})`);
    }
    changed();
  }

  /* ================================================================ Clipboard */

  function rangeText(rg, withHtml) {
    const lines = [];
    let html = '<table>';
    for (let r = rg.r1; r <= rg.r2; r++) {
      const vals = [];
      html += '<tr>';
      for (let c = rg.c1; c <= rg.c2; c++) {
        const cell = getCell(r, c);
        const text = cell ? displayFor(r, c, cell).text : '';
        vals.push(text.replace(/[\t\n]/g, ' '));
        if (withHtml) {
          const s = (cell && cell.s) || EMPTY;
          const css = [s.b ? 'font-weight:bold' : '', s.i ? 'font-style:italic' : '', s.color ? 'color:' + s.color : '', s.bg ? 'background:' + s.bg : '', s.align ? 'text-align:' + s.align : ''].filter(Boolean).join(';');
          html += `<td${css ? ` style="${css}"` : ''}>${Awfice.escapeHTML(text)}</td>`;
        }
      }
      html += '</tr>';
      lines.push(vals.join('\t'));
    }
    return { text: lines.join('\n'), html: html + '</table>' };
  }

  function copySelection(cut) {
    const rg = range();
    const cells = [];
    for (let r = rg.r1; r <= rg.r2; r++) {
      const row = [];
      for (let c = rg.c1; c <= rg.c2; c++) { const cell = getCell(r, c); row.push(cell ? JSON.parse(JSON.stringify(cell)) : null); }
      cells.push(row);
    }
    const t = rangeText(rg, true);
    clip = { si: book.active, ...rg, cells, text: t.text, cut: !!cut };
    drawSelection();
    return t;
  }

  function pasteInternal() {
    if (!editable()) return;
    if (!clip) return;
    const h0 = clip.cells.length, w0 = clip.cells[0].length;
    const rg = range();
    snapshot();
    // A single copied cell fills the whole selection; otherwise paste once.
    const fillAll = h0 === 1 && w0 === 1 && (rg.r2 > rg.r1 || rg.c2 > rg.c1);
    const H = fillAll ? rg.r2 - rg.r1 + 1 : h0;
    const W = fillAll ? rg.c2 - rg.c1 + 1 : w0;
    const srcSheet = book.sheets[clip.si];
    if (clip.cut && srcSheet) {
      for (let r = clip.r1; r <= clip.r2; r++) for (let c = clip.c1; c <= clip.c2; c++) delete srcSheet.cells[keyOf(r, c)];
    }
    for (let i = 0; i < H; i++) {
      for (let j = 0; j < W; j++) {
        const srcCell = clip.cells[i % h0][j % w0];
        const r = rg.r1 + i, c = rg.c1 + j;
        ensureSize(r, c);
        if (!srcCell) { delete sheet().cells[keyOf(r, c)]; continue; }
        const cell = JSON.parse(JSON.stringify(srcCell));
        if (F.isFormula(cell.v) && !clip.cut) cell.v = F.shiftFormula(cell.v, r - (clip.r1 + (i % h0)), c - (clip.c1 + (j % w0)));
        sheet().cells[keyOf(r, c)] = cell;
      }
    }
    sel.r = rg.r1 + H - 1; sel.c = rg.c1 + W - 1;
    if (clip.cut) clip = null;
    changed();
  }

  function pasteText(text) {
    if (!editable()) return;
    const rows = parseDelimited(text.replace(/\r?\n$/, ''), text.includes('\t') ? '\t' : null);
    if (!rows.length) return;
    snapshot();
    rows.forEach((row, i) => row.forEach((v, j) => setRaw(sel.ar + i, sel.ac + j, v)));
    sel.r = sel.ar + rows.length - 1;
    sel.c = sel.ac + Math.max(...rows.map((r) => r.length)) - 1;
    clip = null;
    changed();
  }

  function isGridFocused() { return Awfice.currentView === 'awfxel' && document.activeElement === dom.wrap && !editing; }

  function onCopy(e) {
    if (!isGridFocused()) return;
    const t = copySelection(e.type === 'cut' && !readOnly);
    e.clipboardData.setData('text/plain', t.text);
    e.clipboardData.setData('text/html', t.html);
    e.preventDefault();
  }
  function onPaste(e) {
    if (!isGridFocused()) return;
    const text = e.clipboardData.getData('text/plain');
    e.preventDefault();
    if (clip && (text === clip.text || !text)) pasteInternal();
    else if (text) pasteText(text);
  }

  /* ================================================================ CSV */

  function parseDelimited(text, delim) {
    let d = delim;
    if (!d) {
      const first = text.split(/\r?\n/, 1)[0] || '';
      const count = (ch) => first.split(ch).length - 1;
      d = count('\t') > count(',') ? '\t' : count(';') > count(',') ? ';' : ',';
    }
    const rows = [];
    let row = [], field = '', q = false, i = 0;
    while (i < text.length) {
      const ch = text[i];
      if (q) {
        if (ch === '"') { if (text[i + 1] === '"') { field += '"'; i += 2; continue; } q = false; i++; continue; }
        field += ch; i++; continue;
      }
      if (ch === '"' && field === '') { q = true; i++; continue; }
      if (ch === d) { row.push(field); field = ''; i++; continue; }
      if (ch === '\r') { i++; continue; }
      if (ch === '\n') { row.push(field); rows.push(row); row = []; field = ''; i++; continue; }
      field += ch; i++;
    }
    if (field !== '' || row.length) { row.push(field); rows.push(row); }
    return rows;
  }

  function sheetToCSV(s) {
    const si = book.sheets.indexOf(s);
    const ev = F.createEvaluator(book);
    const used = usedRange(s);
    if (!used) return '';
    const lines = [];
    for (let r = 0; r <= used.r2; r++) {
      const vals = [];
      for (let c = 0; c <= used.c2; c++) {
        const cell = s.cells[keyOf(r, c)];
        let text = '';
        if (cell && cell.v != null) {
          const v = ev.value(si, c, r);
          const fmt = cell.s && cell.s.fmt;
          text = typeof v === 'number' && fmt !== 'date' && fmt !== 'datetime' && !F.literalHint(cell.v) ? F.formatValue(v, {}) : F.formatValue(v, cell.s || {}, F.literalHint(cell.v));
        }
        vals.push(/[",\n\r]/.test(text) || /^\s|\s$/.test(text) ? '"' + text.replace(/"/g, '""') + '"' : text);
      }
      lines.push(vals.join(','));
    }
    return lines.join('\r\n');
  }

  function bookFromRows(rows, name) {
    const b = blankBook();
    b.sheets[0].name = (name || 'Sheet1').slice(0, 30);
    rows.forEach((row, r) => row.forEach((v, c) => { if (v !== '') b.sheets[0].cells[F.cellName(c, r)] = { v }; }));
    return normalizeBook(b);
  }

  function sheetHTML(s) {
    const si = book.sheets.indexOf(s);
    const used = usedRange(s);
    let out = '<table style="border-collapse:collapse;font:13px system-ui,sans-serif">';
    if (used) {
      for (let r = 0; r <= used.r2; r++) {
        out += '<tr>';
        for (let c = 0; c <= used.c2; c++) {
          const cell = s.cells[keyOf(r, c)];
          const st = (cell && cell.s) || EMPTY;
          let text = '';
          let v = null;
          if (cell) {
            v = evaluator.value(si, c, r);
            text = F.formatValue(v, st, F.isFormula(cell.v) ? (F.getAst(cell.v.slice(1)).ast ? F.resultHint(F.getAst(cell.v.slice(1)).ast) : null) : F.literalHint(cell.v));
          }
          const css = ['border:1px solid #d0d4dc', 'padding:3px 6px', 'white-space:nowrap', st.b ? 'font-weight:700' : '', st.i ? 'font-style:italic' : '', st.u ? 'text-decoration:underline' : '', st.color ? 'color:' + st.color : '', st.bg ? 'background:' + st.bg : '', 'text-align:' + (st.align || autoAlign(v)), st.fs ? 'font-size:' + st.fs + 'px' : ''].filter(Boolean).join(';');
          out += `<td style="${css}">${Awfice.escapeHTML(text)}</td>`;
        }
        out += '</tr>';
      }
    }
    return out + '</table>';
  }

  /* ================================================================ Sheets */

  function switchSheet(i) {
    if (i === book.active || !book.sheets[i]) return;
    if (editing) commitEdit();
    book.active = i;
    sel.r = sel.ar = 0; sel.c = sel.ac = 0;
    lastHl = { r1: -1, r2: -1, c1: -1, c2: -1 };
    buildGrid();
    renderAll();
    drawCharts();
    afterSelect();
    renderSheetTabs();
    dom.wrap.scrollTop = 0; dom.wrap.scrollLeft = 0;
    session.changed();
  }

  function uniqueSheetName(base) {
    const names = new Set(book.sheets.map((s) => s.name.toLowerCase()));
    let n = book.sheets.length + 1;
    let name = base + n;
    while (names.has(name.toLowerCase())) name = base + ++n;
    return name;
  }

  function addSheet() {
    if (!editable()) return;
    if (editing) commitEdit();
    snapshot();
    book.sheets.push(blankSheet(uniqueSheetName('Sheet')));
    switchSheet(book.sheets.length - 1);
    changed();
  }

  async function renameSheet(i) {
    if (!editable()) return;
    const s = book.sheets[i];
    const name = await ui.prompt('Sheet name', s.name, { title: 'Rename sheet', okLabel: 'Rename' });
    if (!name || name === s.name) return;
    if (/[\\/?*[\]:]/.test(name)) { ui.toast('Sheet names can’t contain \\ / ? * [ ] or :', { kind: 'error' }); return; }
    if (book.sheets.some((x, j) => j !== i && x.name.toLowerCase() === name.toLowerCase())) { ui.toast('Another sheet already uses that name.', { kind: 'error' }); return; }
    snapshot();
    const old = s.name;
    for (const sh of book.sheets) for (const cell of Object.values(sh.cells)) if (F.isFormula(cell.v)) cell.v = F.renameSheetInFormula(cell.v, old, name);
    s.name = name;
    changed();
  }

  async function deleteSheet(i) {
    if (!editable()) return;
    if (book.sheets.length === 1) { ui.toast('A workbook needs at least one sheet.'); return; }
    const ok = await ui.confirm(`Delete “${book.sheets[i].name}”? Formulas on other sheets that use it will show #REF!.`, { title: 'Delete sheet?', okLabel: 'Delete', danger: true });
    if (!ok) return;
    snapshot();
    book.sheets.splice(i, 1);
    book.active = Math.min(book.active, book.sheets.length - 1);
    if (i <= book.active && book.active > 0 && i !== book.active) book.active--;
    buildGrid();
    changed();
  }

  function duplicateSheet(i) {
    if (!editable()) return;
    snapshot();
    const copy = JSON.parse(JSON.stringify(book.sheets[i]));
    copy.name = uniqueSheetName(book.sheets[i].name.replace(/\d+$/, '') + ' copy ');
    copy.charts.forEach((ch) => { ch.id = 'c' + Math.random().toString(36).slice(2, 9); });
    book.sheets.splice(i + 1, 0, copy);
    switchSheet(i + 1);
    changed();
  }

  function moveSheet(i, d) {
    if (!editable()) return;
    const j = i + d;
    if (j < 0 || j >= book.sheets.length) return;
    snapshot();
    const [s] = book.sheets.splice(i, 1);
    book.sheets.splice(j, 0, s);
    if (book.active === i) book.active = j;
    else if (book.active === j) book.active = i;
    changed();
  }

  function renderSheetTabs() {
    const bar = dom.tabs;
    bar.textContent = '';
    book.sheets.forEach((s, i) => {
      const tab = h('button', { type: 'button', class: 'xl-tab' + (i === book.active ? ' xl-tab-on' : ''), role: 'tab', 'aria-selected': String(i === book.active) }, s.name);
      tab.addEventListener('click', () => switchSheet(i));
      tab.addEventListener('dblclick', () => renameSheet(i));
      tab.addEventListener('contextmenu', (e) => { e.preventDefault(); sheetMenu(null, i, { x: e.clientX, y: e.clientY }); });
      bar.append(tab);
    });
  }

  function sheetMenu(anchor, i, at) {
    ui.menu(anchor, [
      { label: 'Rename…', action: () => renameSheet(i) },
      { label: 'Duplicate', icon: 'copy', action: () => duplicateSheet(i) },
      { label: 'Move left', icon: 'chevronLeft', disabled: i === 0, action: () => moveSheet(i, -1) },
      { label: 'Move right', icon: 'chevronRight', disabled: i === book.sheets.length - 1, action: () => moveSheet(i, 1) },
      '-',
      { label: 'Delete sheet…', icon: 'trash', danger: true, disabled: book.sheets.length === 1, action: () => deleteSheet(i) },
    ], at ? { at } : undefined);
  }

  /* ================================================================ Charts */

  function chartData(ch, si) {
    const rg = F.parseRangeName(ch.range);
    if (!rg) return null;
    const ev = evaluator;
    const vals = [];
    for (let r = rg.r1; r <= rg.r2; r++) {
      const row = [];
      for (let c = rg.c1; c <= rg.c2; c++) row.push(ev.value(si, c, r));
      vals.push(row);
    }
    if (!vals.length) return null;
    const isNum = (v) => typeof v === 'number';
    const headerRow = vals.length > 1 && vals[0].every((v) => !isNum(v)) && vals[0].some((v) => v != null && v !== '');
    const body = headerRow ? vals.slice(1) : vals;
    const catCol = vals[0].length > 1 && body.some((row) => row[0] != null && !isNum(row[0]));
    const categories = body.map((row, i) => (catCol ? F.formatValue(row[0]) : String(i + 1)));
    const series = [];
    for (let c = catCol ? 1 : 0; c < vals[0].length; c++) {
      const name = headerRow ? F.formatValue(vals[0][c]) : '';
      series.push({ name: name || 'Series ' + (series.length + 1), values: body.map((row) => (isNum(row[c]) ? row[c] : null)) });
    }
    return { categories, series: series.slice(0, SERIES.length), hidden: Math.max(0, series.length - SERIES.length) };
  }

  function niceTicks(min, max, count) {
    if (min === max) { max = min + 1; if (min > 0) min = 0; }
    const span = max - min;
    const raw = span / Math.max(1, count);
    const mag = Math.pow(10, Math.floor(Math.log10(raw)));
    const norm = raw / mag;
    const step = (norm < 1.5 ? 1 : norm < 3 ? 2 : norm < 7 ? 5 : 10) * mag;
    const lo = Math.floor(min / step) * step;
    const hi = Math.ceil(max / step) * step;
    const ticks = [];
    for (let v = lo; v <= hi + step / 2; v += step) ticks.push(+v.toPrecision(12));
    return ticks;
  }

  function compactNum(n) {
    const a = Math.abs(n);
    if (a >= 1e9) return +(n / 1e9).toFixed(1) + 'B';
    if (a >= 1e6) return +(n / 1e6).toFixed(1) + 'M';
    if (a >= 1e4) return +(n / 1e3).toFixed(1) + 'K';
    return n.toLocaleString('en-US', { maximumFractionDigits: 2 });
  }

  function roundedBar(g, x, y, w, hgt, radius, end) {
    // Rounded corners only at the data end ('top', 'bottom', 'right', 'left').
    const r = Math.max(0, Math.min(radius, w / 2, hgt / 2));
    g.beginPath();
    if (end === 'top') {
      g.moveTo(x, y + hgt); g.lineTo(x, y + r); g.quadraticCurveTo(x, y, x + r, y); g.lineTo(x + w - r, y);
      g.quadraticCurveTo(x + w, y, x + w, y + r); g.lineTo(x + w, y + hgt);
    } else if (end === 'bottom') {
      g.moveTo(x, y); g.lineTo(x + w, y); g.lineTo(x + w, y + hgt - r); g.quadraticCurveTo(x + w, y + hgt, x + w - r, y + hgt);
      g.lineTo(x + r, y + hgt); g.quadraticCurveTo(x, y + hgt, x, y + hgt - r);
    } else if (end === 'right') {
      g.moveTo(x, y); g.lineTo(x + w - r, y); g.quadraticCurveTo(x + w, y, x + w, y + r); g.lineTo(x + w, y + hgt - r);
      g.quadraticCurveTo(x + w, y + hgt, x + w - r, y + hgt); g.lineTo(x, y + hgt);
    } else {
      g.moveTo(x + w, y); g.lineTo(x + r, y); g.quadraticCurveTo(x, y, x, y + r); g.lineTo(x, y + hgt - r);
      g.quadraticCurveTo(x, y + hgt, x + r, y + hgt); g.lineTo(x + w, y + hgt);
    }
    g.closePath();
    g.fill();
  }

  function fitText(g, text, maxW) {
    if (g.measureText(text).width <= maxW) return text;
    let t = text;
    while (t.length > 1 && g.measureText(t + '…').width > maxW) t = t.slice(0, -1);
    return t + '…';
  }

  function drawChart(view) {
    const { ch, canvas } = view;
    const si = book.active;
    const data = chartData(ch, si);
    const dpr = window.devicePixelRatio || 1;
    const W = ch.w, H = ch.h;
    canvas.width = Math.round(W * dpr);
    canvas.height = Math.round(H * dpr);
    canvas.style.width = W + 'px';
    canvas.style.height = H + 'px';
    const g = canvas.getContext('2d');
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
    g.fillStyle = '#ffffff';
    g.fillRect(0, 0, W, H);
    view.hits = [];
    view.cats = null;

    g.textBaseline = 'alphabetic';
    g.fillStyle = CHART_INK;
    g.font = '600 14px ' + CHART_FONT;
    const title = ch.title || (data && data.series.length === 1 ? data.series[0].name : 'Chart');
    g.fillText(fitText(g, title, W - 90), 14, 24);
    let top = 36;

    if (!data || !data.series.length || !data.categories.length) {
      g.font = '13px ' + CHART_FONT;
      g.fillStyle = CHART_INK_2;
      g.fillText('No numbers in ' + ch.range + ' yet.', 14, top + 20);
      return;
    }

    // Legend (pie: categories; others: series, when there are 2+).
    const isPie = ch.type === 'pie';
    let legend = [];
    if (isPie) {
      const vals = data.series[0].values.map((v) => (v > 0 ? v : 0));
      const total = vals.reduce((a, b) => a + b, 0) || 1;
      let entries = data.categories.map((c, i) => ({ name: c, v: vals[i] }));
      if (entries.length > SERIES.length) {
        const keep = entries.slice(0, SERIES.length - 1);
        const rest = entries.slice(SERIES.length - 1).reduce((a, b) => a + b.v, 0);
        entries = keep.concat([{ name: 'Other', v: rest }]);
      }
      view.pie = { entries, total };
      legend = entries.map((e, i) => ({ name: `${e.name} ${Math.round((e.v / total) * 100)}%`, color: SERIES[i] }));
    } else if (data.series.length > 1) {
      legend = data.series.map((s, i) => ({ name: s.name, color: SERIES[i] }));
    }
    if (legend.length) {
      g.font = '12px ' + CHART_FONT;
      let x = 14, y = top + 8;
      for (const item of legend) {
        const w = 16 + g.measureText(item.name).width;
        if (x + w > W - 14 && x > 14) { x = 14; y += 18; }
        g.fillStyle = item.color;
        g.beginPath(); g.roundRect ? g.roundRect(x, y - 9, 10, 10, 2) : g.rect(x, y - 9, 10, 10); g.fill();
        g.fillStyle = CHART_INK_2;
        g.fillText(item.name, x + 15, y);
        x += w + 14;
      }
      top = y + 12;
    }

    const plot = { left: 14, right: W - 16, top: top + 4, bottom: H - 14 };

    if (isPie) {
      const { entries, total } = view.pie;
      const cx = (plot.left + plot.right) / 2, cy = (plot.top + plot.bottom) / 2;
      const rad = Math.max(10, Math.min(plot.right - plot.left, plot.bottom - plot.top) / 2 - 4);
      let a = -Math.PI / 2;
      entries.forEach((e, i) => {
        const sweep = (e.v / total) * Math.PI * 2;
        if (sweep <= 0) return;
        g.beginPath();
        g.moveTo(cx, cy);
        g.arc(cx, cy, rad, a, a + sweep);
        g.closePath();
        g.fillStyle = SERIES[i];
        g.fill();
        g.lineWidth = 2;
        g.strokeStyle = '#ffffff';
        g.stroke();
        view.hits.push({ kind: 'slice', cx, cy, rad, a0: a, a1: a + sweep, label: e.name, series: data.series[0].name, value: e.v, pct: e.v / total });
        a += sweep;
      });
      return;
    }

    const all = [];
    data.series.forEach((s) => s.values.forEach((v) => { if (v != null) all.push(v); }));
    const vmin = Math.min(0, ...all), vmax = Math.max(0, ...all);
    const ticks = niceTicks(vmin, vmax, Math.max(2, Math.floor((plot.bottom - plot.top) / 48)));
    const lo = ticks[0], hi = ticks[ticks.length - 1];
    g.font = '11px ' + CHART_FONT;
    const horizontal = ch.type === 'bar';
    const nC = data.categories.length;

    if (!horizontal) {
      const labelW = Math.max(...ticks.map((t) => g.measureText(compactNum(t)).width)) + 8;
      plot.left += labelW;
      plot.bottom -= 18;
      const ymap = (v) => plot.bottom - ((v - lo) / (hi - lo || 1)) * (plot.bottom - plot.top);
      // Grid + y labels
      g.textAlign = 'right';
      for (const t of ticks) {
        const y = Math.round(ymap(t)) + 0.5;
        g.strokeStyle = t === 0 ? CHART_BASE : CHART_GRID;
        g.lineWidth = 1;
        g.beginPath(); g.moveTo(plot.left, y); g.lineTo(plot.right, y); g.stroke();
        g.fillStyle = CHART_INK_2;
        g.fillText(compactNum(t), plot.left - 6, y + 4);
      }
      const band = (plot.right - plot.left) / nC;
      // x labels (skip some when crowded)
      g.textAlign = 'center';
      const every = Math.max(1, Math.ceil(nC / Math.max(1, Math.floor((plot.right - plot.left) / 56))));
      data.categories.forEach((c, i) => {
        if (i % every) return;
        g.fillStyle = CHART_INK_2;
        g.fillText(fitText(g, c, band * every - 4), plot.left + band * (i + 0.5), plot.bottom + 14);
      });
      g.textAlign = 'left';
      view.cats = { band, left: plot.left, top: plot.top, bottom: plot.bottom, data, ymap };
      if (ch.type === 'line') {
        data.series.forEach((s, si2) => {
          g.strokeStyle = SERIES[si2];
          g.lineWidth = 2;
          g.lineJoin = 'round';
          g.beginPath();
          let started = false;
          s.values.forEach((v, i) => {
            if (v == null) { started = false; return; }
            const x = plot.left + band * (i + 0.5), y = ymap(v);
            if (!started) { g.moveTo(x, y); started = true; } else g.lineTo(x, y);
          });
          g.stroke();
          if (nC <= 40) {
            s.values.forEach((v, i) => {
              if (v == null) return;
              const x = plot.left + band * (i + 0.5), y = ymap(v);
              g.beginPath(); g.arc(x, y, 4, 0, Math.PI * 2);
              g.fillStyle = SERIES[si2]; g.fill();
              g.lineWidth = 2; g.strokeStyle = '#ffffff'; g.stroke();
            });
          }
        });
        view.hits = 'line';
      } else {
        const nS = data.series.length;
        const groupW = band * 0.72;
        const gap = nS > 1 ? 2 : 0;
        const barW = Math.max(1, (groupW - gap * (nS - 1)) / nS);
        const y0 = ymap(0);
        data.series.forEach((s, k) => {
          g.fillStyle = SERIES[k];
          s.values.forEach((v, i) => {
            if (v == null) return;
            const x = plot.left + band * i + (band - groupW) / 2 + k * (barW + gap);
            const y1 = ymap(v);
            const top2 = Math.min(y0, y1), hgt = Math.max(1, Math.abs(y1 - y0));
            roundedBar(g, x, top2, barW, hgt, 4, v >= 0 ? 'top' : 'bottom');
            view.hits.push({ kind: 'rect', x, y: top2 - 3, w: barW, h: hgt + 6, label: data.categories[i], series: s.name, value: v });
          });
        });
      }
    } else {
      const catW = Math.min((plot.right - plot.left) * 0.32, Math.max(...data.categories.map((c) => g.measureText(c).width)) + 10);
      plot.left += catW;
      plot.bottom -= 16;
      const xmap = (v) => plot.left + ((v - lo) / (hi - lo || 1)) * (plot.right - plot.left);
      g.textAlign = 'center';
      const tickEvery = Math.max(1, Math.ceil(ticks.length / Math.max(2, Math.floor((plot.right - plot.left) / 60))));
      ticks.forEach((t, i) => {
        const x = Math.round(xmap(t)) + 0.5;
        g.strokeStyle = t === 0 ? CHART_BASE : CHART_GRID;
        g.lineWidth = 1;
        g.beginPath(); g.moveTo(x, plot.top); g.lineTo(x, plot.bottom); g.stroke();
        if (i % tickEvery === 0) { g.fillStyle = CHART_INK_2; g.fillText(compactNum(t), x, plot.bottom + 13); }
      });
      const band = (plot.bottom - plot.top) / nC;
      g.textAlign = 'right';
      data.categories.forEach((c, i) => {
        g.fillStyle = CHART_INK_2;
        g.fillText(fitText(g, c, catW - 8), plot.left - 6, plot.top + band * (i + 0.5) + 4);
      });
      g.textAlign = 'left';
      const nS = data.series.length;
      const groupH = band * 0.72;
      const gap = nS > 1 ? 2 : 0;
      const barH = Math.max(1, (groupH - gap * (nS - 1)) / nS);
      const x0 = xmap(0);
      data.series.forEach((s, k) => {
        g.fillStyle = SERIES[k];
        s.values.forEach((v, i) => {
          if (v == null) return;
          const y = plot.top + band * i + (band - groupH) / 2 + k * (barH + gap);
          const x1 = xmap(v);
          const left = Math.min(x0, x1), w = Math.max(1, Math.abs(x1 - x0));
          roundedBar(g, left, y, w, barH, 4, v >= 0 ? 'right' : 'left');
          view.hits.push({ kind: 'rect', x: left - 3, y, w: w + 6, h: barH, label: data.categories[i], series: s.name, value: v });
        });
      });
    }
  }

  function fmtTip(v) { return typeof v === 'number' ? v.toLocaleString('en-US', { maximumFractionDigits: 2 }) : '—'; }

  function chartHover(view, e) {
    const rect = view.canvas.getBoundingClientRect();
    const x = (e.clientX - rect.left) * (view.ch.w / rect.width);
    const y = (e.clientY - rect.top) * (view.ch.h / rect.height);
    let html = null;
    view.cross.hidden = true;
    if (view.hits === 'line' && view.cats) {
      const { band, left, top, bottom, data } = view.cats;
      const i = Math.floor((x - left) / band);
      if (i >= 0 && i < data.categories.length && y >= top - 8 && y <= bottom + 8) {
        const cx = left + band * (i + 0.5);
        view.cross.hidden = false;
        view.cross.style.left = cx + 'px';
        view.cross.style.top = top + 'px';
        view.cross.style.height = bottom - top + 'px';
        html = `<strong>${Awfice.escapeHTML(data.categories[i])}</strong>` + data.series.map((s, k) => `<div><span class="xl-tip-dot" style="background:${SERIES[k]}"></span>${Awfice.escapeHTML(s.name)}: <b>${fmtTip(s.values[i])}</b></div>`).join('');
      }
    } else if (Array.isArray(view.hits)) {
      for (const hit of view.hits) {
        if (hit.kind === 'rect' && x >= hit.x && x <= hit.x + hit.w && y >= hit.y && y <= hit.y + hit.h) {
          html = `<strong>${Awfice.escapeHTML(hit.label)}</strong><div>${Awfice.escapeHTML(hit.series)}: <b>${fmtTip(hit.value)}</b></div>`;
          break;
        }
        if (hit.kind === 'slice') {
          const dx = x - hit.cx, dy = y - hit.cy;
          if (dx * dx + dy * dy > hit.rad * hit.rad) continue;
          let a = Math.atan2(dy, dx);
          if (a < -Math.PI / 2) a += Math.PI * 2;
          if (a >= hit.a0 && a < hit.a1) {
            html = `<strong>${Awfice.escapeHTML(hit.label)}</strong><div>${fmtTip(hit.value)} · ${Math.round(hit.pct * 1000) / 10}%</div>`;
            break;
          }
        }
      }
    }
    if (!html) { view.tip.hidden = true; return; }
    view.tip.innerHTML = html;
    view.tip.hidden = false;
    const tw = view.tip.offsetWidth, th = view.tip.offsetHeight;
    let tx = x + 14, ty = y - th - 10;
    if (tx + tw > view.ch.w - 4) tx = x - tw - 14;
    if (ty < 4) ty = y + 16;
    view.tip.style.left = Math.max(4, tx) + 'px';
    view.tip.style.top = ty + 'px';
  }

  function rebuildCharts() {
    for (const v of chartViews.values()) v.el.remove();
    chartViews = new Map();
    for (const ch of sheet().charts) chartViews.set(ch.id, makeChartView(ch));
  }

  function drawCharts() {
    const ids = new Set(sheet().charts.map((c) => c.id));
    for (const [id, v] of chartViews) if (!ids.has(id)) { v.el.remove(); chartViews.delete(id); }
    for (const ch of sheet().charts) {
      let v = chartViews.get(ch.id);
      if (!v || v.ch !== ch) { if (v) v.el.remove(); v = makeChartView(ch); chartViews.set(ch.id, v); }
      v.el.style.left = ch.x + 'px'; v.el.style.top = ch.y + 'px';
      v.el.style.width = ch.w + 'px'; v.el.style.height = ch.h + 'px';
      drawChart(v);
    }
  }

  const CHART_TYPES = [
    { id: 'column', label: 'Column chart', icon: 'chartBar' },
    { id: 'bar', label: 'Bar chart', icon: 'chartBar' },
    { id: 'line', label: 'Line chart', icon: 'chartLine' },
    { id: 'pie', label: 'Pie chart', icon: 'chartPie' },
  ];

  function makeChartView(ch) {
    const canvas = h('canvas', { role: 'img', 'aria-label': (ch.title || 'Chart') + ' from ' + ch.range });
    const tip = h('div', { class: 'xl-chart-tip', hidden: true });
    const cross = h('div', { class: 'xl-chart-cross', hidden: true });
    const typeBtn = h('button', { type: 'button', class: 'xl-chart-btn', title: 'Chart options', 'aria-label': 'Chart options' }, icon('more', 16));
    const delBtn = h('button', { type: 'button', class: 'xl-chart-btn', title: 'Delete chart', 'aria-label': 'Delete chart' }, icon('trash', 16));
    const grip = h('div', { class: 'xl-chart-grip', title: 'Resize' });
    const el = h('div', { class: 'xl-chart', tabindex: '0' }, canvas, cross, tip, h('div', { class: 'xl-chart-tools' }, typeBtn, delBtn), grip);
    const view = { ch, el, canvas, tip, cross, hits: [] };

    canvas.addEventListener('mousemove', (e) => chartHover(view, e));
    canvas.addEventListener('mouseleave', () => { tip.hidden = true; cross.hidden = true; });
    for (const b of [typeBtn, delBtn]) b.addEventListener('mousedown', (e) => e.stopPropagation());
    delBtn.addEventListener('click', () => deleteChart(ch));
    typeBtn.addEventListener('click', () => ui.menu(typeBtn, [
      ...CHART_TYPES.map((t) => ({ label: t.label, icon: t.icon, checked: ch.type === t.id, action: () => { snapshot(); ch.type = t.id; changed(); } })),
      '-',
      { label: 'Edit title…', action: async () => {
        const t = await ui.prompt('Chart title', ch.title || '', { title: 'Chart title', okLabel: 'Save', allowEmpty: true });
        if (t != null) { snapshot(); ch.title = t; changed(); }
      } },
      { label: 'Change data range…', action: async () => {
        const t = await ui.prompt('Data range (for example A1:C8)', ch.range, { title: 'Chart data', okLabel: 'Save' });
        if (t && F.parseRangeName(t)) { snapshot(); ch.range = t.toUpperCase().replace(/\$/g, ''); changed(); }
        else if (t) ui.toast('That isn’t a range like A1:C8.', { kind: 'error' });
      } },
      { label: 'Delete chart', icon: 'trash', danger: true, action: () => deleteChart(ch) },
    ], { alignRight: true }));

    el.addEventListener('mousedown', (e) => {
      if (e.button !== 0) return;
      e.preventDefault();
      e.stopPropagation();
      if (editing) commitEdit();
      selectChart(view);
      el.focus({ preventScroll: true });
      if (readOnly) return;
      const resizing = e.target === grip;
      const start = { x: e.clientX, y: e.clientY, cx: ch.x, cy: ch.y, w: ch.w, h: ch.h };
      const before = JSON.stringify(book);
      let moved = false;
      const onMove = (ev) => {
        const dx = ev.clientX - start.x, dy = ev.clientY - start.y;
        if (Math.abs(dx) + Math.abs(dy) > 2) moved = true;
        if (resizing) { ch.w = Math.max(220, start.w + dx); ch.h = Math.max(160, start.h + dy); drawChart(view); }
        else { ch.x = Math.max(HEAD_W, start.cx + dx); ch.y = Math.max(dom.thead.offsetHeight, start.cy + dy); }
        el.style.left = ch.x + 'px'; el.style.top = ch.y + 'px'; el.style.width = ch.w + 'px'; el.style.height = ch.h + 'px';
      };
      const onUp = () => {
        document.removeEventListener('mousemove', onMove);
        document.removeEventListener('mouseup', onUp);
        if (moved) { history.push(before); updateUndo(); session.changed(); }
      };
      document.addEventListener('mousemove', onMove);
      document.addEventListener('mouseup', onUp);
    });
    el.addEventListener('keydown', (e) => {
      if (e.key === 'Delete' || e.key === 'Backspace') { e.preventDefault(); deleteChart(ch); }
      if (e.key === 'Escape') { selectChart(null); focusGrid(); }
    });
    el.addEventListener('dblclick', async (e) => {
      if (e.target !== canvas) return;
      const t = await ui.prompt('Chart title', ch.title || '', { title: 'Chart title', okLabel: 'Save', allowEmpty: true });
      if (t != null) { snapshot(); ch.title = t; changed(); }
    });
    dom.chartLayer.append(el);
    return view;
  }

  function selectChart(view) {
    if (selectedChart) selectedChart.el.classList.remove('xl-chart-on');
    selectedChart = view;
    if (view) view.el.classList.add('xl-chart-on');
  }

  function deleteChart(ch) {
    if (!editable()) return;
    snapshot();
    sheet().charts = sheet().charts.filter((c) => c !== ch);
    selectedChart = null;
    changed();
    focusGrid();
  }

  function insertChart(type) {
    if (!editable()) return;
    if (editing) commitEdit();
    let rg = range();
    if (rg.r1 === rg.r2 && rg.c1 === rg.c2) rg = currentRegion(sel.ar, sel.ac);
    if (rg.r1 === rg.r2 && rg.c1 === rg.c2 && !rawOf(rg.r1, rg.c1)) { ui.toast('Select the numbers to chart first, with their labels.'); return; }
    const rc = rectOf(rg.r1, rg.c1, rg.r2, rg.c2);
    snapshot();
    const ch = { id: 'c' + Math.random().toString(36).slice(2, 9), type, range: F.rangeName(rg.c1, rg.r1, rg.c2, rg.r2), x: rc.left + rc.width + 24, y: rc.top, w: 460, h: 290, title: '' };
    sheet().charts.push(ch);
    changed();
    const v = chartViews.get(ch.id);
    if (v) { selectChart(v); v.el.scrollIntoView({ block: 'nearest', inline: 'nearest' }); }
  }

  /* ================================================================ Mouse */

  let drag = null;

  function cellAt(clientX, clientY) {
    const el = document.elementFromPoint(clientX, clientY);
    const td = el && el.closest && el.closest('td');
    if (td && td._r != null && dom.table.contains(td)) return { r: td._r, c: td._c };
    return null;
  }

  function onGridMouseDown(e) {
    if (e.target.closest('.xl-chart') || e.target === dom.editor || e.target.closest('.xl-more')) return;
    selectChart(null);
    const th = e.target.closest('th');
    const td = e.target.closest('td');
    const isPrimary = e.button === 0;

    if (e.target.classList.contains('xl-resize')) { startColResize(e, e.target._c); return; }
    if (e.target === dom.fillHandle) { e.preventDefault(); startFill(e); return; }

    if (th) {
      e.preventDefault();
      if (editing) commitEdit();
      const s = sheet();
      if (th.classList.contains('xl-corner')) { sel.ar = 0; sel.ac = 0; sel.r = s.rows - 1; sel.c = s.cols - 1; afterSelect(); focusGrid(); return; }
      if (th._c != null) {
        const inSel = isPrimary || !(sel.c >= 0 && th._c >= range().c1 && th._c <= range().c2 && range().r1 === 0 && range().r2 === s.rows - 1);
        if (inSel) {
          if (e.shiftKey) { sel.c = th._c; sel.r = s.rows - 1; sel.ar = 0; } else { sel.ac = sel.c = th._c; sel.ar = 0; sel.r = s.rows - 1; }
          afterSelect();
        }
        drag = isPrimary ? { kind: 'cols' } : null;
      } else if (th._r != null) {
        const inSel = isPrimary || !(th._r >= range().r1 && th._r <= range().r2 && range().c1 === 0 && range().c2 === s.cols - 1);
        if (inSel) {
          if (e.shiftKey) { sel.r = th._r; sel.c = s.cols - 1; sel.ac = 0; } else { sel.ar = sel.r = th._r; sel.ac = 0; sel.c = s.cols - 1; }
          afterSelect();
        }
        drag = isPrimary ? { kind: 'rows' } : null;
      }
      focusGrid();
      if (drag) attachDrag();
      return;
    }
    if (!td || td._r == null) return;
    const r = td._r, c = td._c;

    if (editing && isPrimary && pointable()) {
      e.preventDefault();
      insertRef(F.cellName(c, r));
      drag = { kind: 'point', r, c };
      attachDrag();
      return;
    }
    if (editing) commitEdit();
    e.preventDefault();
    if (!isPrimary) {
      const rg = range();
      if (r < rg.r1 || r > rg.r2 || c < rg.c1 || c > rg.c2) select(r, c);
      focusGrid();
      return;
    }
    select(r, c, e.shiftKey);
    focusGrid();
    drag = { kind: 'cells' };
    attachDrag();
  }

  function attachDrag() {
    const onMove = (ev) => {
      if (!drag) return;
      autoScroll(ev);
      const cell = cellAt(ev.clientX, ev.clientY);
      const thEl = document.elementFromPoint(ev.clientX, ev.clientY);
      const th = thEl && thEl.closest && thEl.closest('th');
      if (drag.kind === 'cells' && cell) { if (cell.r !== sel.r || cell.c !== sel.c) { sel.r = cell.r; sel.c = cell.c; afterSelect(); } }
      else if (drag.kind === 'cols') { const c = th && th._c != null ? th._c : cell ? cell.c : null; if (c != null && c !== sel.c) { sel.c = c; afterSelect(); } }
      else if (drag.kind === 'rows') { const r = th && th._r != null ? th._r : cell ? cell.r : null; if (r != null && r !== sel.r) { sel.r = r; afterSelect(); } }
      else if (drag.kind === 'point' && cell) {
        insertRef(cell.r === drag.r && cell.c === drag.c ? F.cellName(cell.c, cell.r) : F.rangeName(Math.min(drag.c, cell.c), Math.min(drag.r, cell.r), Math.max(drag.c, cell.c), Math.max(drag.r, cell.r)));
      }
    };
    const onUp = () => {
      drag = null;
      document.removeEventListener('mousemove', onMove);
      document.removeEventListener('mouseup', onUp);
    };
    document.addEventListener('mousemove', onMove);
    document.addEventListener('mouseup', onUp);
  }

  function autoScroll(ev) {
    const r = dom.wrap.getBoundingClientRect();
    const edge = 24;
    if (ev.clientY > r.bottom - edge) dom.wrap.scrollTop += 18;
    else if (ev.clientY < r.top + dom.thead.offsetHeight + 4) dom.wrap.scrollTop -= 18;
    if (ev.clientX > r.right - edge) dom.wrap.scrollLeft += 18;
    else if (ev.clientX < r.left + HEAD_W + 4) dom.wrap.scrollLeft -= 18;
  }

  function startColResize(e, c) {
    if (!editable()) { e.preventDefault(); return; }
    e.preventDefault();
    e.stopPropagation();
    const startX = e.clientX;
    const startW = colWidth(c);
    const col = dom.colgroup.children[c + 1];
    const before = JSON.stringify(book);
    let w = startW;
    const onMove = (ev) => {
      w = Math.max(24, Math.round(startW + ev.clientX - startX));
      col.style.width = w + 'px';
      dom.table.style.width = (parseFloat(dom.table.style.width) + w - (parseFloat(col.dataset.prev) || startW)) + 'px';
      col.dataset.prev = w;
    };
    const onUp = () => {
      document.removeEventListener('mousemove', onMove);
      document.removeEventListener('mouseup', onUp);
      delete col.dataset.prev;
      if (w !== startW) { history.push(before); sheet().colW[c] = w; dom.needsRebuild = true; changed(); }
    };
    document.addEventListener('mousemove', onMove);
    document.addEventListener('mouseup', onUp);
  }

  function autoFitColumn(c) {
    if (!editable()) return;
    const s = sheet();
    let max = 40;
    const font = getComputedStyle(tds[0][0]).font;
    for (let r = 0; r < s.rows; r++) {
      const cell = getCell(r, c);
      if (!cell) continue;
      const st = cell.s || EMPTY;
      const f = (st.b ? 'bold ' : '') + (st.fs ? font.replace(/\d+(\.\d+)?px/, st.fs + 'px') : font);
      max = Math.max(max, textWidth(displayFor(r, c, cell).text, f) + 16);
    }
    snapshot();
    s.colW[c] = Math.min(600, Math.ceil(max));
    dom.needsRebuild = true;
    changed();
  }

  function startFill(e) {
    if (!editable()) { e.preventDefault(); return; }
    if (editing) commitEdit();
    const src = range();
    const onMove = (ev) => {
      autoScroll(ev);
      const cell = cellAt(ev.clientX, ev.clientY);
      if (!cell) return;
      const dst = fillTarget(src, cell);
      dom.fillPreview.hidden = !dst;
      if (dst) place(dom.fillPreview, rectOf(dst.r1, dst.c1, dst.r2, dst.c2));
      drag = dst;
    };
    const onUp = () => {
      document.removeEventListener('mousemove', onMove);
      document.removeEventListener('mouseup', onUp);
      dom.fillPreview.hidden = true;
      const dst = drag;
      drag = null;
      if (!dst) return;
      snapshot();
      fill(src, dst, dst.c1 === src.c1 && dst.c2 === src.c2);
      sel.ar = dst.r1; sel.ac = dst.c1; sel.r = dst.r2; sel.c = dst.c2;
      changed();
    };
    drag = null;
    document.addEventListener('mousemove', onMove);
    document.addEventListener('mouseup', onUp);
    e.stopPropagation();
  }

  function fillTarget(src, cell) {
    const down = cell.r - src.r2, up = src.r1 - cell.r, right = cell.c - src.c2, left = src.c1 - cell.c;
    const best = Math.max(down, up, right, left);
    if (best <= 0) return null;
    if (best === down) return { r1: src.r1, c1: src.c1, r2: cell.r, c2: src.c2 };
    if (best === up) return { r1: cell.r, c1: src.c1, r2: src.r2, c2: src.c2 };
    if (best === right) return { r1: src.r1, c1: src.c1, r2: src.r2, c2: cell.c };
    return { r1: src.r1, c1: cell.c, r2: src.r2, c2: src.c2 };
  }

  function onContextMenu(e) {
    if (e.target.closest('.xl-chart')) return;
    const th = e.target.closest('th');
    const td = e.target.closest('td');
    if (!th && !td) return;
    e.preventDefault();
    if (readOnly) {
      ui.menu(null, [{ label: 'Copy', icon: 'copy', shortcut: 'Ctrl+C', action: () => document.execCommand('copy') }], { at: { x: e.clientX, y: e.clientY } });
      return;
    }
    const { r1, c1, r2, c2 } = range();
    const nR = r2 - r1 + 1, nC = c2 - c1 + 1;
    const rowsLabel = nR > 1 ? nR + ' rows' : 'row';
    const colsLabel = nC > 1 ? nC + ' columns' : 'column';
    const items = [];
    if (th && th._c != null) {
      items.push({ label: 'Insert ' + colsLabel + ' left', icon: 'colAdd', action: () => insertCols(c1, nC) },
        { label: 'Delete ' + colsLabel, icon: 'colDel', action: () => deleteCols(c1, nC) },
        { label: 'Fit column width', action: () => autoFitColumn(th._c) }, '-');
    } else if (th && th._r != null) {
      items.push({ label: 'Insert ' + rowsLabel + ' above', icon: 'rowAdd', action: () => insertRows(r1, nR) },
        { label: 'Delete ' + rowsLabel, icon: 'rowDel', action: () => deleteRows(r1, nR) }, '-');
    }
    items.push(
      { label: 'Cut', shortcut: 'Ctrl+X', action: () => document.execCommand('cut') },
      { label: 'Copy', icon: 'copy', shortcut: 'Ctrl+C', action: () => document.execCommand('copy') },
      { label: 'Paste', shortcut: 'Ctrl+V', disabled: !clip, action: () => pasteInternal() },
      '-',
      { label: 'Clear contents', icon: 'eraser', shortcut: 'Del', action: () => clearRange('contents') },
      { label: 'Clear formatting', icon: 'clear', action: () => clearRange('formats') });
    if (td) {
      items.push('-',
        { label: 'Insert ' + rowsLabel + ' above', icon: 'rowAdd', action: () => insertRows(r1, nR) },
        { label: 'Insert ' + colsLabel + ' left', icon: 'colAdd', action: () => insertCols(c1, nC) },
        { label: 'Delete ' + rowsLabel, icon: 'rowDel', action: () => deleteRows(r1, nR) },
        { label: 'Delete ' + colsLabel, icon: 'colDel', action: () => deleteCols(c1, nC) },
        '-',
        { label: 'Sort A → Z', icon: 'sortAsc', action: () => sortSelection(false) },
        { label: 'Sort Z → A', icon: 'sortDesc', action: () => sortSelection(true) },
        { label: 'Insert chart', icon: 'chartBar', action: () => insertChart('column') });
    }
    ui.menu(null, items, { at: { x: e.clientX, y: e.clientY } });
  }

  /* ================================================================ Keyboard */

  function jump(dr, dc) {
    const s = sheet();
    let r = sel.r, c = sel.c;
    const filled = (rr, cc) => rawOf(rr, cc) !== '';
    const inside = (rr, cc) => rr >= 0 && cc >= 0 && rr < s.rows && cc < s.cols;
    const nr = r + dr, nc = c + dc;
    if (!inside(nr, nc)) return { r, c };
    if (filled(r, c) && filled(nr, nc)) {
      while (inside(r + dr, c + dc) && filled(r + dr, c + dc)) { r += dr; c += dc; }
    } else {
      r = nr; c = nc;
      while (inside(r + dr, c + dc) && !filled(r, c)) { r += dr; c += dc; }
    }
    return { r, c };
  }

  function onGridKey(e) {
    // Keys typed in the cell editor bubble up to the grid; ignore them here.
    if (e.target !== dom.wrap || editing || ui.modalOpen() || ui.menuOpen()) return;
    const mod = modKey(e);
    const k = e.key;
    const DIRS = { ArrowUp: [-1, 0], ArrowDown: [1, 0], ArrowLeft: [0, -1], ArrowRight: [0, 1] };
    if (mod && !e.altKey) {
      const lk = k.toLowerCase();
      if (DIRS[k]) {
        const t = jump(...DIRS[k]);
        if (e.shiftKey) { sel.r = t.r; sel.c = t.c; afterSelect(); scrollToCell(t.r, t.c); } else select(t.r, t.c);
      } else if (lk === 'z') { e.shiftKey ? redo() : undo(); }
      else if (lk === 'y') redo();
      else if (lk === 'b') toggleStyle('b');
      else if (lk === 'i') toggleStyle('i');
      else if (lk === 'u') toggleStyle('u');
      else if (lk === 'a') { sel.ar = 0; sel.ac = 0; sel.r = sheet().rows - 1; sel.c = sheet().cols - 1; afterSelect(); }
      else if (lk === 'd') fillDirection('down');
      else if (lk === 'r') fillDirection('right');
      else if (lk === 's') { session.saveNow(); ui.toast('Saved'); }
      else if (lk === 'o') ui.fileMenu && openFileMenu();
      else if (lk === 'p') printSheet();
      else if (k === 'Home') select(0, 0);
      else if (k === '`') toggleFormulas();
      else return;
      e.preventDefault();
      return;
    }
    if (DIRS[k]) {
      const [dr, dc] = DIRS[k];
      if (e.shiftKey) { sel.r = Math.max(0, Math.min(sel.r + dr, sheet().rows - 1)); sel.c = Math.max(0, Math.min(sel.c + dc, sheet().cols - 1)); afterSelect(); scrollToCell(sel.r, sel.c); }
      else select(sel.ar + dr, sel.ac + dc);
    } else if (k === 'Tab') select(sel.ar, sel.ac + (e.shiftKey ? -1 : 1));
    else if (k === 'Enter') select(sel.ar + (e.shiftKey ? -1 : 1), sel.ac);
    else if (k === 'Delete' || k === 'Backspace') clearRange('contents');
    else if (k === 'F2') startEdit(null, 'edit');
    else if (k === 'Escape') { if (clip) { clip = null; drawSelection(); } }
    else if (k === 'PageDown') select(sel.ar + 20, sel.ac);
    else if (k === 'PageUp') select(sel.ar - 20, sel.ac);
    else if (k === 'Home') select(sel.ar, 0);
    else if (k.length === 1 && !e.altKey && !e.isComposing) startEdit(k, 'enter');
    else return;
    e.preventDefault();
  }

  /* ================================================================ Undo */

  function restore(state) {
    if (!state) return;
    const prevDims = JSON.stringify(book.sheets.map((s) => [s.rows, s.cols, s.colW, s.name])) + book.active;
    book = normalizeBook(state);
    const dims = JSON.stringify(book.sheets.map((s) => [s.rows, s.cols, s.colW, s.name])) + book.active;
    if (dims !== prevDims) dom.needsRebuild = true;
    if (dom.needsRebuild) { buildGrid(); lastHl = { r1: -1, r2: -1, c1: -1, c2: -1 }; }
    const s = sheet();
    sel.ar = Math.min(sel.ar, s.rows - 1); sel.r = Math.min(sel.r, s.rows - 1);
    sel.ac = Math.min(sel.ac, s.cols - 1); sel.c = Math.min(sel.c, s.cols - 1);
    clip = null;
    changed();
  }
  function undo() { if (!editable()) return; if (editing) { cancelEdit(); return; } restore(history.undo(book)); }
  function redo() { if (!editable() || editing) return; restore(history.redo(book)); }

  /* ================================================================ Views & printing */

  function toggleFormulas() {
    book.view.formulas = !book.view.formulas;
    fr.ribbon.setActive('showFormulas', book.view.formulas);
    for (const row of tds) for (const td of row) td._sig = null;
    changed();
  }
  function toggleGridlines() {
    book.view.gridlines = !book.view.gridlines;
    dom.table.classList.toggle('xl-nogrid', !book.view.gridlines);
    fr.ribbon.setActive('gridlines', book.view.gridlines);
    session.changed();
  }

  function printSheet() {
    dom.print.innerHTML = `<h1>${Awfice.escapeHTML(session.meta.name)} · ${Awfice.escapeHTML(sheet().name)}</h1>` + sheetHTML(sheet());
    files.printWith('@page { size: auto; margin: 0.5in; }');
  }

  /* ================================================================ Ribbon */

  function syncRibbon() {
    const s = styleOf(sel.ar, sel.ac);
    const rb = fr.ribbon;
    rb.setActive('bold', !!s.b);
    rb.setActive('italic', !!s.i);
    rb.setActive('underline', !!s.u);
    rb.setActive('strike', !!s.st);
    rb.setActive('alignLeft', s.align === 'left');
    rb.setActive('alignCenter', s.align === 'center');
    rb.setActive('alignRight', s.align === 'right');
    rb.setActive('wrap', !!s.wrap);
    rb.setValue('fmt', s.fmt || 'general');
    rb.setValue('fontSize', String(s.fs || 13));
  }

  function insertFunctionDialog() {
    const docs = F.DOCS;
    const names = Object.keys(docs);
    const cats = ['All'].concat([...new Set(names.map((n) => docs[n][2]))]);
    const search = h('input', { class: 'aw-input', type: 'search', placeholder: 'Search, e.g. “average” or “lookup”', id: 'xl-fn-search', 'aria-label': 'Search functions' });
    const catSel = h('select', { class: 'aw-select', id: 'xl-fn-cat', 'aria-label': 'Category', style: { height: '36px' } }, cats.map((c) => h('option', { value: c }, c)));
    const list = h('div', { class: 'xl-fn-list', role: 'listbox', 'aria-label': 'Functions' });
    const info = h('div', { class: 'xl-fn-info' });
    let chosen = null;
    let close = null;
    const show = () => {
      const q = search.value.trim().toLowerCase();
      list.textContent = '';
      const matches = names.filter((n) => (catSel.value === 'All' || docs[n][2] === catSel.value) && (!q || n.toLowerCase().includes(q) || docs[n][1].toLowerCase().includes(q)));
      matches.forEach((n, i) => {
        const b = h('button', { type: 'button', class: 'xl-fn-item', role: 'option' }, h('strong', null, n), h('span', null, docs[n][1]));
        b.addEventListener('click', () => pick(n, b));
        b.addEventListener('dblclick', () => close && close(n));
        list.append(b);
        if (i === 0) pick(n, b);
      });
      if (!matches.length) { chosen = null; info.textContent = 'No functions match.'; }
    };
    function pick(n, b) {
      chosen = n;
      list.querySelectorAll('.xl-fn-item').forEach((x) => x.classList.toggle('aw-active', x === b));
      info.innerHTML = `<code>${Awfice.escapeHTML(docs[n][0])}</code><p>${Awfice.escapeHTML(docs[n][1])}</p>`;
    }
    search.addEventListener('input', show);
    catSel.addEventListener('change', show);
    show();
    ui.dialog({
      title: 'Insert function',
      className: 'aw-dialog-wide',
      body: [h('div', { class: 'aw-row', style: { marginBottom: '10px', flexWrap: 'nowrap' } }, search, catSel), list, info],
      initialFocus: search,
      onReady: (f) => { close = f; },
      buttons: [{ label: 'Cancel', value: null }, { label: 'Insert', primary: true, value: () => chosen }],
    }).then((name) => {
      if (!name) return;
      if (editing) {
        const ed = activeInput();
        const v = ed.value;
        const pos = ed.selectionStart;
        const prefix = v === '' ? '=' : '';
        ed.value = v.slice(0, pos) + prefix + name + '(' + v.slice(ed.selectionEnd);
        const end = pos + prefix.length + name.length + 1;
        ed.focus();
        ed.setSelectionRange(end, end);
        onEditorInput({ target: ed });
      } else {
        startEdit('=' + name + '(', 'edit');
      }
    });
  }

  function fnMenu(category) {
    return Object.keys(F.DOCS).filter((n) => F.DOCS[n][2] === category).map((n) => ({
      label: n,
      action: () => { if (!editing) startEdit('=' + n + '(', 'edit'); else insertFnText(n); },
    }));
  }
  function insertFnText(n) {
    const ed = activeInput();
    const pos = ed.selectionStart;
    ed.value = ed.value.slice(0, pos) + n + '(' + ed.value.slice(ed.selectionEnd);
    ed.setSelectionRange(pos + n.length + 1, pos + n.length + 1);
    onEditorInput({ target: ed });
  }

  function buildTabs() {
    const sizes = ['9', '10', '11', '12', '13', '14', '16', '18', '20', '24', '28', '36'];
    const sumMenu = () => ['SUM', 'AVERAGE', 'COUNT', 'MAX', 'MIN'].map((f) => ({ label: f === 'SUM' ? 'Sum' : f[0] + f.slice(1).toLowerCase(), action: () => autoSum(f) }));
    return [
      { id: 'home', label: 'Home', groups: [
        { label: 'Font', className: 'aw-group-rows', items: [
          { type: 'select', id: 'fontSize', title: 'Font size', options: sizes, width: '60px', onChange: (v) => setStyle({ fs: v === '13' ? null : +v }) },
          { id: 'bold', icon: 'bold', title: 'Bold (' + kbd('Ctrl+B') + ')', toggle: true, onClick: () => toggleStyle('b') },
          { id: 'italic', icon: 'italic', title: 'Italic (' + kbd('Ctrl+I') + ')', toggle: true, onClick: () => toggleStyle('i') },
          { id: 'underline', icon: 'underline', title: 'Underline (' + kbd('Ctrl+U') + ')', toggle: true, onClick: () => toggleStyle('u') },
          { id: 'strike', icon: 'strike', title: 'Strikethrough', toggle: true, onClick: () => toggleStyle('st') },
          { type: 'break' },
          { type: 'color', id: 'textColor', icon: 'textColor', title: 'Text colour', value: '#c62828', noneLabel: 'Automatic', onPick: (c) => setStyle({ color: c }) },
          { type: 'color', id: 'fillColor', icon: 'fillColor', title: 'Fill colour', value: '#fff59d', noneLabel: 'No fill', onPick: (c) => setStyle({ bg: c }) },
          { id: 'borders', icon: 'borders', title: 'Borders', menu: () => [
            { label: 'All borders', icon: 'borders', action: () => setStyle({ border: 'all' }) },
            { label: 'Top and bottom border', icon: 'outline', action: () => setStyle({ border: 'outline' }) },
            { label: 'Bottom border', icon: 'borderBottom', action: () => setStyle({ border: 'bottom' }) },
            { label: 'No border', icon: 'noBorder', action: () => setStyle({ border: null }) },
          ] },
        ] },
        { label: 'Alignment', className: 'aw-group-rows', items: [
          { id: 'alignLeft', icon: 'alignLeft', title: 'Align left', toggle: true, onClick: () => setStyle({ align: styleOf(sel.ar, sel.ac).align === 'left' ? null : 'left' }) },
          { id: 'alignCenter', icon: 'alignCenter', title: 'Center', toggle: true, onClick: () => setStyle({ align: styleOf(sel.ar, sel.ac).align === 'center' ? null : 'center' }) },
          { id: 'alignRight', icon: 'alignRight', title: 'Align right', toggle: true, onClick: () => setStyle({ align: styleOf(sel.ar, sel.ac).align === 'right' ? null : 'right' }) },
          { type: 'break' },
          { id: 'wrap', icon: 'wrap', title: 'Wrap text', toggle: true, onClick: () => toggleStyle('wrap') },
        ] },
        { label: 'Number', className: 'aw-group-rows', items: [
          { type: 'select', id: 'fmt', title: 'Number format', width: '118px', options: [
            { value: 'general', label: 'General' }, { value: 'number', label: 'Number' }, { value: 'currency', label: 'Currency' },
            { value: 'percent', label: 'Percent' }, { value: 'date', label: 'Date' }, { value: 'time', label: 'Time' }, { value: 'datetime', label: 'Date & time' }, { value: 'text', label: 'Text' },
          ], onChange: (v) => setStyle({ fmt: v === 'general' ? null : v, dec: null }) },
          { type: 'break' },
          { icon: 'percent', title: 'Percent style', onClick: () => setStyle({ fmt: 'percent', dec: null }) },
          { text: '$', title: 'Currency style', onClick: () => setStyle({ fmt: 'currency', dec: null }) },
          { text: ',', title: 'Thousands separator', onClick: () => setStyle({ fmt: 'number', dec: null }) },
          { text: '.0', textStyle: { fontSize: '11.5px' }, title: 'Fewer decimals', onClick: () => stepDecimals(-1) },
          { text: '.00', textStyle: { fontSize: '11.5px' }, title: 'More decimals', onClick: () => stepDecimals(1) },
        ] },
        { label: 'Cells', items: [
          { size: 'lg', icon: 'rowAdd', label: 'Insert', menu: () => {
            const { r1, c1, r2, c2 } = range();
            return [
              { label: 'Insert rows above', icon: 'rowAdd', action: () => insertRows(r1, r2 - r1 + 1) },
              { label: 'Insert rows below', icon: 'rowAdd', action: () => insertRows(r2 + 1, r2 - r1 + 1) },
              { label: 'Insert columns left', icon: 'colAdd', action: () => insertCols(c1, c2 - c1 + 1) },
              { label: 'Insert columns right', icon: 'colAdd', action: () => insertCols(c2 + 1, c2 - c1 + 1) },
              '-',
              { label: 'Insert sheet', icon: 'plus', action: addSheet },
            ];
          } },
          { size: 'lg', icon: 'rowDel', label: 'Delete', menu: () => {
            const { r1, c1, r2, c2 } = range();
            return [
              { label: 'Delete rows', icon: 'rowDel', action: () => deleteRows(r1, r2 - r1 + 1) },
              { label: 'Delete columns', icon: 'colDel', action: () => deleteCols(c1, c2 - c1 + 1) },
              '-',
              { label: 'Delete sheet…', icon: 'trash', action: () => deleteSheet(book.active) },
            ];
          } },
        ] },
        { label: 'Editing', items: [
          { size: 'lg', icon: 'sigma', label: 'AutoSum', title: 'AutoSum', onClick: () => autoSum('SUM') },
          { size: 'lg', icon: 'fillDown', label: 'Fill', menu: () => [
            { label: 'Fill down', icon: 'down', shortcut: 'Ctrl+D', action: () => fillDirection('down') },
            { label: 'Fill right', icon: 'chevronRight', shortcut: 'Ctrl+R', action: () => fillDirection('right') },
          ] },
          { size: 'lg', icon: 'eraser', label: 'Clear', menu: () => [
            { label: 'Clear all', action: () => clearRange('all') },
            { label: 'Clear formats', icon: 'clear', action: () => clearRange('formats') },
            { label: 'Clear contents', icon: 'eraser', shortcut: 'Del', action: () => clearRange('contents') },
          ] },
          { size: 'lg', icon: 'sortAsc', label: 'Sort', menu: () => [
            { label: 'Sort A → Z', icon: 'sortAsc', action: () => sortSelection(false) },
            { label: 'Sort Z → A', icon: 'sortDesc', action: () => sortSelection(true) },
          ] },
        ] },
      ] },
      { id: 'insert', label: 'Insert', groups: [
        { label: 'Charts', items: CHART_TYPES.map((t) => ({ size: 'lg', icon: t.icon, label: t.label.replace(' chart', ''), title: 'Insert ' + t.label.toLowerCase(), onClick: () => insertChart(t.id), className: t.id === 'bar' ? 'xl-rot' : '' })) },
        { label: 'Functions', items: [{ size: 'lg', icon: 'fx', label: 'Function', title: 'Insert function', onClick: insertFunctionDialog }] },
        { label: 'Sheets', items: [{ size: 'lg', icon: 'plus', label: 'New sheet', onClick: addSheet }] },
      ] },
      { id: 'formulas', label: 'Formulas', groups: [
        { label: 'Function library', className: 'aw-group-wide', items: [
          { size: 'lg', icon: 'fx', label: 'Insert function', onClick: insertFunctionDialog },
          { size: 'lg', icon: 'sigma', label: 'AutoSum', menu: sumMenu },
          ...['Math', 'Statistics', 'Logic', 'Text', 'Date', 'Lookup', 'Conditional', 'Finance'].map((cat) => ({ size: 'lg', icon: { Math: 'plus', Statistics: 'chartBar', Logic: 'check', Text: 'textbox', Date: 'calendar', Lookup: 'search', Conditional: 'filter', Finance: 'percent' }[cat], label: cat, menu: () => fnMenu(cat) })),
        ] },
        { label: 'View', items: [{ size: 'lg', id: 'showFormulas', icon: 'fx', label: 'Show formulas', toggle: true, title: 'Show formulas (' + kbd('Ctrl+`') + ')', onClick: toggleFormulas }] },
      ] },
      { id: 'data', label: 'Data', groups: [
        { label: 'Sort', items: [
          { size: 'lg', icon: 'sortAsc', label: 'Sort A → Z', onClick: () => sortSelection(false) },
          { size: 'lg', icon: 'sortDesc', label: 'Sort Z → A', onClick: () => sortSelection(true) },
        ] },
        { label: 'Text files', items: [
          { size: 'lg', icon: 'upload', label: 'Import CSV', onClick: importCSVIntoSheet },
          { size: 'lg', icon: 'download', label: 'Download CSV', onClick: exportCSV },
        ] },
      ] },
      { id: 'view', label: 'View', groups: [
        { label: 'Show', items: [
          { size: 'lg', id: 'gridlines', icon: 'table', label: 'Gridlines', toggle: true, onClick: toggleGridlines },
          { size: 'lg', id: 'showFormulas2', icon: 'fx', label: 'Formulas', toggle: true, onClick: () => { toggleFormulas(); fr.ribbon.setActive('showFormulas2', book.view.formulas); } },
        ] },
      ] },
    ];
  }

  /* ================================================================ Files */

  function exportCSV() {
    files.download(files.safeFileName(session.meta.name + (book.sheets.length > 1 ? ' - ' + sheet().name : '')) + '.csv', '﻿' + sheetToCSV(sheet()), 'text/csv;charset=utf-8');
  }

  async function importCSVIntoSheet() {
    if (!editable()) return;
    const res = await files.pickFile('.csv,.tsv,.txt');
    if (!res) return;
    const rows = parseDelimited(res.data.replace(/^﻿/, ''), /\.tsv$/i.test(res.name) ? '\t' : null);
    if (!rows.length) { ui.toast('That file is empty.'); return; }
    snapshot();
    const name = uniqueSheetName(res.name.replace(/\.\w+$/, '').slice(0, 24) + ' ');
    const s = blankSheet(name.trim());
    rows.forEach((row, r) => row.forEach((v, c) => { if (v !== '') s.cells[F.cellName(c, r)] = { v }; }));
    book.sheets.push(s);
    normalizeBook(book);
    switchSheet(book.sheets.length - 1);
    changed();
    ui.toast('Imported ' + rows.length + ' rows into “' + s.name + '”');
  }

  function downloadNative(name, content) {
    files.download(files.safeFileName(name) + '.awfx', JSON.stringify(content), 'application/json');
  }

  /* HTML tables (some ".xls" files are web pages) become rows. */
  function rowsFromHTML(html) {
    const doc = new DOMParser().parseFromString(html, 'text/html');
    const table = doc.querySelector('table');
    if (!table) return null;
    return [...table.rows].map((tr) => [...tr.cells].map((td) => td.textContent.trim()));
  }

  async function importData(name, input) {
    const base = name.replace(/\.[^.]+$/, '');
    let text = input;
    if (input instanceof ArrayBuffer) {
      const bytes = new Uint8Array(input);
      const zipped = bytes[0] === 0x50 && bytes[1] === 0x4b;
      if (zipped || window.AwfZip.isCompoundFile(bytes)) {
        const r = window.AwfOOXML.xlsxToAwfxel(input);
        return { name: base, content: normalizeBook(r.book), notes: r.notes };
      }
      text = new TextDecoder().decode(bytes);
      const rows = /<table[\s>]/i.test(text) ? rowsFromHTML(text) : parseDelimited(text.replace(/^\ufeff/, ''), null);
      if (!rows || !rows.length) return null;
      return { name: base, content: bookFromRows(rows, base) };
    }
    if (/\.(csv|tsv)$/i.test(name)) {
      const rows = parseDelimited(String(text).replace(/^﻿/, ''), /\.tsv$/i.test(name) ? '\t' : null);
      return { name: base, content: bookFromRows(rows, base) };
    }
    try {
      const b = normalizeBook(JSON.parse(text));
      return b ? { name: base, content: b } : null;
    } catch (e) { return null; }
  }

  async function importIntoApp() {
    const res = await files.pickFile(Awfice.IMPORT_ACCEPT.awfxel, { raw: true });
    if (res) Awfice.importFile(res.file);
  }

  function openFileMenu() {
    ui.fileMenu(fr.ribbon.fileButton, 'awfxel', {
      session,
      app: appApi,
      onNew: () => Awfice.newDoc('awfxel', 'blank'),
      onImport: importIntoApp,
      onRename: (n) => { session.rename(n); fr.setName(n); },
      onPrint: printSheet,
      exports: [
        { label: 'Awfxel workbook (.awfx)', action: () => { session.flush(); downloadNative(session.meta.name, book); } },
        { label: 'CSV, this sheet (.csv)', action: exportCSV },
        { label: 'Web page, this sheet (.html)', action: () => {
          const html = `<!doctype html><html><head><meta charset="utf-8"><title>${Awfice.escapeHTML(session.meta.name)}</title></head><body>${sheetHTML(sheet())}</body></html>`;
          files.download(files.safeFileName(session.meta.name) + '.html', html, 'text/html');
        } },
      ],
    });
  }

  /* ================================================================ Mount */

  function mount(el) {
    const statusMode = h('span', { class: 'xl-mode' }, 'Ready');
    const stats = h('span', { class: 'xl-stats' });
    fr = ui.frame('awfxel', {
      tabs: buildTabs(),
      onUndo: undo,
      onRedo: redo,
      onRename: (n) => { session.rename(n); fr.setName(n); },
      onFile: openFileMenu,
    });
    el.append(fr.root);
    session = new DocSession('awfxel', {
      getContent: () => book,
      onState: (s) => fr.setSaveState(s),
    });
    appApi = { type: 'awfxel', session, frame: fr, blank: blankBook, load, reload, setReadOnly };

    // Formula bar
    dom.nameBox = h('input', { class: 'xl-namebox', type: 'text', id: 'xl-namebox', 'aria-label': 'Name box: type a cell like B4 and press Enter', spellcheck: 'false' });
    dom.fx = h('input', { class: 'xl-fx', type: 'text', id: 'xl-formula', 'aria-label': 'Formula bar', spellcheck: 'false', autocomplete: 'off' });
    const fxBtn = h('button', { type: 'button', class: 'aw-icon-btn xl-fxbtn', title: 'Insert function', 'aria-label': 'Insert function' }, icon('fx', 17));
    const cancelBtn = h('button', { type: 'button', class: 'aw-icon-btn xl-fxbtn', title: 'Cancel (Esc)', 'aria-label': 'Cancel edit' }, icon('close', 15));
    const okBtn = h('button', { type: 'button', class: 'aw-icon-btn xl-fxbtn', title: 'Enter', 'aria-label': 'Confirm edit' }, icon('check', 16));
    for (const b of [fxBtn, cancelBtn, okBtn]) b.addEventListener('mousedown', (e) => e.preventDefault());
    fxBtn.addEventListener('click', insertFunctionDialog);
    cancelBtn.addEventListener('click', cancelEdit);
    okBtn.addEventListener('click', () => commitEdit());
    const fbar = h('div', { class: 'xl-fbar' }, dom.nameBox, h('span', { class: 'xl-fbar-btns' }, cancelBtn, okBtn, fxBtn), dom.fx);

    dom.nameBox.addEventListener('focus', () => dom.nameBox.select());
    dom.nameBox.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') {
        e.preventDefault();
        const rg = F.parseRangeName(dom.nameBox.value.toUpperCase());
        if (rg) {
          ensureSize(rg.r2, rg.c2);
          if (dom.needsRebuild) { buildGrid(); renderAll(); }
          sel.ar = rg.r1; sel.ac = rg.c1; sel.r = rg.r2; sel.c = rg.c2;
          afterSelect(); scrollToCell(rg.r1, rg.c1);
        } else ui.toast('Type a cell like B4 or a range like A1:C10.');
        focusGrid();
      } else if (e.key === 'Escape') { afterSelect(); focusGrid(); }
    });

    dom.fx.addEventListener('focus', () => {
      if (readOnly) return; // viewers may read formulas here without editing
      if (!editing) startEdit(null, 'edit', true);
      else editing.input = 'fx';
    });
    dom.fx.addEventListener('keydown', onEditorKey);
    dom.fx.addEventListener('input', onEditorInput);
    dom.fx.addEventListener('blur', () => setTimeout(() => {
      if (editing && editing.input === 'fx' && document.activeElement !== dom.fx && document.activeElement !== dom.editor && !ui.modalOpen()) commitEdit();
    }, 0));
    dom.fx.addEventListener('click', refreshEditDecor);
    dom.fx.addEventListener('keyup', () => { if (editing) updateStatus(); });

    // Grid
    dom.wrap = h('div', { class: 'xl-wrap', tabindex: '0', role: 'grid', 'aria-label': 'Spreadsheet' });
    dom.sheetEl = h('div', { class: 'xl-sheet' });
    dom.fillHandle = h('div', { class: 'xl-fill', title: 'Drag to fill' });
    dom.selBox = h('div', { class: 'xl-sel' }, dom.fillHandle);
    dom.activeBox = h('div', { class: 'xl-active' });
    dom.clipBox = h('div', { class: 'xl-clip', hidden: true });
    dom.fillPreview = h('div', { class: 'xl-fillprev', hidden: true });
    dom.refLayer = h('div', { class: 'xl-refs' });
    dom.chartLayer = h('div', { class: 'xl-charts' });
    dom.editor = h('input', { class: 'xl-editor', type: 'text', hidden: true, spellcheck: 'false', autocomplete: 'off', 'aria-label': 'Cell editor' });
    dom.moreRows = h('button', { type: 'button', class: 'xl-more' }, icon('plus', 14), 'Add 100 rows');
    dom.moreRows.addEventListener('click', () => { if (!editable()) return; snapshot(); sheet().rows += 100; dom.needsRebuild = true; changed(); });
    dom.sheetEl.append(dom.selBox, dom.activeBox, dom.clipBox, dom.fillPreview, dom.refLayer, dom.chartLayer, dom.editor, dom.moreRows);
    dom.wrap.append(dom.sheetEl);

    dom.editor.addEventListener('keydown', onEditorKey);
    dom.editor.addEventListener('input', onEditorInput);
    dom.editor.addEventListener('click', refreshEditDecor);
    dom.editor.addEventListener('blur', () => setTimeout(() => {
      if (editing && editing.input !== 'fx' && document.activeElement !== dom.editor && document.activeElement !== dom.fx && !ui.modalOpen()) commitEdit();
    }, 0));

    dom.wrap.addEventListener('mousedown', onGridMouseDown);
    dom.wrap.addEventListener('dblclick', (e) => {
      if (e.target.classList.contains('xl-resize')) { autoFitColumn(e.target._c); return; }
      const td = e.target.closest('td');
      if (td && td._r != null && !editing) { select(td._r, td._c); startEdit(null, 'edit'); }
    });
    dom.wrap.addEventListener('keydown', onGridKey);
    dom.wrap.addEventListener('contextmenu', onContextMenu);
    dom.wrap.addEventListener('scroll', () => { if (editing) positionEditor(); }, { passive: true });

    document.addEventListener('copy', onCopy);
    document.addEventListener('cut', onCopy);
    document.addEventListener('paste', onPaste);

    // Sheet tabs
    dom.tabs = h('div', { class: 'xl-tabs', role: 'tablist', 'aria-label': 'Sheets' });
    const addBtn = h('button', { type: 'button', class: 'aw-icon-btn', title: 'New sheet', 'aria-label': 'New sheet' }, icon('plus', 16));
    addBtn.addEventListener('click', addSheet);
    const sheetMore = h('button', { type: 'button', class: 'aw-icon-btn', title: 'Sheet options', 'aria-label': 'Sheet options' }, icon('more', 16));
    sheetMore.addEventListener('click', () => sheetMenu(sheetMore, book.active));
    const sheetbar = h('div', { class: 'xl-sheetbar' }, addBtn, dom.tabs, sheetMore);

    dom.print = h('div', { class: 'xl-print' });
    fr.work.append(h('div', { class: 'xl-body' }, fbar, dom.wrap, sheetbar), dom.print);
    dom.mode = statusMode;
    dom.stats = stats;
    fr.status.append(statusMode, h('span', { class: 'aw-spacer' }), stats);
    mounted = true;
  }

  function load(content) {
    book = normalizeBook(content) || blankBook();
    history.clear();
    clip = null;
    editing = null;
    dom.editor.hidden = true;
    sel.r = sel.ar = 0; sel.c = sel.ac = 0;
    lastHl = { r1: -1, r2: -1, c1: -1, c2: -1 };
    evaluator = F.createEvaluator(book);
    buildGrid();
    renderAll();
    drawCharts();
    renderSheetTabs();
    afterSelect();
    fr.setName(session.meta.name);
    fr.setSaveState('saved');
    fr.ribbon.setActive('gridlines', book.view.gridlines);
    fr.ribbon.setActive('showFormulas', book.view.formulas);
    fr.ribbon.setActive('showFormulas2', book.view.formulas);
    updateUndo();
    dom.wrap.scrollTop = 0;
    dom.wrap.scrollLeft = 0;
  }

  async function activate(docId) {
    if (await Awfice.activateDoc(appApi, docId)) focusGrid();
  }

  /* Someone else is editing: viewers can move around, select and copy. */
  function setReadOnly(on) {
    readOnly = !!on;
    if (readOnly && editing) cancelEdit();
    dom.fx.readOnly = readOnly;
  }

  /* Shows a newer copy of the workbook, keeping the viewer's sheet,
     selection and scroll position. */
  function reload(content) {
    const keep = { active: book ? book.active : 0, sel: Object.assign({}, sel), top: dom.wrap.scrollTop, left: dom.wrap.scrollLeft };
    load(content);
    if (keep.active !== book.active && book.sheets[keep.active]) {
      book.active = keep.active;
      buildGrid();
      renderAll();
      drawCharts();
      renderSheetTabs();
    }
    const s = sheet();
    sel.ar = Math.min(keep.sel.ar, s.rows - 1); sel.r = Math.min(keep.sel.r, s.rows - 1);
    sel.ac = Math.min(keep.sel.ac, s.cols - 1); sel.c = Math.min(keep.sel.c, s.cols - 1);
    lastHl = { r1: -1, r2: -1, c1: -1, c2: -1 };
    afterSelect();
    dom.wrap.scrollTop = keep.top;
    dom.wrap.scrollLeft = keep.left;
  }

  /* ================================================================ Templates */

  function cellsFrom(rows, styleFn) {
    const cells = {};
    rows.forEach((row, r) => row.forEach((v, c) => {
      if (v === null || v === undefined || v === '') return;
      const cell = { v: String(v) };
      const s = styleFn && styleFn(r, c, v);
      if (s) cell.s = s;
      cells[F.cellName(c, r)] = cell;
    }));
    return cells;
  }

  function budgetBook() {
    const b = blankBook();
    const s = b.sheets[0];
    s.name = 'Budget';
    const items = [['Rent', 1450, 1450, 1450], ['Groceries', 420, 395, 460], ['Utilities', 165, 180, 150], ['Transport', 120, 135, 110], ['Dining out', 180, 210, 160], ['Subscriptions', 45, 45, 52], ['Savings', 400, 400, 450]];
    const rows = [
      ['Household budget'],
      ['Totals and shares update as you change any amount.'],
      [],
      ['Category', 'Jan', 'Feb', 'Mar', 'Total', 'Share'],
    ];
    items.forEach((it, i) => { const r = 5 + i; rows.push([it[0], it[1], it[2], it[3], `=SUM(B${r}:D${r})`, `=E${r}/$E$13`]); });
    rows.push([]);
    rows.push(['Total spending', '=SUM(B5:B11)', '=SUM(C5:C11)', '=SUM(D5:D11)', '=SUM(E5:E11)', '=SUM(F5:F11)']);
    rows.push([]);
    rows.push(['Income', 3200, 3200, 3350, '=SUM(B15:D15)']);
    rows.push(['Left over', '=B15-B13', '=C15-C13', '=D15-D13', '=E15-E13']);
    rows.push(['Savings rate', '=(B11+B16)/B15', '=(C11+C16)/C15', '=(D11+D16)/D15', '=(E11+E16)/E15']);
    s.cells = cellsFrom(rows, (r, c) => {
      if (r === 0) return { b: true, fs: 20 };
      if (r === 1) return { color: '#566074', i: true };
      if (r === 3) return { b: true, bg: '#dff0e6', border: 'bottom', align: c ? 'right' : null };
      if (r === 12) return { b: true, border: 'outline', fmt: c === 5 ? 'percent' : c ? 'currency' : null, dec: c && c < 5 ? 0 : null };
      if (r === 16) return c ? { fmt: 'percent', dec: 1, color: '#17834f', b: true } : { b: true };
      if (r === 15) return c ? { fmt: 'currency', dec: 0, b: true } : { b: true };
      if (c >= 1 && c <= 4) return { fmt: 'currency', dec: 0 };
      if (c === 5) return { fmt: 'percent', dec: 1 };
      return null;
    });
    s.colW = { 0: 150, 1: 90, 2: 90, 3: 90, 4: 100, 5: 80 };
    s.charts = [{ id: 'cbudget', type: 'column', range: 'A4:D11', x: 660, y: 54, w: 470, h: 300, title: 'Spending by month' }];
    return normalizeBook(b);
  }

  function salesBook() {
    const b = blankBook();
    const s = b.sheets[0];
    s.name = 'Sales';
    const data = [
      ['2026-10-03', 'North', 'Priya', 14, 49], ['2026-10-07', 'West', 'Marcus', 9, 129], ['2026-10-12', 'South', 'Elena', 22, 49],
      ['2026-10-18', 'East', 'Tom', 6, 349], ['2026-10-25', 'North', 'Aisha', 17, 129], ['2026-11-02', 'West', 'Priya', 11, 49],
      ['2026-11-09', 'South', 'Marcus', 4, 349], ['2026-11-15', 'East', 'Elena', 19, 129], ['2026-11-21', 'North', 'Tom', 8, 349],
      ['2026-11-27', 'West', 'Aisha', 25, 49],
    ];
    const rows = [['Q4 sales tracker'], ['Add a row for each deal; the summary on the right updates itself.'], ['Date', 'Region', 'Rep', 'Units', 'Unit price', 'Revenue']];
    data.forEach((d, i) => rows.push([...d, `=D${i + 4}*E${i + 4}`]));
    rows.push([]);
    rows.push(['Total', '', '', '=SUM(D4:D13)', '', '=SUM(F4:F13)']);
    const summary = [['Region', 'Revenue', 'Deals'], ...['North', 'South', 'East', 'West'].map((reg, i) => [reg, `=SUMIF($B$4:$B$13,H${5 + i},$F$4:$F$13)`, `=COUNTIF($B$4:$B$13,H${5 + i})`])];
    summary.forEach((row, i) => { rows[3 + i] = rows[3 + i] || []; while (rows[3 + i].length < 7) rows[3 + i].push(''); rows[3 + i].push(...row); });
    rows[10].length = 6; rows[10].push('', 'Best deal by', '=INDEX(C4:C13,MATCH(MAX(F4:F13),F4:F13,0))');
    rows[11].length = 6; rows[11].push('', 'Average deal', '=AVERAGE(F4:F13)');
    s.cells = cellsFrom(rows, (r, c) => {
      if (r === 0) return { b: true, fs: 20 };
      if (r === 1) return { color: '#566074', i: true };
      if (r === 2 && c <= 5) return { b: true, bg: '#dff0e6', border: 'bottom', align: c >= 3 ? 'right' : null };
      if (r === 3 && c >= 7) return { b: true, bg: '#e3f2fd', border: 'bottom', align: c >= 8 ? 'right' : null };
      if (r === 14) return { b: true, border: 'outline', fmt: c === 5 ? 'currency' : null, dec: c === 5 ? 0 : null };
      if (c === 0 && r >= 3 && r <= 12) return { fmt: 'date' };
      if ((c === 4 || c === 5) && r >= 3 && r <= 12) return { fmt: 'currency', dec: 0 };
      if (c === 8 && r >= 4 && r <= 7) return { fmt: 'currency', dec: 0 };
      if (c === 7 && r >= 10) return { b: true };
      if (c === 8 && r === 11) return { fmt: 'currency', dec: 0 };
      return null;
    });
    s.colW = { 0: 110, 1: 80, 2: 80, 3: 64, 4: 88, 5: 96, 6: 24, 7: 100, 8: 110, 9: 64 };
    s.charts = [{ id: 'csales', type: 'bar', range: 'H4:I8', x: 46 + 110 + 80 + 80 + 64 + 88 + 96 + 24 + 100 + 110 + 64 + 24, y: 54, w: 400, h: 260, title: 'Revenue by region' }];
    return normalizeBook(b);
  }

  const thumbGrid = (accentRow, bars) => `<svg viewBox="0 0 120 90" xmlns="http://www.w3.org/2000/svg"><rect width="120" height="90" fill="#ffffff"/>${accentRow ? '<rect x="8" y="16" width="104" height="9" fill="#dff0e6"/>' : ''}<g stroke="#dfe3ea" stroke-width="1">${[16, 25, 34, 43, 52, 61, 70, 79].map((y) => `<line x1="8" x2="112" y1="${y}" y2="${y}"/>`).join('')}${[8, 38, 64, 88, 112].map((x) => `<line y1="16" y2="79" x1="${x}" x2="${x}"/>`).join('')}</g>${accentRow ? '<rect x="8" y="6" width="44" height="5" rx="2" fill="#1a2030"/>' : ''}${bars ? `<g>${bars}</g>` : ''}</svg>`;

  const templates = [
    { id: 'blank', name: 'Blank workbook', thumb: thumbGrid(false), build: blankBook },
    { id: 'budget', name: 'Household budget', docName: 'Budget', sample: true, sampleName: 'Household budget (sample)', description: 'Monthly spending with totals, shares and a chart',
      thumb: thumbGrid(true, '<rect x="72" y="46" width="7" height="24" rx="1.5" fill="#257de0"/><rect x="81" y="38" width="7" height="32" rx="1.5" fill="#f47230"/><rect x="90" y="52" width="7" height="18" rx="1.5" fill="#00b894"/><rect x="99" y="42" width="7" height="28" rx="1.5" fill="#257de0"/>'),
      build: budgetBook },
    { id: 'sales', name: 'Sales tracker', docName: 'Sales tracker', description: 'Deals by region with SUMIF summaries',
      thumb: thumbGrid(true, '<rect x="64" y="42" width="34" height="6" rx="1.5" fill="#257de0"/><rect x="64" y="51" width="22" height="6" rx="1.5" fill="#257de0"/><rect x="64" y="60" width="40" height="6" rx="1.5" fill="#257de0"/><rect x="64" y="69" width="28" height="6" rx="1.5" fill="#257de0"/>'),
      build: salesBook },
  ];

  Awfice.register('awfxel', {
    mount,
    activate,
    deactivate() { if (editing) commitEdit(); Awfice.deactivateDoc(appApi); },
    unsaved: () => !!(session && session.unsaved),
    flush() { if (session) session.flush(); },
    blank: blankBook,
    templates,
    importData,
    downloadNative,
  });
})();
