// Translate: progress + ETA, the last 50 lines as they come in, this run's counters, the brain
// (provider + Thinking) and the log. Listens from mount on, so a run started elsewhere (Overview,
// Review's Translate again) is already here when the page opens. Game text goes in as text/esc().
import { call, on } from '../api.js';
import { esc, errText, langAttr, num, svg, trLang } from '../dom.js';
import { registerPage } from '../router.js';
import { applyRunLock, getState, onState, toast } from '../shell.js';
import { LogBox } from '../log.js';

const FEED_MAX = 50;
const RUN_KINDS = ['translate', 'retranslate'];

let ctx = null;
let box = null;                 // LogBox
let logHost = null;
let stopBtn = null;
let seq = 0;
let renderQueued = false;

const run = {
  job: null, kind: '', state: 'idle',     // idle | running | done | stopped | failed
  done: 0, total: 0, eta: null, counts: {}, thought: 0, feed: [], again: false,
};
let newLines = null;            // overview().counts.new, null until known
let noProject = false;

const visible = () => ctx && ctx.section.classList.contains('on');

function resetRun(job, kind) {
  Object.assign(run, { job, kind, state: 'running', done: 0, total: 0, eta: null, counts: {},
    thought: 0, feed: [], again: kind === 'retranslate' });
  if (box) box.clear();
}

export function fmtEta(s) {
  if (s == null || !isFinite(s)) return '';
  if (s < 45) return 'Less than a minute left';
  const m = Math.round(s / 60);
  if (m < 60) return `About ${m} min left`;
  const h = Math.floor(m / 60);
  return `About ${h} h ${m % 60} min left`;
}

function brain() {
  const { items = [], default: def } = getState().providers || {};
  const p = items.find((x) => x.id === def && x.enabled !== false) || items.find((x) => x.enabled !== false);
  return { items, p };
}

function chipFor(l) {
  const why = l.why ? esc(l.why) : '';
  if (l.status === 'kept') return `<span class="res chip amber" title="${why}">${why || 'kept'}</span>`;
  if (l.status === 'ok') return l.thought ? '<span class="res chip peony">thought, ok</span>' : '<span class="res chip jade">ok</span>';
  if (l.status === 'new') return `<span class="res chip red" title="${why}">${why || 'no answer'}</span>`;
  if (l.status === 'skipped') return '<span class="res chip">skipped</span>';
  return `<span class="res chip">${esc(l.status || '')}</span>`;
}

function feedHtml() {
  const target = getState().settings.target_language;
  return run.feed.map((l) => {
    const who = l.speaker || l.kind || '';
    const fresh = !l.shown && run.state === 'running';
    l.shown = true;
    return `<div class="ln${l.status === 'kept' ? ' kept' : ''}${fresh ? ' new' : ''}">` +
      `<div><span class="who"${langAttr(who)}>${esc(who)}</span><span class="src"${langAttr(l.source)}>${esc(l.source)}</span></div>` +
      `<div class="tr2"${trLang(l.translation, target)}>${esc(l.translation)}</div>${chipFor(l)}</div>`;
  }).join('');
}

function statusText() {
  const kind = run.again ? 'Translating again' : 'Translating';
  switch (run.state) {
    case 'running': return run.total ? kind : `${kind}, starting`;
    case 'done': return 'Finished';
    case 'stopped': return 'Stopped. The lines done so far are saved.';
    case 'failed': return 'The run failed. See the log.';
    default: return 'Ready';
  }
}

function headHtml() {
  const { p } = brain();
  const running = run.state === 'running';
  const total = run.total;
  const eta = running ? fmtEta(run.eta) : '';
  const how = p ? `${esc(p.label || p.id)}, ${num(p.concurrency || 1)} at once` : '';
  let action = '';
  if (!running) {
    if (noProject) action = '<span class="faint" style="font-size:13px">Extract the game on Overview first.</span>';
    else if (newLines) action = `<button class="btn primary" data-run data-act="translate">Translate ${num(newLines)} new lines</button>`;
    else if (newLines === 0) action = '<span class="faint" style="font-size:13px">Nothing new to translate.</span>';
  }
  const count = total || run.done
    ? `${num(run.done)} <span class="muted" style="font-size:15px;font-weight:600">of ${num(total)}</span>`
    : '<span class="muted" style="font-size:20px">-</span>';
  return `<div><div class="faint" style="font-size:12.5px">${esc(statusText())}</div>` +
    `<div class="big" style="font-size:28px">${count}</div></div>` +
    `<div class="st">${action}</div><div class="eta">${esc(eta)}${eta && how ? '<br>' : ''}${how}</div>`;
}

function statsHtml() {
  const c = run.counts || {};
  const row = (label, n, color) => `<div class="stat"><span class="muted">${label}</span><b${color ? ` style="color:var(--${color})"` : ''}>${num(n)}</b></div>`;
  return '<h2>This run</h2>' +
    row('Translated', c.ok || 0, 'jade') + row('Kept in Japanese', c.kept || 0, 'amber') +
    row('No answer, retried later', (c.failed || 0) + (c.new || 0)) +
    row('Saved by a thinking retry', run.thought, 'peony');
}

function brainHtml() {
  const { items, p } = brain();
  const st = getState().providers || {};
  const th = st.thinking || { off: 'Off', retries: 'Retries only', all: 'Every line (slow)' };
  const opts = items.filter((x) => x.enabled !== false)
    .map((x) => `<option value="${esc(x.id)}"${p && x.id === p.id ? ' selected' : ''}>${esc(x.label || x.id)}</option>`).join('');
  const sel = p
    ? `<div class="in brain-sel"><span class="dot ok"></span><select data-run data-brain aria-label="Provider">${opts}</select>${svg('chev', 'chev')}</div>`
    : '<div class="faint" style="font-size:13px">No provider is set up. Add one on the Providers page.</div>';
  const seg = Object.entries(th).map(([k, label]) =>
    `<button data-run data-think="${esc(k)}"${p && p.thinking === k ? ' class="on"' : ''}>${esc(label)}</button>`).join('');
  return '<h2 style="margin-top:18px">Brain</h2>' + `<div class="field">${sel}</div>` +
    (p ? `<div style="margin-top:10px" class="faint">Thinking</div><div class="seg wide" style="margin-top:6px">${seg}</div>` : '');
}

// one skeleton, built once; the parts are patched so the log keeps its scroll position
function build() {
  ctx.el.innerHTML = '<div class="run"><div><div class="runhead" data-head></div>' +
    '<div class="bar" style="height:10px;margin-bottom:16px"><i data-bar style="width:0;background:var(--peony)"></i></div>' +
    '<div class="feed" data-feed></div><div data-log></div></div>' +
    '<div class="panel" style="align-self:start"><div data-stats></div><div data-brain-card></div></div></div>';
  ctx.el.querySelector('[data-log]').appendChild(logHost);
}

const part = (name) => ctx.el.querySelector(`[data-${name}]`);

function paintLeft() {
  part('head').innerHTML = headHtml();
  part('bar').style.width = (run.total ? Math.min(100, (run.done / run.total) * 100) : 0).toFixed(1) + '%';
  part('feed').innerHTML = feedHtml();
  applyRunLock(part('head'));
  stopBtn.hidden = run.state !== 'running';
  stopBtn.disabled = false;
}

function paintStats() { part('stats').innerHTML = statsHtml(); }

let brainLater = false;      // a repaint waits while the provider list is open or focused
function paintBrain() {
  const b = part('brain-card');
  if (b.contains(document.activeElement) && document.activeElement.matches('select,input')) {
    brainLater = true;
    return;
  }
  brainLater = false;
  b.innerHTML = brainHtml();
  applyRunLock(b);
}

// the page repaints from state only when these changed (live ticks never reach it)
const sigOf = (st) => JSON.stringify([st.providers, st.current && st.current.root, st.busy && st.busy.id]);
let lastSig = '';

function paintAll() { paintLeft(); paintStats(); paintBrain(); }

// events can come in dozens per second: repaint once a frame
function queue() {
  if (renderQueued) return;
  renderQueued = true;
  requestAnimationFrame(() => {
    renderQueued = false;
    if (visible()) { paintLeft(); paintStats(); }
  });
}

async function loadNew() {
  const mine = ++seq;
  if (!getState().current) return;
  try {
    const o = await call('overview');
    if (mine !== seq) return;
    noProject = !o.counts;
    newLines = o.counts ? o.counts.new : null;
  } catch (e) {
    if (mine !== seq) return;
    noProject = true;
    newLines = null;
  }
  if (visible()) paintLeft();
}

async function startRun() {
  try {
    await call('translate');
  } catch (e) {
    toast(errText(e), 'error');
  }
}

async function chooseProvider(id) {
  try {
    await call('set_default_provider', id);
  } catch (e) {
    toast(errText(e), 'error');
  }
}

async function chooseThinking(mode) {
  const { p } = brain();
  if (!p || p.thinking === mode) return;
  try {
    await call('save_provider', { ...p, thinking: mode });
    p.thinking = mode;
    paintBrain();
  } catch (e) {
    toast(errText(e), 'error');
  }
}

function adopt() {
  const b = getState().busy;
  if (b && RUN_KINDS.includes(b.kind) && run.job !== (b.id || b.job)) resetRun(b.id || b.job, b.kind);
}

function listen() {
  on('job.started', (ev) => {
    if (!RUN_KINDS.includes(ev.kind)) return;
    resetRun(ev.job, ev.kind);
    queue();
  });
  const mine = (ev) => ev.job && ev.job === run.job;
  on('translate.progress', (ev) => {
    if (!mine(ev) && run.state !== 'running') resetRun(ev.job, 'translate');
    else if (!mine(ev)) return;
    Object.assign(run, { done: ev.done, total: ev.total, eta: ev.eta_s, counts: ev.counts || {} });
    queue();
  });
  on('translate.line', (ev) => {
    if (!mine(ev)) return;
    if (ev.thought) run.thought += 1;
    run.feed.unshift(ev);
    if (run.feed.length > FEED_MAX) run.feed.length = FEED_MAX;
    queue();
  });
  on('job.log', (ev) => {
    if (!mine(ev) || !box) return;
    box.add(ev.text, ev.level || 'normal');
  });
  on('job.done', (ev) => {
    if (!mine(ev)) return;
    run.state = ev.result && ev.result.stopped ? 'stopped' : 'done';
    run.eta = null;
    queue();
    loadNew();
  });
  on('job.error', (ev) => {
    if (!mine(ev)) return;
    run.state = 'failed';
    run.eta = null;
    queue();
  });
}

registerPage('g-translate', {
  mount(c) {
    ctx = c;
    stopBtn = document.createElement('button');
    stopBtn.className = 'btn danger';
    stopBtn.hidden = true;
    stopBtn.innerHTML = `${svg('stop')}Stop after this batch`;
    stopBtn.addEventListener('click', async () => {
      stopBtn.disabled = true;
      try {
        await call('stop');
      } catch (e) {
        toast(errText(e), 'error');
        stopBtn.disabled = false;
      }
    });
    c.actions.appendChild(stopBtn);
    logHost = document.createElement('div');
    box = LogBox(logHost);
    c.el.addEventListener('click', (e) => {
      const t = e.target.closest('[data-act], [data-think]');
      if (!t || t.disabled) return;
      if (t.dataset.act === 'translate') startRun();
      else if (t.dataset.think) chooseThinking(t.dataset.think);
    });
    c.el.addEventListener('change', (e) => {
      if (e.target.matches('[data-brain]')) chooseProvider(e.target.value);
    });
    c.el.addEventListener('focusout', () => setTimeout(() => { if (brainLater && visible()) paintBrain(); }, 0));
    build();
    paintAll();
    listen();
    onState((st) => {
      if (!visible() || sigOf(st) === lastSig) return;
      lastSig = sigOf(st);
      adopt();
      paintAll();
    });
  },
  show() {
    const cur = getState().current;
    ctx.setSub(cur ? cur.label || '' : '');
    lastSig = sigOf(getState());
    adopt();
    paintAll();
    loadNew();
  },
});
