// Providers: the model servers and agents that translate. List on the left; the open one on the
// right with Setup / Speed test / Fallbacks tabs. Test connection, the model list and the speed
// test all act on the SAVED profile, so they ask to save first when there are edits. The status
// dot is the last Test connection result of this session (grey until tested). Every value from a
// profile goes through esc() or .value. Kind, the agent CLIs and the speed test's request count
// come from list_providers().
import { call, on } from '../api.js';
import { $, $$, errText, esc, num, svg } from '../dom.js';
import { registerPage } from '../router.js';
import { applyRunLock, getState, onState, refresh, toast } from '../shell.js';
import { ask, confirmDialog } from '../modal.js';

const THINK_HELP = {
  off: 'Fastest. The usual choice.',
  retries: 'Thinks when a line failed its check, and only for that line.',
  all: 'Many times slower. Batches of 5.',
};
const TABS = [['setup', 'Setup'], ['speed', 'Speed test'], ['fallbacks', 'Fallbacks']];
const FIELDS = ['label', 'kind', 'style', 'thinking_off', 'base_url', 'command', 'model', 'api_key', 'thinking',
  'concurrency', 'rpm', 'enabled', 'fallback'];
const DEFAULTS = { fallback: [], concurrency: 1, rpm: 0, enabled: true };   // providers.new_provider's
const KIND_LABEL = { local: 'Local server', cloud: 'Cloud API', agent: 'Coding agent' };
const VERDICT = { bad: 'slower', stopped: 'stopped' };

let ctx = null;
let sel = '';                    // open profile id
let draft = null;                // the open profile as edited
let tab = 'setup';
const conn = {};                 // id -> {ok, message, ms} from Test connection this session
const models = {};               // id -> {list} | {error} | {loading}
const run = { job: null, pid: '', levels: [], pending: '' };   // the speed test of this page
let testing = false;

const visible = () => ctx && ctx.section.classList.contains('on');
const items = () => (getState().providers && getState().providers.items) || [];
const saved = () => items().find((p) => p.id === sel) || null;
const defaultId = () => (getState().providers || {}).default || '';
const servers = () => (getState().providers || {}).servers || [];   // [{name, style, thinking_off}]
const lists = () => getState().providers || {};                       // kinds, agent_styles, http_styles
const clone = (v) => JSON.parse(JSON.stringify(v));
const val = (o, k) => o[k] ?? (k in DEFAULTS ? DEFAULTS[k] : '');

function fromRow(row) {
  const d = {};
  for (const k of FIELDS) d[k] = clone(val(row, k));
  return { ...d, id: row.id, server: row.server };
}

function dirty() {
  const s = saved();
  if (!s || !draft) return false;
  return FIELDS.some((k) => JSON.stringify(val(draft, k)) !== JSON.stringify(val(s, k)));
}

// the Runs on name for a style + thinking lever (a server list entry, else the first of its style)
function serverOf(d) {
  const s = servers().find((x) => x.style === d.style && x.thinking_off === d.thinking_off) ||
    servers().find((x) => x.style === d.style);
  return s ? s.name : '';
}

// a kind change keeps a style that kind can use, like the classic page
function setKind(kind) {
  const agents = lists().agent_styles || [];
  const https = lists().http_styles || [];
  draft.kind = kind;
  if (kind === 'agent' && !agents.includes(draft.style) && agents.length) draft.style = agents[0];
  else if (kind !== 'agent' && !https.includes(draft.style) && https.length) draft.style = https[0];
  draft.server = kind === 'agent' ? draft.style : serverOf(draft);
}

const isAgent = () => draft && draft.kind === 'agent';

// ------------------------------------------------------------------ list
function dotClass(id) {
  const c = conn[id];
  return c ? (c.ok ? 'ok' : 'bad') : '';
}

function subText(p) {
  const c = conn[p.id];
  if (c && !c.ok) return 'Offline';
  const off = p.enabled === false ? ', off' : '';
  if (p.kind === 'agent') return `Agent, ${p.style}${off}`;
  const at = p.concurrency > 1 ? `, ${num(p.concurrency)} at once` : '';
  return `${p.server}${at}${off}`;
}

const ICONS = {
  agent: '<path d="m4 17 6-6-6-6M12 19h8"/>',
  cloud: '<path d="M7 18a4 4 0 0 1-.6-7.96A6 6 0 0 1 18 9.5 4.3 4.3 0 0 1 17.5 18z"/>',
};

function paintList() {
  const el = $('[data-list]', ctx.el);
  const def = defaultId();
  el.innerHTML = items().map((p) => {
    const icon = ICONS[p.kind] ? `<svg viewBox="0 0 24 24">${ICONS[p.kind]}</svg>` : svg('providers');
    return `<button class="pv${p.id === sel ? ' on' : ''}" data-pick="${esc(p.id)}">` +
      `<span class="ic">${icon}</span><div><b>${esc(p.label || p.id)}</b><span>${esc(subText(p))}</span></div>` +
      `<span class="dot ${dotClass(p.id)}" title="${conn[p.id] ? esc(conn[p.id].message) : 'Not tested yet'}"></span></button>`;
  }).join('') + (items().length ? '' : '<div class="note">No providers yet. Add one.</div>') +
    (def ? `<div class="note">Translating with ${esc((items().find((p) => p.id === def) || {}).label || def)}. ` +
      'Change it from the bar on any game page.</div>' : '');
}

// ------------------------------------------------------------------ detail
function statusChip() {
  const c = conn[sel];
  if (testing) return '<span class="chip amber"><span class="dot busy"></span>Testing…</span>';
  if (!c) return '<span class="chip">Not tested</span>';
  return c.ok ? '<span class="chip jade"><span class="dot ok"></span>Online</span>'
    : `<span class="chip red" title="${esc(c.message)}"><span class="dot bad"></span>Offline</span>`;
}

function infoText() {
  const c = conn[sel];
  if (c) return c.ok ? `${c.message}${c.ms ? `, ${num(c.ms)} ms` : ''}` : c.message;
  const s = saved();
  return s ? s.describe : '';
}

function paintHead() {
  const s = saved();
  const el = $('[data-head]', ctx.el);
  if (!s) { el.innerHTML = ''; return; }
  const isDef = defaultId() === s.id;
  el.innerHTML = `<h2 class="name" title="${esc(s.label || s.id)}">${esc(s.label || s.id)}</h2>` +
    `<span data-status>${statusChip()}</span>` +
    (isDef ? '<span class="chip peony">Default</span>' : '') +
    `<span class="info" data-info title="${esc(infoText())}">${esc(infoText())}</span><span style="flex:1"></span>` +
    '<span class="chip amber" data-unsaved hidden>Unsaved changes</span>' +
    (isDef ? '' : '<button class="btn sm ghost" data-act="default">Use for translating</button>') +
    '<button class="btn sm ghost" data-act="duplicate">Duplicate</button>' +
    '<button class="btn sm ghost" data-act="delete">Delete</button>' +
    `<button class="btn sm" data-act="test"${testing ? ' disabled' : ''}>Test connection</button>` +
    '<button class="btn sm primary" data-act="save" disabled>Save</button>';
  syncDirty();
}

function syncDirty() {
  const d = dirty();
  const b = $('[data-act="save"]', ctx.el);
  if (b) b.disabled = !d;
  const u = $('[data-unsaved]', ctx.el);
  if (u) u.hidden = !d;
}

function modelsHelp() {
  const m = models[sel];
  if (!m || m.loading) return 'Looking for models…';
  if (m.error) return `Could not list models: ${esc(m.error)}`;
  const n = m.list.length;
  return `${n} model${n === 1 ? '' : 's'} on this server. <a href="#" data-act="models" style="color:var(--sky)">Refresh</a>`;
}

// free text with the server's list as suggestions: a run needs a model name
const modelOptions = () => ((models[sel] && models[sel].list) || []).map((x) => `<option value="${esc(x)}"></option>`).join('');

function modelField() {
  return `<div class="in"><input data-f="model" list="pv-models" value="${esc(draft.model)}" placeholder="Type or pick a model"` +
    ` autocomplete="off" spellcheck="false" aria-label="Model"><datalist id="pv-models">${modelOptions()}</datalist></div>`;
}

function thinkingCards() {
  const th = (getState().providers || {}).thinking || {};
  return Object.entries(th).map(([k, label]) =>
    `<button class="choice${draft.thinking === k ? ' on' : ''}" data-think="${esc(k)}"><b>${esc(label)}</b>` +
    `<span>${esc(THINK_HELP[k] || '')}</span></button>`).join('');
}

function setupHtml() {
  const chev = svg('chev', 'chev');
  const kind = '<div class="field"><label>Kind</label><div class="in sel"><select data-f="kind" aria-label="Kind">' +
    (lists().kinds || []).map((k) => `<option value="${esc(k)}"${k === draft.kind ? ' selected' : ''}>${esc(KIND_LABEL[k] || k)}</option>`).join('') +
    `</select>${chev}</div></div>`;
  const runsOn = isAgent()
    ? '<div class="field"><label>Runs on</label><div class="in sel"><select data-f="style" aria-label="Runs on">' +
      (lists().agent_styles || []).map((st) => `<option${st === draft.style ? ' selected' : ''}>${esc(st)}</option>`).join('') +
      `</select>${chev}</div><div class="help">The coding agent's command line. It decides for itself how long it thinks.</div></div>`
    : '<div class="field"><label>Runs on</label><div class="in sel"><select data-f="server" aria-label="Runs on">' +
      servers().map((s) => `<option${s.name === draft.server ? ' selected' : ''}>${esc(s.name)}</option>`).join('') +
      `</select>${svg('chev', 'chev')}</div><div class="help">Decides how thinking is switched on and off.</div></div>`;
  const where = isAgent()
    ? `<div class="field full"><label>Command</label><div class="in"><input data-f="command" value="${esc(draft.command)}" placeholder="Blank: find it on the PATH" autocomplete="off"></div></div>`
    : `<div class="field full"><label>Address</label><div class="in"><input data-f="base_url" value="${esc(draft.base_url)}" placeholder="127.0.0.1:8000/v1" autocomplete="off"></div></div>`;
  const key = isAgent() ? '' :
    '<div class="field"><label>API key</label><div class="in"><input data-f="api_key" value="' + esc(draft.api_key) +
    `" placeholder="${draft.kind === 'local' ? 'Not needed for a local server' : 'Paste your key'}" autocomplete="off" spellcheck="false"></div>` +
    '<div class="help">Shown cut short. Type a new one to replace it.</div></div>';
  const think = isAgent() ? '' :
    `<div class="field full"><label>Thinking</label><div class="choices">${thinkingCards()}</div></div>`;
  const num_ = (f, label, min, help) => `<div class="field"><label>${label}</label><div class="in"><input data-f="${f}" type="number"` +
    ` min="${min}" value="${esc(draft[f])}"></div><div class="help">${help}</div></div>`;
  return '<div class="pform">' +
    `<div class="field"><label>Name</label><div class="in"><input data-f="label" value="${esc(draft.label)}" autocomplete="off"></div></div>` +
    kind + runsOn + where +
    `<div class="field"><label>Model</label>${modelField()}<div class="help" data-models-help>${modelsHelp()}</div></div>` +
    key + think +
    num_('concurrency', 'Lines at once', 1, 'Requests sent in parallel. The speed test finds the best value.') +
    num_('rpm', 'Requests per minute', 0, '0 = no limit.') +
    `<div class="field"><label>Use</label><label class="tog"><input type="checkbox" data-f="enabled"${draft.enabled !== false ? ' checked' : ''}>` +
    '<span></span>Enabled</label><div class="help">When off, it is skipped as a fallback.</div></div>' +
    '</div>';
}

function chartHtml(levels, best, live) {
  const max = Math.max(...levels.map((l) => l.lines_per_sec || 0), 0.001);
  const cols = levels.map((l, i) => {
    const h = Math.max(4, Math.round(((l.lines_per_sec || 0) / max) * 95));
    const isBest = !live && best && l.n === best;
    const dead = l.verdict && l.verdict !== 'good';
    const label = (i === 0 ? `${l.n} at once` : `${l.n}`) + (isBest ? ', picked' : dead ? `, ${VERDICT[l.verdict] || l.verdict}` : '');
    return `<div class="col${isBest ? ' best' : ''}${dead ? ' dead' : ''}"><span class="v">${esc((l.lines_per_sec || 0).toFixed(1))}</span>` +
      `<div class="b" style="height:${h}%"></div><small>${esc(label)}</small></div>`;
  }).join('');
  return `<div class="speed${live ? ' live' : ''}" style="grid-template-columns:repeat(${Math.max(levels.length, 1)},1fr)">${cols}</div>`;
}

function speedHtml() {
  const s = saved();
  const mine = run.job && run.pid === sel;
  const st = s.speed_test;
  const levels = mine ? run.levels : st ? st.levels || [] : [];
  const best = st && st.best;
  const head = '<div style="display:flex;align-items:center;gap:10px;margin-bottom:4px"><h2 style="margin:0">Speed test</h2>' +
    `<span class="faint" style="font-size:12.5px">for ${esc(s.label || s.id)} only${st && !mine ? `, run ${esc(st.date)}` : ''}</span><span style="flex:1"></span>` +
    (mine ? '<button class="btn sm danger" data-act="stop-speed">Stop</button>'
      : `<button class="btn sm" data-run data-act="speed">${st ? 'Run again' : 'Run speed test'}</button>`) + '</div>';
  let body;
  if (!levels.length) {
    body = mine ? '<div class="faint" style="padding:30px 0;text-align:center">Starting…</div>'
      : '<div class="faint" style="padding:26px 0;text-align:center;font-size:13px">No speed test yet. It tries 1, 2, 4 … lines at once and finds how many this server handles without slowing down.</div>';
  } else {
    const cur = s.concurrency || 1;
    const note = mine ? `Testing, ${num(levels.length)} level${levels.length === 1 ? '' : 's'} so far…`
      : best ? `Lines per second at each setting. ${num(best)} at once is the fastest this server handled without slowing down. Using ${num(cur)} at once now.`
        : 'Lines per second at each setting. No setting did better than the first.';
    const apply = !mine && best
      ? `<button class="btn sm primary" data-act="apply"${best === cur ? ' disabled title="Already in use"' : ''}>${best === cur ? `Using ${num(best)} at once` : `Use ${num(best)} at once`}</button>` : '';
    body = chartHtml(levels, best, mine) + '<div style="display:flex;align-items:center;gap:12px;margin-top:10px">' +
      `<div class="faint" style="font-size:12.5px;flex:1">${esc(note)}</div>${apply}</div>`;
  }
  return `<div class="panel">${head}${body}</div>`;
}

function fallbackHtml() {
  const list = draft.fallback;
  const label = (id) => { const p = items().find((x) => x.id === id); return p ? p.label || p.id : id; };
  const rows = list.map((id, i) => `<div class="it"><span class="ord">${i + 1}</span><span class="nm">${esc(label(id))}</span>` +
    `<button class="btn sm ghost" data-fb="up" data-i="${i}"${i === 0 ? ' disabled' : ''} aria-label="Move up">Up</button>` +
    `<button class="btn sm ghost" data-fb="down" data-i="${i}"${i === list.length - 1 ? ' disabled' : ''} aria-label="Move down">Down</button>` +
    `<button class="btn sm ghost" data-fb="del" data-i="${i}" aria-label="Remove">Remove</button></div>`).join('');
  const free = items().filter((p) => p.id !== sel && !list.includes(p.id));
  const add = free.length
    ? '<div class="in sel" style="max-width:300px;margin-top:12px"><select data-fb-add aria-label="Add a fallback"><option value="">Add a fallback…</option>' +
      free.map((p) => `<option value="${esc(p.id)}">${esc(p.label || p.id)}</option>`).join('') + `</select>${svg('chev', 'chev')}</div>` : '';
  return '<div class="panel"><h2 style="margin:0 0 4px">Fallbacks</h2>' +
    '<div class="faint" style="font-size:12.5px;margin-bottom:12px">When this provider fails a request, these are tried in this order.</div>' +
    `<div class="fb">${rows || '<div class="faint" style="font-size:13px">No fallbacks. A failure goes straight to the error.</div>'}</div>${add}</div>`;
}

function paintBody() {
  const body = $('[data-body]', ctx.el);
  if (!draft) { body.innerHTML = ''; return; }
  body.innerHTML = tab === 'setup' ? setupHtml() : tab === 'speed' ? speedHtml() : fallbackHtml();
  for (const b of $$('[data-tab]', ctx.el)) b.classList.toggle('on', b.dataset.tab === tab);
  applyRunLock(body);
}

let lastSig = '';
let pendingRepaint = false;
function paintAll() {
  lastSig = signature();
  pendingRepaint = false;
  paintList();
  const has = !!saved();
  $('[data-detail]', ctx.el).hidden = !has;
  $('[data-empty]', ctx.el).hidden = has;
  if (!has) return;
  paintHead();
  paintBody();
  applyRunLock(ctx.el);
  loadModels();
}

// ------------------------------------------------------------------ models
async function loadModels(force = false) {
  const id = sel;
  if (!id || (models[id] && !force)) return;
  models[id] = { loading: true };
  try {
    models[id] = { list: await call('list_models', id) };
  } catch (e) {
    models[id] = { error: errText(e) };
  }
  if (visible() && sel === id && tab === 'setup' && draft) {   // the field itself is never replaced
    const list = $('#pv-models', ctx.el);
    const help = $('[data-models-help]', ctx.el);
    if (list) list.innerHTML = modelOptions();
    if (help) help.innerHTML = modelsHelp();
  }
}

async function refreshModels() {
  if (!(await savedFirst('The model list'))) return;
  models[sel] = undefined;
  loadModels();
}

// ------------------------------------------------------------------ state
function signature() {
  return JSON.stringify([items(), defaultId(), servers(), (getState().providers || {}).thinking]);
}

function sync() {
  const list = items();
  if (!list.some((p) => p.id === sel)) {
    sel = list.some((p) => p.id === defaultId()) ? defaultId() : list[0] ? list[0].id : '';
    draft = null;
  }
  const s = saved();
  if (s && (!draft || draft.id !== s.id || !dirty())) draft = fromRow(s);
  if (!s) draft = null;
}

async function choose(id) {
  if (id === sel) return;
  if (dirty()) {
    const r = await ask({ title: 'Save your changes?', text: `${(saved().label || sel)} has changes that are not saved.`,
      buttons: [{ label: 'Cancel', value: null, cls: 'ghost' }, { label: 'Discard', value: 'discard' },
        { label: 'Save', value: 'save', cls: 'primary' }] });
    if (!r) return;
    if (r === 'save' && !(await save())) return;
  }
  sel = id;
  draft = null;
  sync();
  paintAll();
}

async function save() {
  if (!draft) return false;
  const out = { id: draft.id };
  for (const k of FIELDS) out[k] = draft[k];
  try {
    await call('save_provider', out);
    await refresh();
    sync();
    paintAll();
    toast('Saved', 'ok', 2500);
    return true;
  } catch (e) {
    toast(errText(e), 'error');
    return false;
  }
}

// Test, models and speed test use the saved profile: ask before running them over unsaved edits
async function savedFirst(what) {
  if (!dirty()) return true;
  const r = await ask({ title: 'Save first?', text: `${what} uses the saved settings, and this provider has changes that are not saved.`,
    buttons: [{ label: 'Cancel', value: false, cls: 'ghost' }, { label: 'Save and continue', value: true, cls: 'primary' }] });
  return r === true && (await save());
}

async function test() {
  if (!(await savedFirst('Test connection'))) return;
  const id = sel;
  testing = true;
  paintHead();
  try {
    conn[id] = await call('test_connection', id);
    if (conn[id].ok) models[id] = undefined;
  } catch (e) {
    conn[id] = { ok: false, message: errText(e), ms: 0 };
  }
  testing = false;
  paintList();
  if (sel === id) { paintHead(); if (conn[id].ok) loadModels(); }
  toast(conn[id].ok ? `${conn[id].message}` : `Could not connect: ${conn[id].message}`, conn[id].ok ? 'ok' : 'error', 5000);
}

async function addProvider() {
  try {
    const row = await call('add_provider');
    await refresh();
    sel = row.id;
    draft = null;
    tab = 'setup';
    sync();
    paintAll();
  } catch (e) {
    toast(errText(e), 'error');
  }
}

async function duplicate() {
  try {
    const row = await call('duplicate_provider', sel);
    await refresh();
    sel = row.id;
    draft = null;
    sync();
    paintAll();
  } catch (e) {
    toast(errText(e), 'error');
  }
}

async function remove() {
  const s = saved();
  if (!s) return;
  const ok = await confirmDialog(`Delete ${s.label || s.id}?`,
    'It is removed from the list and from the fallbacks of other providers. Games and projects are not touched.', 'Delete', 'danger');
  if (!ok) return;
  try {
    await call('delete_provider', s.id);
    delete conn[s.id];
    delete models[s.id];
    await refresh();
    sel = '';
    draft = null;
    sync();
    paintAll();
  } catch (e) {
    toast(errText(e), 'error');
  }
}

async function makeDefault() {
  try {
    await call('set_default_provider', sel);
    await refresh();
  } catch (e) {
    toast(errText(e), 'error');
  }
}

async function startSpeed() {
  if (!(await savedFirst('The speed test'))) return;
  const s = saved();
  if (s.kind !== 'local' && !(await confirmDialog('Run the speed test?',
    `It sends up to ${num(lists().max_requests)} small requests to ${s.label || s.id}, a ` +
    `${s.kind === 'agent' ? 'coding agent' : 'cloud provider'}. That may cost money or usage and can trigger rate limits.`,
    'Run speed test'))) return;
  run.pending = sel;
  run.pid = sel;
  run.levels = [];
  try {
    await call('speed_test', sel);
  } catch (e) {
    run.pending = '';
    run.pid = '';
    toast(errText(e), 'error');
  }
}

async function applySpeed() {
  try {
    const n = await call('apply_speed', sel);
    toast(`Using ${num(n)} at once`, 'ok', 3000);
    await refresh();
    sync();
    paintAll();
  } catch (e) {
    toast(errText(e), 'error');
  }
}

async function stopSpeed() {
  try { await call('stop'); } catch (e) { toast(errText(e), 'error'); }
}

// ------------------------------------------------------------------ events from the page
function onInput(e) {
  const f = e.target.dataset && e.target.dataset.f;
  if (!f || !draft) return;
  if (f === 'server') {
    draft.server = e.target.value;
    const lever = servers().find((s) => s.name === draft.server);
    if (lever) Object.assign(draft, { style: lever.style, thinking_off: lever.thinking_off });
  } else if (f === 'kind') {
    if (draft.kind === e.target.value) return;
    setKind(e.target.value);
    paintBody();             // Runs on, Address / Command, key and Thinking follow the kind
  } else if (f === 'style') {
    draft.style = draft.server = e.target.value;
  } else if (e.target.type === 'checkbox') {
    draft[f] = e.target.checked;
  } else if (e.target.type === 'number') {
    draft[f] = e.target.value === '' ? '' : Number(e.target.value);
  } else {
    draft[f] = e.target.value;
  }
  syncDirty();
}

function onClick(e) {
  const pick = e.target.closest('[data-pick]');
  if (pick) { choose(pick.dataset.pick); return; }
  const tabBtn = e.target.closest('[data-tab]');
  if (tabBtn) { tab = tabBtn.dataset.tab; paintBody(); return; }
  const think = e.target.closest('[data-think]');
  if (think && draft) {
    draft.thinking = think.dataset.think;
    for (const b of $$('[data-think]', ctx.el)) b.classList.toggle('on', b === think);
    syncDirty();
    return;
  }
  const fb = e.target.closest('[data-fb]');
  if (fb && draft) {
    const i = +fb.dataset.i, l = draft.fallback;
    if (fb.dataset.fb === 'del') l.splice(i, 1);
    else if (fb.dataset.fb === 'up' && i > 0) [l[i - 1], l[i]] = [l[i], l[i - 1]];
    else if (fb.dataset.fb === 'down' && i < l.length - 1) [l[i + 1], l[i]] = [l[i], l[i + 1]];
    paintBody();
    syncDirty();
    return;
  }
  const act = e.target.closest('[data-act]');
  if (!act || act.disabled) return;
  const a = act.dataset.act;
  if (a === 'models') { e.preventDefault(); refreshModels(); }
  else if (a === 'save') save();
  else if (a === 'test') test();
  else if (a === 'duplicate') duplicate();
  else if (a === 'delete') remove();
  else if (a === 'default') makeDefault();
  else if (a === 'speed') startSpeed();
  else if (a === 'stop-speed') stopSpeed();
  else if (a === 'apply') applySpeed();
}

function onChange(e) {
  if (e.target.matches('[data-fb-add]') && e.target.value && draft) {
    draft.fallback.push(e.target.value);
    paintBody();
    syncDirty();
  } else if (e.target.dataset && e.target.dataset.f) {
    onInput(e);
  }
}

function listen() {
  on('job.started', (ev) => {
    if (ev.kind !== 'speed_test') return;
    run.job = ev.job;
    run.pid = run.pending || run.pid;
    run.levels = [];
    if (visible() && tab === 'speed') paintBody();
  });
  on('speed.level', (ev) => {
    if (ev.job !== run.job) return;
    run.levels.push(ev);
    if (visible() && tab === 'speed' && sel === run.pid) paintBody();
  });
  const finished = (ev) => {
    if (ev.job !== run.job) return;
    run.job = null;
    run.pending = '';
    if (ev.type === 'job.done' && ev.result && ev.result.stopped) {
      toast('Speed test stopped. Nothing was saved: the last full result stays.', 'info', 5000);
    }
    if (visible()) paintAll();
  };
  on('job.done', finished);
  on('job.error', finished);
}

registerPage('providers', {
  mount(c) {
    ctx = c;
    const add = document.createElement('button');
    add.className = 'btn';
    add.innerHTML = `${svg('plus')}Add provider`;
    add.addEventListener('click', addProvider);
    c.actions.appendChild(add);
    c.el.classList.add('provgrid');
    c.el.innerHTML = '<div class="plist" data-list></div><div class="pcol">' +
      '<div data-empty hidden class="faint" style="padding:30px 0">No provider selected.</div>' +
      '<div data-detail hidden><div class="dhead" data-head></div>' +
      `<div class="tabs">${TABS.map(([k, l]) => `<button data-tab="${k}">${l}</button>`).join('')}</div>` +
      '<div data-body></div></div></div>';
    c.el.addEventListener('click', onClick);
    c.el.addEventListener('input', onInput);
    c.el.addEventListener('change', onChange);
    c.el.addEventListener('focusin', (e) => { if (e.target.matches('[data-f="api_key"]')) e.target.select(); });
    listen();
    // live.status ticks every few seconds: repaint only when providers changed, never under the cursor
    const typing = () => ctx.el.contains(document.activeElement) && document.activeElement.matches('input,select,textarea');
    onState(() => {
      if (!visible() || signature() === lastSig) return;
      if (typing()) { pendingRepaint = true; return; }
      sync();
      paintAll();
    });
    c.el.addEventListener('focusout', () => setTimeout(() => {
      if (pendingRepaint && visible() && !typing()) { sync(); paintAll(); }
    }, 0));
  },
  show() {
    sync();
    paintAll();
  },
});
