// Unity games: Overview (this game's lines seen, the live server's numbers for every game, what
// is installed in the game, on-screen feed) and Lines seen (every line XUnity sent, reviewable,
// like Review). Both are for the open game while its kind is "unity". Game text goes through
// esc()/textContent. While a game plays, refreshes from live.line run at most every REFRESH_MS.
import { call, on } from '../api.js';
import { $, errText, esc, langAttr, num, svg, throttle, trLang } from '../dom.js';
import { linesChanged, onLinesChanged, setOpenLine } from '../openline.js';
import { go, registerPage } from '../router.js';
import { applyRunLock, getState, onLive, onState, playBlocked, setExe, showFolder, targetCode, toast } from '../shell.js';
import { confirmDialog, menu } from '../modal.js';
import { cacheShare, feedHtml, fmtMs, onFeed } from '../livefeed.js';

const UNITY_JOBS = ['unity_install', 'unity_reinstall', 'unity_reconfigure', 'unity_uninstall'];
const REFRESH_MS = 1500;
const codeFor = (label) => ((getState().languages || []).find((l) => l[0] === label) || [])[1] || '';
const root = () => {
  const c = getState().current;
  return c && c.kind === 'unity' ? c.root : null;
};

// ================================================================== Overview
let ov = null;                 // ctx
let info = null;               // unity_info of the open game
let infoRoot = null;
let infoErr = '';
let lang = '';                 // the "Translate into" code
let infoSeq = 0;
let playBtn = null;
const ovVisible = () => ov && ov.section.classList.contains('on');
const kpi = (v, l) => `<div class="kpi"><b>${esc(v)}</b><span>${esc(l)}</span></div>`;

function langOptions() {
  const langs = getState().languages || [];
  const all = langs.some((l) => l[1] === lang) || !lang ? langs : [...langs, [lang, lang]];
  return all.map(([label, code]) => `<option value="${esc(code)}"${code === lang ? ' selected' : ''}>${esc(label)}</option>`).join('');
}

function liveHead() {
  const live = getState().live || { running: false };
  const st = live.stats;
  const seen = info ? kpi(num(info.seen || 0), 'lines seen in this game') : '';
  if (!live.running) {
    return `<div class="livehead"><span class="pulse off"></span><div><b>The live server is off</b>` +
      '<div class="faint" style="font-size:12.5px">The game cannot get translations until it is running.</div></div>' +
      `<span style="flex:1"></span>${seen}<button class="btn primary" data-act="live-start">Start the live server</button></div>`;
  }
  const share = cacheShare(st);
  const kpis = seen + (st ? kpi(share == null ? '-' : share + '%', 'from cache, all games') +
    kpi(st.avg_ms_new ? fmtMs(st.avg_ms_new) : '-', 'per new line, all games') : '');
  const prov = live.provider || (st && st.provider) || 'the provider';
  return '<div class="livehead"><span class="pulse"></span><div><b>Translating live while you play</b>' +
    '<div class="faint" style="font-size:12.5px">The game sends each new line to the live server, which answers from its cache or asks ' +
    `${esc(prov)}.</div></div><span style="flex:1"></span>${kpis}</div>`;
}

function gameCard() {
  if (infoErr) return `<div class="panel"><div class="ph"><h2>In the game</h2></div><div class="callout">${esc(infoErr)}</div></div>`;
  if (!info) return '<div class="panel"><div class="ph"><h2>In the game</h2></div><div class="faint">Looking…</div></div>';
  const det = info.detected || {};
  const port = (getState().live || {}).port;
  let body;
  let chip;
  if (info.installed) {
    chip = '<span class="chip jade">Installed</span>';
    body = `<div class="check">${svg('check')}<div>XUnity AutoTranslator with BepInEx` +
      `<div class="faint" style="font-size:12px">Sends on-screen text to this app${port ? ` on port ${port}` : ''}</div></div></div>` +
      (info.font_fallback
        ? `<div class="check">${svg('check')}<div>Chinese font fallback<div class="faint" style="font-size:12px">Fills the characters the game's own font is missing</div></div></div>`
        : `<div class="check warn">${svg('warn')}<div>No font fallback<div class="faint" style="font-size:12px">Characters the game's font lacks may show as boxes. Reinstall to add one.</div></div></div>`);
  } else if (det.ok === false) {
    chip = '<span class="chip red">Not supported</span>';
    body = `<div class="check warn">${svg('warn')}<div>This folder cannot be set up<div class="faint" style="font-size:12px">${esc(det.error || 'No Unity game found here.')}</div></div></div>`;
  } else {
    chip = '<span class="chip amber">Not installed</span>';
    body = '<div class="muted" style="font-size:13px">Install adds the XUnity plugin to the game and points it at the live server. It can be removed again.</div>';
  }
  const sel = det.ok === false && !info.installed ? '' :
    `<div class="field" style="margin-top:12px"><label>Translate into</label><div class="in sel"><select data-lang aria-label="Translate into">${langOptions()}</select>${svg('chev', 'chev')}</div></div>`;
  const ok = det.ok !== false;
  const btns = info.installed
    ? '<button class="btn sm" data-run data-act="reinstall">Reinstall</button><button class="btn sm" data-run data-act="reconfigure" title="Change the language or server address without reinstalling">Reconfigure</button><button class="btn sm ghost" data-run data-act="uninstall">Uninstall</button>'
    : ok ? '<button class="btn primary" data-run data-act="install">Install</button>' : '';
  return `<div class="panel"><div class="ph"><h2>In the game</h2>${chip}</div>${body}${sel}` +
    `<div style="display:flex;gap:8px;margin-top:14px;flex-wrap:wrap">${btns}</div></div>`;
}

function screenCard() {
  return '<div class="panel"><div class="ph"><h2>On screen now</h2><span style="flex:1"></span>' +
    '<button class="btn sm ghost" data-act="seen">All lines seen</button></div>' +
    `<div class="livefeed" data-feed>${feedHtml(12)}</div></div>`;
}

function paintOv(full = true) {
  if (!ovVisible() && full) return;
  if (!ov.el.firstChild || full) {
    ov.el.innerHTML = `<div data-head>${liveHead()}</div>` +
      `<div class="two" style="grid-template-columns:1fr 1fr"><div data-card>${gameCard()}</div>${screenCard()}</div>`;
    applyRunLock(ov.el);
  }
}

function paintHead() {
  const h = $('[data-head]', ov.el);
  if (h) h.innerHTML = liveHead();
}

async function loadInfo() {
  const r = root();
  const mine = ++infoSeq;
  if (!r) return;
  infoRoot = r;     // set first: state ticks must not start another load
  try {
    const i = await call('unity_info', r);
    if (mine !== infoSeq) return;
    info = i;
    infoErr = '';
    // the language the game has now; before the first install, the app's target
    lang = i.installed && i.lang ? i.lang : codeFor(getState().settings.target_language);
  } catch (e) {
    if (mine !== infoSeq) return;
    info = null;
    infoErr = errText(e);
  }
  infoRoot = r;
  if (ovVisible()) {
    const c = $('[data-card]', ov.el);
    if (c) { c.innerHTML = gameCard(); applyRunLock(c); paintHead(); }
    else paintOv();
  }
}

// this game's lines-seen count while it plays (XUnity writes its file as lines come in)
const refreshSeen = throttle(async () => {
  const r = root();
  if (!r || !ovVisible() || !info) return;
  try {
    const i = await call('unity_info', r);
    if (info && root() === r) { info.seen = i.seen; paintHead(); }
  } catch (e) { /* the next one tries again */ }
}, REFRESH_MS);

function syncPlay() {
  const why = playBlocked();
  playBtn.disabled = !!why;
  playBtn.title = why;
}

async function ovMore(btn) {
  const r = root();
  if (!r) return;
  const act = await menu(btn, [{ label: 'Show folder', value: 'folder' },
    { label: 'Set the .exe Play starts…', value: 'exe' }]);
  if (act === 'folder') showFolder(r);
  else if (act === 'exe') setExe(r);
}

async function installAction(what) {
  const r = root();
  if (!r) return;
  try {
    if (what === 'uninstall') {
      const ok = await confirmDialog('Uninstall from the game?',
        'The XUnity plugin and its files that this app added are removed. Translations already saved stay in the app.', 'Uninstall', 'danger');
      if (!ok) return;
      await call('unity_uninstall', r);
    } else if (what === 'install') await call('unity_install', r, lang);
    else if (what === 'reinstall') await call('unity_reinstall', r, lang);
    else if (what === 'reconfigure') await call('unity_reconfigure', r, lang);
  } catch (e) {
    toast(errText(e), 'error');
  }
}

registerPage('u-overview', {
  mount(c) {
    ov = c;
    const play = document.createElement('button');
    play.className = 'btn go';
    play.innerHTML = `${svg('play')}Play`;
    play.addEventListener('click', async () => {
      const r = root();
      if (!r || play.disabled) return;
      try { await call('play', r); } catch (e) { toast(errText(e), 'error'); }   // starts the live server too
    });
    playBtn = play;
    const moreBtn = document.createElement('button');
    moreBtn.className = 'btn ghost more';
    moreBtn.title = 'More';
    moreBtn.setAttribute('aria-label', 'More');
    moreBtn.innerHTML = svg('more');
    moreBtn.addEventListener('click', () => ovMore(moreBtn));
    c.actions.append(play, moreBtn);
    c.el.addEventListener('click', async (e) => {
      const t = e.target.closest('[data-act]');
      if (!t || t.disabled) return;
      const a = t.dataset.act;
      if (a === 'seen') go('u-lines');
      else if (a === 'live-start') {
        try { await call('live_start'); } catch (err) { toast(errText(err), 'error'); }
      } else installAction(a);
    });
    c.el.addEventListener('change', (e) => { if (e.target.matches('[data-lang]')) lang = e.target.value; });
    on('job.done', (ev) => { if (ovVisible() && ev.result && root() && ev.result.root && sameRoot(ev.result.root, root())) loadInfo(); });
    on('job.error', () => { if (ovVisible()) loadInfo(); });
    onFeed(() => {
      const f = $('[data-feed]', ov.el);
      if (f && ovVisible()) { f.innerHTML = feedHtml(12); refreshSeen(); }
    });
    onLive(() => { if (ovVisible()) paintHead(); });
    onState(() => {
      syncPlay();
      if (ovVisible()) { if (root() !== infoRoot) { info = null; paintOv(); loadInfo(); } else paintHead(); }
    });
  },
  show(c) {
    const cur = getState().current;
    syncPlay();
    c.setSub(cur ? cur.label || '' : '');
    if (root() !== infoRoot) { info = null; infoErr = ''; }
    paintOv();
    loadInfo();
  },
});

const sameRoot = (a, b) => String(a).toLowerCase() === String(b).toLowerCase();

// ================================================================== Lines seen
const PAGE = 200;
const ROW = 74;
let ls = null;                 // ctx
let el = {};
let seenRoot = null;
let rows = [];                 // loaded rows
let total = 0;
let counts = { all: 0, kept: 0, edited: 0, offlist: 0 };
let offline = false;
let loading = false;
let loadErr = '';
let filter = 'all', text = '';
let find = '', repl = '';
let active = null;             // source of the open row
let epoch = 0, previewSeq = 0;
let timers = {};
const lsVisible = () => ls && ls.section.classList.contains('on');
const later = (k, fn, ms = 250) => { clearTimeout(timers[k]); timers[k] = setTimeout(fn, ms); };
const target = () => getState().settings.target_language;

// words of the word list this line does not follow (drawer)
const OFFW = (off) => (off && off.length ? `<div class="offw"><span>Word list: <span lang="ja">${esc(off.join('、'))}</span></span>` +
  '<button class="btn sm" data-run data-act="fine" title="Right without the word: stop listing this line">This is fine</button></div>' : '');

function chipFor(r) {
  if (r.off && r.off.length) return `<span class="chip peony" title="Word list: ${esc(r.off.join('、'))}">off-list</span>`;
  if (r.kept) return `<span class="chip amber" title="${esc(r.reason)}">${esc(r.reason || 'kept')}</span>`;
  if (r.edited) return '<span class="chip">edited</span>';
  return '<span class="chip">ok</span>';
}

const hl = (t, needle) => (needle ? String(t).split(needle).map(esc).join(`<span class="hl">${esc(needle)}</span>`) : esc(t));

function rowHtml(r, i) {
  const cls = `r${r.source === active ? ' sel' : ''}${r.kept ? ' keptr' : ''}`;
  return `<div class="${cls}" style="top:${i * ROW}px" data-i="${i}"><span class="no">${i + 1}</span>` +
    `<div><span class="src"${langAttr(r.source)}>${esc(r.source)}</span></div>` +
    `<div class="tr"${trLang(r.translation, target())}>${hl(r.translation, find)}</div>${chipFor(r)}</div>`;
}

function paintRows() {
  const none = loadErr ? loadErr : !loading && !rows.length
    ? (counts.all ? 'No lines match.' : 'No lines yet. Play the game with the live server running and they show up here.') : '';
  const more = rows.length < total;
  el.vs.style.height = (rows.length * ROW + (more ? 44 : 0)) + 'px';
  el.vs.innerHTML = none ? `<div class="empty">${esc(none)}</div>`
    : rows.map(rowHtml).join('') +
      (more ? `<div class="more" style="top:${rows.length * ROW}px">${loading ? 'Loading…' : 'Scroll for more'}</div>` : '');
}

function paintChips() {
  const L = [['all', 'All', counts.all], ['kept', 'Kept', counts.kept], ['edited', 'Edited', counts.edited], ['offlist', 'Off-list', counts.offlist]];
  el.chips.innerHTML = L.map(([k, l, n]) =>
    `<button class="chip${k === 'kept' ? ' amber' : ''}${filter === k ? ' sel' : ''}" data-filter="${k}">${l}${k !== 'all' ? ` ${num(n)}` : ''}</button>`).join('');
  ls.setSub(counts.all ? `${num(counts.all)} line${counts.all === 1 ? '' : 's'} translated live` : '');
  el.off.hidden = !offline;
}

function takeCounts(res) {
  counts = res.counts || counts;
  offline = res.server === 'offline';
}

// counts only, while the game plays: one lines_seen call, at most every REFRESH_MS, when shown
const refreshCounts = throttle(async () => {
  const r = seenRoot;
  if (!r || !lsVisible()) return;
  try {
    const res = await call('lines_seen', r, filter, text, 0, 0);
    if (r !== seenRoot) return;
    takeCounts(res);
    paintChips();
  } catch (e) { /* the list shows its own error */ }
}, REFRESH_MS);

async function loadMore(reset = false) {
  const r = seenRoot;
  if (!r || loading) return;
  if (reset) { epoch += 1; rows = []; total = 0; loadErr = ''; }
  const mine = epoch;
  loading = true;
  try {
    const res = await call('lines_seen', r, filter, text, rows.length, PAGE);
    if (mine !== epoch) return;
    rows = rows.concat(res.rows);
    total = res.total;
    takeCounts(res);
  } catch (e) {
    if (mine !== epoch) return;
    loadErr = errText(e);
  }
  loading = false;
  paintChips();
  paintRows();
}

function reload() {
  loading = false;
  loadMore(true);
}

// ---- drawer
function drawerEmpty() {
  setOpenLine(null);
  el.drawer.innerHTML = '<div class="multi">Pick a line to see it here.</div>';
}

function openDrawer() {
  const r = rows.find((x) => x.source === active);
  if (!r) return drawerEmpty();
  setOpenLine({ key: r.source, label: `"${r.source}" is open` });
  const chip = r.kept ? '<span class="chip amber">Kept</span>' : r.edited ? '<span class="chip">Edited</span>' : '<span class="chip jade">ok</span>';
  el.drawer.innerHTML = `<div class="hd"><b>Line ${rows.indexOf(r) + 1}</b>${chip}</div>` +
    (r.kept && r.reason ? `<div class="note2" style="color:var(--amber)">${esc(r.reason)}</div>` : '') +
    `<div class="sec"><label>Original</label><div class="box"${langAttr(r.source)}>${esc(r.source)}</div></div>` +
    '<div class="sec"><label>Translation, shown in the game</label><textarea class="box edit" rows="4" data-edit></textarea></div>' + OFFW(r.off) +
    '<div class="note2">An edit shows the next time this line appears in the game.</div>' +
    '<div class="foot"><button class="btn primary" data-run data-act="save">Save</button></div>';
  const ta = $('[data-edit]', el.drawer);
  ta.value = ta.defaultValue = r.translation;
  ta.lang = targetCode();     // what is typed here is the target language
  ta.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) { e.preventDefault(); saveRow(); }
  });
  applyRunLock(el.drawer);
}

async function saveRow() {
  const r = rows.find((x) => x.source === active);
  const ta = $('[data-edit]', el.drawer);
  if (!r || !ta) return;
  try {
    const res = await call('save_seen', seenRoot, r.source, ta.value);
    Object.assign(r, { translation: res.translation, edited: true, kept: false, reason: '', off: res.off || [] });
    toast(res.posted ? 'Saved' : 'Saved to the game file. The live server is off, so it takes effect when it starts.', res.posted ? 'ok' : 'info', res.posted ? 2500 : 6000);
    paintRows();
    openDrawer();
    refreshCounts();
  } catch (e) {
    toast(errText(e), 'error');
  }
}

async function fine() {
  const r = rows.find((x) => x.source === active);
  try {
    for (const w of r.off) await call('words_fine', w, [r.source]);
  } catch (e) {
    toast(errText(e), 'error');
  }
  linesChanged();
}

// ---- Replace all
const plural = (n, one, many) => `${num(n)} ${n === 1 ? one : many}`;

function schedulePreview() {
  later('preview', async () => {
    const mine = ++previewSeq;
    el.hits.classList.remove('err');
    if (!find || find === repl) { el.hits.textContent = find ? 'Nothing would change' : ''; return; }
    try {
      const r = await call('seen_replace_preview', seenRoot, find, repl);
      if (mine === previewSeq) el.hits.textContent = r.lines ? plural(r.lines, 'line', 'lines') : 'No matches';
    } catch (e) {
      if (mine === previewSeq) { el.hits.textContent = errText(e); el.hits.classList.add('err'); }
    }
  });
}

async function replaceAll() {
  if (!find || find === repl) { toast('Type the wrong text and what it should be', 'info'); return; }
  try {
    const p = await call('seen_replace_preview', seenRoot, find, repl);
    if (!p.lines) { toast('Nothing to replace', 'info'); return; }
    const ok = await confirmDialog('Replace all?',
      `Change "${find}" to "${repl}" in ${plural(p.lines, 'line', 'lines')} (${plural(p.places, 'place', 'places')}). It covers every translation, not only the lines listed. Undo replace puts the last one back.`,
      'Replace all');
    if (!ok) return;
    const r = await call('seen_replace_all', seenRoot, find, repl);
    toast(`Replaced in ${plural(r.lines, 'line', 'lines')}`, 'ok');
    afterBulk();
  } catch (e) {
    toast(errText(e), 'error');
  }
}

async function undoReplace() {
  if (!seenRoot) return;
  try {
    const n = await call('seen_undo', seenRoot);
    toast(n ? `Put back ${plural(n, 'line', 'lines')}` : 'Nothing to undo', n ? 'ok' : 'info');
    if (n) afterBulk();
  } catch (e) {
    toast(errText(e), 'error');
  }
}

function afterBulk() {
  reload();
  loading = false;
  const keep = active;
  setTimeout(() => { if (keep === active) openDrawer(); }, 120);
}

// the helper changed lines: read them again, keep the open one and what is typed in it
async function again() {
  loading = false;
  await loadMore(true);
  const ta = $('[data-edit]', el.drawer);
  if (active && !(ta && ta.value !== ta.defaultValue)) openDrawer();
}

function buildLines() {
  ls.el.style.display = 'flex';
  ls.el.style.flexDirection = 'column';
  ls.el.innerHTML = '<div class="rv"><div class="rv-list"><div class="off-note" data-off hidden>The live server is off, so lines it kept in Japanese are not listed. Edits are saved to the game file.</div>' +
    '<div class="filters"><span data-chips style="display:contents"></span>' +
    `<div class="search txt" style="margin-left:auto">${svg('search')}<input data-text placeholder="Search lines" aria-label="Search lines"></div></div>` +
    `<div class="replace">${svg('replace').replace('<svg', '<svg style="color:var(--faint)"')}` +
    '<div class="in"><input data-find placeholder="Replace" aria-label="Text to replace"></div><span class="faint">to</span>' +
    '<div class="in"><input data-repl placeholder="with" aria-label="Replacement"></div>' +
    '<span class="hits" data-hits></span><span style="flex:1"></span>' +
    '<button class="btn sm primary" data-run data-act="replace">Replace all</button></div>' +
    '<div class="rows" data-rows><div class="vs" data-vs></div></div></div><div class="drawer" data-drawer></div></div>';
  el = { chips: $('[data-chips]', ls.el), rows: $('[data-rows]', ls.el), vs: $('[data-vs]', ls.el),
    drawer: $('[data-drawer]', ls.el), hits: $('[data-hits]', ls.el), off: $('[data-off]', ls.el),
    text: $('[data-text]', ls.el), find: $('[data-find]', ls.el), repl: $('[data-repl]', ls.el) };
  drawerEmpty();
}

function wireLines() {
  el.rows.addEventListener('click', (e) => {
    const r = e.target.closest('.r[data-i]');
    if (!r) return;
    active = rows[+r.dataset.i].source;
    paintRows();
    openDrawer();
  });
  el.rows.addEventListener('scroll', () => {
    if (!loading && rows.length < total && el.rows.scrollTop + el.rows.clientHeight > el.vs.offsetHeight - 200) loadMore();
  }, { passive: true });
  el.chips.addEventListener('click', (e) => {
    const b = e.target.closest('[data-filter]');
    if (b && b.dataset.filter !== filter) { filter = b.dataset.filter; active = null; drawerEmpty(); paintChips(); reload(); }
  });
  el.text.addEventListener('input', () => later('text', () => { text = el.text.value; active = null; drawerEmpty(); reload(); }));
  el.find.addEventListener('input', () => { find = el.find.value; paintRows(); schedulePreview(); });
  el.repl.addEventListener('input', () => { repl = el.repl.value; schedulePreview(); });
  ls.el.addEventListener('click', (e) => {
    const t = e.target.closest('[data-act]');
    if (!t || t.disabled) return;
    if (t.dataset.act === 'replace') replaceAll();
    else if (t.dataset.act === 'save') saveRow();
    else if (t.dataset.act === 'fine') fine();
  });
}

registerPage('u-lines', {
  mount(c) {
    ls = c;
    const undo = document.createElement('button');
    undo.className = 'btn ghost';
    undo.dataset.run = '';
    undo.innerHTML = `${svg('undo')}Undo replace`;
    undo.addEventListener('click', undoReplace);
    c.actions.appendChild(undo);
    applyRunLock(c.actions);
    buildLines();
    wireLines();
    applyRunLock(ls.el);
    on('live.line', () => refreshCounts());
    onLinesChanged(() => { if (lsVisible()) again(); });
  },
  show() {
    el.find.lang = el.repl.lang = targetCode();   // Settings may have changed it
    const r = root();
    if (r !== seenRoot) {
      seenRoot = r;
      filter = 'all'; text = ''; find = repl = ''; active = null;
      el.text.value = el.find.value = el.repl.value = '';
      el.hits.textContent = '';
      drawerEmpty();
      counts = { all: 0, kept: 0, edited: 0, offlist: 0 };
    }
    paintChips();
    reload();
  },
});
