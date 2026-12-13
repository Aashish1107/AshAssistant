/* Awfice core: DOM helpers, icons, document storage, dialogs, menus,
   the ribbon, the shared app frame and the hash router. Every app
   (Awford, Awfxel, AwferPoint) is built on top of this file. */
(function () {
  'use strict';

  const Awfice = (window.Awfice = window.Awfice || {});

  /* ================================================================ DOM */

  function h(tag, attrs, ...kids) {
    const el = document.createElement(tag);
    if (attrs) {
      for (const key of Object.keys(attrs)) {
        const v = attrs[key];
        if (v == null || v === false) continue;
        if (key === 'class') el.className = v;
        else if (key === 'style' && typeof v === 'object') setStyles(el, v);
        else if (key === 'dataset') Object.assign(el.dataset, v);
        else if (key === 'html') el.innerHTML = v;
        else if (key.startsWith('on') && typeof v === 'function') el.addEventListener(key.slice(2), v);
        else if (v === true) el.setAttribute(key, '');
        else el.setAttribute(key, v);
      }
    }
    append(el, kids);
    return el;
  }

  /* Like Object.assign(el.style, …) but also handles --custom-properties. */
  function setStyles(el, styles) {
    for (const k of Object.keys(styles)) {
      const val = styles[k];
      if (k.startsWith('--')) el.style.setProperty(k, val);
      else el.style[k] = val == null ? '' : val;
    }
    return el;
  }

  function append(el, kids) {
    for (const k of kids) {
      if (k == null || k === false) continue;
      if (Array.isArray(k)) append(el, k);
      else el.append(k instanceof Node ? k : document.createTextNode(String(k)));
    }
  }

  function escapeHTML(s) {
    return String(s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  }

  function debounce(fn, ms) {
    let t = null;
    const wrapped = (...args) => {
      clearTimeout(t);
      t = setTimeout(() => { t = null; fn(...args); }, ms);
    };
    wrapped.flush = () => { if (t) { clearTimeout(t); t = null; fn(); } };
    wrapped.pending = () => t !== null;
    return wrapped;
  }

  const isMac = /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent);
  const modKey = (e) => (isMac ? e.metaKey : e.ctrlKey);
  const kbd = (s) => (isMac ? s.replace('Ctrl+', '⌘').replace('Shift+', '⇧').replace('Alt+', '⌥') : s);

  /* ================================================================ Icons
     20×20 line icons. A plain string is a path "d"; strings that start
     with "<" are raw SVG markup. */

  const ICONS = {
    home: 'M3 9.5 10 3.5l7 6M5 8.5V17h4v-5h2v5h4V8.5',
    undo: 'M7.5 4.5 4 8l3.5 3.5M4 8h8.5a4 4 0 0 1 0 8H9',
    redo: 'M12.5 4.5 16 8l-3.5 3.5M16 8H7.5a4 4 0 0 0 0 8H11',
    save: 'M4 3.5h9.5l2.5 2.5v10.5H4zM7 3.5V7h5.5V3.5M7 16.5v-5h6v5',
    print: 'M6 7.5V3.5h8v4M6 14H4V7.5h12V14h-2M6 11.5h8V17H6z',
    search: '<circle cx="8.5" cy="8.5" r="5"/><path d="m12.5 12.5 4.5 4.5"/>',
    replace: 'M3 6h9M9 3l3 3-3 3M17 14H8M11 11l-3 3 3 3',
    alignLeft: 'M3 4.5h14M3 8.5h9M3 12.5h14M3 16.5h9',
    alignCenter: 'M3 4.5h14M5.5 8.5h9M3 12.5h14M5.5 16.5h9',
    alignRight: 'M3 4.5h14M8 8.5h9M3 12.5h14M8 16.5h9',
    alignJustify: 'M3 4.5h14M3 8.5h14M3 12.5h14M3 16.5h14',
    listBullet: '<path d="M8 5h9M8 10h9M8 15h9"/><circle cx="4" cy="5" r="1.1" fill="currentColor" stroke="none"/><circle cx="4" cy="10" r="1.1" fill="currentColor" stroke="none"/><circle cx="4" cy="15" r="1.1" fill="currentColor" stroke="none"/>',
    listNumber: '<path d="M8.5 5h8.5M8.5 10h8.5M8.5 15h8.5"/><path d="M3.2 3.6 4.4 3v4" stroke-width="1.2"/><path d="M3 8.6c.4-.6 1.9-.7 1.9.3 0 .8-1.9 1.4-1.9 2.1h2" stroke-width="1.2"/><path d="M3 13.4h1.9l-1 1.1c.9 0 1.2.4 1.2.9 0 .9-1.6 1-2.1.4" stroke-width="1.2"/>',
    indent: 'M3 4.5h14M9 8.5h8M9 12.5h8M3 16.5h14M3.5 8l3 2.5-3 2.5',
    outdent: 'M3 4.5h14M9 8.5h8M9 12.5h8M3 16.5h14M6.5 8l-3 2.5 3 2.5',
    link: 'M8.5 11.5l3-3M7.2 9.3 5.5 11a2.6 2.6 0 0 0 3.6 3.6l1.6-1.7M12.8 10.7 14.5 9a2.6 2.6 0 0 0-3.6-3.6L9.3 7',
    unlink: 'M7.2 9.3 5.5 11a2.6 2.6 0 0 0 3.6 3.6l1.6-1.7M12.8 10.7 14.5 9a2.6 2.6 0 0 0-3.6-3.6L9.3 7M4 4l2 2M14 14l2 2',
    image: '<rect x="3" y="4" width="14" height="12" rx="1.5"/><circle cx="12.8" cy="7.8" r="1.4"/><path d="m3.5 14.5 4-4.2 3.2 3.2 1.8-1.8 4 3.8"/>',
    table: '<rect x="3" y="4" width="14" height="12" rx="1.2"/><path d="M3 8h14M3 12h14M8 4v12M12.5 4v12"/>',
    hr: 'M3 10h14M6 6.5h8M6 13.5h8',
    pageBreak: 'M5 3v4h10V3M5 17v-4h10v4M3 10h2M7.5 10h2M12 10h2M16 10h1',
    calendar: '<rect x="3.5" y="4.5" width="13" height="12" rx="1.5"/><path d="M3.5 8.5h13M7 3v3M13 3v3"/>',
    omega: 'M5 16h3.5v-1.8A5 5 0 1 1 11.5 14.2V16H15',
    plus: 'M10 4v12M4 10h12',
    minus: 'M4 10h12',
    trash: 'M4 6h12M8 6V4h4v2M5.8 6l.9 11h6.6l.9-11',
    copy: '<rect x="7" y="7" width="10" height="10" rx="1.5"/><path d="M13 7V4.5A1.5 1.5 0 0 0 11.5 3h-7A1.5 1.5 0 0 0 3 4.5v7A1.5 1.5 0 0 0 4.5 13H7"/>',
    up: 'M10 16V4M5 9l5-5 5 5',
    down: 'M10 4v12M5 11l5 5 5-5',
    play: '<path d="M6 4.5v11l9-5.5z" fill="currentColor"/>',
    present: '<rect x="3" y="3.5" width="14" height="9.5" rx="1"/><path d="M10 13v3.5M7 17h6M8.5 6.3v4.4l3.7-2.2z"/>',
    textbox: '<rect x="3" y="4" width="14" height="12" rx="1" stroke-dasharray="2 1.6"/><path d="M7 7.5h6M10 7.5v6"/>',
    rect: '<rect x="3" y="5" width="14" height="10"/>',
    rounded: '<rect x="3" y="5" width="14" height="10" rx="3"/>',
    ellipse: '<ellipse cx="10" cy="10" rx="7" ry="5.5"/>',
    triangle: 'M10 4 17 16H3z',
    arrowShape: 'M3 7.5h8V4.5l6 5.5-6 5.5v-3H3z',
    star: 'm10 3 2.1 4.4 4.8.6-3.5 3.3.9 4.7L10 13.7 5.7 16l.9-4.7L3.1 8l4.8-.6z',
    chartBar: '<path d="M3 17h14"/><rect x="4.5" y="10" width="2.8" height="7"/><rect x="8.6" y="5" width="2.8" height="12"/><rect x="12.7" y="8" width="2.8" height="9"/>',
    chartLine: 'M3 17h14M3.5 14l4-5 3.5 3 5-7',
    chartPie: '<circle cx="10" cy="10" r="6.5"/><path d="M10 3.5V10l5.6 3.2"/>',
    sortAsc: 'M6 4v12M3 7l3-3 3 3M11 5h6M11 9h4.5M11 13h3M11 17h1.5',
    sortDesc: 'M6 16V4M3 13l3 3 3-3M11 5h1.5M11 9h3M11 13h4.5M11 17h6',
    borders: '<rect x="3" y="3" width="14" height="14"/><path d="M3 10h14M10 3v14" stroke-dasharray="1.6 1.6"/>',
    borderBottom: '<path d="M3 3h14M3 10h14M3 3v14M17 3v14M10 3v14" stroke-dasharray="1.6 1.6" stroke-width="1.2"/><path d="M2.5 17h15" stroke-width="2.2"/>',
    noBorder: '<path d="M3 3h14v14H3zM3 10h14M10 3v14" stroke-dasharray="1.6 1.6" stroke-width="1.2"/>',
    wrap: 'M3 5h14M3 10h11a2.5 2.5 0 0 1 0 5h-3.5M12.5 13l-2 2 2 2M3 15h4.5',
    clear: 'M5 5h9M9.5 5v8M12.5 12.5l4 4M16.5 12.5l-4 4',
    eraser: 'M7.5 16.5h9M3.8 12.6l7.5-7.5a1.6 1.6 0 0 1 2.3 0l2.3 2.3a1.6 1.6 0 0 1 0 2.3l-6.4 6.8H7.6z',
    rowAdd: '<rect x="3" y="3.5" width="14" height="6" rx="1"/><path d="M10 12v5.5M7.2 14.8h5.6"/>',
    rowDel: '<rect x="3" y="3.5" width="14" height="6" rx="1"/><path d="M7.2 14.8h5.6"/>',
    colAdd: '<rect x="3.5" y="3" width="6" height="14" rx="1"/><path d="M12 10h5.5M14.8 7.2v5.6"/>',
    colDel: '<rect x="3.5" y="3" width="6" height="14" rx="1"/><path d="M12 10h5.5"/>',
    forward: '<rect x="3" y="3" width="9" height="9" rx="1"/><rect x="8" y="8" width="9" height="9" rx="1" fill="currentColor" fill-opacity=".25"/>',
    backward: '<rect x="8" y="8" width="9" height="9" rx="1"/><rect x="3" y="3" width="9" height="9" rx="1" fill="currentColor" fill-opacity=".25"/>',
    folder: 'M3 6V4.5h5l2 2h7V16H3z',
    file: 'M5 3h7l3 3v11H5zM12 3v3h3',
    upload: 'M10 13V3.5M6 7.5l4-4 4 4M4 16.5h12',
    download: 'M10 3.5V13M6 9l4 4 4-4M4 16.5h12',
    close: 'M5 5l10 10M15 5 5 15',
    more: '<circle cx="5" cy="10" r="1.3" fill="currentColor" stroke="none"/><circle cx="10" cy="10" r="1.3" fill="currentColor" stroke="none"/><circle cx="15" cy="10" r="1.3" fill="currentColor" stroke="none"/>',
    chevronDown: 'm5.5 8 4.5 4.5L14.5 8',
    chevronLeft: 'M12.5 4.5 7 10l5.5 5.5',
    chevronRight: 'M7.5 4.5 13 10l-5.5 5.5',
    zoomIn: '<circle cx="8.5" cy="8.5" r="5"/><path d="m12.5 12.5 4.5 4.5M6.5 8.5h4M8.5 6.5v4"/>',
    zoomOut: '<circle cx="8.5" cy="8.5" r="5"/><path d="m12.5 12.5 4.5 4.5M6.5 8.5h4"/>',
    notes: '<rect x="4" y="3" width="12" height="14" rx="1.5"/><path d="M7 7h6M7 10h6M7 13h4"/>',
    palette: '<path d="M10 3a7 7 0 0 0 0 14c1 0 1.5-.6 1.5-1.4 0-1.2-1-1.3-1-2.3 0-.8.6-1.3 1.4-1.3H14a3 3 0 0 0 3-3C17 5.8 14 3 10 3z"/><circle cx="6.5" cy="9" r="1" fill="currentColor"/><circle cx="9" cy="6" r="1" fill="currentColor"/><circle cx="12.8" cy="6.6" r="1" fill="currentColor"/>',
    layout: '<rect x="3" y="3.5" width="14" height="13" rx="1"/><path d="M3 7.5h14M8 7.5v9"/>',
    slideAdd: '<rect x="2.5" y="4" width="11" height="8" rx="1"/><path d="M15.5 12v5M13 14.5h5"/>',
    fx: '<path d="M9 4.5c-1.8 0-2.3 1-2.6 2.8L5 16.5M4.5 9h4.5" /><path d="m11 9.5 5 6M16 9.5l-5 6"/>',
    sigma: 'M15 5V3.5H5L10.5 10 5 16.5h10V15',
    fillDown: '<rect x="4" y="3" width="12" height="4" rx="1"/><path d="M10 9v8M6.5 13.5 10 17l3.5-3.5"/>',
    percent: '<circle cx="6" cy="6" r="2"/><circle cx="14" cy="14" r="2"/><path d="M15 5 5 15"/>',
    filter: 'M3 4h14l-5.5 6.5V16l-3 1.5v-7z',
    check: 'm4.5 10.5 3.5 3.5 7.5-8',
    info: '<circle cx="10" cy="10" r="7"/><path d="M10 9v5M10 6.5v.1"/>',
    bold: '<text x="10" y="15" text-anchor="middle" font-size="13" font-weight="800" fill="currentColor" stroke="none" font-family="Georgia,serif">B</text>',
    italic: '<text x="10.5" y="15" text-anchor="middle" font-size="14" font-style="italic" fill="currentColor" stroke="none" font-family="Georgia,serif">I</text>',
    underline: '<text x="10" y="13" text-anchor="middle" font-size="12" fill="currentColor" stroke="none" font-family="Georgia,serif">U</text><path d="M5.5 16.5h9"/>',
    strike: '<text x="10" y="14.5" text-anchor="middle" font-size="12" fill="currentColor" stroke="none" font-family="Georgia,serif">S</text><path d="M4.5 10.2h11"/>',
    sub: '<text x="8" y="13" text-anchor="middle" font-size="11" fill="currentColor" stroke="none" font-family="Georgia,serif">x</text><text x="14.5" y="17" text-anchor="middle" font-size="7" fill="currentColor" stroke="none">2</text>',
    sup: '<text x="8" y="15" text-anchor="middle" font-size="11" fill="currentColor" stroke="none" font-family="Georgia,serif">x</text><text x="14.5" y="8" text-anchor="middle" font-size="7" fill="currentColor" stroke="none">2</text>',
    textColor: '<text x="10" y="13" text-anchor="middle" font-size="12.5" font-weight="700" fill="currentColor" stroke="none" font-family="Georgia,serif">A</text>',
    highlight: 'M5.5 11.5 12 5l3 3-6.5 6.5H5.5zM10.5 6.5l3 3',
    fillColor: 'M4.5 9.5 10 4l5 5-5.5 5.5zM4.5 9.5h10.3M16.5 11.5s1.5 1.8 1.5 2.7a1.5 1.5 0 0 1-3 0c0-.9 1.5-2.7 1.5-2.7z',
    outline: '<rect x="4" y="4" width="12" height="9" rx="1.5"/>',
    valignTop: 'M3 3.5h14M10 7v9.5M7 10l3-3 3 3',
    valignMiddle: 'M3 10h14M10 3v4.5M10 12.5V17M7.5 5.5 10 8l2.5-2.5M7.5 14.5 10 12l2.5 2.5',
    valignBottom: 'M3 16.5h14M10 3.5V13M7 10l3 3 3-3',
  };

  function icon(name, size) {
    const s = size || 18;
    const span = document.createElement('span');
    span.className = 'aw-icon';
    let body = ICONS[name] || '';
    if (body && body[0] !== '<') body = `<path d="${body}"/>`;
    span.innerHTML = `<svg viewBox="0 0 20 20" width="${s}" height="${s}" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false">${body}</svg>`;
    return span;
  }

  /* App marks: one tile per app, plus the Awfice mark (three tiles). */
  const APP_MARK_BODY = {
    awford: '<rect x="8" y="9" width="16" height="2.4" rx="1.2" fill="#fff"/><rect x="8" y="14.8" width="16" height="2.4" rx="1.2" fill="#fff"/><rect x="8" y="20.6" width="10" height="2.4" rx="1.2" fill="#fff"/>',
    awfxel: '<rect x="7.5" y="8" width="17" height="16" rx="1.5" fill="none" stroke="#fff" stroke-width="2"/><path d="M7.5 13.4h17M7.5 18.6h17M13.2 8v16M18.8 8v16" stroke="#fff" stroke-width="1.6"/>',
    awferpoint: '<rect x="6.5" y="8.5" width="19" height="13" rx="1.5" fill="none" stroke="#fff" stroke-width="2"/><path d="M14 12v6l5-3z" fill="#fff"/><path d="M16 21.5V25M12 25h8" stroke="#fff" stroke-width="2" stroke-linecap="round"/>',
  };

  function appMark(appId, size) {
    const s = size || 28;
    const span = document.createElement('span');
    span.className = 'aw-mark';
    span.innerHTML = `<svg viewBox="0 0 32 32" width="${s}" height="${s}" aria-hidden="true"><rect width="32" height="32" rx="8" fill="var(--mark-${appId})"/>${APP_MARK_BODY[appId] || ''}</svg>`;
    return span;
  }

  function awficeMark(size) {
    const s = size || 30;
    const span = document.createElement('span');
    span.className = 'aw-mark';
    span.innerHTML = `<svg viewBox="0 0 32 32" width="${s}" height="${s}" aria-hidden="true">
      <rect x="1" y="12" width="17" height="17" rx="4.5" fill="var(--mark-awford)"/>
      <rect x="8" y="7" width="17" height="17" rx="4.5" fill="var(--mark-awfxel)" stroke="var(--surface)" stroke-width="2"/>
      <rect x="14" y="2" width="17" height="17" rx="4.5" fill="var(--mark-awferpoint)" stroke="var(--surface)" stroke-width="2"/></svg>`;
    return span;
  }

  /* ================================================================ Storage
     Files live either in this browser (personal mode: index.html opened from
     disk) or on an Awfice server on the network (shared mode, shared.js).
     Both backends offer the same async interface through `store`. */

  const memory = new Map();
  const kv = {
    get(key) {
      if (memory.has(key)) return memory.get(key);
      try { return window.localStorage.getItem(key); } catch (e) { return null; }
    },
    set(key, value) {
      memory.set(key, value);
      try { window.localStorage.setItem(key, value); return true; } catch (e) { return false; }
    },
    remove(key) {
      memory.delete(key);
      try { window.localStorage.removeItem(key); } catch (e) { /* ignore */ }
    },
  };

  const INDEX_KEY = 'awfice:index';
  const docKey = (id) => 'awfice:doc:' + id;
  const uid = () => Date.now().toString(36) + Math.random().toString(36).slice(2, 8);

  function readIndex() {
    try {
      const v = JSON.parse(kv.get(INDEX_KEY) || '[]');
      return Array.isArray(v) ? v : [];
    } catch (e) { return []; }
  }
  function writeIndex(list) { return kv.set(INDEX_KEY, JSON.stringify(list)); }
  function readLocal(id) {
    const raw = kv.get(docKey(id));
    if (!raw) return null;
    try { return JSON.parse(raw); } catch (e) { return null; }
  }

  let warnedStorage = false;
  function storageWarning(ok) {
    if (!ok && !warnedStorage) {
      warnedStorage = true;
      toast('Browser storage is full. Your changes stay in this tab only, so download a copy to keep them.', { kind: 'warn', timeout: 7000 });
    }
    return ok;
  }

  const localBackend = {
    shared: false,
    async list(type) {
      const all = readIndex();
      return (type ? all.filter((d) => d.type === type) : all).sort((a, b) => b.modified - a.modified);
    },
    async meta(id) { return readIndex().find((d) => d.id === id) || null; },
    async open(id) {
      const meta = readIndex().find((d) => d.id === id);
      const content = meta && readLocal(id);
      return meta && content ? { meta: Object.assign({}, meta), content } : null;
    },
    async load(id) { return readLocal(id); },
    async create(type, name, content, extra) {
      const now = Date.now();
      const meta = Object.assign({ id: uid(), type, name, created: now, modified: now, version: 1 }, extra || {});
      const ok = kv.set(docKey(meta.id), JSON.stringify(content));
      const idx = readIndex();
      idx.push(meta);
      writeIndex(idx);
      storageWarning(ok);
      return Object.assign({}, meta);
    },
    async save(id, content) {
      const ok = kv.set(docKey(id), JSON.stringify(content));
      const idx = readIndex();
      const m = idx.find((d) => d.id === id);
      if (m) { m.modified = Date.now(); m.version = (m.version || 1) + 1; delete m.sample; writeIndex(idx); }
      storageWarning(ok);
      return ok ? { ok: true, version: m ? m.version : null, modified: m ? m.modified : null } : { ok: false, reason: 'full' };
    },
    async rename(id, name) {
      const idx = readIndex();
      const m = idx.find((d) => d.id === id);
      if (m) { m.name = name; m.modified = Date.now(); writeIndex(idx); }
      return m || null;
    },
    async remove(id) {
      kv.remove(docKey(id));
      writeIndex(readIndex().filter((d) => d.id !== id));
      return { ok: true };
    },
    async duplicate(id, name) {
      const m = readIndex().find((d) => d.id === id);
      const content = readLocal(id);
      if (!m || !content) return null;
      return localBackend.create(m.type, name, content);
    },
  };

  let backend = localBackend;
  const store = {
    kv,
    get shared() { return !!backend.shared; },
    use(b) { backend = b; },
    list: (type) => backend.list(type),
    meta: (id) => backend.meta(id),
    open: (id) => backend.open(id),
    load: (id) => backend.load(id),
    create: (type, name, content, extra) => backend.create(type, name, content, extra),
    save: (id, content, opts) => backend.save(id, content, opts || {}),
    rename: (id, name) => backend.rename(id, name),
    remove: (id, opts) => backend.remove(id, opts || {}),
    async duplicate(id, name) {
      const m = await backend.meta(id);
      return m ? backend.duplicate(id, name || (await store.copyName(m.name))) : null;
    },
    async uniqueName(type, base) {
      const names = new Set((await backend.list(type)).map((d) => d.name));
      let n = 1;
      while (names.has(`${base} ${n}`)) n++;
      return `${base} ${n}`;
    },
    async copyName(name) {
      const names = new Set((await backend.list()).map((d) => d.name));
      let candidate = `${name} (copy)`;
      let n = 2;
      while (names.has(candidate)) candidate = `${name} (copy ${n++})`;
      return candidate;
    },
  };

  /* ================================================================ Undo history
     Snapshot-based history used by Awfxel and AwferPoint. */

  class History {
    constructor(limit) { this.limit = limit || 80; this.undoStack = []; this.redoStack = []; }
    push(snapshot) {
      const s = typeof snapshot === 'string' ? snapshot : JSON.stringify(snapshot);
      if (this.undoStack[this.undoStack.length - 1] === s) return;
      this.undoStack.push(s);
      if (this.undoStack.length > this.limit) this.undoStack.shift();
      this.redoStack.length = 0;
    }
    undo(current) {
      if (!this.undoStack.length) return null;
      this.redoStack.push(JSON.stringify(current));
      return JSON.parse(this.undoStack.pop());
    }
    redo(current) {
      if (!this.redoStack.length) return null;
      this.undoStack.push(JSON.stringify(current));
      return JSON.parse(this.redoStack.pop());
    }
    clear() { this.undoStack.length = 0; this.redoStack.length = 0; }
    get canUndo() { return this.undoStack.length > 0; }
    get canRedo() { return this.redoStack.length > 0; }
  }

  /* ================================================================ Toasts */

  let toastHost = null;
  function toast(message, opts) {
    const o = opts || {};
    if (!toastHost) {
      toastHost = h('div', { class: 'aw-toasts', role: 'status', 'aria-live': 'polite' });
      document.body.append(toastHost);
    }
    const t = h('div', { class: 'aw-toast' + (o.kind ? ' aw-toast-' + o.kind : '') }, message);
    toastHost.append(t);
    setTimeout(() => {
      t.classList.add('aw-toast-out');
      setTimeout(() => t.remove(), 300);
    }, o.timeout || 2600);
  }

  /* ================================================================ Dialogs
     In-page dialogs. They return promises; Escape or the backdrop resolves
     with null. */

  let modalCount = 0;
  let dialogSeq = 0;

  function dialog(opts) {
    const { title, body, buttons, className, initialFocus, onReady } = opts;
    const btns = buttons || [{ label: 'OK', value: true, primary: true }];
    return new Promise((resolve) => {
      const prev = document.activeElement;
      const titleId = 'aw-dlg-' + ++dialogSeq;
      const footer = h('div', { class: 'aw-dialog-actions' });
      const closeBtn = h('button', { class: 'aw-icon-btn', type: 'button', 'aria-label': 'Close', title: 'Close' }, icon('close', 16));
      const box = h('div', { class: 'aw-dialog ' + (className || ''), role: 'dialog', 'aria-modal': 'true', 'aria-labelledby': titleId },
        h('div', { class: 'aw-dialog-head' }, h('h2', { id: titleId }, title), closeBtn),
        h('div', { class: 'aw-dialog-body' }, body),
        footer);
      const backdrop = h('div', { class: 'aw-backdrop' }, box);
      const appHost = document.querySelector('.aw-view:not([hidden]) [data-app]');
      if (appHost) backdrop.dataset.app = appHost.dataset.app;
      let done = false;
      let primary = null;

      function finish(value) {
        if (done) return;
        done = true;
        modalCount--;
        backdrop.remove();
        document.removeEventListener('keydown', onKey, true);
        if (prev && prev.focus) { try { prev.focus({ preventScroll: true }); } catch (e) { /* ignore */ } }
        resolve(value);
      }

      for (const b of btns) {
        const btn = h('button', { type: 'button', class: 'aw-btn' + (b.primary ? ' aw-btn-primary' : '') + (b.danger ? ' aw-btn-danger' : '') }, b.label);
        btn.addEventListener('click', () => {
          const v = typeof b.value === 'function' ? b.value() : b.value;
          if (v === undefined) return; // validation failed: keep open
          finish(v);
        });
        footer.append(btn);
        if (b.primary) primary = btn;
      }
      closeBtn.addEventListener('click', () => finish(null));
      backdrop.addEventListener('mousedown', (e) => { if (e.target === backdrop) finish(null); });

      function onKey(e) {
        if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); finish(null); return; }
        if (e.key === 'Enter' && primary && !e.isComposing) {
          const tag = e.target.tagName;
          if (tag === 'TEXTAREA' || tag === 'BUTTON' || tag === 'SELECT') return;
          if (!box.contains(e.target)) return;
          e.preventDefault();
          primary.click();
          return;
        }
        if (e.key === 'Tab') {
          const f = [...box.querySelectorAll('button, input, select, textarea, [tabindex]:not([tabindex="-1"])')].filter((x) => !x.disabled && x.offsetParent !== null);
          if (!f.length) return;
          const first = f[0], last = f[f.length - 1];
          if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
          else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
        }
      }

      modalCount++;
      document.addEventListener('keydown', onKey, true);
      document.body.append(backdrop);
      if (onReady) onReady(finish);
      const target = initialFocus || box.querySelector('input, select, textarea') || primary || closeBtn;
      setTimeout(() => {
        target.focus();
        if (target.select && target.tagName === 'INPUT') target.select();
      }, 0);
    });
  }

  function confirmDialog(message, opts) {
    const o = opts || {};
    return dialog({
      title: o.title || 'Are you sure?',
      body: h('p', { class: 'aw-dialog-text' }, message),
      buttons: [
        { label: o.cancelLabel || 'Cancel', value: false },
        { label: o.okLabel || 'OK', value: true, primary: true, danger: !!o.danger },
      ],
    }).then((v) => v === true);
  }

  function promptDialog(message, value, opts) {
    const o = opts || {};
    const input = h('input', { class: 'aw-input', type: 'text', value: value || '', id: 'aw-prompt-input', 'aria-label': message });
    return dialog({
      title: o.title || message,
      body: [o.title ? h('label', { class: 'aw-label', for: 'aw-prompt-input' }, message) : null, input],
      buttons: [
        { label: 'Cancel', value: null },
        { label: o.okLabel || 'OK', primary: true, value: () => {
          const v = input.value.trim();
          if (!v && !o.allowEmpty) { input.focus(); return undefined; }
          return v;
        } },
      ],
      initialFocus: input,
    });
  }

  /* ================================================================ Menus
     Dropdown and context menus. Items keep the editor's selection because
     their mousedown is cancelled; arrow keys move through items. */

  let openMenuState = null;

  function closeMenu() {
    if (!openMenuState) return;
    const s = openMenuState;
    openMenuState = null;
    s.el.remove();
    document.removeEventListener('mousedown', s.onDown, true);
    document.removeEventListener('keydown', s.onKey, true);
    window.removeEventListener('resize', closeMenu);
    if (s.anchor) s.anchor.setAttribute('aria-expanded', 'false');
    if (s.onClose) s.onClose();
  }

  function menu(anchor, items, opts) {
    const o = opts || {};
    const reopening = openMenuState && openMenuState.anchor === anchor && anchor;
    closeMenu();
    if (reopening && !o.at) return null;

    const el = h('div', { class: 'aw-menu' + (o.className ? ' ' + o.className : ''), role: 'menu' });
    const appHost = (anchor && anchor.closest && anchor.closest('[data-app]')) || document.querySelector('.aw-view:not([hidden]) [data-app]');
    if (appHost) el.dataset.app = appHost.dataset.app;
    const buttons = [];
    for (const it of items) {
      if (!it) continue;
      if (it === '-') { el.append(h('div', { class: 'aw-menu-sep', role: 'separator' })); continue; }
      if (it.header) { el.append(h('div', { class: 'aw-menu-header' }, it.header)); continue; }
      if (it.el) { el.append(it.el); continue; }
      const btn = h('button', { type: 'button', class: 'aw-menu-item' + (it.danger ? ' aw-danger' : ''), role: it.checked != null ? 'menuitemcheckbox' : 'menuitem', disabled: !!it.disabled, 'aria-checked': it.checked != null ? String(!!it.checked) : null },
        h('span', { class: 'aw-menu-lead' }, it.icon ? icon(it.icon, 16) : it.checked ? icon('check', 16) : null),
        h('span', { class: 'aw-menu-label', style: it.style || null }, it.label),
        it.shortcut ? h('span', { class: 'aw-menu-kbd' }, kbd(it.shortcut)) : null);
      btn.addEventListener('mousedown', (e) => e.preventDefault());
      btn.addEventListener('click', () => { closeMenu(); if (it.action) it.action(); });
      buttons.push(btn);
      el.append(btn);
    }
    document.body.append(el);

    // Position below the anchor (or at a point), kept on screen.
    const vw = window.innerWidth, vh = window.innerHeight;
    const mw = el.offsetWidth, mh = el.offsetHeight;
    let x, y;
    if (o.at) { x = o.at.x; y = o.at.y; }
    else {
      const r = anchor.getBoundingClientRect();
      x = o.alignRight ? r.right - mw : r.left;
      y = r.bottom + 4;
      if (y + mh > vh - 8 && r.top - mh - 4 > 8) y = r.top - mh - 4;
    }
    x = Math.max(8, Math.min(x, vw - mw - 8));
    y = Math.max(8, Math.min(y, vh - mh - 8));
    el.style.left = x + 'px';
    el.style.top = y + 'px';

    let active = -1;
    const setActive = (i) => {
      buttons.forEach((b, j) => b.classList.toggle('aw-active', j === i));
      active = i;
      if (buttons[i]) buttons[i].scrollIntoView({ block: 'nearest' });
    };
    const onDown = (e) => {
      if (el.contains(e.target)) return;
      if (anchor && anchor.contains && anchor.contains(e.target)) return; // anchor toggles itself
      closeMenu();
    };
    const onKey = (e) => {
      if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); closeMenu(); return; }
      if (el.contains(e.target) && (e.target.tagName === 'INPUT')) return;
      const enabled = buttons.map((b, i) => (b.disabled ? -1 : i)).filter((i) => i >= 0);
      if (!enabled.length) return;
      if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
        e.preventDefault(); e.stopPropagation();
        const pos = enabled.indexOf(active);
        const next = e.key === 'ArrowDown' ? enabled[(pos + 1) % enabled.length] : enabled[(pos - 1 + enabled.length) % enabled.length];
        setActive(next === undefined ? enabled[0] : next);
      } else if (e.key === 'Enter' && active >= 0) {
        e.preventDefault(); e.stopPropagation();
        buttons[active].click();
      }
    };
    openMenuState = { el, anchor, onDown, onKey, onClose: o.onClose };
    if (anchor) anchor.setAttribute('aria-expanded', 'true');
    document.addEventListener('mousedown', onDown, true);
    document.addEventListener('keydown', onKey, true);
    window.addEventListener('resize', closeMenu);
    if (o.focusFirst) setActive(buttons.findIndex((b) => !b.disabled));
    return el;
  }

  /* Colour picker menu: theme swatches, an automatic/none option and a
     custom colour from the native picker. */
  const SWATCHES = [
    ['#000000', '#262626', '#434343', '#666666', '#999999', '#b7b7b7', '#cccccc', '#d9d9d9', '#efefef', '#ffffff'],
    ['#c62828', '#ef6c00', '#f9a825', '#2e7d32', '#00897b', '#1565c0', '#3949ab', '#6a1b9a', '#ad1457', '#4e342e'],
    ['#ef9a9a', '#ffcc80', '#fff59d', '#a5d6a7', '#80cbc4', '#90caf9', '#9fa8da', '#ce93d8', '#f48fb1', '#bcaaa4'],
    ['#ffebee', '#fff3e0', '#fffde7', '#e8f5e9', '#e0f2f1', '#e3f2fd', '#e8eaf6', '#f3e5f5', '#fce4ec', '#efebe9'],
  ];

  function colorMenu(anchor, opts) {
    const o = opts || {};
    const grid = h('div', { class: 'aw-swatches' });
    for (const row of SWATCHES) {
      for (const c of row) {
        const b = h('button', { type: 'button', class: 'aw-swatch', title: c, 'aria-label': c, style: { background: c } });
        b.addEventListener('mousedown', (e) => e.preventDefault());
        b.addEventListener('click', () => { closeMenu(); o.onPick(c); });
        grid.append(b);
      }
    }
    const custom = h('input', { type: 'color', class: 'aw-color-input', value: o.current && /^#[0-9a-f]{6}$/i.test(o.current) ? o.current : '#2f5bd3', 'aria-label': 'Custom colour' });
    custom.addEventListener('change', () => { closeMenu(); o.onPick(custom.value); });
    const items = [];
    if (o.noneLabel) items.push({ label: o.noneLabel, icon: 'close', action: () => o.onPick(null) });
    items.push({ el: grid });
    items.push({ el: h('label', { class: 'aw-menu-custom' }, custom, h('span', null, 'Custom colour…')) });
    return menu(anchor, items, { className: 'aw-color-menu' });
  }

  /* ================================================================ Ribbon */

  function ribbon(tabs, opts) {
    const o = opts || {};
    const controls = {};
    const tabBar = h('div', { class: 'aw-tabs', role: 'tablist' });
    const panel = h('div', { class: 'aw-ribbon-panel' });
    const fileBtn = h('button', { type: 'button', class: 'aw-tab aw-tab-file', 'aria-haspopup': 'menu' }, 'File');
    fileBtn.addEventListener('mousedown', (e) => e.preventDefault());
    fileBtn.addEventListener('click', () => o.onFile && o.onFile(fileBtn));
    tabBar.append(fileBtn);

    const tabButtons = {};
    const panes = {};
    for (const tab of tabs) {
      const btn = h('button', { type: 'button', class: 'aw-tab', role: 'tab', 'aria-selected': 'false' }, tab.label);
      btn.addEventListener('mousedown', (e) => e.preventDefault());
      btn.addEventListener('click', () => select(tab.id));
      tabButtons[tab.id] = btn;
      tabBar.append(btn);
      const pane = h('div', { class: 'aw-pane', role: 'tabpanel', hidden: true });
      for (const g of tab.groups) {
        const row = h('div', { class: 'aw-group-items' });
        for (const item of g.items) row.append(buildControl(item, controls));
        pane.append(h('div', { class: 'aw-group' + (g.className ? ' ' + g.className : '') }, row, h('div', { class: 'aw-group-label' }, g.label)));
      }
      panes[tab.id] = pane;
      panel.append(pane);
    }

    let current = null;
    function select(id) {
      if (!panes[id]) return;
      if (current) { panes[current].hidden = true; tabButtons[current].setAttribute('aria-selected', 'false'); tabButtons[current].classList.remove('aw-tab-on'); }
      current = id;
      panes[id].hidden = false;
      tabButtons[id].setAttribute('aria-selected', 'true');
      tabButtons[id].classList.add('aw-tab-on');
    }
    select(tabs[0].id);

    return {
      el: h('div', { class: 'aw-ribbon' }, tabBar, panel),
      fileButton: fileBtn,
      controls,
      select,
      setActive(id, on) { const c = controls[id]; if (c) { c.classList.toggle('aw-on', !!on); c.setAttribute('aria-pressed', String(!!on)); } },
      setDisabled(id, off) { const c = controls[id]; if (c) c.disabled = !!off; },
      setValue(id, v, label) {
        const c = controls[id];
        if (!c) return;
        if (c.tagName === 'SELECT') {
          if (![...c.options].some((op) => op.value === String(v))) {
            const extra = c.querySelector('option[data-extra]') || c.appendChild(h('option', { 'data-extra': '1' }));
            extra.value = String(v); extra.textContent = label || String(v);
          }
          c.value = String(v);
        } else if (c._setColor) c._setColor(v);
      },
    };
  }

  function buildControl(item, controls) {
    if (item.type === 'sep') return h('div', { class: 'aw-rb-sep', role: 'separator' });
    if (item.type === 'break') return h('div', { class: 'aw-rb-break', 'aria-hidden': 'true' });
    if (item.type === 'custom') { if (item.id) controls[item.id] = item.el; return item.el; }
    if (item.type === 'select') {
      const sel = h('select', { class: 'aw-select', title: item.title, 'aria-label': item.title, id: item.domId || null, style: item.width ? { width: item.width } : null });
      for (const op of item.options) {
        const v = typeof op === 'object' ? op : { value: op, label: op };
        sel.append(h('option', { value: v.value, style: v.style || null }, v.label));
      }
      sel.addEventListener('change', () => item.onChange(sel.value));
      if (item.id) controls[item.id] = sel;
      return sel;
    }
    if (item.type === 'color') {
      let color = item.value;
      const bar = h('span', { class: 'aw-color-bar' });
      const setColor = (c) => { color = c; bar.style.background = c || 'transparent'; bar.classList.toggle('aw-color-none', !c); };
      setColor(color);
      const main = h('button', { type: 'button', class: 'aw-rb aw-rb-sm aw-rb-color', title: item.title, 'aria-label': item.title }, h('span', { class: 'aw-color-glyph' }, icon(item.icon, 18), bar));
      const caret = h('button', { type: 'button', class: 'aw-rb aw-rb-caret', title: item.title + ' options', 'aria-label': item.title + ' options', 'aria-haspopup': 'menu' }, icon('chevronDown', 12));
      for (const b of [main, caret]) b.addEventListener('mousedown', (e) => e.preventDefault());
      main.addEventListener('click', () => item.onPick(color));
      caret.addEventListener('click', () => colorMenu(caret, { noneLabel: item.noneLabel, current: color, onPick: (c) => { setColor(c); item.onPick(c); } }));
      const wrap = h('span', { class: 'aw-split' }, main, caret);
      wrap._setColor = setColor;
      if (item.id) controls[item.id] = wrap;
      return wrap;
    }
    // Buttons (plain, toggle or dropdown).
    const lg = item.size === 'lg';
    const btn = h('button', {
      type: 'button',
      class: 'aw-rb ' + (lg ? 'aw-rb-lg' : 'aw-rb-sm') + (item.label && !lg && item.showLabel ? ' aw-rb-wide' : '') + (item.className ? ' ' + item.className : ''),
      title: item.title || item.label,
      'aria-label': item.title || item.label,
      'aria-pressed': item.toggle ? 'false' : null,
      'aria-haspopup': item.menu ? 'menu' : null,
    },
    item.icon ? icon(item.icon, lg ? 24 : 18) : null,
    item.text ? h('span', { class: 'aw-rb-text', style: item.textStyle || null }, item.text) : null,
    lg || item.showLabel ? h('span', { class: 'aw-rb-label' }, item.label) : null,
    item.menu ? icon('chevronDown', 11) : null);
    btn.addEventListener('mousedown', (e) => e.preventDefault());
    btn.addEventListener('click', () => {
      if (item.menu) {
        const items = typeof item.menu === 'function' ? item.menu() : item.menu;
        if (items instanceof Node) menu(btn, [{ el: items }], { className: item.menuClass });
        else menu(btn, items, { className: item.menuClass });
      } else if (item.onClick) item.onClick(btn);
    });
    if (item.id) controls[item.id] = btn;
    return btn;
  }

  /* ================================================================ App frame
     Title bar + ribbon + work area + status bar, shared by every app. */

  const APPS = {
    awford: { id: 'awford', name: 'Awford', noun: 'document', blankName: 'Document', ext: 'awfd', tagline: 'Documents and letters' },
    awfxel: { id: 'awfxel', name: 'Awfxel', noun: 'workbook', blankName: 'Book', ext: 'awfx', tagline: 'Spreadsheets and formulas' },
    awferpoint: { id: 'awferpoint', name: 'AwferPoint', noun: 'presentation', blankName: 'Presentation', ext: 'awfp', tagline: 'Slides and slide shows' },
  };

  function frame(appId, opts) {
    const app = APPS[appId];
    const root = h('div', { class: 'aw-app', 'data-app': appId });

    const homeBtn = h('button', { type: 'button', class: 'aw-home-btn', title: 'Back to Awfice home', 'aria-label': 'Back to Awfice home' }, appMark(appId, 26));
    homeBtn.addEventListener('click', () => Awfice.goHome());

    const undoBtn = h('button', { type: 'button', class: 'aw-icon-btn', title: 'Undo (' + kbd('Ctrl+Z') + ')', 'aria-label': 'Undo' }, icon('undo'));
    const redoBtn = h('button', { type: 'button', class: 'aw-icon-btn', title: 'Redo (' + kbd('Ctrl+Y') + ')', 'aria-label': 'Redo' }, icon('redo'));
    for (const b of [undoBtn, redoBtn]) b.addEventListener('mousedown', (e) => e.preventDefault());
    undoBtn.addEventListener('click', () => opts.onUndo && opts.onUndo());
    redoBtn.addEventListener('click', () => opts.onRedo && opts.onRedo());

    const nameInput = h('input', { class: 'aw-docname', type: 'text', id: 'aw-docname-' + appId, 'aria-label': 'Document name', spellcheck: 'false' });
    let lastName = '';
    const commitName = () => {
      const v = nameInput.value.trim();
      if (!v) { nameInput.value = lastName; return; }
      if (v !== lastName) { lastName = v; opts.onRename && opts.onRename(v); }
    };
    nameInput.addEventListener('change', commitName);
    nameInput.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') { e.preventDefault(); nameInput.blur(); }
      if (e.key === 'Escape') { nameInput.value = lastName; nameInput.blur(); }
    });

    const saveState = h('span', { class: 'aw-savestate', 'aria-live': 'polite' }, 'Saved');

    const titlebar = h('header', { class: 'aw-titlebar' },
      homeBtn,
      h('span', { class: 'aw-appname' }, app.name),
      h('span', { class: 'aw-quick' }, undoBtn, redoBtn),
      h('span', { class: 'aw-docname-wrap' }, nameInput, saveState),
      h('span', { class: 'aw-titlebar-end' }, opts.titleExtras || null));

    const rb = ribbon(opts.tabs, { onFile: opts.onFile });
    const banner = h('div', { class: 'aw-banner', role: 'status', hidden: true });
    const work = h('main', { class: 'aw-work' });
    const status = h('footer', { class: 'aw-status' });
    root.append(titlebar, rb.el, banner, work, status);

    return {
      root, work, status, banner, ribbon: rb, undoBtn, redoBtn, nameInput,
      setReadOnly(on) {
        root.classList.toggle('aw-readonly', !!on);
        nameInput.readOnly = !!on;
      },
      setName(n) { lastName = n; nameInput.value = n; document.title = `${n} · ${app.name}`; },
      setSaveState(s) {
        saveState.textContent = { saving: 'Saving…', error: 'Not saved', offline: 'Offline, will retry', readonly: 'View only' }[s] || 'Saved';
        saveState.dataset.state = s;
      },
      setUndo(canUndo, canRedo) { undoBtn.disabled = !canUndo; redoBtn.disabled = !canRedo; },
    };
  }

  /* ================================================================ Doc session
     Tracks the open document for an app and autosaves it. Saves never
     overlap; each one says which version it builds on, so the server can
     refuse a save that would overwrite someone else's work. */

  class DocSession {
    constructor(type, opts) {
      this.type = type;
      this.meta = null;
      this.version = null;
      this.readOnly = false;
      this.dirty = false;
      this.stale = false;
      this.inflight = null;
      this.again = false;
      this.retry = null;
      this.getContent = opts.getContent;
      this.onState = opts.onState || (() => {});
      this.saver = debounce(() => this.saveNow(), opts.delay || 700);
    }
    async open(id) {
      const res = await store.open(id);
      if (!res) return null;
      this.meta = res.meta;
      this.version = res.meta.version;
      this.dirty = false;
      kv.set('awfice:last:' + this.type, id);
      return res.content;
    }
    async create(name, content) {
      await this.flush();
      this.meta = await store.create(this.type, name, content);
      this.version = this.meta.version;
      this.dirty = false;
      kv.set('awfice:last:' + this.type, this.meta.id);
      return content;
    }
    async lastId() {
      const id = kv.get('awfice:last:' + this.type);
      if (id && (await store.meta(id))) return id;
      const recent = (await store.list(this.type))[0];
      return recent ? recent.id : null;
    }
    changed() {
      if (!this.meta || this.readOnly) return;
      this.dirty = true;
      this.onState('saving');
      this.saver();
    }
    async saveNow() {
      if (!this.meta || this.readOnly) return;
      if (this.inflight) { this.again = true; return this.inflight; }
      clearTimeout(this.retry);
      const meta = this.meta;
      this.dirty = false;
      const content = this.getContent();
      const lock = Awfice.shared ? Awfice.shared.tokenFor(meta.id) : '';
      this.inflight = Promise.resolve(store.save(meta.id, content, { base: this.version, lock })).catch((e) => ({ ok: false, reason: 'error', message: e.message }));
      let res;
      try { res = await this.inflight; } finally { this.inflight = null; }
      if (this.meta !== meta) return;
      if (res.ok) {
        if (res.version != null) this.version = res.version;
        if (res.modified) meta.modified = res.modified;
        if (this.again || this.dirty) { this.again = false; this.onState('saving'); this.saver(); }
        else this.onState('saved');
        return;
      }
      this.again = false;
      this.dirty = true;
      if (res.reason === 'offline') {
        this.onState('offline');
        this.retry = setTimeout(() => this.saveNow(), 4000);
        return;
      }
      this.onState('error');
      if (Awfice.shared && store.shared) Awfice.shared.saveProblem(this, res, content);
    }
    /* Saves pending changes now; resolves when the save has finished. */
    flush() {
      if (this.saver.pending()) this.saver.flush();
      return this.inflight || Promise.resolve();
    }
    get unsaved() { return this.dirty || !!this.inflight || this.saver.pending(); }
    async rename(name) {
      if (!this.meta) return;
      await store.rename(this.meta.id, name);
      this.meta.name = name;
    }
  }

  /* Opens the right document when an app is shown. `app` is the app's
     { type, session, frame, blank(), load(content), reload(content),
     setReadOnly(on) }. In shared mode it also takes the editing lock. */
  async function activateDoc(app, docId) {
    const ticket = (app.ticket = (app.ticket || 0) + 1);
    const s = app.session;
    const target = docId || (s.stale && s.meta ? s.meta.id : null);
    let content = null;
    try {
      if (target && (!s.meta || s.meta.id !== target || s.stale)) {
        await s.flush();
        content = await s.open(target);
        if (!content) toast('That ' + APPS[app.type].noun + ' couldn’t be found.', { kind: 'error' });
      }
      if (ticket !== app.ticket) return false;
      if (!content && !s.meta) {
        const last = await s.lastId();
        content = last ? await s.open(last) : null;
        if (!content) content = await s.create(await store.uniqueName(app.type, APPS[app.type].blankName), app.blank());
      }
    } catch (e) {
      console.error(e);
      toast(e.friendly ? e.message : 'That ' + APPS[app.type].noun + ' couldn’t be opened.', { kind: 'error' });
      return false;
    }
    if (ticket !== app.ticket) return false;
    s.stale = false;
    if (content) app.load(content);
    else if (s.meta) app.frame.setName(s.meta.name);
    if (store.shared && Awfice.shared) await Awfice.shared.begin(app);
    return ticket === app.ticket;
  }

  /* Saves and lets go of the document when an app is hidden. */
  function deactivateDoc(app) {
    app.ticket = (app.ticket || 0) + 1;
    const s = app.session;
    const done = s.flush();
    if (store.shared && Awfice.shared) {
      done.then(() => Awfice.shared.end(app));
      s.stale = true;
    }
    return done;
  }

  /* ================================================================ Files */

  function safeFileName(name) {
    return (name || 'Untitled').replace(/[\\/:*?"<>|]+/g, '-').trim() || 'Untitled';
  }

  function download(filename, data, mime) {
    const blob = data instanceof Blob ? data : new Blob([data], { type: mime || 'application/octet-stream' });
    const url = URL.createObjectURL(blob);
    const a = h('a', { href: url, download: filename, style: { display: 'none' } });
    document.body.append(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 5000);
  }

  function pickFile(accept, opts) {
    const o = opts || {};
    return new Promise((resolve) => {
      const input = h('input', { type: 'file', accept: accept || '', style: { display: 'none' } });
      input.addEventListener('change', () => {
        const file = input.files && input.files[0];
        input.remove();
        if (!file) return resolve(null);
        if (o.raw) return resolve({ file, name: file.name });
        const reader = new FileReader();
        reader.onload = () => resolve({ file, name: file.name, data: reader.result });
        reader.onerror = () => { toast('That file could not be read.', { kind: 'error' }); resolve(null); };
        if (o.dataURL) reader.readAsDataURL(file);
        else reader.readAsText(file);
      });
      document.body.append(input);
      input.click();
    });
  }

  /* ================================================================ Opening files
     Every "open from your computer" path ends here: the file is read as
     text or bytes, handed to the app that understands it, saved, opened. */

  const IMPORT_TYPES = {
    awfd: 'awford', docx: 'awford', docm: 'awford', dotx: 'awford', dotm: 'awford', doc: 'awford',
    html: 'awford', htm: 'awford', txt: 'awford', md: 'awford',
    awfx: 'awfxel', xlsx: 'awfxel', xlsm: 'awfxel', xltx: 'awfxel', xltm: 'awfxel', xls: 'awfxel', csv: 'awfxel', tsv: 'awfxel',
    awfp: 'awferpoint',
  };
  const BINARY_TYPES = /^(docx|docm|dotx|dotm|doc|xlsx|xlsm|xltx|xltm|xls)$/;
  const IMPORT_ACCEPT = {
    awford: '.awfd,.docx,.docm,.dotx,.doc,.html,.htm,.txt,.md,.json',
    awfxel: '.awfx,.xlsx,.xlsm,.xltx,.xls,.csv,.tsv,.json',
    awferpoint: '.awfp,.json',
  };
  IMPORT_ACCEPT.all = [...new Set(Object.values(IMPORT_ACCEPT).join(',').split(','))].join(',');

  async function importFile(file) {
    const name = file.name || 'Untitled';
    const ext = (name.includes('.') ? name.split('.').pop() : '').toLowerCase();
    let data;
    try { data = BINARY_TYPES.test(ext) ? await file.arrayBuffer() : await file.text(); }
    catch (e) { toast('That file couldn’t be read.', { kind: 'error' }); return null; }
    let type = IMPORT_TYPES[ext];
    if (ext === 'json') {
      try { type = { awford: 'awford', awfxel: 'awfxel', awferpoint: 'awferpoint' }[JSON.parse(data).format] || null; } catch (e) { type = null; }
    }
    if (!type || !modules[type]) {
      toast(ext === 'pptx' || ext === 'ppt'
        ? 'AwferPoint can’t open PowerPoint files yet.'
        : 'Awfice can’t open ' + (ext ? '.' + ext : 'this kind of') + ' files yet.', { kind: 'error' });
      return null;
    }
    const size = data.byteLength || data.length || 0;
    if (size > 400000) toast('Opening ' + name + '…', { timeout: 1600 });
    let result;
    try {
      result = await modules[type].importData(name, data);
    } catch (e) {
      if (!(e && e.friendly)) console.error(e);
      toast(e && e.friendly ? e.message : 'That file couldn’t be opened. It may be damaged or in a format Awfice doesn’t understand.', { kind: 'error', timeout: 8000 });
      return null;
    }
    if (!result || !result.content) {
      toast('That file couldn’t be opened. It may be damaged or in a format Awfice doesn’t understand.', { kind: 'error' });
      return null;
    }
    let meta;
    try {
      meta = await store.create(type, result.name || name.replace(/\.[^.]+$/, ''), result.content);
    } catch (e) {
      toast(e.friendly ? e.message : 'That file couldn’t be saved.', { kind: 'error' });
      return null;
    }
    openDoc(type, meta.id);
    const notes = result.notes || [];
    toast(['Opened ' + name + ' in ' + APPS[type].name + '.'].concat(notes).join('\n'), { timeout: notes.length ? 9000 : 2800 });
    return meta;
  }

  /* In shared mode, pictures are uploaded to the server once and documents
     point at them; in personal mode they stay inside the document. */
  async function storeImage(src) {
    if (!store.shared || !Awfice.shared || !/^data:image\//.test(src)) return src;
    try { return await Awfice.shared.uploadImage(src); } catch (e) { return src; }
  }

  /* Puts server pictures back inside a document (or HTML) before it is
     downloaded, so the file works anywhere. */
  async function inlineAssets(value) {
    const isString = typeof value === 'string';
    let text = isString ? value : JSON.stringify(value);
    const urls = [...new Set(text.match(/\/assets\/[a-f0-9]{64}\.(?:png|jpg|gif|webp|bmp|svg)/g) || [])];
    for (const u of urls) {
      try {
        const blob = await (await fetch(u)).blob();
        const dataURL = await new Promise((resolve, reject) => {
          const r = new FileReader();
          r.onload = () => resolve(r.result);
          r.onerror = reject;
          r.readAsDataURL(blob);
        });
        text = text.split(u).join(dataURL);
      } catch (e) { /* leave the link */ }
    }
    return isString ? text : JSON.parse(text);
  }

  /* Sets the @page rule for this print job, then opens the print dialog. */
  function printWith(pageCss) {
    let st = document.getElementById('aw-print-page');
    if (!st) { st = h('style', { id: 'aw-print-page' }); document.head.append(st); }
    st.textContent = '@media print { ' + pageCss + ' }';
    window.print();
  }

  /* Shrinks large images so documents stay small enough for storage. */
  function shrinkImage(dataURL, maxSide) {
    const limit = maxSide || 1600;
    return new Promise((resolve) => {
      const img = new Image();
      img.onload = () => {
        const { naturalWidth: w, naturalHeight: hgt } = img;
        const scale = Math.min(1, limit / Math.max(w, hgt));
        if (scale === 1 && dataURL.length < 900000) return resolve({ src: dataURL, w, h: hgt });
        const c = document.createElement('canvas');
        c.width = Math.round(w * scale);
        c.height = Math.round(hgt * scale);
        c.getContext('2d').drawImage(img, 0, 0, c.width, c.height);
        const isPng = /^data:image\/(png|gif|svg)/.test(dataURL);
        resolve({ src: c.toDataURL(isPng ? 'image/png' : 'image/jpeg', 0.86), w: c.width, h: c.height });
      };
      img.onerror = () => resolve(null);
      img.src = dataURL;
    });
  }

  /* Removes scripts, event handlers and other active content from HTML
     that comes from files or the clipboard. */
  function sanitizeHTML(html) {
    const doc = new DOMParser().parseFromString(String(html), 'text/html');
    doc.querySelectorAll('script, style, iframe, object, embed, link, meta, base, form, input, button, textarea, select, noscript, template, svg foreignObject').forEach((n) => n.remove());
    doc.querySelectorAll('*').forEach((n) => {
      for (const attr of [...n.attributes]) {
        const name = attr.name.toLowerCase();
        const val = attr.value.trim().toLowerCase();
        if (name.startsWith('on') || name === 'contenteditable' || name === 'srcdoc') n.removeAttribute(attr.name);
        else if ((name === 'href' || name === 'src' || name === 'xlink:href' || name === 'action') && /^(javascript|vbscript|data:text\/html)/.test(val)) n.removeAttribute(attr.name);
        // Classes from other apps and Awfice's own UI states; Awford's own
        // content classes (page breaks, tables) are kept.
        else if (name === 'class' && /^(Mso|xl)|(^|\s)(aw-|pp-|wd-img)/.test(attr.value)) n.removeAttribute('class');
      }
    });
    return doc.body.innerHTML;
  }

  /* ================================================================ Formatting */

  function timeAgo(ts) {
    const s = Math.round((Date.now() - ts) / 1000);
    if (s < 45) return 'Just now';
    if (s < 3600) { const m = Math.round(s / 60); return m + (m === 1 ? ' minute ago' : ' minutes ago'); }
    if (s < 86400) { const hr = Math.round(s / 3600); return hr + (hr === 1 ? ' hour ago' : ' hours ago'); }
    const d = new Date(ts);
    const days = Math.round(s / 86400);
    if (days < 7) return days === 1 ? 'Yesterday' : d.toLocaleDateString(undefined, { weekday: 'long' });
    return d.toLocaleDateString(undefined, { month: 'short', day: 'numeric', year: d.getFullYear() === new Date().getFullYear() ? undefined : 'numeric' });
  }

  /* ================================================================ Shared File menu */

  function fileMenu(anchor, appId, opts) {
    const app = APPS[appId];
    const viewOnly = !!(opts.session && opts.session.readOnly);
    const items = [
      { label: 'New blank ' + app.noun, icon: 'file', shortcut: opts.newShortcut, action: opts.onNew },
      { label: 'Open…', icon: 'folder', shortcut: 'Ctrl+O', action: () => openDialog(appId, opts) },
      { label: 'Open from your computer…', icon: 'upload', action: opts.onImport },
      '-',
      viewOnly ? null : { label: 'Rename…', action: async () => {
        const name = await promptDialog('Name', opts.session.meta ? opts.session.meta.name : '', { title: 'Rename ' + app.noun, okLabel: 'Rename' });
        if (name) opts.onRename(name);
      } },
      { label: 'Make a copy', icon: 'copy', action: async () => {
        await opts.session.flush();
        const m = await store.duplicate(opts.session.meta.id);
        if (m) { Awfice.openDoc(appId, m.id); toast('Opened a copy: ' + m.name); }
      } },
      store.shared && opts.app ? { label: 'Version history…', icon: 'calendar', action: () => Awfice.shared.versionsDialog(opts.app) } : null,
      '-',
      { header: 'Download' },
      ...opts.exports.map((x) => ({ label: x.label, icon: 'download', action: x.action })),
      '-',
      opts.onPrint ? { label: 'Print or save as PDF', icon: 'print', shortcut: 'Ctrl+P', action: opts.onPrint } : null,
      viewOnly ? null : { label: (store.shared ? 'Move to Trash' : 'Delete ' + app.noun) + '…', icon: 'trash', danger: true, action: async () => {
        const meta = opts.session.meta;
        if (!meta) return;
        const ok = await confirmDialog(store.shared
          ? `“${meta.name}” will move to the Trash. Anyone can restore it from the home screen for 30 days.`
          : `“${meta.name}” will be deleted from this browser. This can’t be undone.`,
        { title: (store.shared ? 'Move to Trash' : 'Delete ' + app.noun) + '?', okLabel: store.shared ? 'Move to Trash' : 'Delete', danger: true });
        if (!ok) return;
        await opts.session.flush();
        const res = await store.remove(meta.id, { lock: Awfice.shared ? Awfice.shared.tokenFor(meta.id) : '' });
        if (res && res.ok === false) { toast(res.message, { kind: 'error' }); return; }
        opts.session.meta = null;
        toast((store.shared ? 'Moved “' + meta.name + '” to the Trash' : 'Deleted “' + meta.name + '”'));
        Awfice.goHome();
      } },
      { label: 'Close', icon: 'close', action: () => Awfice.goHome() },
    ];
    menu(anchor, items, { className: 'aw-file-menu' });
  }

  async function openDialog(appId, opts) {
    const app = APPS[appId];
    let docs = [];
    try { docs = await store.list(appId); } catch (e) { toast(e.message, { kind: 'error' }); return; }
    const list = h('div', { class: 'aw-open-list' });
    let close = null;
    if (!docs.length) list.append(h('p', { class: 'aw-muted' }, 'No saved ' + app.noun + 's yet.'));
    for (const d of docs) {
      const row = h('button', { type: 'button', class: 'aw-open-row' + (opts.session.meta && opts.session.meta.id === d.id ? ' aw-current' : '') },
        appMark(appId, 22),
        h('span', { class: 'aw-open-name' }, d.name),
        d.lock ? h('span', { class: 'aw-lock-chip' }, d.lock.name + ' is editing') : null,
        h('span', { class: 'aw-open-time' }, timeAgo(d.modified)));
      row.addEventListener('click', () => close && close({ open: d.id }));
      list.append(row);
    }
    dialog({
      title: 'Open ' + app.noun,
      body: list,
      className: 'aw-dialog-wide',
      onReady: (finish) => { close = finish; },
      buttons: [
        { label: 'Open from your computer…', value: 'import' },
        { label: 'Cancel', value: null },
      ],
    }).then((v) => {
      if (v === 'import') opts.onImport();
      else if (v && v.open) Awfice.openDoc(appId, v.open);
    });
  }

  /* ================================================================ Router */

  const modules = {};
  const views = {};
  let currentView = null;
  let pendingDoc = null;
  let shellRoot = null;

  function register(id, impl) { modules[id] = impl; }

  function show(viewId, docId) {
    closeMenu();
    if (currentView && currentView !== viewId) {
      const prev = modules[currentView];
      if (prev && prev.deactivate) prev.deactivate();
      if (views[currentView]) views[currentView].hidden = true;
    }
    if (!views[viewId]) {
      views[viewId] = h('div', { class: 'aw-view aw-view-' + viewId });
      shellRoot.append(views[viewId]);
      modules[viewId].mount(views[viewId]);
    }
    views[viewId].hidden = false;
    currentView = viewId;
    document.documentElement.dataset.view = viewId;
    if (modules[viewId].activate) modules[viewId].activate(docId);
    if (viewId === 'home') document.title = 'Awfice';
  }

  function route() {
    const id = decodeURIComponent(location.hash.slice(1));
    const viewId = modules[id] && id !== 'home' ? id : 'home';
    let docId = null;
    if (pendingDoc && pendingDoc.type === viewId) docId = pendingDoc.id;
    pendingDoc = null;
    show(viewId, docId);
  }

  function openDoc(type, id) {
    pendingDoc = { type, id };
    if (location.hash.slice(1) === type) route();
    else location.hash = type;
  }

  async function newDoc(type, templateId) {
    const mod = modules[type];
    const tpl = (mod.templates || []).find((t) => t.id === templateId);
    const content = tpl ? tpl.build() : mod.blank();
    try {
      const name = await store.uniqueName(type, tpl && tpl.id !== 'blank' ? tpl.docName || tpl.name : APPS[type].blankName);
      const meta = await store.create(type, name, content);
      openDoc(type, meta.id);
      return meta;
    } catch (e) {
      toast(e.friendly ? e.message : 'That file couldn’t be created.', { kind: 'error' });
      return null;
    }
  }

  function goHome() {
    if (location.hash === '#home' || location.hash === '') route();
    else location.hash = 'home';
  }

  /* Adds the sample files on the very first visit (once per browser in
     personal mode, once per server in shared mode). */
  async function seedSamples() {
    if (store.shared) {
      if (!(await Awfice.shared.claimSeed())) return;
    } else {
      if (kv.get('awfice:seeded')) return;
      kv.set('awfice:seeded', '1');
      if (readIndex().length) return;
    }
    for (const type of Object.keys(APPS)) {
      const mod = modules[type];
      const sample = mod && (mod.templates || []).find((t) => t.sample);
      if (sample) await store.create(type, sample.sampleName || sample.name, sample.build(), { sample: true });
    }
  }

  async function start(root) {
    shellRoot = root;
    if (Awfice.shared) await Awfice.shared.connect();
    try { await seedSamples(); } catch (e) { console.error(e); }
    window.addEventListener('hashchange', route);
    const flushAll = () => { for (const m of Object.values(modules)) if (m.flush) m.flush(); };
    const unsaved = () => Object.values(modules).some((m) => m.unsaved && m.unsaved());
    window.addEventListener('pagehide', () => { flushAll(); if (Awfice.shared && store.shared) Awfice.shared.releaseAll(); });
    window.addEventListener('beforeunload', (e) => {
      flushAll();
      // Shared-mode saves travel over the network; warn before closing mid-save.
      if (store.shared && unsaved()) { e.preventDefault(); e.returnValue = ''; }
    });
    document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'hidden') flushAll(); });
    route();
  }

  /* ================================================================ Exports */

  Object.assign(Awfice, {
    h, setStyles, escapeHTML, debounce, isMac, modKey, kbd, icon, appMark, awficeMark,
    store, History, DocSession, activateDoc, deactivateDoc,
    ui: { toast, dialog, confirm: confirmDialog, prompt: promptDialog, menu, closeMenu, colorMenu, ribbon, frame, fileMenu, timeAgo, modalOpen: () => modalCount > 0, menuOpen: () => !!openMenuState },
    files: { download, pickFile, shrinkImage, safeFileName, printWith, storeImage, inlineAssets },
    sanitizeHTML,
    APPS, register, registered: (id) => modules[id], openDoc, newDoc, goHome, start,
    importFile, IMPORT_ACCEPT,
  });
  // A live getter (Object.assign would copy only today's value).
  Object.defineProperty(Awfice, 'currentView', { get: () => currentView, enumerable: true });
})();
