// MTool export: translate MTool's text file without opening the game. A file dropped anywhere
// (the shell routes it here) waits for Translate; Choose file starts at once. One job with
// progress and a log; "Last run" remembers the file and where its translated copy went.
// File names and paths are untrusted text: esc() only.
import { call, on } from '../api.js';
import { $, errText, esc, num, svg } from '../dom.js';
import { registerPage } from '../router.js';
import { applyRunLock, getState, onState, toast } from '../shell.js';
import { LogBox } from '../log.js';

let ctx = null;
let box = null;
let stopBtn = null;
let last = null;                  // mtool_last(): {path, out_path, summary}
let picked = '';                  // a dropped export, not started yet
const run = { job: null, state: 'idle', done: 0, total: 0, path: '' };   // idle | running | done | stopped | failed
const visible = () => ctx && ctx.section.classList.contains('on');

const base = (p) => String(p || '').split(/[\\/]/).pop();

function fmtSecs(s) {
  if (s == null) return '';
  return s < 60 ? `${s.toFixed(0)} s` : `${Math.floor(s / 60)} min ${Math.round(s % 60)} s`;
}

function lastText(l) {
  const s = l.summary || {};
  const skipped = (s.src_count || 0) - (s.total_translatable || 0);
  const parts = [`<b>${esc(base(l.path))}</b>, ${num(s.src_count)} entries.`,
    `${num(s.total_translatable)} could be translated, ${num(Math.max(0, skipped))} skipped as code or file names.`];
  if (s.total_batches != null) {
    parts.push(`${num(s.batches_done)} of ${num(s.total_batches)} batches done, ${num(s.failures)} failure${s.failures === 1 ? '' : 's'}` +
      `${s.elapsed != null ? `, ${esc(fmtSecs(s.elapsed))}` : ''}.`);
  }
  return parts.join(' ');
}

function runHtml() {
  if (run.state === 'idle') return '';
  const pct = run.total ? Math.min(100, (run.done / run.total) * 100) : 0;
  const label = { running: 'Translating', done: 'Finished', stopped: 'Stopped. Progress is saved, run it again to continue.',
    failed: 'The run failed. See the log.' }[run.state];
  return `<div class="panel mt-prog"><div class="top2"><b>${esc(label)}</b>` +
    `<span class="muted">${run.total ? `${num(run.done)} of ${num(run.total)} batches` : 'starting'}</span>` +
    `<span style="flex:1"></span><span class="mtpath">${esc(base(run.path))}</span></div>` +
    `<div class="bar" style="height:10px"><i style="width:${pct.toFixed(1)}%;background:var(--peony)"></i></div></div>`;
}

function lastHtml() {
  const chip = !last ? '' : last.summary && last.summary.stopped ? '<span class="chip amber">Stopped</span>' : '<span class="chip jade">Done</span>';
  const btns = last
    ? '<button class="btn sm" data-act="open">Open output folder</button>' +
      `<button class="btn sm primary" data-run data-act="again" title="Runs the same file again. Lines already translated are kept.">Translate again</button>` : '';
  return `<div class="panel" style="margin-top:16px"><div class="ph"><h2>Last run</h2>${chip}<span style="flex:1"></span>${btns}</div>` +
    (last ? `<div class="muted" style="font-size:13px">${lastText(last)}</div>` +
      `<div class="mtpath" style="margin-top:6px">Saved as ${esc(last.out_path)}</div>`
      : '<div class="faint" style="font-size:13px">Nothing translated yet.</div>') +
    '</div>';
}

function pickedHtml() {
  if (!picked) return '';
  return `<div class="panel mt-prog"><div class="ph"><h2>Ready to translate</h2><span style="flex:1"></span>` +
    '<button class="btn sm ghost" data-act="unpick">Clear</button>' +
    '<button class="btn sm primary" data-run data-act="picked">Translate</button></div>' +
    `<div><b>${esc(base(picked))}</b></div><div class="mtpath">${esc(picked)}</div></div>`;
}

function paint() {
  $('[data-picked]', ctx.el).innerHTML = pickedHtml();
  $('[data-run-panel]', ctx.el).innerHTML = runHtml();
  $('[data-last]', ctx.el).innerHTML = lastHtml();
  stopBtn.hidden = run.state !== 'running';
  stopBtn.disabled = false;
  applyRunLock(ctx.el);
}

async function loadLast() {
  try {
    last = await call('mtool_last');
  } catch (e) {
    last = null;
  }
  if (ctx) paint();
}

async function start(path) {
  try {
    const id = await call('mtool_translate', path);
    if (id == null) return;            // the file dialog was cancelled
    if (path && path === picked) { picked = ''; paint(); }
  } catch (e) {
    toast(errText(e), 'error');
  }
}

registerPage('mtool', {
  mount(c) {
    ctx = c;
    stopBtn = document.createElement('button');
    stopBtn.className = 'btn danger';
    stopBtn.hidden = true;
    stopBtn.innerHTML = `${svg('stop')}Stop after this batch`;
    stopBtn.addEventListener('click', async () => {
      stopBtn.disabled = true;
      try { await call('stop'); } catch (e) { toast(errText(e), 'error'); stopBtn.disabled = false; }
    });
    c.actions.appendChild(stopBtn);
    c.el.innerHTML = `<div class="drop">${svg('file').replace('<svg', '<svg style="width:28px;height:28px"')}` +
      '<div><b>Drop ManualTransFile.json here</b><div class="faint" style="font-size:12.5px">or choose it. The translated copy is saved next to it.</div></div>' +
      '<span style="flex:1"></span><button class="btn primary" data-run data-act="choose">Choose file</button></div>' +
      '<div data-picked></div><div data-run-panel></div><div data-last></div><div data-log></div>';
    box = LogBox($('[data-log]', c.el));
    c.el.addEventListener('click', async (e) => {
      const t = e.target.closest('[data-act]');
      if (!t || t.disabled) return;
      if (t.dataset.act === 'choose') start(null);
      else if (t.dataset.act === 'picked' && picked) start(picked);
      else if (t.dataset.act === 'unpick') { picked = ''; paint(); }
      else if (t.dataset.act === 'again' && last) start(last.path);
      else if (t.dataset.act === 'open') {
        try { await call('open_output_folder'); } catch (err) { toast(errText(err), 'error'); }
      }
    });
    const mine = (ev) => ev.job && ev.job === run.job;
    on('job.started', (ev) => {
      if (ev.kind !== 'mtool') return;
      Object.assign(run, { job: ev.job, state: 'running', done: 0, total: 0, path: String(ev.label || '').replace(/^MTool translate:?\s*/, '') });
      box.clear();
      if (ctx) paint();
    });
    on('mtool.progress', (ev) => {
      if (!mine(ev)) return;
      Object.assign(run, { done: ev.done, total: ev.total });
      if (visible()) paint();
    });
    on('job.log', (ev) => { if (mine(ev)) box.add(ev.text, ev.level || 'normal'); });
    on('job.done', (ev) => {
      if (!mine(ev)) return;
      run.state = ev.result && ev.result.stopped ? 'stopped' : 'done';
      loadLast().then(() => { if (last) run.path = last.path; paint(); });
    });
    on('job.error', (ev) => {
      if (!mine(ev)) return;
      run.state = 'failed';
      paint();
    });
    onState(() => {
      const b = getState().busy;
      if (b && b.kind === 'mtool' && run.job !== (b.id || b.job)) {
        Object.assign(run, { job: b.id || b.job, state: 'running', done: 0, total: 0 });
        if (visible()) paint();
      }
    });
    paint();
  },
  show(c, params) {
    if (params && params.path) { picked = params.path; paint(); }
    loadLast();
  },
});
