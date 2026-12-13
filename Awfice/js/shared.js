/* Awfice shared mode. When the app is served by an Awfice server on the
   network, files live on the server. One person edits a file at a time;
   everyone else sees a read-only copy that updates as the editor saves.
   Opened from disk (or any other host), Awfice keeps working in personal
   mode and none of this runs. */
(function () {
  'use strict';
  const { h, icon, ui, store, APPS } = Awfice;

  const state = {
    enabled: false,
    info: null,
    client: '',
    name: '',
    online: true,
    feed: { epoch: '', seq: 0, running: false },
  };
  const listeners = new Set();
  const held = new Map(); // docId → { token, app }
  const sessions = new Map(); // app type → { doc, mode, info, app }
  const enc = encodeURIComponent;
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

  /* ================================================================ Identity
     There's no sign-in: each browser picks a display name so others can see
     who is editing. It's a courtesy label, not a security check. */

  function randomId() {
    return Array.from(crypto.getRandomValues(new Uint8Array(12)), (b) => b.toString(16).padStart(2, '0')).join('');
  }
  function tabClientId() {
    try {
      let id = sessionStorage.getItem('awfice:client');
      if (!id) { id = randomId(); sessionStorage.setItem('awfice:client', id); }
      return id;
    } catch (e) { return randomId(); }
  }

  async function askName(force) {
    if (state.name && !force) return state.name;
    const name = await ui.prompt('Your name', state.name || '', {
      title: force ? 'Change your name' : 'What should others call you?',
      okLabel: 'Save',
      allowEmpty: !force,
    });
    if (name) {
      state.name = name.slice(0, 60);
      store.kv.set('awfice:name', state.name);
      emit({ docs: [], reset: false, self: true });
    } else if (!state.name) {
      state.name = 'Guest ' + state.client.slice(0, 4).toUpperCase();
      store.kv.set('awfice:name', state.name);
    }
    return state.name;
  }

  /* ================================================================ HTTP */

  function friendlyError(message) {
    const e = new Error(message);
    e.friendly = true;
    return e;
  }

  async function request(method, path, opts) {
    const o = opts || {};
    const headers = Object.assign({
      'X-Awfice': '1',
      'X-Awfice-Client': state.client,
      'X-Awfice-Name': enc(state.name || 'Someone'),
    }, o.headers || {});
    try {
      return await fetch('api/' + path, { method, headers, body: o.body, cache: 'no-store' });
    } catch (e) {
      setOnline(false);
      throw friendlyError('Can’t reach the Awfice server. Check that it’s still running.');
    }
  }

  async function call(method, path, body, headers) {
    const opts = { headers: Object.assign({}, headers || {}) };
    if (body !== undefined) {
      opts.body = JSON.stringify(body);
      opts.headers['Content-Type'] = 'application/json';
    }
    const res = await request(method, path, opts);
    setOnline(true);
    let data = null;
    if (res.status !== 204 && res.status !== 304) {
      try { data = await res.json(); } catch (e) { data = null; }
    }
    return { status: res.status, ok: res.ok, data, res };
  }

  function setOnline(on) {
    if (on === state.online) return;
    state.online = on;
    if (on) {
      for (const st of sessions.values()) {
        if (st.mode === 'edit' && st.app.session.dirty) st.app.session.saveNow();
      }
    }
    if (state.enabled) ui.toast(on ? 'Reconnected to the Awfice server.' : 'Lost the connection to the Awfice server. Retrying…', { kind: on ? null : 'warn', timeout: on ? 2500 : 6000 });
  }

  /* ================================================================ Server storage
     Same interface as the browser storage in core.js. */

  const server = {
    shared: true,
    async list(type) {
      const r = await call('GET', 'docs');
      if (!r.ok) throw friendlyError('The server couldn’t list files.');
      return type ? r.data.docs.filter((d) => d.type === type) : r.data.docs;
    },
    async trash() {
      const r = await call('GET', 'docs?trash=1');
      return r.ok ? r.data.docs : [];
    },
    async meta(id) {
      const r = await call('GET', 'docs/' + enc(id));
      return r.ok ? r.data : null;
    },
    async open(id) {
      const [m, c] = await Promise.all([call('GET', 'docs/' + enc(id)), request('GET', 'docs/' + enc(id) + '/content')]);
      if (!m.ok || !c.ok) return null;
      const meta = m.data;
      meta.version = +c.headers.get('X-Awfice-Version') || meta.version;
      return { meta, content: await c.json() };
    },
    async load(id) {
      const c = await request('GET', 'docs/' + enc(id) + '/content');
      return c.ok ? c.json() : null;
    },
    async create(type, name, content, extra) {
      const r = await call('POST', 'docs', { type, name, content, sample: !!(extra && extra.sample) });
      if (!r.ok) throw friendlyError((r.data && r.data.message) || 'The server couldn’t save that file.');
      return r.data;
    },
    async save(id, content, opts) {
      let res;
      try {
        res = await request('PUT', 'docs/' + enc(id) + '/content', {
          body: JSON.stringify(content),
          headers: { 'Content-Type': 'application/json', 'X-Awfice-Base': String(opts.base || 0), 'X-Awfice-Lock': opts.lock || '' },
        });
      } catch (e) {
        return { ok: false, reason: 'offline' };
      }
      setOnline(true);
      let data = null;
      try { data = await res.json(); } catch (e) { data = null; }
      if (res.ok) return { ok: true, version: data.version, modified: data.modified };
      if (res.status === 423) return { ok: false, reason: 'locked', lock: data && data.lock };
      if (res.status === 409) return { ok: false, reason: 'conflict' };
      if (res.status === 404 || res.status === 410) return { ok: false, reason: 'gone' };
      return { ok: false, reason: 'error', message: data && data.message };
    },
    async rename(id, name) {
      const r = await call('PATCH', 'docs/' + enc(id), { name });
      return r.ok ? r.data : null;
    },
    async remove(id, opts) {
      const r = await call('DELETE', 'docs/' + enc(id), undefined, { 'X-Awfice-Lock': (opts && opts.lock) || '' });
      if (r.status === 423) return { ok: false, message: ((r.data && r.data.lock && r.data.lock.name) || 'Someone') + ' is editing this file, so it can’t be deleted right now.' };
      return { ok: r.ok || r.status === 404 };
    },
    async restore(id) {
      const r = await call('POST', 'docs/' + enc(id) + '/restore');
      return r.ok ? r.data : null;
    },
    async purge(id) {
      const r = await call('DELETE', 'docs/' + enc(id) + '?purge=1');
      return r.ok;
    },
    async duplicate(id, name) {
      const r = await call('POST', 'docs/' + enc(id) + '/copy', { name });
      return r.ok ? r.data : null;
    },
  };

  /* ================================================================ Change feed
     One long poll per tab. It brings news of other people's saves and lock
     changes, and it renews this tab's editing locks. */

  function onChange(fn) { listeners.add(fn); return () => listeners.delete(fn); }
  function emit(ev) { for (const fn of listeners) { try { fn(ev); } catch (e) { console.error(e); } } }

  async function feedLoop() {
    const f = state.feed;
    if (f.running) return;
    f.running = true;
    let first = true;
    let delay = 0;
    while (state.enabled) {
      try {
        const locks = [...held.entries()].map(([doc, l]) => doc + '=' + l.token).join(';');
        const r = await call('GET', `changes?since=${f.seq}&epoch=${enc(f.epoch)}&wait=${first ? 0 : 25}`, undefined, locks ? { 'X-Awfice-Locks': locks } : {});
        if (!r.ok) throw new Error('feed ' + r.status);
        const d = r.data;
        const reset = !first && (d.reset || d.epoch !== f.epoch);
        f.epoch = d.epoch;
        f.seq = d.seq;
        for (const doc of d.lost || []) await lostLock(doc);
        if (!first && (reset || d.docs.length)) emit({ docs: d.docs, reset });
        first = false;
        delay = 0;
      } catch (e) {
        delay = Math.min(10000, delay ? delay * 2 : 1500);
        await sleep(delay);
      }
    }
    f.running = false;
  }

  /* ================================================================ One editor at a time */

  const nounOf = (app) => APPS[app.type].noun;

  async function begin(app) {
    if (!state.enabled || !app.session.meta) return;
    const doc = app.session.meta.id;
    const prev = sessions.get(app.type);
    if (prev && prev.doc !== doc) await end(app);
    const st = { doc, mode: null, info: {}, app };
    sessions.set(app.type, st);
    await acquire(st, { takeover: false, fresh: false });
  }

  async function acquire(st, opts) {
    let r;
    try {
      r = await call('POST', `docs/${enc(st.doc)}/lock${opts.takeover ? '?takeover=1' : ''}`);
    } catch (e) {
      setMode(st, 'view', { offline: true });
      return false;
    }
    if (sessions.get(st.app.type) !== st) return false; // the person moved on
    if (r.ok) {
      held.set(st.doc, { token: r.data.token, app: st.app });
      if (opts.fresh) await refresh(st);
      setMode(st, 'edit');
      return true;
    }
    if (r.status === 423) {
      setMode(st, 'view', { holder: r.data.lock });
      return false;
    }
    if (r.status === 404 || r.status === 410) {
      setMode(st, 'view', { gone: true });
      return false;
    }
    setMode(st, 'view', { error: true });
    return false;
  }

  function setMode(st, mode, info) {
    st.mode = mode;
    st.info = info || {};
    const ro = mode !== 'edit';
    const s = st.app.session;
    s.readOnly = ro;
    st.app.frame.setReadOnly(ro);
    st.app.setReadOnly(ro);
    if (!ro && s.unsaved) {
      // Back in charge with changes still waiting (after a restart or a
      // dropped connection): save them now rather than on the next retry.
      st.app.frame.setSaveState('saving');
      s.saveNow();
    } else st.app.frame.setSaveState(ro ? 'readonly' : 'saved');
    renderBanner(st);
  }

  async function end(app) {
    const st = sessions.get(app.type);
    if (!st) return;
    sessions.delete(app.type);
    const l = held.get(st.doc);
    app.session.readOnly = false;
    app.frame.setReadOnly(false);
    app.setReadOnly(false);
    app.frame.banner.hidden = true;
    if (l && l.app === app) {
      held.delete(st.doc);
      try { await call('POST', `docs/${enc(st.doc)}/lock/release`, { token: l.token }); } catch (e) { /* the lock lapses by itself */ }
    }
  }

  function releaseAll() {
    for (const [doc, l] of held) {
      try {
        navigator.sendBeacon(`api/docs/${enc(doc)}/lock/release`, new Blob([JSON.stringify({ token: l.token })], { type: 'application/json' }));
      } catch (e) { /* the lock lapses by itself */ }
    }
    held.clear();
  }

  const tokenFor = (doc) => (held.get(doc) ? held.get(doc).token : '');

  /* Reloads the open file from the server (for people viewing it). */
  async function refresh(st) {
    let res;
    try { res = await store.open(st.doc); } catch (e) { return; }
    if (!res || sessions.get(st.app.type) !== st) return;
    const s = st.app.session;
    s.meta = res.meta;
    s.version = res.meta.version;
    s.dirty = false;
    st.app.reload(res.content);
    st.app.frame.setName(res.meta.name);
  }

  /* Keeps edits that couldn't be saved to the file (someone else took over
     or it was deleted) by saving them as a new file. */
  async function keepAsCopy(app, content, why) {
    const meta = app.session.meta;
    const name = `${meta.name} (${state.name || 'my'} changes)`;
    try {
      const copy = await store.create(app.type, name, content);
      ui.toast(`${why} Your latest changes were kept in “${copy.name}”.`, { kind: 'warn', timeout: 9000 });
      return copy;
    } catch (e) {
      ui.toast(`${why} Your latest changes couldn’t be kept: ${e.message}`, { kind: 'error', timeout: 9000 });
      return null;
    }
  }

  async function lostLock(doc) {
    const l = held.get(doc);
    if (!l) return;
    held.delete(doc);
    const st = sessions.get(l.app.type);
    if (!st || st.doc !== doc) return;
    const s = st.app.session;
    // Try to take it back (for example after the server restarted).
    if (await acquire(st, { takeover: false, fresh: false })) return;
    if (s.unsaved) await keepAsCopy(st.app, s.getContent(), `${(st.info.holder && st.info.holder.name) || 'Someone'} took over editing.`);
    await refresh(st);
  }

  /* Called by DocSession when a save is refused. */
  async function saveProblem(session, res, content) {
    const st = [...sessions.values()].find((x) => x.app.session === session);
    if (!st) { if (res.message) ui.toast(res.message, { kind: 'error' }); return; }
    if (res.reason === 'error') { ui.toast(res.message || 'The server couldn’t save your changes.', { kind: 'error' }); return; }
    held.delete(st.doc);
    session.dirty = false;
    if (res.reason === 'gone') {
      await keepAsCopy(st.app, content, 'Someone moved this file to the Trash.');
      setMode(st, 'view', { gone: true });
      return;
    }
    const who = (res.lock && res.lock.name) || 'Someone else';
    await keepAsCopy(st.app, content, `${who} is now editing this file.`);
    setMode(st, 'view', { holder: res.lock || null });
    await refresh(st);
  }

  /* Keeps a viewer's copy and banner up to date. */
  async function remoteChange(ev) {
    for (const st of sessions.values()) {
      if (!ev.reset && !ev.docs.includes(st.doc)) continue;
      const meta = await server.meta(st.doc).catch(() => null);
      if (sessions.get(st.app.type) !== st) continue;
      if (!meta || meta.deleted) {
        if (st.mode !== 'edit') setMode(st, 'view', { gone: true });
        continue;
      }
      if (st.mode === 'edit') {
        if (meta.name !== st.app.session.meta.name) { st.app.session.meta.name = meta.name; st.app.frame.setName(meta.name); }
        continue;
      }
      if (meta.version !== st.app.session.version) await refresh(st);
      const before = st.info.holder;
      if (meta.lock) setMode(st, 'view', { holder: meta.lock });
      else setMode(st, 'view', { free: true, endedName: before ? before.name : '' });
    }
  }

  /* ================================================================ Banner */

  function bannerButton(label, fn, primary) {
    const b = h('button', { type: 'button', class: 'aw-btn aw-banner-btn' + (primary ? ' aw-btn-primary' : '') }, label);
    b.addEventListener('click', fn);
    return b;
  }

  function renderBanner(st) {
    const b = st.app.frame.banner;
    b.textContent = '';
    if (st.mode === 'edit') { b.hidden = true; return; }
    b.hidden = false;
    const info = st.info;
    const noun = nounOf(st.app);
    const actions = [];
    let text;
    if (info.offline) {
      text = 'Can’t reach the Awfice server, so this ' + noun + ' is view only for now.';
      actions.push(bannerButton('Try again', () => acquire(st, { takeover: false, fresh: true })));
    } else if (info.gone) {
      text = 'This ' + noun + ' was moved to the Trash.';
      actions.push(bannerButton('Go to Home', () => Awfice.goHome(), true));
    } else if (info.holder) {
      text = `${info.holder.name} is editing this ${noun}. You’ll see their changes as they save.`;
      actions.push(bannerButton('Make a copy', () => copyForMe(st)));
      actions.push(bannerButton('Take over editing', () => takeOver(st)));
    } else if (info.free) {
      text = `${info.endedName || 'The editor'} has finished. You can edit this ${noun} now.`;
      actions.push(bannerButton('Start editing', () => acquire(st, { takeover: false, fresh: true }), true));
    } else {
      text = 'This ' + noun + ' is view only.';
      actions.push(bannerButton('Try to edit', () => acquire(st, { takeover: false, fresh: true })));
    }
    b.append(h('span', { class: 'aw-banner-icon' }, icon(info.holder ? 'notes' : 'info', 18)), h('span', { class: 'aw-banner-text' }, text), h('span', { class: 'aw-banner-actions' }, actions));
  }

  async function copyForMe(st) {
    const s = st.app.session;
    const name = await store.copyName(s.meta.name);
    const copy = await store.duplicate(s.meta.id, name);
    if (copy) { Awfice.openDoc(st.app.type, copy.id); ui.toast('Opened your copy: ' + copy.name); }
  }

  async function takeOver(st) {
    const who = st.info.holder ? st.info.holder.name : 'The other person';
    const ok = await ui.confirm(`${who} will switch to view only. Anything they haven’t saved yet is kept for them as a copy.`, { title: 'Take over editing?', okLabel: 'Take over' });
    if (ok) await acquire(st, { takeover: true, fresh: true });
  }

  /* ================================================================ Versions */

  function when(ts) {
    const d = new Date(ts);
    const today = new Date();
    const time = d.toLocaleTimeString(undefined, { hour: 'numeric', minute: '2-digit' });
    if (d.toDateString() === today.toDateString()) return 'Today, ' + time;
    return d.toLocaleDateString(undefined, { month: 'short', day: 'numeric', year: d.getFullYear() === today.getFullYear() ? undefined : 'numeric' }) + ', ' + time;
  }

  async function versionsDialog(app) {
    const s = app.session;
    if (!s.meta) return;
    await s.flush();
    const id = s.meta.id;
    const r = await call('GET', `docs/${enc(id)}/versions`);
    if (!r.ok) { ui.toast('Version history isn’t available right now.', { kind: 'error' }); return; }
    const st = sessions.get(app.type);
    const editing = st && st.mode === 'edit';
    const list = h('div', { class: 'aw-versions' });
    let close = null;
    list.append(h('div', { class: 'aw-version aw-version-current' },
      h('div', null, h('strong', null, 'Current version'), h('span', { class: 'aw-muted' }, when(s.meta.modified) + (s.meta.author ? ' · ' + s.meta.author : '')))));
    if (!r.data.versions.length) list.append(h('p', { class: 'aw-muted' }, 'Earlier versions are kept when someone finishes editing, and every few minutes during long sessions.'));
    for (const v of r.data.versions) {
      const openCopy = h('button', { type: 'button', class: 'aw-btn' }, 'Open as a copy');
      const restore = h('button', { type: 'button', class: 'aw-btn', disabled: !editing, title: editing ? null : 'Only the person editing can restore a version' }, 'Restore');
      openCopy.addEventListener('click', async () => {
        const content = await (await request('GET', `docs/${enc(id)}/versions/${v.version}`)).json();
        const copy = await store.create(app.type, `${s.meta.name} (${when(v.saved)})`, content);
        close && close(null);
        Awfice.openDoc(app.type, copy.id);
      });
      restore.addEventListener('click', async () => {
        const res = await call('POST', `docs/${enc(id)}/versions/${v.version}/restore`, undefined, { 'X-Awfice-Lock': tokenFor(id) });
        if (!res.ok) { ui.toast((res.data && res.data.message) || 'That version couldn’t be restored.', { kind: 'error' }); return; }
        close && close(null);
        const fresh = await store.open(id);
        if (fresh) { s.meta = fresh.meta; s.version = fresh.meta.version; app.reload(fresh.content); }
        ui.toast('Restored the version from ' + when(v.saved));
      });
      list.append(h('div', { class: 'aw-version' },
        h('div', null, h('strong', null, when(v.saved)), h('span', { class: 'aw-muted' }, v.author ? 'Saved by ' + v.author : '')),
        h('span', { class: 'aw-version-actions' }, openCopy, restore)));
    }
    ui.dialog({ title: 'Version history', body: list, className: 'aw-dialog-wide', onReady: (f) => { close = f; }, buttons: [{ label: 'Close', value: null, primary: true }] });
  }

  /* ================================================================ Pictures */

  async function uploadImage(dataURL) {
    const m = /^data:(image\/[a-z0-9.+-]+);base64,(.*)$/i.exec(dataURL);
    if (!m) return dataURL;
    const bin = atob(m[2]);
    const bytes = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
    const res = await request('POST', 'assets', { body: new Blob([bytes], { type: m[1] }), headers: { 'Content-Type': m[1] } });
    if (!res.ok) return dataURL;
    return (await res.json()).url;
  }

  /* ================================================================ Start */

  async function connect() {
    if (!/^https?:$/.test(location.protocol)) return false;
    let info = null;
    try {
      const ctrl = new AbortController();
      const timer = setTimeout(() => ctrl.abort(), 2500);
      const res = await fetch('api/info', { cache: 'no-store', signal: ctrl.signal });
      clearTimeout(timer);
      if (res.ok && (res.headers.get('Content-Type') || '').includes('json')) info = await res.json();
    } catch (e) { info = null; }
    if (!info || info.app !== 'awfice' || info.mode !== 'shared') return false;
    state.enabled = true;
    state.info = info;
    state.client = tabClientId();
    state.name = store.kv.get('awfice:name') || '';
    state.feed.epoch = info.epoch;
    store.use(server);
    document.documentElement.dataset.shared = '1';
    onChange(remoteChange);
    feedLoop();
    return true;
  }

  async function claimSeed() {
    const r = await call('POST', 'seed');
    return !!(r.ok && r.data.claimed);
  }

  Awfice.shared = {
    connect, claimSeed, begin, end, releaseAll, tokenFor, saveProblem, versionsDialog, uploadImage, onChange, askName,
    trash: () => server.trash(),
    restore: (id) => server.restore(id),
    purge: (id) => server.purge(id),
    get enabled() { return state.enabled; },
    get name() { return state.name; },
    get host() { return state.info ? state.info.host : ''; },
  };
})();
