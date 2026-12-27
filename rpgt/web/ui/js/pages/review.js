// Review: every line, filtered and searched, with a drawer to fix one. The list is a window onto
// the project: rows are fixed height, pages of 200 come from review_lines as you scroll and only
// the rows on screen (plus a few) are in the DOM. Game text always goes through esc()/textContent.
import { call, on } from '../api.js';
import { $, esc, errText, langAttr, num, svg, trLang } from '../dom.js';
import { linesChanged, onLinesChanged, setOpenLine } from '../openline.js';
import { go, registerPage } from '../router.js';
import { applyRunLock, getState, onState, setNavCount, targetCode, toast } from '../shell.js';
import { confirmDialog } from '../modal.js';

const ROW = 74;          // px, matches .rows .r in app.css
const PAGE = 200;
const KEEP_PAGES = 5;    // pages kept on each side of the one in view
const OVERSCAN = 8;
const STATUSES = ['all', 'kept', 'edited', 'new', 'flagged', 'offlist'];
const STATUS_MAP = { ok: 'ok', kept: 'kept', new: 'new', skipped: 'skipped' };

let ctx = null;
let el = {};                      // parts of the page
let root = null;                  // the game the list belongs to
const F = { status: 'all', scene: '', text: '' };
let find = '', repl = '';
let total = 0, counts = null, loadError = '';
let pages = new Map();            // page index -> rows | 'loading'
let epoch = 0;
let paintQueued = false, lastKey = '';
let selected = new Set(), active = null, anchor = null;
let detailSeq = 0, previewSeq = 0, navSeq = 0;
const revertable = new Set();     // lines edited since the project opened: Revert works for them
let timers = {};

const visible = () => ctx && ctx.section.classList.contains('on');
const target = () => getState().settings.target_language;
const rowAt = (i) => {
  const pg = pages.get(Math.floor(i / PAGE));
  return Array.isArray(pg) ? pg[i % PAGE] || null : null;
};
const later = (key, fn, ms = 250) => {
  clearTimeout(timers[key]);
  timers[key] = setTimeout(fn, ms);
};

// ------------------------------------------------------------------ list
// words of the word list this line does not follow (drawer)
const OFFW = (off) => (off && off.length ? `<div class="offw"><span>Word list: <span lang="ja">${esc(off.join('、'))}</span></span>` +
  '<button class="btn sm" data-run data-d="fine" title="Right without the word: stop listing this line">This is fine</button></div>' : '');
function chipFor(r) {
  if (r.off && r.off.length && r.status !== 'flagged') {
    return `<span class="chip peony" title="Word list: ${esc(r.off.join('、'))}">off-list</span>`;
  }
  const why = r.why ? esc(r.why) : '';
  switch (r.status) {
    case 'kept': return `<span class="chip amber" title="${why}">${why || 'kept'}</span>`;
    case 'new': return `<span class="chip peony" title="${why}">${why ? why : 'new'}</span>`;
    case 'flagged': return '<span class="chip red">flagged</span>';
    default: return `<span class="chip">${esc(r.status)}</span>`;
  }
}

function hl(text, needle) {
  return needle ? String(text).split(needle).map(esc).join(`<span class="hl">${esc(needle)}</span>`) : esc(text);
}

function rowHtml(i) {
  const r = rowAt(i);
  const top = `style="top:${i * ROW}px"`;
  if (!r) return `<div class="r ghost" ${top}><span class="no">${i + 1}</span></div>`;
  const cls = `r${selected.has(r.id) ? ' sel' : ''}${r.status === 'kept' ? ' keptr' : ''}`;
  const spk = r.speaker ? `<span class="spk"${langAttr(r.speaker)}>${esc(r.speaker)}</span>` : '';
  return `<div class="${cls}" ${top} data-i="${i}" data-id="${esc(r.id)}"><span class="no">${r.n}</span>` +
    `<div>${spk}<span class="src"${langAttr(r.source)}>${esc(r.source)}</span></div>` +
    `<div class="tr"${trLang(r.translation, target())}>${hl(r.translation, find)}</div>${chipFor(r)}</div>`;
}

function fetchPage(p) {
  if (pages.has(p) || p < 0) return;
  pages.set(p, 'loading');
  const mine = epoch;
  call('review_lines', F.status, F.scene, F.text, p * PAGE, PAGE).then((r) => {
    if (mine !== epoch) return;
    loadError = '';
    total = r.total;
    setCounts(r.counts);
    pages.set(p, r.rows);
    schedulePaint(true);
  }).catch((e) => {
    if (mine !== epoch) return;
    pages.set(p, 'failed');     // stays until a filter change or the page is shown again: no retry loop
    loadError = errText(e);
    total = 0;
    schedulePaint(true);
  });
}

function paint(force = false) {
  if (!el.rows) return;
  const h = el.rows.clientHeight || 600;
  const top = el.rows.scrollTop;
  const first = Math.max(0, Math.floor(top / ROW) - OVERSCAN);
  const last = Math.min(total - 1, Math.ceil((top + h) / ROW) + OVERSCAN);
  el.vs.style.height = total * ROW + 'px';
  if (total === 0) {
    fetchPage(0);     // the total is not known until a page has come back
    const none = loadError ? (/no project/i.test(loadError)
      ? 'Nothing to review yet. Extract the game on Overview first.' : loadError)
      : pages.size && [...pages.values()].every((v) => v !== 'loading') ? 'No lines match.' : '';
    const key = 'empty' + none;
    if (key !== lastKey || force) el.vs.innerHTML = none ? `<div class="empty">${esc(none)}</div>` : '';
    lastKey = key;
    return;
  }
  const mid = Math.floor((first + last) / 2 / PAGE);
  for (let p = Math.floor(first / PAGE); p <= Math.floor(last / PAGE); p++) fetchPage(p);
  for (const k of [...pages.keys()]) if (Math.abs(k - mid) > KEEP_PAGES) pages.delete(k);
  const key = `${first}:${last}`;
  if (key === lastKey && !force) return;
  lastKey = key;
  let html = '';
  for (let i = first; i <= last; i++) html += rowHtml(i);
  el.vs.innerHTML = html;
}

function schedulePaint(force = false) {
  if (force) lastKey = '';
  if (paintQueued) return;
  paintQueued = true;
  requestAnimationFrame(() => {
    paintQueued = false;
    if (visible()) paint(!lastKey);
  });
}

// forget everything fetched and start again from the filter (keep: stay at this scroll position)
function reload(keep = false) {
  epoch += 1;
  pages = new Map();
  lastKey = '';
  if (!keep) el.rows.scrollTop = 0;
  paint(true);
  schedulePreview();
}

// ------------------------------------------------------------------ counts, chips, header
function setCounts(c) {
  counts = c;
  const labels = [['all', 'All'], ['kept', 'Kept'], ['edited', 'Edited'], ['new', 'New'], ['flagged', 'Flagged'], ['offlist', 'Off-list']];
  el.chips.innerHTML = labels.map(([k, l]) =>
    `<button class="chip${k === 'kept' ? ' amber' : ''}${F.status === k ? ' sel' : ''}" data-status="${k}">` +
    `${l}${k !== 'all' && c ? ` ${num(c[k])}` : ''}</button>`).join('');
  setNavCount('g-review', c && c.kept ? `${num(c.kept)} kept` : '', 'warn');
  ctx.setSub(c ? (total !== c.all ? `${num(total)} of ${num(c.all)} lines` : `${num(c.all)} lines`) : '');
}

async function refreshCounts() {
  try {
    const r = await call('review_lines', F.status, F.scene, F.text, 0, 0);
    setCounts(r.counts);
  } catch (e) { /* the list shows its own error */ }
}

// the sidebar's "12 kept" before the page was ever opened
async function refreshNav() {
  const mine = ++navSeq;
  const cur = getState().current;
  if (!cur || cur.kind === 'unity' || !cur.has_project) { setNavCount('g-review', ''); return; }
  try {
    const r = await call('review_lines', 'all', '', '', 0, 0);
    if (mine === navSeq) setNavCount('g-review', r.counts.kept ? `${num(r.counts.kept)} kept` : '', 'warn');
  } catch (e) {
    if (mine === navSeq) setNavCount('g-review', '');
  }
}

// ------------------------------------------------------------------ rows changed in place
function patchRow(row) {
  for (const pg of pages.values()) {
    if (!Array.isArray(pg)) continue;
    const i = pg.findIndex((x) => x.id === row.id);
    if (i >= 0) pg[i] = { ...pg[i], ...row };
  }
  schedulePaint(true);
}

// ------------------------------------------------------------------ selection
async function idsBetween(a, b) {
  const lo = Math.min(a, b), hi = Math.max(a, b);
  const mine = epoch;
  const out = [];
  for (let p = Math.floor(lo / PAGE); p <= Math.floor(hi / PAGE); p++) {
    // ids come straight from each response, never from the page cache (eviction can drop pages)
    const r = await call('review_lines', F.status, F.scene, F.text, p * PAGE, PAGE);
    if (mine !== epoch) return null;
    const from = Math.max(lo, p * PAGE), to = Math.min(hi, p * PAGE + r.rows.length - 1);
    for (let i = from; i <= to; i++) out.push(r.rows[i - p * PAGE].id);
  }
  return out;
}

async function onRowClick(e) {
  const rowEl = e.target.closest('.r[data-id]');
  if (!rowEl) return;
  const i = +rowEl.dataset.i, id = rowEl.dataset.id;
  if (e.shiftKey && anchor != null) {
    const ids = await idsBetween(anchor, i);
    if (!ids) return;
    selected = e.ctrlKey || e.metaKey ? new Set([...selected, ...ids]) : new Set(ids);
    active = id;
  } else if (e.ctrlKey || e.metaKey) {
    if (selected.has(id)) selected.delete(id); else selected.add(id);
    anchor = i;
    active = selected.has(id) ? id : [...selected].pop() || null;
  } else {
    selected = new Set([id]);
    anchor = i;
    active = id;
  }
  schedulePaint(true);
  openDrawer();
}

// ------------------------------------------------------------------ drawer
const idList = () => (selected.size ? [...selected] : active ? [active] : []);

// text typed in the drawer and not saved: a refresh must not wipe it
const typing = () => {
  const ta = $('[data-edit]', el.drawer);
  return !!ta && ta.value !== ta.defaultValue;
};

function drawerEmpty() {
  setOpenLine(null);
  el.drawer.innerHTML = '<div class="multi">Pick a line to see it here. Ctrl or Shift click picks several.</div>';
}

function drawerMulti() {
  setOpenLine(null);
  el.drawer.innerHTML = `<div class="hd"><b>${num(selected.size)} lines selected</b></div>` +
    '<div class="multi">Translate them again, or flag them to come back to later.</div>' +
    '<div class="foot"><button class="btn primary" data-run data-d="again">Translate again</button><span style="flex:1"></span>' +
    '<button class="btn ghost" data-run data-d="flag" title="Flag or unflag the selected lines">Flag</button></div>';
  applyRunLock(el.drawer);
}

async function openDrawer() {
  const mine = ++detailSeq;
  if (!selected.size) return drawerEmpty();
  if (selected.size > 1) return drawerMulti();
  const id = [...selected][0];
  let d;
  try {
    d = await call('line_detail', id);
  } catch (e) {
    if (mine === detailSeq) { drawerEmpty(); toast(errText(e), 'error'); }
    return;
  }
  if (mine !== detailSeq) return;
  setOpenLine({ key: d.id, label: `Line ${d.n} is open` });
  const st = d.status;
  const chip = st === 'kept' ? '<span class="chip amber">Kept</span>' : st === 'flagged' ? '<span class="chip red">Flagged</span>'
    : st === 'new' ? '<span class="chip peony">New</span>' : `<span class="chip">${esc(st[0].toUpperCase() + st.slice(1))}</span>`;
  const rej = d.rejected
    ? `<div class="sec"><label>Rejected answer${d.why ? ', ' + esc(d.why) : ''}</label>` +
      `<div class="box rej"${trLang(d.rejected, target())}>${esc(d.rejected)}</div>` +
      '<button class="btn sm" style="margin-top:8px" data-run data-d="use">Use this answer</button></div>' : '';
  const ctxLines = (d.context || []).length
    ? '<div class="sec"><label>Before this line</label><div class="ctx">' +
      d.context.map(([s, t]) => `<div${trLang(t || s, target())}>${esc(t || s)}</div>`).join('') + '</div></div>' : '';
  el.drawer.innerHTML =
    `<div class="hd"><b>Line ${d.n}</b>${chip}<span class="faint" style="font-size:12px;margin-left:auto"${langAttr(d.scene)}>${esc(d.scene)}</span></div>` +
    (d.speaker ? `<div class="sec" style="padding-bottom:0"><label>Speaker</label><div class="box"${langAttr(d.speaker)}>${esc(d.speaker)}</div></div>` : '') +
    `<div class="sec"><label>Japanese</label><div class="box"${langAttr(d.source)}>${esc(d.source)}</div></div>` + rej +
    '<div class="sec"><label>Your translation</label><textarea class="box edit" rows="4" data-edit></textarea></div>' + OFFW(d.off) + ctxLines +
    '<div class="foot"><button class="btn primary" data-run data-d="save">Save</button>' +
    '<button class="btn" data-run data-d="again">Translate again</button>' +
    (revertable.has(d.id) ? '<button class="btn" data-run data-d="revert">Revert</button>' : '') +
    `<span style="flex:1"></span><button class="btn ghost" data-run data-d="flag" title="Flag or unflag this line">${d.flagged ? 'Unflag' : 'Flag'}</button></div>`;
  const ta = $('[data-edit]', el.drawer);
  ta.value = ta.defaultValue = d.translation;
  ta.lang = targetCode();     // what is typed here is the target language
  ta.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) { e.preventDefault(); drawerAct('save'); }
  });
  applyRunLock(el.drawer);
}

async function drawerAct(what) {
  const ids = idList();
  if (!ids.length) return;
  try {
    if (what === 'save') {
      const ta = $('[data-edit]', el.drawer);
      if (!ta) return;
      const row = await call('save_line', ids[0], ta.value);
      revertable.add(row.id);
      patchRow(row);
      toast('Saved', 'ok', 2500);
    } else if (what === 'use') {
      const row = await call('use_rejected', ids[0]);
      revertable.add(row.id);
      patchRow(row);
      toast('Using the rejected answer', 'ok', 2500);
    } else if (what === 'revert') {
      const row = await call('revert_line', ids[0]);
      revertable.delete(row.id);
      patchRow(row);
    } else if (what === 'fine') {
      const d = await call('line_detail', ids[0]);
      for (const w of d.off) await call('words_fine', w, ids);
      linesChanged();
      return;
    } else if (what === 'flag') {
      const rows = await call('toggle_flag', ids);
      rows.forEach(patchRow);
    } else if (what === 'again') {
      await call('retranslate', ids);
      toast(`Translating ${ids.length === 1 ? 'the line' : num(ids.length) + ' lines'} again`, 'info', 3500);
      go('g-translate');
      return;
    }
  } catch (e) {
    toast(errText(e), 'error');
    return;
  }
  await refreshCounts();
  if (selected.size === 1) openDrawer();
}

// ------------------------------------------------------------------ Replace all
function plural(n, one, many) { return `${num(n)} ${n === 1 ? one : many}`; }

function hitsText(r) {
  if (!r.lines && !r.names) return 'No matches';
  return [r.lines ? plural(r.lines, 'line', 'lines') : '', r.names ? plural(r.names, 'speaker name', 'speaker names') : '']
    .filter(Boolean).join(', ');
}

function schedulePreview() {
  later('preview', async () => {
    const mine = ++previewSeq;
    el.hits.classList.remove('err');
    if (!find || find === repl) { el.hits.textContent = find ? 'Nothing would change' : ''; return; }
    try {
      const r = await call('replace_preview', find, repl, F.status, F.scene, F.text);
      if (mine === previewSeq) el.hits.textContent = hitsText(r);
    } catch (e) {
      if (mine === previewSeq) { el.hits.textContent = errText(e); el.hits.classList.add('err'); }
    }
  });
}

async function replaceAll() {
  if (!find || find === repl) { toast('Type the wrong text and what it should be', 'info'); return; }
  try {
    const p = await call('replace_preview', find, repl, F.status, F.scene, F.text);
    if (!p.lines && !p.names) { toast('Nothing to replace', 'info'); return; }
    const where = [p.lines ? `${plural(p.lines, 'line', 'lines')} (${plural(p.places, 'place', 'places')})` : '',
      p.names ? plural(p.names, 'speaker name', 'speaker names') : ''].filter(Boolean).join(' and ');
    const go_ = await confirmDialog('Replace all?',
      `Change "${find}" to "${repl}" in ${where}. This only touches the lines the current filter shows. Undo replace puts the last one back.`,
      'Replace all');
    if (!go_) return;
    const r = await call('replace_all', find, repl, F.status, F.scene, F.text);
    toast(`Replaced in ${plural(r.lines, 'line', 'lines')}`, 'ok');
    afterBulk();
  } catch (e) {
    toast(errText(e), 'error');
  }
}

async function undoReplace() {
  try {
    const n = await call('undo_replace');
    toast(n ? `Put back ${plural(n, 'line', 'lines')}` : 'Nothing to undo', n ? 'ok' : 'info');
    if (n) afterBulk();
  } catch (e) {
    toast(errText(e), 'error');
  }
}

function afterBulk() {
  reload(true);
  if (selected.size === 1) openDrawer();
}

// ------------------------------------------------------------------ page
function build() {
  ctx.el.style.display = 'flex';
  ctx.el.style.flexDirection = 'column';
  ctx.el.innerHTML = '<div class="rv"><div class="rv-list">' +
    '<div class="filters"><span data-chips style="display:contents"></span>' +
    `<div class="search scene">${svg('search')}<input data-scene placeholder="Scene" aria-label="Scene"></div>` +
    `<div class="search txt">${svg('search')}<input data-text placeholder="Search lines" aria-label="Search lines"></div></div>` +
    `<div class="replace">${svg('replace').replace('<svg', '<svg style="color:var(--faint)"')}` +
    '<div class="in"><input data-find placeholder="Replace" aria-label="Text to replace"></div><span class="faint">to</span>' +
    '<div class="in"><input data-repl placeholder="with" aria-label="Replacement"></div>' +
    '<span class="hits" data-hits></span><span style="flex:1"></span>' +
    '<button class="btn sm primary" data-run data-act="replace">Replace all</button></div>' +
    '<div class="rows" data-rows><div class="vs" data-vs></div></div></div>' +
    '<div class="drawer" data-drawer></div></div>';
  el = {
    chips: $('[data-chips]', ctx.el), rows: $('[data-rows]', ctx.el), vs: $('[data-vs]', ctx.el),
    drawer: $('[data-drawer]', ctx.el), hits: $('[data-hits]', ctx.el),
    scene: $('[data-scene]', ctx.el), text: $('[data-text]', ctx.el),
    find: $('[data-find]', ctx.el), repl: $('[data-repl]', ctx.el),
  };
  drawerEmpty();
  setCounts(null);
}

function again() {
  reload(true);
  if (selected.size === 1 && !typing()) openDrawer();
}

function setStatus(s) {
  if (!STATUSES.includes(s)) s = 'all';
  F.status = s;
  setCounts(counts);
}

function filterChanged() {
  selected = new Set();
  active = null;
  anchor = null;
  detailSeq += 1;
  drawerEmpty();
  reload();
}

function wire() {
  el.rows.addEventListener('scroll', () => schedulePaint(), { passive: true });
  new ResizeObserver(() => schedulePaint()).observe(el.rows);
  el.rows.addEventListener('click', onRowClick);
  el.chips.addEventListener('click', (e) => {
    const b = e.target.closest('[data-status]');
    if (b && b.dataset.status !== F.status) { setStatus(b.dataset.status); filterChanged(); }
  });
  el.text.addEventListener('input', () => later('text', () => { F.text = el.text.value; filterChanged(); }));
  el.scene.addEventListener('input', () => later('scene', () => { F.scene = el.scene.value; filterChanged(); }));
  el.find.addEventListener('input', () => { find = el.find.value; schedulePaint(true); schedulePreview(); });
  el.repl.addEventListener('input', () => { repl = el.repl.value; schedulePreview(); });
  ctx.el.addEventListener('click', (e) => {
    const t = e.target.closest('[data-act], [data-d]');
    if (!t || t.disabled) return;
    if (t.dataset.act === 'replace') replaceAll();
    else if (t.dataset.d) drawerAct(t.dataset.d);
  });
}

function resetForGame(cur) {
  root = cur ? cur.root : null;
  F.status = 'all'; F.scene = ''; F.text = '';
  find = repl = '';
  el.scene.value = el.text.value = el.find.value = el.repl.value = '';
  el.hits.textContent = '';
  selected = new Set(); active = null; anchor = null;
  revertable.clear();
  drawerEmpty();
  total = 0; counts = null; loadError = '';
  setCounts(null);
}

registerPage('g-review', {
  mount(c) {
    ctx = c;
    const undo = document.createElement('button');
    undo.className = 'btn ghost';
    undo.dataset.run = '';
    undo.innerHTML = `${svg('undo')}Undo replace`;
    undo.addEventListener('click', undoReplace);
    c.actions.appendChild(undo);
    applyRunLock(c.actions);
    build();
    wire();
    applyRunLock(ctx.el);
    on('translate.line', (ev) => {
      if (!el.rows) return;
      const status = STATUS_MAP[ev.status];
      patchRowQuiet(ev.id, { translation: ev.translation, why: ev.why || '', ...(status ? { status } : {}) });
    });
    on('job.done', () => { if (visible() && root) again(); });
    onLinesChanged(() => { if (visible() && root) again(); });
  },
  show(c, params) {
    el.find.lang = el.repl.lang = targetCode();   // Settings may have changed it
    const cur = getState().current;
    const fresh = !cur || cur.root !== root || params.status;
    if (!cur || cur.root !== root) resetForGame(cur);
    if (params.status) { setStatus(params.status); }
    if (params.status || !root) { selected = new Set(); active = null; drawerEmpty(); }
    reload(!fresh);
  },
});

// a translate.line for a row that is on screen: new text, no refetch
function patchRowQuiet(id, fields) {
  for (const pg of pages.values()) {
    if (!Array.isArray(pg)) continue;
    const r = pg.find((x) => x.id === id);
    if (r) { Object.assign(r, fields); if (visible()) schedulePaint(true); return; }
  }
}

// sidebar count for a game that is open but whose Review page was never visited
onState(() => { if (!visible()) later('nav', refreshNav, 400); });
