// The app frame: sidebar, top bar (game picker, provider pill, running game, running job), the
// busy lock, toasts and file-drop feedback. State lives in Python: this keeps the last
// get_state() and asks again after events.
//
// For pages: getState(), refresh(), onState(fn), onLive(fn), isBusy(), onBusy(fn), toast(text, kind),
// setNavCount(view, html, cls), openGame(root), addGame(path), openProjectFile(path), setExe(root),
// showFolder(root), playBlocked(), targetCode(), overviewOf(game). Mark buttons that start a job
// with data-run: they are disabled while any job runs (Stop buttons stay usable). The shell fills
// the counts of library, g-translate, live. live.status ticks go to onLive only, never onState:
// a page that does not show the live server never repaints for it.
import { call, on } from './api.js';
import { $, $$, errText, esc, gameTile, langAttr, num, pct, svg } from './dom.js';
import { VIEWS, current as currentView, go, initRouter, onRoute, setGuard } from './router.js';
import { layer, stageInfo } from './stage.js';

const S = {
  ready: false, settings: {}, games: [], current: null, busy: null, running: null, live: null,
  providers: { items: [], default: '' }, openLog: [],
};
const jobs = new Map();     // running job id -> {kind, label}, from job.* events
const ended = new Set();    // job ids already done: a late job.started must not lock again
const stateFns = new Set();
const liveFns = new Set();
const busyFns = new Set();
let jobSeq = 0;             // bumps on every job event: a get_state older than that is stale
let refreshSeq = 0;
let wasBusy = false;
let picker, pop, pill, runChip, jobChip;

export const getState = () => S;
export const isBusy = () => jobs.size > 0;
export const kindOf = (game) => (!game ? null : game.kind === 'unity' ? 'unity' : 'rpg');
export const overviewOf = (game) => (kindOf(game) === 'unity' ? 'u-overview' : 'g-overview');
const rowOf = (root) => S.games.find((g) => g.root === root) || null;

export function onState(fn) {
  stateFns.add(fn);
  return () => stateFns.delete(fn);
}

export function onLive(fn) {
  liveFns.add(fn);
  return () => liveFns.delete(fn);
}

// why Play is off right now ('' = it is on): one game started with Play at a time
export const playBlocked = () =>
  (S.running ? `${S.running.name} is running. Play another game when it closes.` : '');

// the target language's code ("zh-Hant"), for lang= on the fields translations are typed in
export function targetCode() {
  const t = S.settings.target_language;
  return ((S.languages || []).find((l) => l[0] === t) || [])[1] || '';
}

export function onBusy(fn) {
  busyFns.add(fn);
  return () => busyFns.delete(fn);
}

// ------------------------------------------------------------------ markup
const NAV = (view, icon, label) =>
  `<button class="nav" data-view="${view}">${svg(icon)}${label} <span class="count"></span></button>`;

const SIDEBAR = `
<aside class="sb">
  <div class="brand"><span class="logo" lang="ja">訳</span><div>RPG-Translator<small>Japanese games into Chinese</small></div></div>
  <nav class="sb-body" aria-label="Pages">
    ${NAV('library', 'library', 'Library')}
    <div class="ggroup" data-kind="rpg" hidden>
      <div class="group" data-game-name></div>
      ${NAV('g-overview', 'overview', 'Overview')}
      ${NAV('g-translate', 'translate', 'Translate')}
      ${NAV('g-review', 'review', 'Review')}
    </div>
    <div class="ggroup" data-kind="unity" hidden>
      <div class="group" data-game-name></div>
      ${NAV('u-overview', 'overview', 'Overview')}
      ${NAV('u-lines', 'review', 'Lines seen')}
    </div>
    <div class="group">Tools</div>
    ${NAV('providers', 'providers', 'Providers')}
    ${NAV('live', 'live', 'Live server')}
    ${NAV('mtool', 'file', 'MTool export')}
  </nav>
  <div class="sb-foot">${NAV('settings', 'settings', 'Settings')}</div>
</aside>
<main class="main" id="views"></main>`;

const TOOLS = `
<div class="picker-wrap">
  <button class="picker" aria-haspopup="listbox" aria-expanded="false" title="Switch game"></button>
  <div class="pop" role="listbox" aria-label="Switch game" hidden></div>
</div>
<button class="pill" data-view="providers" title="Provider used for translating"></button>`;

const VEIL = `<div class="drop-veil" aria-hidden="true"><div class="drop-box">
  <div class="drop-big">Drop here</div>
  <div class="drop-sub">a game folder, its .exe, a project file or an MTool export</div></div></div>`;

// ------------------------------------------------------------------ state
function emitState() {
  for (const fn of [...stateFns]) {
    try {
      fn(S);
    } catch (e) {
      console.error('state listener failed', e);
    }
  }
}

export async function refresh() {
  const mine = ++refreshSeq;
  const seq = jobSeq;
  const [st, prov] = await Promise.all([call('get_state'), call('list_providers').catch(() => null)]);
  if (mine !== refreshSeq) return S;          // a newer refresh is on its way
  Object.assign(S, st, { ready: true });
  if (prov) S.providers = prov;
  if (seq === jobSeq) syncJobs(st.busy);
  render();
  return S;
}

async function refreshGames() {
  S.games = await call('list_games');
  render();
}

async function refreshProviders() {
  S.providers = await call('list_providers');
  renderPill();
  emitState();
}

function syncJobs(busy) {
  for (const id of [...jobs.keys()]) if (!busy || busy.id !== id) jobs.delete(id);
  if (busy && !ended.has(busy.id)) jobs.set(busy.id, { kind: busy.kind, label: busy.label });
  applyBusy();
}

// ------------------------------------------------------------------ busy lock
function lockRuns(root, busy) {
  if (busy) {
    for (const el of $$('[data-run]:not(:disabled)', root)) {
      el.disabled = true;
      el.dataset.locked = '1';
    }
  } else {
    for (const el of $$('[data-run][data-locked]', root)) {
      el.disabled = false;
      delete el.dataset.locked;
    }
  }
}

// Pages call this at the end of every render: buttons they just built with data-run get the lock.
export function applyRunLock(root = document) {
  lockRuns(root, isBusy());
}

// A page that follows up a failed job with its own dialog claims the error code: no toast for it.
const handledCodes = new Set();
export const handleErrorCode = (code) => handledCodes.add(code);

function applyBusy() {
  const busy = isBusy();
  document.body.classList.toggle('busy', busy);
  lockRuns(document, busy);
  if (picker) {
    picker.disabled = busy;
    picker.title = busy ? 'A job is running. Switch games when it is done.' : 'Switch game';
    if (busy) closePop();
  }
  renderStatus();
  if (busy !== wasBusy) {
    wasBusy = busy;
    for (const fn of [...busyFns]) {
      try {
        fn(busy);
      } catch (e) {
        console.error('busy listener failed', e);
      }
    }
  }
}

// ------------------------------------------------------------------ render
function render() {
  renderSidebar();
  renderPicker();
  renderPill();
  renderStatus();
  emitState();
}

export function setNavCount(view, html, cls = '') {
  const c = $(`.sb .nav[data-view="${view}"] .count`);
  if (!c) return;
  c.innerHTML = html || '';
  c.className = 'count' + (cls ? ' ' + cls : '');
}

function renderSidebar() {
  const cur = S.current;
  const kind = kindOf(cur);
  for (const g of $$('.sb .ggroup')) g.hidden = g.dataset.kind !== kind;
  for (const label of $$('.sb [data-game-name]')) {
    label.textContent = cur ? cur.name : '';
    if (cur && langAttr(cur.name)) label.setAttribute('lang', 'ja'); else label.removeAttribute('lang');
  }
  const unknown = !!cur && cur.kind === 'unknown';    // no reader: Overview says why
  $('.sb .nav[data-view="g-translate"]').hidden = unknown;
  $('.sb .nav[data-view="g-review"]').hidden = unknown;
  setNavCount('library', S.games.length ? num(S.games.length) : '');
  const row = cur && rowOf(cur.root);
  const left = row && row.lines ? row.lines - row.done : 0;
  setNavCount('g-translate', left > 0 ? `${num(left)} left` : '');
  if (S.live) setNavCount('live', S.live.running ? 'on <span class="dot ok"></span>' : 'off');
}

function pickerSub(g) {
  if (g.missing) return 'Folder missing';
  if (g.kind === 'unity') return `${g.label}, translated live`;
  if (!g.label) return 'Not recognised';
  if (g.patched) return `${g.label}, patched`;
  return g.kind === 'rpg' && !g.lines ? `${g.label}, not extracted` : g.label;
}

function miniBar(g) {
  if (g.missing) return '';
  if (g.kind === 'unity') return '<i style="width:100%;background:var(--sky)"></i>';
  if (!g.lines) return '';
  const p = pct(g.done, g.lines);
  return `<i style="width:${p}%;background:var(${g.patched || p === 100 ? '--jade' : '--peony'})"></i>`;
}

function renderPicker() {
  if (!picker) return;
  const cur = S.current;
  if (cur) {
    const row = rowOf(cur.root) || { ...cur, icon: null };
    const p = cur.kind === 'unity' ? 'live' : row.lines ? `${pct(row.done, row.lines)}%` : '';
    picker.innerHTML = `${gameTile(row)}<span${langAttr(cur.name)}>${esc(cur.name)}</span>` +
      `<span class="pct">${p}</span>${svg('chev', 'chev')}`;
  } else {
    picker.innerHTML = `<span class="muted">Choose a game</span>${svg('chev', 'chev')}`;
  }
  const rows = S.games.map((g) => {
    const on = cur && g.root === cur.root ? ' on' : '';
    const off = g.missing ? ' disabled title="Folder missing"' : '';
    return `<button class="pg${on}" role="option" data-root="${esc(g.root)}"${off}>${gameTile(g)}` +
      `<div><b${langAttr(g.name)}>${esc(g.name)}</b><span>${esc(pickerSub(g))}</span></div>` +
      `<div class="mini">${miniBar(g)}</div></button>`;
  }).join('');
  pop.innerHTML = '<div class="pop-h">Switch game</div>' + rows +
    '<button class="pg add" data-act="add-game"><span class="gi">+</span><div><b>Add a game folder</b>' +
    '<span>or drop one anywhere</span></div></button>' +
    `<button class="pg add" data-act="open-project"><span class="gi">${svg('file')}</span><div>` +
    '<b>Open a project file…</b><span>a project.json kept anywhere</span></div></button>';
}

function renderPill() {
  if (!pill) return;
  const items = (S.providers && S.providers.items) || [];
  const p = items.find((x) => x.id === S.providers.default);
  pill.innerHTML = p
    ? `<span class="dot${p.enabled === false ? ' off' : ''}"></span>${esc(p.label || p.id)}${svg('chev', 'chev')}`
    : `<span class="dot off"></span>No provider${svg('chev', 'chev')}`;
}

function renderStatus() {
  if (!runChip) return;
  const r = S.running;
  runChip.hidden = !r;
  if (r) {
    runChip.title = `Started with Play (process ${r.pid}). Play another game when it closes.`;
    runChip.innerHTML = `${svg('play')}<span${langAttr(r.name)}>${esc(r.name)}</span> running`;
  }
  const job = [...jobs.values()][0];
  jobChip.hidden = !job;
  if (job) jobChip.textContent = `${job.label || job.kind}…`;
}

// ------------------------------------------------------------------ picker popup
function closePop() {
  if (pop && !pop.hidden) {
    pop.hidden = true;
    picker.setAttribute('aria-expanded', 'false');
  }
}

function togglePop() {
  if (picker.disabled) return;
  pop.hidden = !pop.hidden;
  picker.setAttribute('aria-expanded', String(!pop.hidden));
}

// ------------------------------------------------------------------ actions for pages
export function toast(text, kind = 'info', ms = 7000) {
  const t = document.createElement('div');
  t.className = 'toast ' + kind;
  t.setAttribute('role', kind === 'error' ? 'alert' : 'status');
  t.textContent = text;
  t.title = 'Click to close';
  t.addEventListener('click', () => t.remove());
  $('.toasts').appendChild(t);
  setTimeout(() => t.remove(), ms);
}

async function opened(cur) {
  S.openLog = (cur && cur.log) || [];
  await refresh();
  go(overviewOf(S.current));
}

export async function openGame(root) {
  try {
    const cur = await call('open_game', root);
    await opened(cur);
    return cur;
  } catch (e) {
    toast(errText(e), 'error');
    return null;
  }
}

export async function addGame(path = null) {
  try {
    const r = await call('add_game', path);
    if (!r) return null;                       // dialog cancelled
    if (r.opened) await opened(r.current);
    else {
      await refresh();
      toast('Added to the library. Open it when the job is done.', 'ok');
    }
    return r;
  } catch (e) {
    toast(errText(e), 'error');
    return null;
  }
}

export async function setExe(root) {
  try {
    const exe = await call('set_exe', root, null);
    if (exe) toast(`Play starts ${exe}`, 'ok', 3500);
    return exe;
  } catch (e) {
    toast(errText(e), 'error');
    return null;
  }
}

export async function showFolder(root) {
  try {
    await call('show_folder', root);
  } catch (e) {
    toast(errText(e), 'error');
  }
}

export async function openProjectFile(path = null) {
  try {
    const cur = await call('open_project_file', path);
    if (cur) await opened(cur);
    return cur;
  } catch (e) {
    toast(errText(e), 'error');
    return null;
  }
}

// ------------------------------------------------------------------ events
let gamesTimer = 0;
let provTimer = 0;
const later = (timer, fn) => { clearTimeout(timer); return setTimeout(fn, 50); };

function wireEvents() {
  on('games.changed', () => { gamesTimer = later(gamesTimer, () => refreshGames().catch(console.error)); });
  on('providers.changed', () => { provTimer = later(provTimer, () => refreshProviders().catch(console.error)); });
  on('live.status', (ev) => {
    const { type, ...st } = ev;
    S.live = st;
    renderSidebar();
    for (const fn of [...liveFns]) {
      try {
        fn(st);
      } catch (e) {
        console.error('live listener failed', e);
      }
    }
  });
  on('job.started', (ev) => {
    jobSeq++;
    if (!ended.has(ev.job)) jobs.set(ev.job, { kind: ev.kind, label: ev.label });
    applyBusy();
  });
  const finished = (ev) => {
    jobSeq++;
    const job = jobs.get(ev.job);
    ended.add(ev.job);
    jobs.delete(ev.job);
    applyBusy();
    if (ev.type === 'job.error' && !(ev.code && handledCodes.has(ev.code))) {
      toast(`${(job && (job.label || job.kind)) || 'Job'} failed: ${ev.message}`, 'error');
    }
    refresh().catch(console.error);            // counts, patched, the open project may have changed
  };
  on('job.done', finished);
  on('job.error', finished);
  on('game.started', (ev) => {
    const { type, ...info } = ev;
    S.running = info;
    renderStatus();
    emitState();
  });
  on('game.exited', (ev) => {
    if (S.running && S.running.root === ev.root) S.running = null;
    renderStatus();
    emitState();
  });
  on('events.dropped', () => refresh().catch(console.error));
  on('drop.done', (ev) => {
    if (ev.action === 'mtool_select') {      // shown on the MTool page; Translate starts it
      go('mtool', { path: ev.path });
      return;
    }
    refresh().then(() => {
      if (!isBusy() && S.current) go(overviewOf(S.current));
      else if (ev.action === 'add_game') toast('Added to the library. Open it when the job is done.', 'ok');
    }).catch((e) => toast(errText(e), 'error'));
  });
  on('drop.error', (ev) => toast(ev.message, 'error'));
}

function wireClicks() {
  document.addEventListener('click', (e) => {
    const t = e.target;
    if (t.closest('.picker')) {
      togglePop();
      return;
    }
    const pg = t.closest('.pg[data-root]');
    if (pg) {
      closePop();
      if (!pg.classList.contains('on')) openGame(pg.dataset.root);
      return;
    }
    const act = t.closest('[data-act]');
    if (act && act.closest('.pop')) {
      closePop();
      if (act.dataset.act === 'add-game') addGame();
      else if (act.dataset.act === 'open-project') openProjectFile();
      return;
    }
    const nav = t.closest('.sb [data-view], .pill[data-view]');
    if (nav) {
      go(nav.dataset.view);
      return;
    }
    if (!t.closest('.pop')) closePop();
  });
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') closePop();
  });
}

let clearDrop = () => {};
function wireDrop() {
  document.addEventListener('keydown', (e) => { if (e.key === 'Escape') clearDrop(); });
  let depth = 0;
  const files = (e) => [...((e.dataTransfer && e.dataTransfer.types) || [])].includes('Files');
  const clear = clearDrop = () => { depth = 0; document.body.classList.remove('dropping'); };
  document.addEventListener('dragenter', (e) => {
    if (!files(e)) return;
    e.preventDefault();
    depth++;
    document.body.classList.add('dropping');
  });
  document.addEventListener('dragover', (e) => { if (files(e)) e.preventDefault(); });
  document.addEventListener('dragleave', (e) => {
    if (files(e) && --depth <= 0) clear();
  });
  document.addEventListener('drop', (e) => {   // Python gets the full paths (app.py on_drop)
    e.preventDefault();
    clear();
  });
}

function onRouteChange(name) {
  const section = $(`.main .view[data-view="${name}"]`);
  const game = !!VIEWS[name].kind;
  const tools = $('.tools', section);
  if (game) tools.append(picker.parentElement, pill);
  $('.status', section).append(runChip, jobChip);
  for (const n of $$('.sb .nav')) n.classList.toggle('on', n.dataset.view === name);
  closePop();
}

// ------------------------------------------------------------------ start
export async function initShell(app) {
  app.innerHTML = SIDEBAR;
  layer().insertAdjacentHTML('beforeend', '<div class="toasts" aria-live="polite"></div>' + VEIL);
  initRouter($('#views', app));
  const holder = document.createElement('div');
  holder.innerHTML = TOOLS;
  picker = $('.picker', holder);
  pop = $('.pop', holder);
  pill = $('.pill', holder);
  runChip = document.createElement('span');
  runChip.className = 'chip jade';
  runChip.hidden = true;
  jobChip = document.createElement('span');
  jobChip.className = 'chip peony';
  jobChip.hidden = true;
  setGuard((name) => {
    const need = VIEWS[name].kind;
    if (!need || need === kindOf(S.current)) return name;
    return S.current ? overviewOf(S.current) : 'library';
  });
  onRoute(onRouteChange);
  new MutationObserver(() => { if (isBusy()) lockRuns(document, true); })
    .observe(app, { childList: true, subtree: true });
  wireEvents();
  wireClicks();
  wireDrop();
  window.rpgt.probe = probe;
  go('library');
  render();
  try {
    await refresh();
  } catch (e) {
    toast('Could not read the app state: ' + errText(e), 'error');
  }
}

// what the page shows, for RPGT_WEB_SMOKE=1 and browser checks
function probe() {
  return {
    ready: S.ready,
    view: currentView(),
    picker: $$('.pg[data-root] b', pop).map((b) => b.textContent),
    current: S.current && S.current.name,
    kind: kindOf(S.current),
    group: $$('.sb .ggroup').filter((g) => !g.hidden).map((g) => g.dataset.kind),
    busy: isBusy(),
    pickerDisabled: picker.disabled,
    running: S.running && S.running.name,
    live: S.live && S.live.running,
    provider: pill.textContent.trim(),
    figtree: document.fonts.check('600 14px Figtree'),
    stage: stageInfo(),
  };
}
