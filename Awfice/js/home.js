/* Awfice home: start a new file from a template, or reopen a recent one.
   In shared mode it also shows who is editing what, keeps itself up to
   date, and has a Trash. */
(function () {
  'use strict';
  const { h, icon, appMark, awficeMark, store, ui, APPS } = Awfice;

  let root = null;
  let listEl = null;
  let sharedBar = null;
  let footEl = null;
  let chipsEl = null;
  let filter = 'all';
  let query = '';
  let renderTicket = 0;
  let renderTimer = null;

  async function importAny() {
    const res = await Awfice.files.pickFile(Awfice.IMPORT_ACCEPT.all, { raw: true });
    if (res) Awfice.importFile(res.file);
  }

  function mount(el) {
    root = el;
    const search = h('input', { class: 'aw-input hm-search', type: 'search', placeholder: 'Search files', 'aria-label': 'Search files', id: 'hm-search' });
    search.addEventListener('input', () => { query = search.value.trim().toLowerCase(); renderList(); });

    chipsEl = h('div', { class: 'hm-chips', role: 'group', 'aria-label': 'Filter files' });
    const chipDefs = [['all', 'All']].concat(Object.values(APPS).map((a) => [a.id, a.name]));
    if (store.shared) chipDefs.push(['trash', 'Trash']);
    for (const [id, label] of chipDefs) {
      const c = h('button', { type: 'button', class: 'hm-chip' + (id === 'trash' ? ' hm-chip-trash' : ''), 'aria-pressed': String(id === filter) }, id === 'trash' ? icon('trash', 14) : null, label);
      c.addEventListener('click', () => {
        filter = id;
        chipsEl.querySelectorAll('.hm-chip').forEach((x) => x.setAttribute('aria-pressed', String(x === c)));
        renderList();
      });
      chipsEl.append(c);
    }

    const apps = h('div', { class: 'hm-apps' });
    for (const app of Object.values(APPS)) apps.append(appCard(app));

    listEl = h('div', { class: 'hm-list', role: 'table', 'aria-label': 'Recent files' });
    sharedBar = h('div', { class: 'hm-shared', hidden: !store.shared });
    footEl = h('p', { class: 'hm-foot' });

    const importBtn = h('button', { type: 'button', class: 'aw-btn' }, icon('upload', 16), 'Open from your computer');
    importBtn.addEventListener('click', importAny);

    root.append(h('div', { class: 'hm' }, h('div', { class: 'hm-inner' },
      h('header', { class: 'hm-top' },
        h('div', { class: 'hm-brand' }, awficeMark(40), h('div', null, h('h1', null, 'Awfice'), h('p', null, 'Write in Awford, crunch numbers in Awfxel, present with AwferPoint.'))),
        h('div', { class: 'hm-top-actions' }, importBtn)),
      sharedBar,
      h('section', { 'aria-labelledby': 'hm-new-title' }, h('h2', { id: 'hm-new-title', style: { marginBottom: '12px' } }, 'Start something new'), apps),
      h('section', { class: 'hm-recent', 'aria-labelledby': 'hm-recent-title' },
        h('div', { class: 'hm-recent-head' }, h('h2', { id: 'hm-recent-title' }, store.shared ? 'Files' : 'Recent files'), chipsEl, search),
        listEl),
      footEl)));
    footEl.textContent = store.shared
      ? 'Opens Word (.docx) and Excel (.xlsx) files as well as Awfice’s own. Files are kept on the Awfice server, and everyone on this network can open them. One person edits a file at a time; others see it update as they save.'
      : 'Opens Word (.docx) and Excel (.xlsx) files as well as Awfice’s own. Files are saved automatically in this browser; download a copy from an app’s File menu to keep it somewhere else or share it.';

    // Drag a file anywhere on the home screen to open it.
    root.addEventListener('dragover', (e) => { if (e.dataTransfer && [...e.dataTransfer.types].includes('Files')) e.preventDefault(); });
    root.addEventListener('drop', (e) => {
      const f = e.dataTransfer && e.dataTransfer.files[0];
      if (!f) return;
      e.preventDefault();
      Awfice.importFile(f);
    });

    if (store.shared) {
      Awfice.shared.onChange(() => {
        renderSharedBar();
        if (Awfice.currentView === 'home') renderSoon();
      });
    }
  }

  function renderSharedBar() {
    if (!store.shared || !sharedBar) return;
    sharedBar.textContent = '';
    const change = h('button', { type: 'button', class: 'hm-link' }, 'Change');
    change.addEventListener('click', () => Awfice.shared.askName(true));
    sharedBar.append(
      h('span', { class: 'hm-shared-dot', 'aria-hidden': 'true' }),
      h('span', null, 'Shared on ', h('strong', null, Awfice.shared.host || 'this network')),
      h('span', { class: 'hm-shared-sep', 'aria-hidden': 'true' }, '·'),
      h('span', null, 'You appear as ', h('strong', null, Awfice.shared.name || 'a guest')),
      change);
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

  function renderSoon() {
    clearTimeout(renderTimer);
    renderTimer = setTimeout(renderList, 150);
  }

  async function renderList() {
    const ticket = ++renderTicket;
    let docs;
    try {
      docs = filter === 'trash' ? await Awfice.shared.trash() : await store.list(filter === 'all' ? null : filter);
    } catch (e) {
      if (ticket !== renderTicket) return;
      listEl.textContent = '';
      listEl.append(h('div', { class: 'hm-empty' }, e.friendly ? e.message : 'Files couldn’t be listed.'));
      return;
    }
    if (ticket !== renderTicket) return;
    if (query) docs = docs.filter((d) => d.name.toLowerCase().includes(query));
    listEl.textContent = '';
    if (!docs.length) {
      const empty = query ? 'No files match “' + query + '”.'
        : filter === 'trash' ? 'The Trash is empty. Deleted files stay here for 30 days.'
          : filter === 'all' ? 'No files yet. Pick a template above to start one.' : 'No ' + APPS[filter].noun + 's yet.';
      listEl.append(h('div', { class: 'hm-empty' }, empty));
      return;
    }
    const trash = filter === 'trash';
    listEl.append(h('div', { class: 'hm-row hm-row-head', role: 'row' }, h('span', null), h('span', null, 'Name'), h('span', null, 'App'), h('span', null, trash ? 'Deleted' : 'Last edited'), h('span', null)));
    for (const d of docs) {
      const more = h('button', { type: 'button', class: 'aw-icon-btn', title: 'More actions', 'aria-label': 'More actions for ' + d.name }, icon('more'));
      more.addEventListener('click', (e) => { e.stopPropagation(); (trash ? trashMenu : rowMenu)(more, d); });
      const editing = d.lock ? h('span', { class: 'aw-lock-chip', title: d.lock.name + ' is editing this file' }, icon('notes', 13), d.lock.name + ' is editing') : null;
      const row = h('div', { class: 'hm-row' + (trash ? ' hm-row-trash' : ''), role: 'row', tabindex: '0' },
        appMark(d.type, 26),
        h('span', { class: 'hm-name' }, h('span', { class: 'hm-name-text' }, d.name), d.sample ? h('span', { class: 'hm-tag' }, 'Sample') : null, editing),
        h('span', { class: 'hm-cell-muted' }, APPS[d.type] ? APPS[d.type].name : d.type),
        h('span', { class: 'hm-cell-muted' }, ui.timeAgo(trash ? d.deleted : d.modified) + (store.shared && d.author && !trash && !d.sample ? ' · ' + d.author : '')),
        more);
      if (trash) {
        row.addEventListener('click', () => trashMenu(more, d));
      } else {
        row.addEventListener('click', () => Awfice.openDoc(d.type, d.id));
        row.addEventListener('keydown', (e) => { if (e.key === 'Enter' && e.target === row) Awfice.openDoc(d.type, d.id); });
        row.addEventListener('contextmenu', (e) => { e.preventDefault(); rowMenu(null, d, { x: e.clientX, y: e.clientY }); });
      }
      listEl.append(row);
    }
  }

  function rowMenu(anchor, d, at) {
    ui.menu(anchor, [
      { label: 'Open', icon: 'folder', action: () => Awfice.openDoc(d.type, d.id) },
      { label: 'Rename…', action: async () => {
        const name = await ui.prompt('Name', d.name, { title: 'Rename', okLabel: 'Rename' });
        if (name) { await store.rename(d.id, name); renderList(); }
      } },
      { label: 'Make a copy', icon: 'copy', action: async () => { await store.duplicate(d.id); renderList(); } },
      { label: 'Download', icon: 'download', action: async () => {
        const content = await store.load(d.id);
        if (content) await Awfice.registered(d.type).downloadNative(d.name, content);
      } },
      '-',
      { label: store.shared ? 'Move to Trash…' : 'Delete…', icon: 'trash', danger: true, action: async () => {
        const ok = await ui.confirm(store.shared
          ? `“${d.name}” will move to the Trash. Anyone can restore it for 30 days.`
          : `“${d.name}” will be deleted from this browser. This can’t be undone.`,
        { title: store.shared ? 'Move to Trash?' : 'Delete file?', okLabel: store.shared ? 'Move to Trash' : 'Delete', danger: true });
        if (!ok) return;
        const res = await store.remove(d.id);
        if (res && res.ok === false) { ui.toast(res.message, { kind: 'error' }); return; }
        renderList();
        ui.toast((store.shared ? 'Moved “' : 'Deleted “') + d.name + (store.shared ? '” to the Trash' : '”'));
      } },
    ], at ? { at } : undefined);
  }

  function trashMenu(anchor, d) {
    ui.menu(anchor, [
      { label: 'Restore', icon: 'undo', action: async () => {
        const restored = await Awfice.shared.restore(d.id);
        if (restored) { ui.toast('Restored “' + d.name + '”'); renderList(); }
      } },
      '-',
      { label: 'Delete forever…', icon: 'trash', danger: true, action: async () => {
        const ok = await ui.confirm(`“${d.name}” and its version history will be deleted for everyone. This can’t be undone.`, { title: 'Delete forever?', okLabel: 'Delete forever', danger: true });
        if (ok && (await Awfice.shared.purge(d.id))) { ui.toast('Deleted “' + d.name + '” forever'); renderList(); }
      } },
    ]);
  }

  Awfice.register('home', {
    mount,
    async activate() {
      renderSharedBar();
      renderList();
      if (store.shared && !Awfice.shared.name) {
        await Awfice.shared.askName(false);
        renderSharedBar();
      }
    },
  });
})();
