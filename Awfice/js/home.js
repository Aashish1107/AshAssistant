/* Awfice home: start a new file from a template, or reopen a recent one. */
(function () {
  'use strict';
  const { h, icon, appMark, awficeMark, store, ui, APPS } = Awfice;

  let root = null;
  let listEl = null;
  let filter = 'all';
  let query = '';

  const IMPORT_TYPES = {
    awfd: 'awford', html: 'awford', htm: 'awford', txt: 'awford', md: 'awford',
    awfx: 'awfxel', csv: 'awfxel', tsv: 'awfxel',
    awfp: 'awferpoint',
  };

  async function importAny() {
    const res = await Awfice.files.pickFile('.awfd,.awfx,.awfp,.html,.htm,.txt,.md,.csv,.tsv,.json');
    if (!res) return;
    importFileData(res.name, res.data);
  }

  /* Routes a picked file to the app that understands it. */
  function importFileData(name, text) {
    let ext = (name.split('.').pop() || '').toLowerCase();
    let type = IMPORT_TYPES[ext];
    if (ext === 'json') {
      try {
        const fmt = JSON.parse(text).format;
        type = { awford: 'awford', awfxel: 'awfxel', awferpoint: 'awferpoint' }[fmt];
      } catch (e) { type = null; }
    }
    if (!type) { ui.toast('Awfice can’t open .' + ext + ' files yet.', { kind: 'error' }); return; }
    const mod = Awfice.registered(type);
    const result = mod.importData(name, text);
    if (!result) { ui.toast('That file couldn’t be opened. It may be damaged or in another format.', { kind: 'error' }); return; }
    const meta = store.create(type, result.name, result.content);
    Awfice.openDoc(type, meta.id);
    ui.toast('Opened ' + name + ' in ' + APPS[type].name);
  }
  Awfice.importFileData = importFileData;

  function mount(el) {
    root = el;
    const search = h('input', { class: 'aw-input hm-search', type: 'search', placeholder: 'Search files', 'aria-label': 'Search files', id: 'hm-search' });
    search.addEventListener('input', () => { query = search.value.trim().toLowerCase(); renderList(); });

    const chips = h('div', { class: 'hm-chips', role: 'group', 'aria-label': 'Filter by app' });
    const chipDefs = [['all', 'All']].concat(Object.values(APPS).map((a) => [a.id, a.name]));
    for (const [id, label] of chipDefs) {
      const c = h('button', { type: 'button', class: 'hm-chip', 'aria-pressed': String(id === filter) }, label);
      c.addEventListener('click', () => {
        filter = id;
        chips.querySelectorAll('.hm-chip').forEach((x) => x.setAttribute('aria-pressed', String(x === c)));
        renderList();
      });
      chips.append(c);
    }

    const apps = h('div', { class: 'hm-apps' });
    for (const app of Object.values(APPS)) apps.append(appCard(app));

    listEl = h('div', { class: 'hm-list', role: 'table', 'aria-label': 'Recent files' });

    const importBtn = h('button', { type: 'button', class: 'aw-btn' }, icon('upload', 16), 'Open from your computer');
    importBtn.addEventListener('click', importAny);

    root.append(h('div', { class: 'hm' }, h('div', { class: 'hm-inner' },
      h('header', { class: 'hm-top' },
        h('div', { class: 'hm-brand' }, awficeMark(40), h('div', null, h('h1', null, 'Awfice'), h('p', null, 'Write in Awford, crunch numbers in Awfxel, present with AwferPoint.'))),
        h('div', { class: 'hm-top-actions' }, importBtn)),
      h('section', { 'aria-labelledby': 'hm-new-title' }, h('h2', { id: 'hm-new-title', style: { marginBottom: '12px' } }, 'Start something new'), apps),
      h('section', { class: 'hm-recent', 'aria-labelledby': 'hm-recent-title' },
        h('div', { class: 'hm-recent-head' }, h('h2', { id: 'hm-recent-title' }, 'Recent files'), chips, search),
        listEl),
      h('p', { class: 'hm-foot' }, 'Files are saved automatically in this browser. Download a copy from an app’s File menu to keep it somewhere else or share it.'))));

    // Drag a file anywhere on the home screen to open it.
    root.addEventListener('dragover', (e) => { if (e.dataTransfer && [...e.dataTransfer.types].includes('Files')) e.preventDefault(); });
    root.addEventListener('drop', (e) => {
      const f = e.dataTransfer && e.dataTransfer.files[0];
      if (!f) return;
      e.preventDefault();
      const r = new FileReader();
      r.onload = () => importFileData(f.name, r.result);
      r.readAsText(f);
    });
  }

  function appCard(app) {
    const mod = Awfice.registered(app.id);
    const tpls = h('div', { class: 'hm-tpls' });
    for (const t of (mod.templates || []).slice(0, 3)) {
      const b = h('button', { type: 'button', class: 'hm-tpl', title: t.description || t.name },
        h('span', { class: 'hm-thumb', html: t.thumb || '' }),
        h('span', { class: 'hm-tpl-name' }, t.name));
      b.addEventListener('click', () => Awfice.newDoc(app.id, t.id));
      tpls.append(b);
    }
    const open = h('button', { type: 'button', class: 'hm-link hm-app-open' }, 'Open ' + app.name);
    open.addEventListener('click', () => { location.hash = app.id; });
    return h('article', { class: 'hm-app', style: { '--app-color': `var(--mark-${app.id})` } },
      h('div', { class: 'hm-app-head' }, appMark(app.id, 34), h('div', null, h('h3', null, app.name), h('p', null, app.tagline)), open),
      tpls);
  }

  function renderList() {
    listEl.textContent = '';
    let docs = store.list(filter === 'all' ? null : filter);
    if (query) docs = docs.filter((d) => d.name.toLowerCase().includes(query));
    if (!docs.length) {
      listEl.append(h('div', { class: 'hm-empty' }, query ? 'No files match “' + query + '”.' : filter === 'all' ? 'No files yet. Pick a template above to start one.' : 'No ' + APPS[filter].noun + 's yet.'));
      return;
    }
    listEl.append(h('div', { class: 'hm-row hm-row-head', role: 'row' }, h('span', null), h('span', null, 'Name'), h('span', null, 'App'), h('span', null, 'Last edited'), h('span', null)));
    for (const d of docs) {
      const more = h('button', { type: 'button', class: 'aw-icon-btn', title: 'More actions', 'aria-label': 'More actions for ' + d.name }, icon('more'));
      more.addEventListener('click', (e) => { e.stopPropagation(); rowMenu(more, d); });
      const row = h('div', { class: 'hm-row', role: 'row', tabindex: '0' },
        appMark(d.type, 26),
        h('span', { class: 'hm-name' }, h('span', { class: 'hm-name-text' }, d.name), d.sample ? h('span', { class: 'hm-tag' }, 'Sample') : null),
        h('span', { class: 'hm-cell-muted' }, APPS[d.type] ? APPS[d.type].name : d.type),
        h('span', { class: 'hm-cell-muted' }, ui.timeAgo(d.modified)),
        more);
      row.addEventListener('click', () => Awfice.openDoc(d.type, d.id));
      row.addEventListener('keydown', (e) => { if (e.key === 'Enter' && e.target === row) Awfice.openDoc(d.type, d.id); });
      row.addEventListener('contextmenu', (e) => { e.preventDefault(); rowMenu(null, d, { x: e.clientX, y: e.clientY }); });
      listEl.append(row);
    }
  }

  function rowMenu(anchor, d) {
    const at = arguments[2];
    ui.menu(anchor, [
      { label: 'Open', icon: 'folder', action: () => Awfice.openDoc(d.type, d.id) },
      { label: 'Rename…', action: async () => {
        const name = await ui.prompt('Name', d.name, { title: 'Rename', okLabel: 'Rename' });
        if (name) { store.rename(d.id, name); renderList(); }
      } },
      { label: 'Make a copy', icon: 'copy', action: () => { store.duplicate(d.id); renderList(); } },
      { label: 'Download', icon: 'download', action: () => {
        const content = store.load(d.id);
        if (!content) return;
        Awfice.registered(d.type).downloadNative(d.name, content);
      } },
      '-',
      { label: 'Delete…', icon: 'trash', danger: true, action: async () => {
        const ok = await ui.confirm(`“${d.name}” will be deleted from this browser. This can’t be undone.`, { title: 'Delete file?', okLabel: 'Delete', danger: true });
        if (ok) { store.remove(d.id); renderList(); ui.toast('Deleted “' + d.name + '”'); }
      } },
    ], at ? { at } : undefined);
  }

  Awfice.register('home', {
    mount,
    activate() { renderList(); },
  });
})();
