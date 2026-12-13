/* AwferPoint: the Awfice presentation app.
   Slides with layouts and themes, text boxes, shapes and pictures you can
   move and resize, speaker notes, transitions and a full-screen show. */
(function () {
  'use strict';
  const { h, icon, store, ui, files, History, DocSession, modKey, kbd, escapeHTML } = Awfice;

  const SIZES = { '16:9': [1280, 720], '4:3': [960, 720] };
  const SANS = '"Segoe UI", system-ui, -apple-system, "Helvetica Neue", Arial, sans-serif';
  const THEMES = {
    paper: { name: 'Paper', bg: '#ffffff', fg: '#1d2230', muted: '#5c667a', accent: '#d4572a', onAccent: '#ffffff', title: 'Georgia, "Times New Roman", serif', body: SANS },
    midnight: { name: 'Midnight', bg: '#111a2c', fg: '#eef2fb', muted: '#a8b3cb', accent: '#6ea8ff', onAccent: '#0b1220', title: '"Trebuchet MS", "Segoe UI", sans-serif', body: SANS },
    citrus: { name: 'Citrus', bg: '#fff3d6', fg: '#38290f', muted: '#7a6440', accent: '#e46f12', onAccent: '#ffffff', title: '"Gill Sans", "Gill Sans MT", "Trebuchet MS", sans-serif', body: SANS },
    forest: { name: 'Forest', bg: '#11312a', fg: '#e9f5ef', muted: '#a7c9b9', accent: '#8bd5ab', onAccent: '#0c2620', title: 'Georgia, serif', body: SANS },
    blueprint: { name: 'Blueprint', bg: '#1a4782', fg: '#ffffff', muted: '#c7d8f2', accent: '#ffd166', onAccent: '#1a2b45', title: '"Courier New", Courier, monospace', body: SANS },
    mono: { name: 'Mono', bg: '#f3f3f1', fg: '#111111', muted: '#5a5a5a', accent: '#111111', onAccent: '#ffffff', title: '"Helvetica Neue", Helvetica, Arial, sans-serif', body: '"Helvetica Neue", Helvetica, Arial, sans-serif' },
  };
  const LAYOUTS = [
    { id: 'title', label: 'Title slide' },
    { id: 'content', label: 'Title and content' },
    { id: 'two', label: 'Two content' },
    { id: 'section', label: 'Section header' },
    { id: 'titleOnly', label: 'Title only' },
    { id: 'blank', label: 'Blank' },
  ];
  const TRANSITIONS = [
    { id: 'none', label: 'None' },
    { id: 'fade', label: 'Fade' },
    { id: 'push', label: 'Push' },
    { id: 'zoom', label: 'Zoom' },
  ];
  const SHAPES = [
    { id: 'rect', label: 'Rectangle', icon: 'rect' },
    { id: 'rounded', label: 'Rounded rectangle', icon: 'rounded' },
    { id: 'ellipse', label: 'Oval', icon: 'ellipse' },
    { id: 'triangle', label: 'Triangle', icon: 'triangle' },
    { id: 'arrow', label: 'Arrow', icon: 'arrowShape' },
    { id: 'star', label: 'Star', icon: 'star' },
  ];
  const FONT_SIZES = ['12', '14', '16', '18', '20', '24', '28', '32', '36', '40', '44', '54', '64', '72', '88', '96', '120'];

  /* Slide CSS lives here so the editor and exported shows share it. */
  const SLIDE_CSS = `
.pp-slide{position:relative;overflow:hidden;background:var(--pp-bg);color:var(--pp-fg);font-family:var(--pp-body);transform-origin:0 0;}
.pp-el{position:absolute;box-sizing:border-box;}
.pp-shape-bg{position:absolute;inset:0;}
.pp-shape-bg svg{width:100%;height:100%;display:block;overflow:visible;}
.pp-el img{width:100%;height:100%;object-fit:cover;display:block;user-select:none;-webkit-user-drag:none;}
.pp-text{position:absolute;inset:0;display:flex;flex-direction:column;padding:10px 16px;}
.pp-tc{outline:none;line-height:1.18;overflow-wrap:break-word;min-height:1.2em;}
.pp-tc p,.pp-tc div{margin:0;}
.pp-tc ul,.pp-tc ol{margin:0;padding-left:1.15em;}
.pp-tc li{margin:0 0 .45em;}
.pp-tc li::marker{color:var(--pp-accent);}
.pp-role-title .pp-tc{font-family:var(--pp-title);font-weight:600;letter-spacing:-.01em;line-height:1.08;}
.pp-role-subtitle .pp-tc{color:var(--pp-muted);}
.pp-shape .pp-tc{color:var(--pp-on-accent);}
.pp-tc a{color:inherit;}`;

  let fr = null;
  let session = null;
  let deck = null;
  let current = 0;
  let selected = null; // element id
  let editing = null; // { el, tc, before, dirty }
  let scale = 1;
  let clipEl = null;
  const history = new History(80);
  const dom = {};

  let readOnly = false; // someone else is editing (shared mode)
  let appApi = null;

  /* In view-only mode, changes are refused with a gentle reminder. */
  function editable() {
    if (!readOnly) return true;
    if (!editable.warned || Date.now() - editable.warned > 4000) {
      editable.warned = Date.now();
      ui.toast('Someone else is editing this presentation, so it’s view only for you.');
    }
    return false;
  }

  const W = () => SIZES[deck.size][0];
  const H = () => SIZES[deck.size][1];
  const slide = () => deck.slides[current];
  const theme = () => THEMES[deck.theme] || THEMES.paper;
  const uid = () => Math.random().toString(36).slice(2, 10);

  /* ================================================================ Model */

  function layoutEls(layout, w, hgt) {
    const m = 72;
    const T = (o) => Object.assign({ id: uid(), kind: 'text', html: '', align: 'left', valign: 'top' }, o);
    switch (layout) {
      case 'title': return [
        T({ role: 'title', x: m + 24, y: hgt * 0.3, w: w - 2 * m - 48, h: 150, fontSize: w < 1100 ? 56 : 66, align: 'center', valign: 'bottom', placeholder: 'Click to add title' }),
        T({ role: 'subtitle', x: m + 24, y: hgt * 0.3 + 164, w: w - 2 * m - 48, h: 80, fontSize: 28, align: 'center', placeholder: 'Click to add subtitle' }),
      ];
      case 'content': return [
        T({ role: 'title', x: m, y: 44, w: w - 2 * m, h: 104, fontSize: 44, valign: 'middle', placeholder: 'Click to add title' }),
        T({ role: 'body', x: m, y: 168, w: w - 2 * m, h: hgt - 168 - 56, fontSize: 28, bullets: true, placeholder: 'Click to add text' }),
      ];
      case 'two': {
        const cw = (w - 2 * m - 48) / 2;
        return [
          T({ role: 'title', x: m, y: 44, w: w - 2 * m, h: 104, fontSize: 44, valign: 'middle', placeholder: 'Click to add title' }),
          T({ role: 'body', x: m, y: 168, w: cw, h: hgt - 168 - 56, fontSize: 26, bullets: true, placeholder: 'Click to add text' }),
          T({ role: 'body2', x: m + cw + 48, y: 168, w: cw, h: hgt - 168 - 56, fontSize: 26, bullets: true, placeholder: 'Click to add text' }),
        ];
      }
      case 'section': return [
        T({ role: 'title', x: m, y: hgt * 0.38, w: w - 2 * m, h: 130, fontSize: 60, valign: 'bottom', placeholder: 'Click to add section title' }),
        T({ role: 'subtitle', x: m, y: hgt * 0.38 + 140, w: w - 2 * m, h: 70, fontSize: 26, placeholder: 'Click to add text' }),
      ];
      case 'titleOnly': return [T({ role: 'title', x: m, y: 44, w: w - 2 * m, h: 104, fontSize: 44, valign: 'middle', placeholder: 'Click to add title' })];
      default: return [];
    }
  }

  function newSlide(layout) {
    return { id: uid(), layout, bg: null, transition: 'fade', notes: '', els: layoutEls(layout, W(), H()) };
  }

  function blankDeck() {
    const d = { format: 'awferpoint', version: 1, size: '16:9', theme: 'paper', slides: [] };
    const prev = deck;
    deck = d;
    d.slides.push(newSlide('title'));
    deck = prev;
    return d;
  }

  function normalizeDeck(d) {
    if (!d || !Array.isArray(d.slides)) return null;
    d.format = 'awferpoint';
    d.version = 1;
    if (!SIZES[d.size]) d.size = '16:9';
    if (!THEMES[d.theme]) d.theme = 'paper';
    if (!d.slides.length) d.slides.push({ id: uid(), layout: 'blank', els: [] });
    for (const s of d.slides) {
      s.id = s.id || uid();
      s.els = Array.isArray(s.els) ? s.els : [];
      s.notes = s.notes || '';
      s.transition = s.transition || 'none';
      for (const e of s.els) {
        e.id = e.id || uid();
        e.kind = e.kind || 'text';
        if (e.html) e.html = Awfice.sanitizeHTML(e.html);
      }
    }
    return d;
  }

  const findEl = (id, s) => (s || slide()).els.find((e) => e.id === id);
  function snapshot() { history.push(JSON.stringify(deck)); updateUndo(); }
  function updateUndo() { if (fr) fr.setUndo(history.canUndo || !!(editing && editing.dirty), history.canRedo); }

  /* ================================================================ Rendering */

  function themeVars(t) {
    return { '--pp-bg': t.bg, '--pp-fg': t.fg, '--pp-muted': t.muted, '--pp-accent': t.accent, '--pp-on-accent': t.onAccent, '--pp-title': t.title, '--pp-body': t.body };
  }

  function shapeBg(e) {
    const fill = e.fill || 'var(--pp-accent)';
    const stroke = e.stroke || 'none';
    const div = h('div', { class: 'pp-shape-bg' });
    if (e.shape === 'rect' || e.shape === 'rounded' || e.shape === 'ellipse') {
      Object.assign(div.style, {
        background: fill,
        border: e.stroke ? `3px solid ${stroke}` : 'none',
        borderRadius: e.shape === 'ellipse' ? '50%' : e.shape === 'rounded' ? '22px' : '0',
        boxSizing: 'border-box',
      });
      return div;
    }
    const pts = {
      triangle: '50,0 100,100 0,100',
      arrow: '0,30 60,30 60,6 100,50 60,94 60,70 0,70',
      star: '50,2 62,36 98,37 69,58 80,94 50,73 20,94 31,58 2,37 38,36',
    }[e.shape] || '0,0 100,0 100,100 0,100';
    div.innerHTML = `<svg viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true"><polygon points="${pts}" fill="${escapeHTML(fill)}" stroke="${escapeHTML(stroke)}" stroke-width="3" vector-effect="non-scaling-stroke" stroke-linejoin="round"/></svg>`;
    return div;
  }

  function renderEl(e, interactive) {
    const div = h('div', { class: 'pp-el pp-' + e.kind + (e.role ? ' pp-role-' + e.role.replace(/\d+$/, '') : ''), 'data-id': e.id });
    Object.assign(div.style, { left: e.x + 'px', top: e.y + 'px', width: e.w + 'px', height: e.h + 'px' });
    if (e.kind === 'shape') div.append(shapeBg(e));
    else if (e.kind === 'text' && e.fill) div.style.background = e.fill;
    if (e.kind === 'image') {
      div.append(h('img', { src: e.src, alt: e.alt || '', draggable: 'false' }));
      if (e.fit === 'contain') div.firstChild.style.objectFit = 'contain';
      return div;
    }
    const tc = h('div', { class: 'pp-tc' + (e.bullets ? ' pp-bul' : '') });
    tc.innerHTML = e.html || '';
    if (interactive && e.placeholder) tc.dataset.placeholder = e.placeholder;
    Object.assign(tc.style, { fontSize: (e.fontSize || 28) + 'px', textAlign: e.align || 'left' });
    if (e.color) tc.style.color = e.color;
    const box = h('div', { class: 'pp-text', style: { justifyContent: { top: 'flex-start', middle: 'center', bottom: 'flex-end' }[e.valign || 'top'] } }, tc);
    if (e.kind === 'shape' && !e.valign) box.style.justifyContent = 'center';
    div.append(box);
    if (!interactive && !e.html) box.hidden = true;
    return div;
  }

  function renderSlide(s, interactive) {
    const t = theme();
    const root = h('div', { class: 'pp-slide' });
    Awfice.setStyles(root, Object.assign(themeVars(t), { width: W() + 'px', height: H() + 'px' }));
    if (s.bg) root.style.background = s.bg;
    for (const e of s.els) root.append(renderEl(e, interactive));
    return root;
  }

  function renderStage() {
    if (dom.slideEl) dom.slideEl.remove();
    dom.slideEl = renderSlide(slide(), true);
    dom.slideEl.classList.add('pp-edit');
    dom.frame.prepend(dom.slideEl);
    fitStage();
    drawSelection();
    dom.notes.value = slide().notes || '';
    syncRibbon();
    updateStatus();
  }

  function fitStage() {
    if (!dom.stage || !deck) return;
    const sw = dom.stage.clientWidth, sh = dom.stage.clientHeight;
    if (!sw || !sh) return;
    const pad = sw < 600 ? 16 : 40;
    scale = Math.max(0.05, Math.min((sw - pad * 2) / W(), (sh - pad * 2) / H()));
    dom.frame.style.width = W() * scale + 'px';
    dom.frame.style.height = H() * scale + 'px';
    if (dom.slideEl) dom.slideEl.style.transform = `scale(${scale})`;
    drawSelection();
  }

  const THUMB_W = 168;
  function thumbFor(s) {
    const box = h('div', { class: 'pp-thumb-box', style: { width: THUMB_W + 'px', height: (THUMB_W * H()) / W() + 'px' } });
    const el = renderSlide(s, false);
    el.style.transform = `scale(${THUMB_W / W()})`;
    box.append(el);
    return box;
  }

  function renderThumbs() {
    dom.thumbs.textContent = '';
    deck.slides.forEach((s, i) => {
      const item = h('div', { class: 'pp-thumb' + (i === current ? ' pp-thumb-on' : ''), draggable: 'true', tabindex: '0', role: 'option', 'aria-selected': String(i === current), 'aria-label': 'Slide ' + (i + 1), 'data-i': i },
        h('span', { class: 'pp-thumb-num' }, String(i + 1), s.transition && s.transition !== 'none' ? h('span', { class: 'pp-thumb-tr', title: 'Transition: ' + s.transition }, '✦') : null),
        thumbFor(s));
      item.addEventListener('click', () => goTo(i));
      item.addEventListener('contextmenu', (e) => { e.preventDefault(); goTo(i); slideMenu(null, { x: e.clientX, y: e.clientY }); });
      item.addEventListener('dragstart', (e) => { if (readOnly) { e.preventDefault(); return; } e.dataTransfer.setData('text/x-awf-slide', String(i)); e.dataTransfer.effectAllowed = 'move'; item.classList.add('pp-dragging'); });
      item.addEventListener('dragend', () => { item.classList.remove('pp-dragging'); clearDropMarks(); });
      item.addEventListener('dragover', (e) => {
        if (![...e.dataTransfer.types].includes('text/x-awf-slide')) return;
        e.preventDefault();
        const r = item.getBoundingClientRect();
        clearDropMarks();
        item.classList.add(e.clientY < r.top + r.height / 2 ? 'pp-drop-before' : 'pp-drop-after');
      });
      item.addEventListener('drop', (e) => {
        const from = +e.dataTransfer.getData('text/x-awf-slide');
        if (Number.isNaN(from)) return;
        e.preventDefault();
        const r = item.getBoundingClientRect();
        let to = i + (e.clientY < r.top + r.height / 2 ? 0 : 1);
        if (from < to) to--;
        clearDropMarks();
        moveSlideTo(from, to);
      });
      dom.thumbs.append(item);
    });
    const add = h('button', { type: 'button', class: 'pp-thumb-add' }, icon('plus', 16), 'New slide');
    add.addEventListener('click', () => addSlide(slide() && slide().layout === 'title' ? 'content' : (slide() ? slide().layout : 'content')));
    dom.thumbs.append(add);
    const on = dom.thumbs.querySelector('.pp-thumb-on');
    if (on) on.scrollIntoView({ block: 'nearest' });
  }
  function clearDropMarks() { dom.thumbs.querySelectorAll('.pp-drop-before,.pp-drop-after').forEach((x) => x.classList.remove('pp-drop-before', 'pp-drop-after')); }

  let thumbTimer = null;
  function thumbSoon() {
    clearTimeout(thumbTimer);
    thumbTimer = setTimeout(() => {
      const item = dom.thumbs.querySelector(`.pp-thumb[data-i="${current}"]`);
      if (!item) return renderThumbs();
      item.querySelector('.pp-thumb-box').replaceWith(thumbFor(slide()));
    }, 160);
  }

  function changed(opts) {
    const o = opts || {};
    session.changed();
    if (o.stage !== false) renderStage();
    if (o.thumbs === 'all') renderThumbs(); else thumbSoon();
    updateUndo();
  }

  function updateStatus() {
    dom.slideInfo.textContent = `Slide ${current + 1} of ${deck.slides.length}`;
    dom.themeInfo.textContent = theme().name + ' theme';
  }

  /* ================================================================ Selection */

  function elView(id) { return dom.slideEl && dom.slideEl.querySelector(`.pp-el[data-id="${id}"]`); }

  function select(id) {
    if (editing && (!id || editing.el.id !== id)) stopTextEdit();
    selected = id;
    drawSelection();
    syncRibbon();
  }

  function drawSelection() {
    const e = selected && findEl(selected);
    dom.sel.hidden = !e;
    if (!e) return;
    Object.assign(dom.sel.style, { left: e.x * scale + 'px', top: e.y * scale + 'px', width: e.w * scale + 'px', height: e.h * scale + 'px' });
    dom.sel.classList.toggle('pp-sel-editing', !!(editing && editing.el.id === e.id));
  }

  /* ================================================================ Text editing */

  function startTextEdit(e, at) {
    if (!editable()) return;
    if (e.kind === 'image') return;
    if (editing && editing.el.id === e.id) return;
    stopTextEdit();
    select(e.id);
    const view = elView(e.id);
    if (!view) return;
    const tc = view.querySelector('.pp-tc');
    view.querySelector('.pp-text').hidden = false;
    editing = { el: e, tc, before: JSON.stringify(deck), dirty: false };
    tc.contentEditable = 'true';
    tc.spellcheck = true;
    tc.focus({ preventScroll: true });
    if (e.bullets && !tc.textContent.trim()) {
      tc.innerHTML = '<ul><li><br></li></ul>';
      placeCaretIn(tc.querySelector('li'), false);
    } else if (at && document.caretRangeFromPoint) {
      const r = document.caretRangeFromPoint(at.x, at.y);
      if (r && tc.contains(r.startContainer)) { const s = window.getSelection(); s.removeAllRanges(); s.addRange(r); }
      else placeCaretIn(tc, true);
    } else placeCaretIn(tc, true);
    try { document.execCommand('styleWithCSS', false, true); } catch (err) { /* ignore */ }
    drawSelection();
    syncRibbon();
  }

  function placeCaretIn(el, atEnd) {
    const r = document.createRange();
    r.selectNodeContents(el);
    r.collapse(!atEnd);
    const s = window.getSelection();
    s.removeAllRanges();
    s.addRange(r);
  }

  function selectAllIn(el) {
    const r = document.createRange();
    r.selectNodeContents(el);
    const s = window.getSelection();
    s.removeAllRanges();
    s.addRange(r);
  }

  function cleanHTML(tc) {
    const text = tc.textContent.replace(/​/g, '').trim();
    if (!text && !tc.querySelector('img')) return '';
    return Awfice.sanitizeHTML(tc.innerHTML);
  }

  function onTextInput() {
    if (!editing) return;
    if (!editing.dirty) { history.push(editing.before); editing.dirty = true; }
    editing.tc.querySelectorAll('font[size="7"]').forEach((f) => { f.removeAttribute('size'); f.style.fontSize = (editing.pendingPx || 32) + 'px'; });
    editing.el.html = editing.tc.innerHTML;
    session.changed();
    thumbSoon();
    updateUndo();
  }

  function stopTextEdit() {
    if (!editing) return;
    const { el, tc } = editing;
    const html = cleanHTML(tc);
    tc.contentEditable = 'false';
    window.getSelection().removeAllRanges();
    const wasDirty = editing.dirty || html !== (el.html || '');
    editing = null;
    el.html = html;
    if (wasDirty) {
      session.changed();
      thumbSoon();
    }
    const view = elView(el.id);
    if (view) {
      const fresh = renderEl(el, true);
      view.replaceWith(fresh);
    }
    drawSelection();
    updateUndo();
  }

  /* Applies a text command to the whole element when it isn't being edited. */
  function withWholeText(e, fn) {
    const view = elView(e.id);
    const tc = view && view.querySelector('.pp-tc');
    if (!tc) return;
    snapshot();
    tc.contentEditable = 'true';
    tc.focus({ preventScroll: true });
    selectAllIn(tc);
    try { document.execCommand('styleWithCSS', false, true); } catch (err) { /* ignore */ }
    fn();
    e.html = cleanHTML(tc);
    tc.contentEditable = 'false';
    window.getSelection().removeAllRanges();
    dom.stage.focus({ preventScroll: true });
    changed();
  }

  /* Puts focus and the remembered caret back into the box being edited
     (a colour picker or font-size list may have taken focus). */
  function restoreEditRange() {
    if (!editing) return;
    if (document.activeElement !== editing.tc) editing.tc.focus({ preventScroll: true });
    if (editing.range && editing.tc.contains(editing.range.startContainer)) {
      const s = window.getSelection();
      s.removeAllRanges();
      s.addRange(editing.range);
    }
  }

  function textCommand(cmd, value) {
    if (!editable()) return;
    if (editing) {
      restoreEditRange();
      document.execCommand(cmd, false, value == null ? null : value);
      onTextInput();
      syncRibbon();
      return;
    }
    const e = selected && findEl(selected);
    if (!e || e.kind === 'image') { ui.toast('Select a text box or shape first.'); return; }
    withWholeText(e, () => document.execCommand(cmd, false, value == null ? null : value));
  }

  function setProp(props, opts) {
    if (!editable()) return;
    const e = selected && findEl(selected);
    if (!e) { ui.toast('Select something on the slide first.'); return; }
    if (editing) stopTextEdit();
    snapshot();
    Object.assign(e, props);
    if (opts && opts.stripSizes && e.html) e.html = e.html.replace(/font-size:\s*[^;"]+;?/gi, '');
    changed();
  }

  function setFontSize(px) {
    if (!editable()) return;
    if (editing) {
      restoreEditRange();
      const s = window.getSelection();
      if (s.rangeCount && !s.isCollapsed) {
        editing.pendingPx = px;
        document.execCommand('styleWithCSS', false, false);
        document.execCommand('fontSize', false, '7');
        document.execCommand('styleWithCSS', false, true);
        onTextInput();
        return;
      }
    }
    setProp({ fontSize: px }, { stripSizes: true });
  }

  function setColor(c) {
    if (!editable()) return;
    if (editing) {
      restoreEditRange();
      const s = window.getSelection();
      if (s.rangeCount && !s.isCollapsed) { textCommand('foreColor', c || theme().fg); return; }
    }
    setProp({ color: c }, {});
    const e = selected && findEl(selected);
    if (e && e.html) { e.html = e.html.replace(/(^|[;"\s])color:\s*[^;"]+;?/gi, '$1'); renderStage(); }
  }

  /* ================================================================ Element ops */

  function addElement(e) {
    if (!editable()) return;
    if (editing) stopTextEdit();
    snapshot();
    slide().els.push(e);
    selected = e.id;
    changed();
    return e;
  }

  function addTextBox() {
    if (!editable()) return;
    const e = addElement({ id: uid(), kind: 'text', x: W() / 2 - 240, y: H() / 2 - 40, w: 480, h: 80, html: '', fontSize: 28, align: 'left', valign: 'top' });
    startTextEdit(e);
  }

  function addShape(shape) {
    if (!editable()) return;
    const size = shape === 'arrow' ? [300, 160] : shape === 'rect' || shape === 'rounded' ? [320, 180] : [220, 220];
    addElement({ id: uid(), kind: 'shape', shape, x: W() / 2 - size[0] / 2, y: H() / 2 - size[1] / 2, w: size[0], h: size[1], html: '', fontSize: 24, align: 'center', valign: 'middle', fill: null, stroke: null });
  }

  async function addPicture(dataURL, name) {
    if (!editable()) return;
    let src = dataURL;
    if (!src) {
      const res = await files.pickFile('image/*', { dataURL: true });
      if (!res) return;
      src = res.data;
      name = res.name;
    }
    let img = await files.shrinkImage(src, 1600);
    if (img) img = Object.assign({}, img, { src: await files.storeImage(img.src) });
    if (!img) { ui.toast('That picture couldn’t be read.', { kind: 'error' }); return; }
    const maxW = W() * 0.6, maxH = H() * 0.6;
    const k = Math.min(1, maxW / img.w, maxH / img.h);
    const w = Math.round(img.w * k), hgt = Math.round(img.h * k);
    addElement({ id: uid(), kind: 'image', src: img.src, alt: (name || '').replace(/\.[^.]+$/, ''), x: (W() - w) / 2, y: (H() - hgt) / 2, w, h: hgt });
  }

  function deleteSelected() {
    if (!editable()) return;
    const e = selected && findEl(selected);
    if (!e) return;
    if (editing) stopTextEdit();
    snapshot();
    slide().els = slide().els.filter((x) => x !== e);
    selected = null;
    changed();
  }

  function duplicateSelected() {
    if (!editable()) return;
    const e = selected && findEl(selected);
    if (!e) { duplicateSlide(); return; }
    if (editing) stopTextEdit();
    const copy = JSON.parse(JSON.stringify(e));
    copy.id = uid();
    copy.x += 24; copy.y += 24;
    delete copy.role; delete copy.placeholder;
    addElement(copy);
  }

  function arrange(dir) {
    if (!editable()) return;
    const e = selected && findEl(selected);
    if (!e) return;
    const els = slide().els;
    const i = els.indexOf(e);
    const j = dir === 'front' ? els.length - 1 : dir === 'back' ? 0 : i + (dir === 'forward' ? 1 : -1);
    if (j < 0 || j >= els.length || i === j) return;
    snapshot();
    els.splice(i, 1);
    els.splice(j, 0, e);
    changed();
  }

  function nudge(dx, dy) {
    if (!editable()) return;
    const e = selected && findEl(selected);
    if (!e) return;
    if (!nudge.timer) snapshot();
    clearTimeout(nudge.timer);
    nudge.timer = setTimeout(() => { nudge.timer = null; }, 600);
    e.x += dx; e.y += dy;
    const v = elView(e.id);
    if (v) { v.style.left = e.x + 'px'; v.style.top = e.y + 'px'; }
    drawSelection();
    session.changed();
    thumbSoon();
  }

  /* ================================================================ Slide ops */

  function goTo(i) {
    if (i < 0 || i >= deck.slides.length) return;
    if (editing) stopTextEdit();
    commitNotes();
    current = i;
    selected = null;
    renderStage();
    dom.thumbs.querySelectorAll('.pp-thumb').forEach((t, k) => { t.classList.toggle('pp-thumb-on', k === i); t.setAttribute('aria-selected', String(k === i)); });
    const on = dom.thumbs.querySelector('.pp-thumb-on');
    if (on) on.scrollIntoView({ block: 'nearest' });
  }

  function addSlide(layout) {
    if (!editable()) return;
    if (editing) stopTextEdit();
    snapshot();
    deck.slides.splice(current + 1, 0, newSlide(layout));
    current++;
    selected = null;
    changed({ thumbs: 'all' });
  }

  function duplicateSlide() {
    if (!editable()) return;
    if (editing) stopTextEdit();
    snapshot();
    const copy = JSON.parse(JSON.stringify(slide()));
    copy.id = uid();
    copy.els.forEach((e) => { e.id = uid(); });
    deck.slides.splice(current + 1, 0, copy);
    current++;
    selected = null;
    changed({ thumbs: 'all' });
  }

  function deleteSlide() {
    if (!editable()) return;
    if (deck.slides.length === 1) { ui.toast('A presentation needs at least one slide.'); return; }
    if (editing) stopTextEdit();
    snapshot();
    deck.slides.splice(current, 1);
    current = Math.min(current, deck.slides.length - 1);
    selected = null;
    changed({ thumbs: 'all' });
  }

  function moveSlideTo(from, to) {
    if (!editable()) return;
    if (from === to || to < 0 || to >= deck.slides.length) return;
    snapshot();
    const [s] = deck.slides.splice(from, 1);
    deck.slides.splice(to, 0, s);
    current = to;
    changed({ thumbs: 'all' });
  }

  function applyLayout(layout) {
    if (!editable()) return;
    if (editing) stopTextEdit();
    snapshot();
    const s = slide();
    const fresh = layoutEls(layout, W(), H());
    const byRole = {};
    for (const e of s.els) if (e.role) byRole[e.role] = e;
    const keep = s.els.filter((e) => !e.role);
    const out = fresh.map((n) => {
      const old = byRole[n.role] || (n.role === 'body2' ? null : n.role === 'subtitle' ? byRole.body : n.role === 'body' ? byRole.subtitle : null);
      if (old && old.html) { n.html = old.html; if (n.bullets !== !!old.bullets && n.role === 'subtitle') n.html = n.html.replace(/<\/?(ul|ol|li)[^>]*>/g, ' '); }
      if (old) delete byRole[old.role];
      return n;
    });
    // Placeholders with text that the new layout has no slot for are kept.
    for (const leftover of Object.values(byRole)) if (leftover.html) out.push(leftover);
    s.els = out.concat(keep);
    s.layout = layout;
    selected = null;
    changed();
  }

  function setTransition(t, all) {
    if (!editable()) return;
    snapshot();
    if (all) deck.slides.forEach((s) => { s.transition = t; });
    else slide().transition = t;
    changed({ thumbs: 'all', stage: false });
    syncRibbon();
    if (!all && t !== 'none') previewTransition();
    ui.toast(all ? 'Transition applied to every slide' : TRANSITIONS.find((x) => x.id === t).label + ' transition on slide ' + (current + 1));
  }

  function previewTransition() {
    const t = slide().transition;
    if (!t || t === 'none') return;
    dom.frame.classList.remove('pp-tr-fade', 'pp-tr-push', 'pp-tr-zoom');
    void dom.frame.offsetWidth;
    dom.frame.classList.add('pp-tr-' + t);
    setTimeout(() => dom.frame.classList.remove('pp-tr-' + t), 700);
  }

  function setTheme(id) {
    if (!editable()) return;
    if (editing) stopTextEdit();
    snapshot();
    deck.theme = id;
    changed({ thumbs: 'all' });
    syncRibbon();
  }

  function setSize(size) {
    if (!editable()) return;
    if (size === deck.size) return;
    snapshot();
    const [ow] = SIZES[deck.size];
    const [nw] = SIZES[size];
    const k = nw / ow;
    for (const s of deck.slides) for (const e of s.els) { e.x *= k; e.w *= k; if (e.kind !== 'text') { /* keep height */ } }
    deck.size = size;
    changed({ thumbs: 'all' });
  }

  let notesBefore = null;
  function commitNotes() {
    if (!dom.notes || !deck || !deck.slides) return;
    if (notesBefore && notesBefore !== JSON.stringify(deck)) { history.push(notesBefore); updateUndo(); }
    notesBefore = null;
    if (dom.notes.value !== (slide().notes || '')) { slide().notes = dom.notes.value; session.changed(); }
  }

  function slideMenu(anchor, at) {
    if (!editable()) return;
    ui.menu(anchor, [
      { label: 'New slide', icon: 'slideAdd', shortcut: 'Ctrl+M', action: () => addSlide(slide().layout === 'title' ? 'content' : slide().layout) },
      { label: 'Duplicate slide', icon: 'copy', action: duplicateSlide },
      { label: 'Move up', icon: 'up', disabled: current === 0, action: () => moveSlideTo(current, current - 1) },
      { label: 'Move down', icon: 'down', disabled: current === deck.slides.length - 1, action: () => moveSlideTo(current, current + 1) },
      '-',
      { header: 'Layout' },
      ...LAYOUTS.map((l) => ({ label: l.label, checked: slide().layout === l.id, action: () => applyLayout(l.id) })),
      '-',
      { label: 'Delete slide', icon: 'trash', danger: true, disabled: deck.slides.length === 1, action: deleteSlide },
    ], at ? { at } : undefined);
  }

  /* ================================================================ Mouse on the stage */

  function slidePoint(ev) {
    const r = dom.frame.getBoundingClientRect();
    return { x: (ev.clientX - r.left) / scale, y: (ev.clientY - r.top) / scale };
  }

  function onStageDown(ev) {
    if (readOnly) { dom.stage.focus({ preventScroll: true }); return; }
    if (ev.button !== 0 && ev.button !== 2) return;
    const handle = ev.target.closest('.pp-handle');
    if (handle) { startResize(ev, handle.dataset.dir); return; }
    const view = ev.target.closest('.pp-el');
    if (editing && view && view.dataset.id === editing.el.id) return; // clicks inside the box being edited place the caret
    if (ev.target.closest('.pp-sel') && selected && !handle) {
      // Clicking inside the selection frame of the selected element.
      const e = findEl(selected);
      if (ev.detail >= 2 && e && e.kind !== 'image') { ev.preventDefault(); startTextEdit(e, { x: ev.clientX, y: ev.clientY }); return; }
      startMove(ev, e);
      return;
    }
    if (!view) {
      if (editing) stopTextEdit();
      select(null);
      dom.stage.focus({ preventScroll: true });
      return;
    }
    const e = findEl(view.dataset.id);
    if (!e) return;
    ev.preventDefault();
    if (editing) stopTextEdit();
    select(e.id);
    dom.stage.focus({ preventScroll: true });
    if (ev.button === 0) startMove(ev, e);
  }

  function snapGuides(e) {
    const T = 6 / scale;
    const guides = [];
    const cx = e.x + e.w / 2, cy = e.y + e.h / 2;
    if (Math.abs(cx - W() / 2) < T) { e.x = W() / 2 - e.w / 2; guides.push(['v', W() / 2]); }
    else if (Math.abs(e.x) < T) { e.x = 0; guides.push(['v', 0]); }
    else if (Math.abs(e.x + e.w - W()) < T) { e.x = W() - e.w; guides.push(['v', W()]); }
    if (Math.abs(cy - H() / 2) < T) { e.y = H() / 2 - e.h / 2; guides.push(['h', H() / 2]); }
    else if (Math.abs(e.y) < T) { e.y = 0; guides.push(['h', 0]); }
    else if (Math.abs(e.y + e.h - H()) < T) { e.y = H() - e.h; guides.push(['h', H()]); }
    return guides;
  }

  function showGuides(guides) {
    dom.guides.textContent = '';
    for (const [k, v] of guides) {
      const g = h('div', { class: 'pp-guide pp-guide-' + k });
      if (k === 'v') g.style.left = v * scale + 'px'; else g.style.top = v * scale + 'px';
      dom.guides.append(g);
    }
  }

  function startMove(ev, e) {
    if (!e) return;
    const start = slidePoint(ev);
    const ox = e.x, oy = e.y;
    const before = JSON.stringify(deck);
    let moved = false;
    const view = elView(e.id);
    const onMove = (m) => {
      const p = slidePoint(m);
      const dx = p.x - start.x, dy = p.y - start.y;
      if (!moved && Math.abs(dx) * scale + Math.abs(dy) * scale < 3) return;
      moved = true;
      e.x = ox + dx; e.y = oy + dy;
      showGuides(m.altKey ? [] : snapGuides(e));
      if (view) { view.style.left = e.x + 'px'; view.style.top = e.y + 'px'; }
      drawSelection();
    };
    const onUp = () => {
      document.removeEventListener('mousemove', onMove);
      document.removeEventListener('mouseup', onUp);
      dom.guides.textContent = '';
      if (moved) {
        e.x = Math.round(e.x); e.y = Math.round(e.y);
        history.push(before);
        session.changed();
        thumbSoon();
        updateUndo();
      }
    };
    document.addEventListener('mousemove', onMove);
    document.addEventListener('mouseup', onUp);
  }

  function startResize(ev, dir) {
    ev.preventDefault();
    ev.stopPropagation();
    const e = findEl(selected);
    if (!e) return;
    const start = slidePoint(ev);
    const o = { x: e.x, y: e.y, w: e.w, h: e.h };
    const ratio = o.w / o.h;
    const before = JSON.stringify(deck);
    const view = elView(e.id);
    let moved = false;
    const onMove = (m) => {
      moved = true;
      const p = slidePoint(m);
      const dx = p.x - start.x, dy = p.y - start.y;
      let { x, y, w, h: hh } = o;
      if (dir.includes('e')) w = o.w + dx;
      if (dir.includes('s')) hh = o.h + dy;
      if (dir.includes('w')) { w = o.w - dx; x = o.x + dx; }
      if (dir.includes('n')) { hh = o.h - dy; y = o.y + dy; }
      const keep = (e.kind === 'image') !== m.shiftKey;
      if (keep && dir.length === 2) {
        if (w / hh > ratio) { const nw = hh * ratio; if (dir.includes('w')) x += w - nw; w = nw; }
        else { const nh = w / ratio; if (dir.includes('n')) y += hh - nh; hh = nh; }
      }
      const min = 24;
      if (w < min) { if (dir.includes('w')) x -= min - w; w = min; }
      if (hh < min) { if (dir.includes('n')) y -= min - hh; hh = min; }
      Object.assign(e, { x, y, w, h: hh });
      if (view) Object.assign(view.style, { left: x + 'px', top: y + 'px', width: w + 'px', height: hh + 'px' });
      drawSelection();
    };
    const onUp = () => {
      document.removeEventListener('mousemove', onMove);
      document.removeEventListener('mouseup', onUp);
      if (moved) {
        ['x', 'y', 'w', 'h'].forEach((k) => { e[k] = Math.round(e[k]); });
        history.push(before);
        session.changed();
        thumbSoon();
        updateUndo();
      }
    };
    document.addEventListener('mousemove', onMove);
    document.addEventListener('mouseup', onUp);
  }

  /* ================================================================ Keyboard & clipboard */

  function typingTarget(t) {
    return t && (t.tagName === 'INPUT' || t.tagName === 'TEXTAREA' || t.tagName === 'SELECT' || t.isContentEditable);
  }

  function onKey(ev) {
    if (Awfice.currentView !== 'awferpoint' || ui.modalOpen() || ui.menuOpen() || dom.show) return;
    const mod = modKey(ev);
    const k = ev.key;
    if (editing) {
      if (k === 'Escape') { ev.preventDefault(); const id = editing.el.id; stopTextEdit(); select(id); dom.stage.focus({ preventScroll: true }); }
      else if (mod && (k === 's' || k === 'S')) { ev.preventDefault(); session.saveNow(); ui.toast('Saved'); }
      return;
    }
    if (typingTarget(ev.target)) return;
    if (readOnly) {
      const nav = { ArrowRight: 1, ArrowDown: 1, PageDown: 1, ArrowLeft: -1, ArrowUp: -1, PageUp: -1 }[k];
      if (nav) { ev.preventDefault(); goTo(current + nav); }
      else if (k === 'F5') { ev.preventDefault(); present(ev.shiftKey ? current : 0); }
      else if (mod && k.toLowerCase() === 'p') { ev.preventDefault(); printDeck(); }
      else if (mod && k.toLowerCase() === 'o') { ev.preventDefault(); openFileMenu(); }
      return;
    }
    if (k === 'F5') { ev.preventDefault(); present(ev.shiftKey ? current : 0); return; }
    if (mod && !ev.altKey) {
      const lk = k.toLowerCase();
      const map = {
        z: () => (ev.shiftKey ? redo() : undo()),
        y: redo,
        d: duplicateSelected,
        m: () => addSlide(slide().layout === 'title' ? 'content' : slide().layout),
        s: () => { session.saveNow(); ui.toast('Saved'); },
        p: printDeck,
        o: openFileMenu,
        b: () => textCommand('bold'),
        i: () => textCommand('italic'),
        u: () => textCommand('underline'),
        enter: () => present(current),
      };
      if (map[lk]) { ev.preventDefault(); map[lk](); }
      return;
    }
    const e = selected && findEl(selected);
    if (k === 'Delete' || k === 'Backspace') { ev.preventDefault(); if (e) deleteSelected(); else if (document.activeElement && document.activeElement.closest('.pp-thumbs')) deleteSlide(); return; }
    if (k === 'Escape') { if (e) { ev.preventDefault(); select(null); } return; }
    if (k.startsWith('Arrow')) {
      ev.preventDefault();
      const step = ev.shiftKey ? 10 : 1;
      if (e) nudge(k === 'ArrowLeft' ? -step : k === 'ArrowRight' ? step : 0, k === 'ArrowUp' ? -step : k === 'ArrowDown' ? step : 0);
      else goTo(current + (k === 'ArrowUp' || k === 'ArrowLeft' ? -1 : 1));
      return;
    }
    if (k === 'PageDown') { ev.preventDefault(); goTo(current + 1); return; }
    if (k === 'PageUp') { ev.preventDefault(); goTo(current - 1); return; }
    if (k === 'Tab') {
      ev.preventDefault();
      const els = slide().els;
      if (!els.length) return;
      const i = e ? els.indexOf(e) : -1;
      select(els[(i + (ev.shiftKey ? -1 : 1) + els.length) % els.length].id);
      return;
    }
    if (k === 'Enter' && e && e.kind !== 'image') { ev.preventDefault(); startTextEdit(e); return; }
    if (e && e.kind !== 'image' && k.length === 1 && !ev.altKey && !ev.isComposing) {
      ev.preventDefault();
      startTextEdit(e);
      document.execCommand('insertText', false, k);
      onTextInput();
    }
  }

  function onCopy(ev) {
    if (Awfice.currentView !== 'awferpoint' || editing || typingTarget(ev.target) || dom.show) return;
    const e = selected && findEl(selected);
    if (!e) return;
    clipEl = JSON.parse(JSON.stringify(e));
    ev.clipboardData.setData('text/plain', e.kind === 'image' ? '' : (elView(e.id) ? elView(e.id).innerText : ''));
    ev.clipboardData.setData('application/x-awferpoint', 'element');
    ev.preventDefault();
    if (ev.type === 'cut') deleteSelected();
  }

  function onPaste(ev) {
    if (Awfice.currentView !== 'awferpoint' || editing || typingTarget(ev.target) || dom.show) return;
    const dt = ev.clipboardData;
    const imgItem = dt && [...dt.items].find((it) => it.kind === 'file' && it.type.startsWith('image/'));
    if (imgItem) {
      ev.preventDefault();
      const r = new FileReader();
      r.onload = () => addPicture(r.result, 'Pasted picture');
      r.readAsDataURL(imgItem.getAsFile());
      return;
    }
    const isOurs = dt && [...dt.types].includes('application/x-awferpoint');
    if (clipEl && (isOurs || !dt.getData('text/plain'))) {
      ev.preventDefault();
      const copy = JSON.parse(JSON.stringify(clipEl));
      copy.id = uid();
      if (findEl(clipEl.id)) { copy.x += 24; copy.y += 24; }
      delete copy.role; delete copy.placeholder;
      clipEl = JSON.parse(JSON.stringify(copy));
      addElement(copy);
      return;
    }
    const text = dt && dt.getData('text/plain');
    if (text) {
      ev.preventDefault();
      const e = addElement({ id: uid(), kind: 'text', x: 120, y: 160, w: W() - 240, h: 120, html: escapeHTML(text).replace(/\n/g, '<br>'), fontSize: 28, align: 'left', valign: 'top' });
      select(e.id);
    }
  }

  /* ================================================================ Undo */

  function restore(state) {
    if (!state) return;
    deck = normalizeDeck(state);
    current = Math.min(current, deck.slides.length - 1);
    if (selected && !findEl(selected)) selected = null;
    session.changed();
    renderStage();
    renderThumbs();
    updateUndo();
  }
  function undo() {
    if (!editable()) return;
    if (editing) { document.execCommand('undo'); onTextInput(); return; }
    restore(history.undo(deck));
  }
  function redo() {
    if (!editable()) return;
    if (editing) { document.execCommand('redo'); onTextInput(); return; }
    restore(history.redo(deck));
  }

  /* ================================================================ Slide show */

  function present(from) {
    if (editing) stopTextEdit();
    commitNotes();
    select(null);
    let i = Math.max(0, Math.min(from || 0, deck.slides.length - 1));
    const stage = h('div', { class: 'pp-show-stage' });
    const counter = h('span', { class: 'pp-show-count' });
    const prevB = h('button', { type: 'button', class: 'pp-show-btn', 'aria-label': 'Previous slide' }, icon('chevronLeft', 18));
    const nextB = h('button', { type: 'button', class: 'pp-show-btn', 'aria-label': 'Next slide' }, icon('chevronRight', 18));
    const exitB = h('button', { type: 'button', class: 'pp-show-btn', 'aria-label': 'End show' }, icon('close', 18));
    const notesB = h('button', { type: 'button', class: 'pp-show-btn', 'aria-label': 'Speaker notes', title: 'Speaker notes (S)' }, icon('notes', 18));
    const notesPanel = h('div', { class: 'pp-show-notes', hidden: true });
    const hud = h('div', { class: 'pp-show-hud' }, prevB, counter, nextB, notesB, exitB);
    const overlay = h('div', { class: 'pp-show', tabindex: '0', role: 'dialog', 'aria-label': 'Slide show' }, stage, notesPanel, hud);
    document.body.append(overlay);
    dom.show = overlay;
    overlay.focus();
    let fsEntered = false;
    try {
      if (overlay.requestFullscreen) overlay.requestFullscreen().then(() => { fsEntered = true; }).catch(() => {});
    } catch (e) { /* not allowed here */ }

    let blank = null;
    let ended = false;
    function frameFor(idx) {
      const s = deck.slides[idx];
      const k = Math.min(window.innerWidth / W(), window.innerHeight / H());
      const el = renderSlide(s, false);
      el.style.transform = `scale(${k})`;
      return h('div', { class: 'pp-show-frame', style: { width: W() * k + 'px', height: H() * k + 'px' } }, el);
    }
    function show(idx, dir, animate) {
      ended = false;
      const f = frameFor(idx);
      const t = animate ? deck.slides[idx].transition : 'none';
      const old = [...stage.children];
      if (t && t !== 'none') {
        f.classList.add('pp-tr-' + t, dir < 0 ? 'pp-tr-back' : 'pp-tr-fwd');
        stage.append(f);
        setTimeout(() => old.forEach((o) => o.remove()), 650);
      } else {
        old.forEach((o) => o.remove());
        stage.append(f);
      }
      counter.textContent = `${idx + 1} / ${deck.slides.length}`;
      notesPanel.textContent = deck.slides[idx].notes || 'No speaker notes for this slide.';
    }
    function endScreen() {
      ended = true;
      stage.textContent = '';
      stage.append(h('div', { class: 'pp-show-end' }, 'End of slide show. Click or press Esc to exit.'));
      counter.textContent = 'End';
    }
    function next() { if (blank) { setBlank(null); return; } if (ended) return exit(); if (i < deck.slides.length - 1) { i++; show(i, 1, true); } else endScreen(); }
    function prev() { if (blank) { setBlank(null); return; } if (ended) { show(i, -1, false); return; } if (i > 0) { i--; show(i, -1, true); } }
    function setBlank(color) {
      blank = color;
      overlay.style.setProperty('--pp-blank', color || 'transparent');
      overlay.classList.toggle('pp-show-blank', !!color);
    }
    function exit() {
      document.removeEventListener('keydown', onShowKey, true);
      window.removeEventListener('resize', onResize);
      document.removeEventListener('fullscreenchange', onFs);
      if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
      overlay.remove();
      dom.show = null;
      goTo(Math.min(i, deck.slides.length - 1));
      dom.stage.focus({ preventScroll: true });
    }
    function onShowKey(ev) {
      const k = ev.key;
      if (['ArrowRight', 'ArrowDown', 'PageDown', ' ', 'Enter', 'n', 'N'].includes(k)) { ev.preventDefault(); next(); }
      else if (['ArrowLeft', 'ArrowUp', 'PageUp', 'Backspace', 'p', 'P'].includes(k)) { ev.preventDefault(); prev(); }
      else if (k === 'Home') { ev.preventDefault(); i = 0; show(i, -1, false); }
      else if (k === 'End') { ev.preventDefault(); i = deck.slides.length - 1; show(i, 1, false); }
      else if (k === 'Escape') { ev.preventDefault(); exit(); }
      else if (k === 'b' || k === 'B' || k === '.') { ev.preventDefault(); setBlank(blank ? null : '#000'); }
      else if (k === 'w' || k === 'W' || k === ',') { ev.preventDefault(); setBlank(blank ? null : '#fff'); }
      else if (k === 's' || k === 'S') { ev.preventDefault(); notesPanel.hidden = !notesPanel.hidden; }
      ev.stopPropagation();
    }
    function onResize() { if (!ended) show(i, 0, false); }
    function onFs() { if (!document.fullscreenElement && fsEntered) exit(); }
    document.addEventListener('keydown', onShowKey, true);
    window.addEventListener('resize', onResize);
    document.addEventListener('fullscreenchange', onFs);
    let touchX = null;
    stage.addEventListener('pointerdown', (ev) => { touchX = ev.clientX; });
    stage.addEventListener('pointerup', (ev) => {
      if (touchX == null) return;
      const dx = ev.clientX - touchX;
      touchX = null;
      if (ev.pointerType !== 'mouse' && Math.abs(dx) > 40) { dx < 0 ? next() : prev(); return; }
      if (ev.button === 0) next();
    });
    stage.addEventListener('contextmenu', (ev) => { ev.preventDefault(); prev(); });
    prevB.addEventListener('click', prev);
    nextB.addEventListener('click', next);
    exitB.addEventListener('click', exit);
    notesB.addEventListener('click', () => { notesPanel.hidden = !notesPanel.hidden; });
    show(i, 1, false);
  }

  /* ================================================================ Files */

  async function showHTML() {
    const slides = (await files.inlineAssets(deck)).slides.map((s) => {
      const el = renderSlide(s, false);
      return `<section class="frame" data-tr="${s.transition || 'none'}">${el.outerHTML}</section>`;
    }).join('\n');
    const title = escapeHTML(session.meta.name);
    return `<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>${title}</title><style>
html,body{margin:0;height:100%;background:#000;overflow:hidden;font-family:system-ui,sans-serif}
${SLIDE_CSS}
.frame{position:absolute;left:50%;top:50%;width:${W()}px;height:${H()}px;display:none;}
.frame.on{display:block;}
.frame.fade{animation:fade .5s ease}.frame.zoom{animation:zoom .5s ease}.frame.push{animation:push .5s ease}
@keyframes fade{from{opacity:0}}@keyframes zoom{from{opacity:0;scale:.92}}@keyframes push{from{translate:8% 0;opacity:.3}}
.hint{position:fixed;bottom:12px;left:50%;transform:translateX(-50%);color:#fff9;font-size:13px;}
</style></head><body>
${slides}
<div class="hint">Use ← → or click to move between slides</div>
<script>
(function(){var f=[].slice.call(document.querySelectorAll('.frame')),i=0;
function fit(){var k=Math.min(innerWidth/${W()},innerHeight/${H()});f.forEach(function(x){x.style.transform='translate(-50%,-50%) scale('+k+')';x.firstElementChild.style.transform='none';});}
function show(n,anim){f[i].classList.remove('on','fade','zoom','push');i=Math.max(0,Math.min(n,f.length-1));var t=f[i].dataset.tr;f[i].classList.add('on');if(anim&&t!=='none')f[i].classList.add(t);}
addEventListener('keydown',function(e){if(['ArrowRight','ArrowDown','PageDown',' ','Enter'].indexOf(e.key)>=0){show(i+1,1);e.preventDefault();}if(['ArrowLeft','ArrowUp','PageUp','Backspace'].indexOf(e.key)>=0){show(i-1,1);e.preventDefault();}if(e.key==='Home')show(0);if(e.key==='End')show(f.length-1);});
addEventListener('click',function(e){show(e.clientX<innerWidth/3?i-1:i+1,1);});addEventListener('resize',fit);fit();show(0);
setTimeout(function(){var h=document.querySelector('.hint');if(h)h.remove();},4000);})();
<\/script></body></html>`;
  }

  function printDeck() {
    if (editing) stopTextEdit();
    commitNotes();
    dom.print.textContent = '';
    const k = 960 / W();
    for (const s of deck.slides) {
      const el = renderSlide(s, false);
      el.style.transform = `scale(${k})`;
      dom.print.append(h('div', { class: 'pp-print-page', style: { width: W() * k + 'px', height: H() * k + 'px' } }, el));
      if (s.notes) dom.print.append(h('div', { class: 'pp-print-notes' }, s.notes));
    }
    files.printWith('@page { size: landscape; margin: 0.4in; }');
  }

  async function downloadNative(name, content) {
    const full = await files.inlineAssets(content);
    files.download(files.safeFileName(name) + '.awfp', JSON.stringify(full), 'application/json');
  }

  function importData(name, text) {
    try {
      const d = normalizeDeck(JSON.parse(text));
      return d ? { name: name.replace(/\.[^.]+$/, ''), content: d } : null;
    } catch (e) { return null; }
  }

  async function importIntoApp() {
    const res = await files.pickFile(Awfice.IMPORT_ACCEPT.awferpoint, { raw: true });
    if (res) Awfice.importFile(res.file);
  }

  function openFileMenu() {
    ui.fileMenu(fr.ribbon.fileButton, 'awferpoint', {
      session,
      app: appApi,
      onNew: () => Awfice.newDoc('awferpoint', 'blank'),
      onImport: importIntoApp,
      onRename: (n) => { session.rename(n); fr.setName(n); },
      onPrint: printDeck,
      exports: [
        { label: 'AwferPoint presentation (.awfp)', action: () => { commitNotes(); session.flush(); downloadNative(session.meta.name, deck); } },
        { label: 'Slide show web page (.html)', action: async () => files.download(files.safeFileName(session.meta.name) + '.html', await showHTML(), 'text/html') },
      ],
    });
  }

  /* ================================================================ Ribbon */

  function syncRibbon() {
    if (!fr || !deck) return;
    const rb = fr.ribbon;
    const e = selected && findEl(selected);
    const textish = !!e && e.kind !== 'image';
    for (const id of ['bold', 'italic', 'underline', 'strike']) {
      let on = false;
      if (editing) { try { on = document.queryCommandState({ bold: 'bold', italic: 'italic', underline: 'underline', strike: 'strikeThrough' }[id]); } catch (err) { on = false; } }
      else if (textish && e.html) on = { bold: /<(b|strong)\b|font-weight:\s*(bold|[6-9]00)/i, italic: /<(i|em)\b|font-style:\s*italic/i, underline: /<u\b|underline/i, strike: /<(s|strike)\b|line-through/i }[id].test(e.html);
      rb.setActive(id, on);
      rb.setDisabled(id, !textish);
    }
    rb.setActive('alignLeft', textish && (e.align || 'left') === 'left');
    rb.setActive('alignCenter', textish && e.align === 'center');
    rb.setActive('alignRight', textish && e.align === 'right');
    rb.setActive('valignTop', textish && (e.valign || (e.kind === 'shape' ? 'middle' : 'top')) === 'top');
    rb.setActive('valignMiddle', textish && (e.valign || (e.kind === 'shape' ? 'middle' : 'top')) === 'middle');
    rb.setActive('valignBottom', textish && e.valign === 'bottom');
    rb.setActive('bullets', textish && !!e.bullets);
    if (textish) rb.setValue('fontSize', String(e.fontSize || 28));
    else rb.controls.fontSize.selectedIndex = -1;
    for (const id of ['fontSize', 'alignLeft', 'alignCenter', 'alignRight', 'bullets', 'valignTop', 'valignMiddle', 'valignBottom', 'textColor']) rb.setDisabled(id, !textish);
    for (const id of ['forward', 'backward', 'deleteEl']) rb.setDisabled(id, !e);
    rb.setDisabled('fill', !e || e.kind === 'image');
    rb.setDisabled('outline', !e || e.kind !== 'shape');
    rb.setValue('slideSize', deck.size);
    TRANSITIONS.forEach((t) => rb.setActive('tr_' + t.id, (slide().transition || 'none') === t.id));
    if (dom.themeBtns) dom.themeBtns.forEach((b) => b.classList.toggle('aw-on', b.dataset.theme === deck.theme));
  }

  function themeGallery() {
    const wrap = h('div', { class: 'pp-themes', role: 'group', 'aria-label': 'Themes' });
    dom.themeBtns = Object.entries(THEMES).map(([id, t]) => {
      const b = h('button', { type: 'button', class: 'pp-theme', 'data-theme': id, title: t.name + ' theme', style: { background: t.bg, color: t.fg } },
        h('span', { class: 'pp-theme-aa', style: { fontFamily: t.title } }, 'Aa'),
        h('span', { class: 'pp-theme-bar', style: { background: t.accent } }),
        h('span', { class: 'pp-theme-name', style: { color: t.muted } }, t.name));
      b.addEventListener('mousedown', (e) => e.preventDefault());
      b.addEventListener('click', () => setTheme(id));
      wrap.append(b);
      return b;
    });
    return wrap;
  }

  function layoutMenu(onPick, checkedId) {
    return LAYOUTS.map((l) => ({ label: l.label, icon: 'layout', checked: checkedId ? checkedId === l.id : undefined, action: () => onPick(l.id) }));
  }

  function buildTabs() {
    return [
      { id: 'home', label: 'Home', groups: [
        { label: 'Slides', items: [
          { size: 'lg', icon: 'slideAdd', label: 'New slide', menu: () => layoutMenu(addSlide) },
          { size: 'lg', icon: 'layout', label: 'Layout', menu: () => layoutMenu(applyLayout, slide().layout) },
          { size: 'lg', icon: 'copy', label: 'Duplicate', onClick: duplicateSlide },
          { size: 'lg', icon: 'trash', label: 'Delete', onClick: deleteSlide },
        ] },
        { label: 'Font', className: 'aw-group-rows', items: [
          { type: 'select', id: 'fontSize', title: 'Font size', options: FONT_SIZES, width: '62px', onChange: (v) => setFontSize(+v) },
          { id: 'bold', icon: 'bold', title: 'Bold (' + kbd('Ctrl+B') + ')', toggle: true, onClick: () => textCommand('bold') },
          { id: 'italic', icon: 'italic', title: 'Italic (' + kbd('Ctrl+I') + ')', toggle: true, onClick: () => textCommand('italic') },
          { id: 'underline', icon: 'underline', title: 'Underline (' + kbd('Ctrl+U') + ')', toggle: true, onClick: () => textCommand('underline') },
          { id: 'strike', icon: 'strike', title: 'Strikethrough', toggle: true, onClick: () => textCommand('strikeThrough') },
          { type: 'break' },
          { type: 'color', id: 'textColor', icon: 'textColor', title: 'Text colour', value: '#d4572a', noneLabel: 'Theme colour', onPick: setColor },
        ] },
        { label: 'Paragraph', className: 'aw-group-rows', items: [
          { id: 'bullets', icon: 'listBullet', title: 'Bullets', toggle: true, onClick: () => {
            const e = selected && findEl(selected);
            if (!e || e.kind === 'image') return;
            if (editing) { textCommand('insertUnorderedList'); return; }
            const on = !e.bullets;
            setProp({ bullets: on, html: on ? (e.html && !/<li/i.test(e.html) ? '<ul>' + e.html.split(/<br\s*\/?>|<\/?(?:div|p)>/i).filter((x) => x.trim()).map((x) => '<li>' + x + '</li>').join('') + '</ul>' : e.html) : (e.html || '').replace(/<\/li>/gi, '<br>').replace(/<\/?(ul|ol|li)[^>]*>/gi, '') });
          } },
          { id: 'alignLeft', icon: 'alignLeft', title: 'Align left', toggle: true, onClick: () => setProp({ align: 'left' }) },
          { id: 'alignCenter', icon: 'alignCenter', title: 'Center', toggle: true, onClick: () => setProp({ align: 'center' }) },
          { id: 'alignRight', icon: 'alignRight', title: 'Align right', toggle: true, onClick: () => setProp({ align: 'right' }) },
          { type: 'break' },
          { id: 'valignTop', icon: 'valignTop', title: 'Align top', toggle: true, onClick: () => setProp({ valign: 'top' }) },
          { id: 'valignMiddle', icon: 'valignMiddle', title: 'Align middle', toggle: true, onClick: () => setProp({ valign: 'middle' }) },
          { id: 'valignBottom', icon: 'valignBottom', title: 'Align bottom', toggle: true, onClick: () => setProp({ valign: 'bottom' }) },
        ] },
        { label: 'Drawing', className: 'aw-group-rows', items: [
          { type: 'color', id: 'fill', icon: 'fillColor', title: 'Shape fill', value: '#2f5bd3', noneLabel: 'Theme colour', onPick: (c) => setProp({ fill: c }) },
          { type: 'color', id: 'outline', icon: 'outline', title: 'Shape outline', value: '#1d2230', noneLabel: 'No outline', onPick: (c) => setProp({ stroke: c }) },
          { type: 'break' },
          { id: 'forward', icon: 'forward', title: 'Bring forward', onClick: () => arrange('forward') },
          { id: 'backward', icon: 'backward', title: 'Send backward', onClick: () => arrange('backward') },
          { id: 'deleteEl', icon: 'trash', title: 'Delete selected item (Del)', onClick: deleteSelected },
        ] },
        { label: 'Slide show', items: [{ size: 'lg', icon: 'play', label: 'Present', title: 'Present from this slide (' + kbd('Shift+F5') + ')', onClick: () => present(current) }] },
      ] },
      { id: 'insert', label: 'Insert', groups: [
        { label: 'Slides', items: [{ size: 'lg', icon: 'slideAdd', label: 'New slide', menu: () => layoutMenu(addSlide) }] },
        { label: 'Text', items: [{ size: 'lg', icon: 'textbox', label: 'Text box', onClick: addTextBox }] },
        { label: 'Images', items: [{ size: 'lg', icon: 'image', label: 'Picture', onClick: () => addPicture() }] },
        { label: 'Shapes', className: 'aw-group-wide', items: SHAPES.map((s) => ({ size: 'lg', icon: s.icon, label: s.label.replace(' rectangle', '').replace('Rectangle', 'Box'), title: s.label, onClick: () => addShape(s.id) })) },
      ] },
      { id: 'design', label: 'Design', groups: [
        { label: 'Themes', className: 'pp-themes-group', items: [{ type: 'custom', el: themeGallery() }] },
        { label: 'Customise', items: [
          { type: 'select', id: 'slideSize', title: 'Slide size', width: '138px', options: [{ value: '16:9', label: 'Widescreen 16:9' }, { value: '4:3', label: 'Standard 4:3' }], onChange: (v) => setSize(v) },
          { type: 'color', id: 'bgColor', icon: 'fillColor', title: 'Slide background', value: '#fff3d6', noneLabel: 'Theme background', onPick: (c) => { snapshot(); slide().bg = c; changed(); } },
          { icon: 'copy', showLabel: true, label: 'Background to all', title: 'Use this background on every slide', onClick: () => { snapshot(); const bg = slide().bg; deck.slides.forEach((s) => { s.bg = bg; }); changed({ thumbs: 'all' }); } },
        ] },
      ] },
      { id: 'transitions', label: 'Transitions', groups: [
        { label: 'Transition to this slide', items: TRANSITIONS.map((t) => ({ size: 'lg', id: 'tr_' + t.id, icon: { none: 'close', fade: 'layout', push: 'chevronRight', zoom: 'zoomIn' }[t.id], label: t.label, toggle: true, onClick: () => setTransition(t.id) })) },
        { label: 'Timing', items: [
          { size: 'lg', icon: 'play', label: 'Preview', onClick: previewTransition },
          { size: 'lg', icon: 'copy', label: 'Apply to all', onClick: () => setTransition(slide().transition || 'none', true) },
        ] },
      ] },
      { id: 'show', label: 'Slide Show', groups: [
        { label: 'Start slide show', items: [
          { size: 'lg', icon: 'present', label: 'From beginning', title: 'From beginning (F5)', onClick: () => present(0) },
          { size: 'lg', icon: 'play', label: 'From current slide', title: 'From current slide (' + kbd('Shift+F5') + ')', onClick: () => present(current) },
        ] },
        { label: 'Share', items: [{ size: 'lg', icon: 'download', label: 'Download show', title: 'Download as a web page that plays the slide show', onClick: async () => files.download(files.safeFileName(session.meta.name) + '.html', await showHTML(), 'text/html') }] },
      ] },
    ];
  }

  /* ================================================================ Mount */

  function mount(el) {
    const style = h('style', null, SLIDE_CSS);
    document.head.append(style);
    const presentBtn = h('button', { type: 'button', class: 'aw-btn aw-btn-primary pp-present-btn', title: 'Present (F5)' }, icon('play', 15), h('span', { class: 'pp-present-label' }, 'Present'));
    presentBtn.addEventListener('click', () => present(current));
    fr = ui.frame('awferpoint', {
      tabs: buildTabs(),
      onUndo: undo,
      onRedo: redo,
      onRename: (n) => { session.rename(n); fr.setName(n); },
      onFile: openFileMenu,
      titleExtras: presentBtn,
    });
    el.append(fr.root);
    session = new DocSession('awferpoint', { getContent: () => deck, onState: (s) => fr.setSaveState(s) });
    appApi = { type: 'awferpoint', session, frame: fr, blank: blankDeck, load, reload, setReadOnly };

    dom.thumbs = h('div', { class: 'pp-thumbs', role: 'listbox', 'aria-label': 'Slides' });
    dom.sel = h('div', { class: 'pp-sel', hidden: true }, ...['nw', 'n', 'ne', 'e', 'se', 's', 'sw', 'w'].map((d) => h('span', { class: 'pp-handle pp-h-' + d, 'data-dir': d })));
    dom.guides = h('div', { class: 'pp-guides' });
    dom.frame = h('div', { class: 'pp-frame' }, dom.sel, dom.guides);
    dom.stage = h('div', { class: 'pp-stage', tabindex: '0', 'aria-label': 'Slide editor' }, dom.frame);
    dom.notes = h('textarea', { class: 'pp-notes', id: 'pp-notes', placeholder: 'Click to add speaker notes', 'aria-label': 'Speaker notes', rows: '3' });
    dom.notes.addEventListener('focus', () => { notesBefore = JSON.stringify(deck); });
    dom.notes.addEventListener('input', () => { if (readOnly) return; slide().notes = dom.notes.value; session.changed(); });
    dom.notes.addEventListener('blur', commitNotes);
    const main = h('div', { class: 'pp-main' }, dom.stage, dom.notes);
    dom.print = h('div', { class: 'pp-print' });
    fr.work.append(h('div', { class: 'pp-body' }, dom.thumbs, main), dom.print);

    dom.slideInfo = h('span');
    dom.themeInfo = h('span');
    const notesToggle = h('button', { type: 'button', title: 'Show or hide speaker notes' }, icon('notes', 14), ' Notes');
    notesToggle.addEventListener('click', () => { dom.notes.hidden = !dom.notes.hidden; fitStage(); });
    fr.status.append(dom.slideInfo, dom.themeInfo, h('span', { class: 'aw-spacer' }), notesToggle);

    dom.stage.addEventListener('mousedown', onStageDown);
    dom.stage.addEventListener('dblclick', (ev) => {
      const view = ev.target.closest('.pp-el');
      const id = view ? view.dataset.id : selected;
      const e = id && findEl(id);
      if (e && e.kind !== 'image' && !(editing && editing.el.id === e.id)) startTextEdit(e, { x: ev.clientX, y: ev.clientY });
    });
    dom.stage.addEventListener('contextmenu', (ev) => {
      ev.preventDefault();
      if (readOnly) return;
      const e = selected && findEl(selected);
      const items = e ? [
        { label: 'Edit text', disabled: e.kind === 'image', action: () => startTextEdit(e) },
        { label: 'Duplicate', icon: 'copy', shortcut: 'Ctrl+D', action: duplicateSelected },
        { label: 'Bring to front', icon: 'forward', action: () => arrange('front') },
        { label: 'Send to back', icon: 'backward', action: () => arrange('back') },
        e.kind === 'image' ? { label: e.fit === 'contain' ? 'Crop to fill box' : 'Fit whole picture', action: () => setProp({ fit: e.fit === 'contain' ? 'cover' : 'contain' }) } : null,
        e.kind === 'image' ? { label: 'Alt text…', action: async () => { const t = await ui.prompt('Describe this picture', e.alt || '', { title: 'Alt text', okLabel: 'Save', allowEmpty: true }); if (t != null) setProp({ alt: t }); } } : null,
        '-',
        { label: 'Delete', icon: 'trash', danger: true, shortcut: 'Del', action: deleteSelected },
      ] : [
        { label: 'Add text box', icon: 'textbox', action: addTextBox },
        { label: 'Add picture…', icon: 'image', action: () => addPicture() },
        '-',
        ...layoutMenu(applyLayout, slide().layout).map((x) => Object.assign(x, { label: 'Layout: ' + x.label })),
      ];
      ui.menu(null, items, { at: { x: ev.clientX, y: ev.clientY } });
    });
    dom.stage.addEventListener('input', (ev) => { if (editing && editing.tc.contains(ev.target)) onTextInput(); });
    dom.stage.addEventListener('focusout', (ev) => {
      if (!editing || !editing.tc.contains(ev.target)) return;
      setTimeout(() => {
        if (!editing) return;
        const a = document.activeElement;
        if (editing.tc.contains(a) || ui.modalOpen() || ui.menuOpen()) return;
        if (a && (a.closest('.aw-ribbon') || a.closest('.aw-menu'))) return;
        const id = editing.el.id;
        stopTextEdit();
        if (selected === id) drawSelection();
      }, 0);
    });
    dom.stage.addEventListener('dragover', (ev) => { if (ev.dataTransfer && [...ev.dataTransfer.types].includes('Files')) ev.preventDefault(); });
    dom.stage.addEventListener('drop', (ev) => {
      const f = ev.dataTransfer && ev.dataTransfer.files[0];
      if (!f || !f.type.startsWith('image/')) return;
      ev.preventDefault();
      const r = new FileReader();
      r.onload = () => addPicture(r.result, f.name);
      r.readAsDataURL(f);
    });
    document.addEventListener('selectionchange', () => {
      if (!editing) return;
      const s = window.getSelection();
      if (s.rangeCount && editing.tc.contains(s.anchorNode)) editing.range = s.getRangeAt(0).cloneRange();
      clearTimeout(syncRibbon.t);
      syncRibbon.t = setTimeout(syncRibbon, 80);
    });
    document.addEventListener('keydown', onKey);
    document.addEventListener('copy', onCopy);
    document.addEventListener('cut', onCopy);
    document.addEventListener('paste', onPaste);
    if (window.ResizeObserver) new ResizeObserver(() => fitStage()).observe(dom.stage);
    else window.addEventListener('resize', fitStage);
  }

  function load(content) {
    deck = normalizeDeck(content) || blankDeck();
    current = 0;
    selected = null;
    editing = null;
    history.clear();
    fr.setName(session.meta.name);
    fr.setSaveState('saved');
    renderStage();
    renderThumbs();
    updateUndo();
  }

  async function activate(docId) {
    const ok = await Awfice.activateDoc(appApi, docId);
    requestAnimationFrame(fitStage);
    if (ok) dom.stage.focus({ preventScroll: true });
  }

  /* Someone else is editing: viewers can page through and present. */
  function setReadOnly(on) {
    readOnly = !!on;
    if (readOnly) {
      if (editing) stopTextEdit();
      selected = null;
      if (dom.sel) drawSelection();
    }
    dom.notes.readOnly = readOnly;
  }

  /* Shows a newer copy of the deck, staying on the viewer's slide. */
  function reload(content) {
    const keep = current;
    load(content);
    if (keep !== current && keep < deck.slides.length) goTo(keep);
  }

  /* ================================================================ Templates */

  function T(o) { return Object.assign({ id: uid(), kind: 'text', html: '', align: 'left', valign: 'top', fontSize: 28 }, o); }
  function S(o) { return Object.assign({ id: uid(), kind: 'shape', shape: 'rounded', html: '', align: 'center', valign: 'middle', fontSize: 26 }, o); }
  const ul = (items) => '<ul>' + items.map((x) => '<li>' + x + '</li>').join('') + '</ul>';

  function pitchDeck() {
    const prevDeck = deck;
    deck = { size: '16:9' };
    const slides = [];
    const mk = (layout, fill, extra) => {
      const s = newSlide(layout);
      s.els.forEach((e) => { if (fill[e.role] != null) e.html = fill[e.role]; });
      if (extra) s.els.push(...extra);
      return s;
    };
    slides.push(Object.assign(mk('title', { title: 'Awfice', subtitle: 'Documents, numbers and slides in one browser tab' }, [
      S({ shape: 'rect', x: 590, y: 552, w: 100, h: 6, fill: null }),
    ]), { notes: 'Welcome everyone. This deck is a sample: edit any slide, or press F5 to present.' }));
    slides.push(Object.assign(mk('content', { title: 'Why another office suite?', body: ul(['Most of what we write fits on a few pages', 'Most spreadsheets are lists with a total at the bottom', 'Most decks are a title, some bullets and a picture', 'You shouldn’t need an install for any of that']) }), { notes: 'Keep this short. The point: everyday office work is simple.' }));
    const apps = [['Awford', 'Write letters, reports and notes', '#5b82f0'], ['Awfxel', 'Budgets, lists and 100+ formulas', '#2fa86d'], ['AwferPoint', 'Slides, themes and slide shows', '#ec7247']];
    slides.push(Object.assign(mk('titleOnly', { title: 'Three apps, one home' }, apps.flatMap(([name, desc, color], i) => [
      S({ x: 72 + i * 392, y: 220, w: 352, h: 200, fill: color, html: `<b>${name}</b>`, fontSize: 40, color: '#ffffff' }),
      T({ x: 72 + i * 392, y: 440, w: 352, h: 120, html: desc, fontSize: 26, align: 'center' }),
    ])), { notes: 'Each app saves automatically and opens from the Awfice home screen.' }));
    slides.push(Object.assign(mk('two', { title: 'What works today', body: ul(['Rich text with styles, tables and pictures', 'Find and replace', 'Downloads as .doc, .html and .txt']), body2: ul(['Formulas, charts and sorting', 'Multiple sheets and CSV files', 'Slide shows with transitions']) }), { notes: 'Left column is Awford, right column is Awfxel and AwferPoint.' }));
    slides.push(Object.assign(mk('section', { title: '0 installs', subtitle: 'Open the page and start working. Files stay in your browser.' }), { transition: 'zoom' }));
    slides.push(Object.assign(mk('title', { title: 'Thank you', subtitle: 'Questions?' }), { transition: 'fade' }));
    slides[0].transition = 'none';
    deck = prevDeck;
    return { format: 'awferpoint', version: 1, size: '16:9', theme: 'midnight', slides };
  }

  function updateDeck() {
    const prevDeck = deck;
    deck = { size: '16:9' };
    const mk = (layout, fill, extra) => {
      const s = newSlide(layout);
      s.els.forEach((e) => { if (fill[e.role] != null) e.html = fill[e.role]; });
      if (extra) s.els.push(...extra);
      return s;
    };
    const bars = [['Design', 100], ['Build', 70], ['Testing', 35], ['Launch', 10]];
    const slides = [
      mk('title', { title: 'Project update', subtitle: new Date().toLocaleDateString(undefined, { month: 'long', year: 'numeric' }) + ' · [Team name]' }),
      mk('content', { title: 'Agenda', body: ul(['Where we are', 'What’s at risk', 'What we need from you', 'Next steps']) }),
      mk('titleOnly', { title: 'Progress by phase' }, bars.flatMap(([name, pct], i) => [
        T({ x: 72, y: 196 + i * 110, w: 220, h: 70, html: name, fontSize: 30, valign: 'middle' }),
        S({ shape: 'rect', x: 300, y: 214 + i * 110, w: 860, h: 40, fill: '#e7e9ef' }),
        S({ shape: 'rect', x: 300, y: 214 + i * 110, w: Math.max(8, 8.6 * pct), h: 40, fill: null, html: '' }),
        T({ x: 1168, y: 196 + i * 110, w: 100, h: 70, html: pct + '%', fontSize: 26, valign: 'middle' }),
      ])),
      mk('two', { title: 'Risks and asks', body: ul(['[Risk]: [impact] — [mitigation]', '[Risk]: [impact] — [mitigation]']), body2: ul(['[Decision we need, by when]', '[People or budget we need]']) }),
      mk('content', { title: 'Next steps', body: ul(['[Step] — [owner], [date]', '[Step] — [owner], [date]', '[Step] — [owner], [date]']) }),
    ];
    deck = prevDeck;
    return { format: 'awferpoint', version: 1, size: '16:9', theme: 'paper', slides };
  }

  const slideThumb = (t, body) => `<svg viewBox="0 0 120 90" xmlns="http://www.w3.org/2000/svg"><rect width="120" height="90" fill="var(--canvas)"/><rect x="8" y="17" width="104" height="58.5" rx="2" fill="${t.bg}" stroke="#d9dde6"/>${body}</svg>`;

  const templates = [
    { id: 'blank', name: 'Blank presentation', thumb: slideThumb(THEMES.paper, '<rect x="30" y="38" width="60" height="6" rx="2" fill="#c6ccd8"/><rect x="40" y="49" width="40" height="3.5" rx="1.5" fill="#dfe3ea"/>'), build: blankDeck },
    { id: 'pitch', name: 'Awfice pitch', docName: 'Awfice pitch', sample: true, sampleName: 'Awfice pitch (sample)', description: 'A six-slide sample deck in the Midnight theme',
      thumb: slideThumb(THEMES.midnight, '<rect x="34" y="36" width="52" height="8" rx="2" fill="#eef2fb"/><rect x="38" y="49" width="44" height="3.5" rx="1.5" fill="#a8b3cb"/><rect x="54" y="58" width="12" height="1.6" fill="#6ea8ff"/>'),
      build: pitchDeck },
    { id: 'update', name: 'Project update', docName: 'Project update', description: 'Agenda, progress bars, risks and next steps',
      thumb: slideThumb(THEMES.paper, '<rect x="16" y="24" width="40" height="5" rx="1.5" fill="#1d2230"/><rect x="16" y="36" width="14" height="3" rx="1" fill="#5c667a"/><rect x="34" y="36" width="70" height="4" fill="#e7e9ef"/><rect x="34" y="36" width="70" height="4" fill="#d4572a"/><rect x="16" y="46" width="14" height="3" rx="1" fill="#5c667a"/><rect x="34" y="46" width="70" height="4" fill="#e7e9ef"/><rect x="34" y="46" width="49" height="4" fill="#d4572a"/><rect x="16" y="56" width="14" height="3" rx="1" fill="#5c667a"/><rect x="34" y="56" width="70" height="4" fill="#e7e9ef"/><rect x="34" y="56" width="24" height="4" fill="#d4572a"/>'),
      build: updateDeck },
  ];

  Awfice.register('awferpoint', {
    mount,
    activate,
    deactivate() { if (editing) stopTextEdit(); commitNotes(); Awfice.deactivateDoc(appApi); },
    unsaved: () => !!(session && session.unsaved),
    flush() { if (session) { if (deck) commitNotes(); session.flush(); } },
    blank: blankDeck,
    templates,
    importData,
    downloadNative,
  });
})();
