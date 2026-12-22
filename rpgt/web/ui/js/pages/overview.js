// RPG game Overview: what opening the game said, patched warning, progress, Extract card, Patch
// card, backups; Play and a More menu (Save a copy, Show folder, Set .exe) in the top bar.
// Project numbers come from overview(); names, paths, log lines and coverage examples are
// untrusted text. It reloads only when the open game, its row or the job changed.
import { call, on } from '../api.js';
import { esc, errText, langAttr, num, pct, svg } from '../dom.js';
import { go, registerPage } from '../router.js';
import { applyRunLock, getState, handleErrorCode, isBusy, onState, playBlocked, setExe, showFolder, toast } from '../shell.js';
import { ask, confirmDialog, menu } from '../modal.js';
import { fmtWhen } from './library.js';

const NO_EXTRACT_PATCHED = 'Roll back first: the game is patched, so Extract would read the patched text as the source.';

let ctx = null;
let data = null;       // the last overview()
let loadSeq = 0;
let playBtn = null;
let lastSig = '';

const visible = () => ctx && ctx.section.classList.contains('on');
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

// "2026-12-19 22:48:03" -> "Dec 19, 22:48" (a year is added when it is not this one)
export function fmtDate(s) {
  const m = /^(\d{4})-(\d\d)-(\d\d)[ T](\d\d):(\d\d)/.exec(s || '');
  if (!m) return s || '';
  const yr = +m[1] === new Date().getFullYear() ? '' : ` ${m[1]}`;
  return `${MONTHS[+m[2] - 1]} ${+m[3]}${yr}, ${m[4]}:${m[5]}`;
}

export const appliedBackups = (backups) =>
  [...(backups || [])].filter((b) => b.status === 'applied')
    .sort((a, b) => (a.created < b.created ? 1 : -1));

const BK_CHIP = {
  applied: '<span class="chip jade">In the game</span>',
  rolled_back: '<span class="chip">Rolled back</span>',
};
const bkChip = (st) => BK_CHIP[st] || `<span class="chip amber">${esc(st || 'unknown')}</span>`;

function progressPanel(c) {
  if (!c) {
    return `<div class="panel"><div style="display:flex;align-items:center;gap:16px">
      <div><b>Nothing extracted yet</b><div class="muted" style="font-size:13px">Extract reads every line the game shows, then Translate fills them in.</div></div>
      <span style="flex:1"></span><button class="btn primary" data-run data-act="extract">Extract</button></div></div>`;
  }
  const trans = c.translatable || 0;
  const w = (n) => (c.lines ? (n / c.lines) * 100 : 0).toFixed(2);
  const seg = (n, color) => `<i style="width:${w(n)}%;background:${color}"></i>`;
  const tr = c.new
    ? `<button class="btn primary" data-run data-act="translate">Translate ${num(c.new)} new lines</button>`
    : '<button class="btn primary" data-act="translate" disabled title="Every line is already translated or kept">Translate</button>';
  const rv = `<button class="btn" data-act="review">Review${c.kept ? ` ${num(c.kept)} kept` : ''}</button>`;
  return `<div class="panel">
    <div style="display:flex;align-items:center;gap:16px">
      <div><div style="display:flex;align-items:baseline;gap:10px"><span class="big">${pct(c.done, trans)}%</span>
        <span class="muted">${num(c.done)} of ${num(trans)} lines translated</span></div></div>
      <span style="flex:1"></span>${tr}${rv}
    </div>
    <div class="bar" style="margin-top:14px;height:10px">${seg(c.ok, 'var(--jade)')}${seg(c.edited, 'var(--sky)')}${seg(c.kept, 'var(--amber)')}${seg(c.new, 'var(--peony)')}</div>
    <div class="legend"><span><i style="background:var(--jade)"></i>Translated ${num(c.ok)}</span>
      <span><i style="background:var(--sky)"></i>Edited by you ${num(c.edited)}</span>
      <span><i style="background:var(--amber)"></i>Kept ${num(c.kept)}</span>
      <span><i style="background:var(--peony)"></i>New ${num(c.new)}</span>
      <span><i style="background:var(--ink-4)"></i>Nothing to translate ${num(c.skipped)}</span></div></div>`;
}

function extractPanel(d) {
  const ex = d.extract;
  const label = ex ? 'Extract again' : 'Extract';
  const dis = d.warn_patched ? ` disabled title="${esc(NO_EXTRACT_PATCHED)}"` : '';
  const btn = `<button class="btn sm" data-run data-act="extract"${dis}>${label}</button>`;
  let body = '<div class="muted" style="font-size:13px">Not extracted yet.</div>';
  if (ex) {
    const when = fmtWhen(ex.extracted_at);
    const fresh = ex.new_since_last;
    body = `<div class="muted" style="font-size:13px">${num(ex.lines)} lines read ${esc(when || 'earlier')}.` +
      (fresh && fresh < ex.lines ? ` ${num(fresh)} of them are new since last time.` : '') + '</div>';
  }
  const cov = d.coverage || [];
  const drawn = cov.filter((r) => r.drawn);
  const hidden = cov.filter((r) => !r.drawn);
  let list = '';
  if (drawn.length) {
    list = '<div class="sub2">Not extracted, will stay Japanese</div><ul class="miss">' +
      drawn.map((r) => `<li><span class="n2">${num(r.n)}</span>${esc(r.where)}` +
        `<span class="ex"${langAttr(r.example)}>${esc(r.example)}</span></li>`).join('') + '</ul>';
  }
  if (hidden.length) {
    const n = hidden.reduce((a, r) => a + (r.n || 0), 0);
    list += `<div class="faint" style="font-size:12px;margin:8px 10px 0">${num(n)} more in ` +
      `${esc(hidden.map((r) => r.where.toLowerCase()).join(', '))}. Players never see those.</div>`;
  }
  const chip = ex ? '<span class="chip jade">Done</span>' : '<span class="chip">Not yet</span>';
  return `<div class="panel"><div class="ph"><h2>Extract</h2>${chip}<span style="flex:1"></span>${btn}</div>${body}${list}</div>`;
}

function patchPanel(d) {
  const applied = appliedBackups(d.backups);
  const c = d.counts;
  const nothing = !c || !c.done;
  let text = 'Not patched yet. Patch writes the translations into the game files, with a backup first.';
  if (applied.length) {
    const b = applied[0];
    text = `Patched ${esc(fmtDate(b.created))}, ${num(b.files)} files.` +
      (c && c.new ? ` The ${num(c.new)} new lines are not in the game yet.` : '');
  }
  const chip = d.patched ? '<span class="chip jade">Patched</span>' : '<span class="chip">Not patched</span>';
  const rb = applied.length ? '<button class="btn sm" data-run data-act="rollback">Roll back</button>' : '';
  const pt = nothing
    ? '<button class="btn sm primary" data-act="patch" disabled title="Nothing is translated yet">Patch game</button>'
    : '<button class="btn sm primary" data-run data-act="patch">Patch game</button>';
  const check = (t, warn = false) => `<div class="check${warn ? ' warn' : ''}">` +
    (warn ? '<svg viewBox="0 0 24 24"><path d="M12 9v4M12 17h.01"/><circle cx="12" cy="12" r="9"/></svg>' : svg('check')) +
    `<div>${t}</div></div>`;
  const bks = (d.backups || []).length
    ? [...d.backups].sort((a, b) => (a.created < b.created ? 1 : -1)).map((b) =>
      `<div class="bk"><span><b>${esc(fmtDate(b.created))}</b> <span class="faint">${num(b.files)} files</span></span>${bkChip(b.status)}</div>`).join('')
    : '<div class="faint" style="font-size:12.5px;margin:0 10px">No backups yet.</div>';
  return `<div class="panel"><div class="ph"><h2>Patch</h2>${chip}<span style="flex:1"></span>${rb}${pt}</div>
    <div class="muted" style="font-size:13px">${text}</div>
    <div class="sub2">Every patch</div>
    ${check('Backs up each file it changes first')}
    ${check('Reads the result back; one wrong line and nothing is written')}
    ${c && c.kept ? check(`Leaves the ${num(c.kept)} kept lines in Japanese`, true) : ''}
    <div class="sub2">Backups</div>${bks}</div>`;
}

// the open game's warning (no engine, unreadable project…) and what opening it logged
function noticeHtml() {
  const st = getState();
  const cur = st.current;
  let h = cur && cur.warning ? `<div class="callout">${svg('warn')}<span>${esc(cur.warning)}</span></div>` : '';
  const log = st.openLog || [];
  if (log.length) {
    h += `<div class="callout note"><div class="lines">${log.map((l) => `<div${langAttr(l)}>${esc(l)}</div>`).join('')}</div>` +
      '<button class="btn sm ghost" data-act="hide-log" title="Hide what opening the game said">Hide</button></div>';
  }
  return h;
}

function calloutHtml(d) {
  if (!d.warn_patched) return '';
  const applied = appliedBackups(d.backups);
  const msg = d.patched
    ? 'The game is patched. Roll back before you extract again, or the patched text is read as the source.'
    : 'The backup records could not be read, so the game may be patched. Extract is off until that is sorted out.';
  const btn = applied.length ? '<button class="btn sm" data-run data-act="rollback">Roll back</button>' : '';
  return `<div class="callout">${svg('warn')}<span>${esc(msg)}</span><span class="sp"></span>${btn}</div>`;
}

function render() {
  if (!ctx) return;
  const cur = getState().current;
  ctx.setSub(cur ? cur.label || '' : '');
  if (!data) {
    ctx.el.innerHTML = noticeHtml();
    return;
  }
  ctx.el.innerHTML = noticeHtml() + calloutHtml(data) + progressPanel(data.counts) +
    `<div class="two" style="margin-top:16px;grid-template-columns:1fr 1fr">${extractPanel(data)}${patchPanel(data)}</div>`;
  applyRunLock(ctx.el);
}

async function load() {
  const seq = ++loadSeq;
  if (!getState().current) return;
  try {
    const d = await call('overview');
    if (seq !== loadSeq) return;
    data = d;
    render();
  } catch (e) {
    if (seq === loadSeq && visible()) toast(errText(e), 'error');
  }
}

// ---- actions
async function start(name, ...args) {
  try {
    return await call(name, ...args);
  } catch (e) {
    toast(errText(e), 'error');
    return null;
  }
}

// run rollback(path, force); a refusal for changed files asks before overwriting
async function rollbackJob(path, force = false) {
  let id = null;
  const early = [];
  const handle = (ev) => {
    if (ev.code === 'changed' && !force) offerForce(path);
  };
  const offDone = on('job.done', (ev) => { if (ev.job === id) end(); });
  const off = on('job.error', (ev) => {
    if (id === null) early.push(ev);
    else if (ev.job === id) { end(); handle(ev); }
  });
  function end() { off(); offDone(); }
  id = await start('rollback', path, force);
  if (id === null) { end(); return; }
  const hit = early.find((ev) => ev.job === id);
  if (hit) { end(); handle(hit); }
}

async function offerForce(path) {
  const yes = await confirmDialog('Overwrite anyway?',
    'Some files in the game changed after the patch. Rolling back now replaces those changes with the original files.',
    'Overwrite anyway', 'danger');
  if (yes) rollbackJob(path, true);
}

async function chooseRollback() {
  const applied = appliedBackups(data && data.backups);
  if (!applied.length) {
    toast('There is no applied patch to roll back.', 'info');
    return;
  }
  let path = applied[0].path;
  if (applied.length > 1) {
    path = await ask({ title: 'Roll back which patch?', text: 'Latest first.',
      items: applied.map((b, i) => ({ label: fmtDate(b.created) + (i === 0 ? ' (latest)' : ''),
        detail: `${num(b.files)} files`, value: b.path })),
      buttons: [{ label: 'Cancel', value: null, cls: 'ghost' }] });
    if (!path) return;
  } else if (!(await confirmDialog('Roll back the patch?',
    `Puts the original files back (patched ${fmtDate(applied[0].created)}). Your translations stay in the project.`,
    'Roll back', 'primary'))) return;
  rollbackJob(path);
}

async function onClick(e) {
  const el = e.target.closest('[data-act]');
  if (!el || el.disabled) return;
  const act = el.dataset.act;
  if (act === 'extract') await start('extract');
  else if (act === 'patch') await start('patch');
  else if (act === 'rollback') chooseRollback();
  else if (act === 'translate') {
    if (await start('translate')) go('g-translate');
  } else if (act === 'review') go('g-review', { status: 'kept' });
  else if (act === 'hide-log') {
    getState().openLog = [];
    render();
  }
}

function syncPlay() {
  const why = playBlocked();
  playBtn.disabled = !!why;
  playBtn.title = why;
}

async function saveCopy() {
  try {
    const path = await call('save_project_copy', null);
    if (path) toast(`Saved a copy as ${path}`, 'ok');
  } catch (e) {
    toast(errText(e), 'error');
  }
}

async function more(btn) {
  const cur = getState().current;
  if (!cur) return;
  const noCopy = !cur.has_project ? 'Extract the game first' : isBusy() ? 'Wait until the job is done' : '';
  const act = await menu(btn, [
    { label: 'Save a copy of the project…', value: 'copy', disabled: !!noCopy, title: noCopy },
    { label: 'Show folder', value: 'folder' },
    { label: 'Set the .exe Play starts…', value: 'exe' },
  ]);
  if (act === 'copy') saveCopy();
  else if (act === 'folder') showFolder(cur.root);
  else if (act === 'exe') setExe(cur.root);
}

// what the page shows depends on these; live and provider changes do not reload it
const sigOf = (st) => {
  const c = st.current;
  const row = c && (st.games || []).find((g) => g.root === c.root);
  return JSON.stringify([c, row && [row.lines, row.done, row.patched], st.busy && st.busy.id, isBusy()]);
};

registerPage('g-overview', {
  mount(c) {
    ctx = c;
    handleErrorCode('changed');     // rollback refused: offerForce() asks instead of a toast
    c.actions.innerHTML = `<button class="btn go" data-top="play">${svg('play')}Play</button>` +
      `<button class="btn ghost more" data-top="more" title="More" aria-label="More">${svg('more')}</button>`;
    playBtn = c.actions.querySelector('[data-top=play]');
    playBtn.addEventListener('click', () => {
      const cur = getState().current;
      if (cur && !playBtn.disabled) start('play', cur.root);
    });
    const moreBtn = c.actions.querySelector('[data-top=more]');
    moreBtn.addEventListener('click', () => more(moreBtn));
    c.el.addEventListener('click', onClick);
    onState((st) => {
      syncPlay();
      if (!visible()) return;
      const sig = sigOf(st);
      if (sig === lastSig) return;
      lastSig = sig;
      load();
    });
  },
  show() {
    lastSig = sigOf(getState());
    syncPlay();
    data = null;
    render();
    load();
  },
});
