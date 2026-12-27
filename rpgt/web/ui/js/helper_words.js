// The Words tab of the helper: this game's word list. A row saves when a field changes; old lines
// change only with Fix. Works without a model (Fix then swaps what it can).
import { call, on } from './api.js';
import { $, $$, errText, esc, num } from './dom.js';
import { linesChanged } from './openline.js';
import { applyRunLock, targetCode, toast } from './shell.js';

const KINDS = ['person', 'item', 'weapon', 'place', 'skill', 'other'];
const plural = (n) => `${num(n)} line${n === 1 ? '' : 's'}`;
let list = null;            // last words_list()
let drafts = [];            // rows not saved yet: {source, target, kind}
let last = null;            // {text, undo} of the last Fix started here
let fixJob = null;
const ended = new Map();    // job id -> job.done event: a quick job ends before its id is known
let seq = 0;
let box = null, ask = null, count = null;

export function initWords(opts) {
  ({ box, ask, count } = opts);
  box.addEventListener('change', onChange);
  box.addEventListener('click', onClick);
  on('job.done', (ev) => { ended.set(ev.job, ev); ifFixed(); });
  on('job.error', (ev) => { if (ev.job === fixJob) fixDone('', false); });
}

export function resetWords() {
  seq += 1;
  list = null; drafts = []; last = null; fixJob = null;
  count(0);
  box.innerHTML = '';
}

export async function loadWords() {
  const mine = ++seq;
  try {
    const r = await call('words_list');
    if (mine !== seq) return;
    list = r;
    count(r.words.length);
    paint();
  } catch (e) {
    if (mine === seq) box.innerHTML = `<div class="ai dim">${esc(errText(e))}</div>`;
  }
}

const options = (kind) => KINDS.map((k) => `<option${k === kind ? ' selected' : ''}>${k}</option>`).join('');

function rowHtml(w, key) {
  const what = [w.off ? `${plural(w.off)} not following it` : '', w.names ? `another name in ${num(w.names)} name box${w.names === 1 ? '' : 'es'}` : ''].filter(Boolean).join(', ');
  const off = what ? `<div class="off"><span>${what}</span>` +
    `<button class="btn sm" data-run data-w="fix">Fix</button></div>` : '';
  return `<div class="wrow" data-key="${esc(key)}"><input data-f="source" value="${esc(w.source)}" lang="ja" placeholder="Japanese" aria-label="Japanese">` +
    `<input data-f="target" value="${esc(w.target)}" lang="${esc(targetCode())}" placeholder="Translation" aria-label="Translation">` +
    `<select data-f="kind" aria-label="Kind">${options(w.kind)}</select>` +
    `<button data-w="del" title="Remove" aria-label="Remove">✕</button>${off}</div>`;
}

function paint() {
  const at = focused();
  box.innerHTML = '<button class="btn" data-run data-w="find">Find names and items</button>' +
    (list.blocked ? `<div class="ai dim">${esc(list.blocked)}</div>` : '') +
    (last ? `<div class="pc done"><div>${esc(last.text)}</div>${last.undo
      ? '<div class="bt"><button class="btn sm" data-run data-w="undo">Undo</button></div>' : ''}</div>` : '') +
    `<div class="wl">${list.words.map((w) => rowHtml(w, 'w' + w.source)).join('')}${
      drafts.map((d, i) => rowHtml(d, 'd' + i)).join('')}</div>` +
    (list.words.length || drafts.length ? '' : '<div class="ai dim">No words yet. A word on this list is always translated the same way in this game.</div>') +
    '<button class="btn sm ghost" style="align-self:flex-start" data-w="add">Add a word</button>';
  applyRunLock(box);
  if (at) refocus(at);
}

// a reload while the user is in a field must not lose the field or what was typed in it
function focused() {
  const f = document.activeElement;
  const r = f && box.contains(f) && f.closest('.wrow');
  return r && f.dataset.f ? { key: r.dataset.key, f: f.dataset.f, value: f.value,
    dirty: f.tagName === 'INPUT' && f.value !== f.defaultValue, from: f.selectionStart, to: f.selectionEnd } : null;
}
const rowOf = (key) => $$('.wrow', box).find((r) => r.dataset.key === key);
function refocus(at) {
  const r = rowOf(at.key);
  const f = r && $(`[data-f="${at.f}"]`, r);
  if (!f) return;
  if (at.dirty) f.value = at.value;
  f.focus();
  if (f.setSelectionRange) f.setSelectionRange(at.from, at.to);
}

async function onChange(e) {
  const r = e.target.closest('.wrow');
  if (!r) return;
  const [source, target, kind] = ['source', 'target', 'kind'].map((f) => $(`[data-f="${f}"]`, r).value.trim());
  const key = r.dataset.key, draft = key[0] === 'd', old = draft ? '' : key.slice(1);
  if (draft) drafts[+key.slice(1)] = { source, target, kind };
  if (!source || !target) {
    if (!draft) { toast('A word needs both texts. Use ✕ to remove it.', 'info'); loadWords(); }
    return;
  }
  if (source !== old && list.words.some((w) => w.source === source)) {
    toast('This word is already on the list', 'info');
    return;
  }
  try {
    await call('words_put', source, target, kind);
    if (old && old !== source) await call('words_remove', old);
  } catch (err) {
    toast(errText(err), 'error');
    return;
  }
  if (draft) {
    drafts.splice(+key.slice(1), 1);
    for (const x of $$('.wrow', box)) {          // later drafts moved up one
      const k = x.dataset.key;
      if (k[0] === 'd' && +k.slice(1) > +key.slice(1)) x.dataset.key = 'd' + (+k.slice(1) - 1);
    }
  }
  r.dataset.key = 'w' + source;
  await new Promise((done) => setTimeout(done));      // Tab first moves the focus, then we repaint
  await loadWords();
  linesChanged();
}

async function onClick(e) {
  const b = e.target.closest('[data-w]');
  if (!b || b.disabled) return;
  const r = b.closest('.wrow'), key = r && r.dataset.key, what = b.dataset.w;
  try {
    if (what === 'find') ask('Find names and items');
    else if (what === 'add') {
      drafts.push({ source: '', target: '', kind: 'other' });
      paint();
      $('[data-f]', rowOf('d' + (drafts.length - 1))).focus();
    } else if (what === 'del') {
      if (key[0] === 'd') { drafts.splice(+key.slice(1), 1); paint(); return; }
      await call('words_remove', key.slice(1));
      await loadWords();
      linesChanged();
    } else if (what === 'fix') await fix(key.slice(1));
    else if (what === 'undo') {
      const n = await call('words_undo');
      last = { text: n ? `Undone: ${plural(n)} back as before. The word stays on the list.` : 'Nothing to undo.', undo: false };
      await loadWords();
      linesChanged();
    }
  } catch (err) {
    toast(errText(err), 'error');
  }
}

async function fix(source) {
  const p = await call('words_plan', [source]);
  if (!p.swap && !p.retry && !p.names) {
    toast('Only lines you edited yourself differ. Fix leaves those alone.', 'info');
    return;
  }
  last = null;
  fixJob = await call('words_fix', [source]);
  ifFixed();
}

function ifFixed() {
  const ev = ended.get(fixJob);
  if (ev) fixDone(report(ev.result), ev.result.fixed + ev.result.names > 0);
}

function report(r) {
  const out = [`Fixed ${plural(r.fixed)}.`];
  if (r.names) out.push(`Changed the name in the name box of ${plural(r.names)}.`);
  if (r.not_fixed.length) out.push(`${plural(r.not_fixed.length)} kept the old translation.`);
  if (r.waiting) out.push(`${plural(r.waiting)} need the model: fix them after you close the Unity game.`);
  if (r.stopped) out.push('Stopped before the end.');
  if (r.patched && (r.fixed || r.names)) out.push('Patch the game again to see it in the game.');
  return out.join(' ');
}

async function fixDone(text, undo) {
  fixJob = null;
  last = text ? { text, undo } : null;
  await loadWords();
  linesChanged();
}
