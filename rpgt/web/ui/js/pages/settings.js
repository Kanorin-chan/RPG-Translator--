// Settings: how translating behaves for every game. Edit, then Save (one set_settings call);
// the default provider has its own call. Folders are plain text (blank = the app's own folder).
import { call } from '../api.js';
import { errText, esc, svg } from '../dom.js';
import { registerPage } from '../router.js';
import { getState, onState, refresh, toast } from '../shell.js';
import { LOG_LEVELS } from '../log.js';

const LEVEL_LABEL = { full: 'Full', normal: 'Normal', less: 'Less' };
const MODE_LABEL = { dynamic: 'Any language', strict_ja: 'Japanese only' };   // get_state().modes
let ctx = null;
let form = {};            // the edited values
let saveBtn = null;
let busy = false;
const visible = () => ctx && ctx.section.classList.contains('on');
const S = () => getState().settings || {};
const provs = () => (getState().providers || {});

const KEYS = ['target_language', 'mode', 'batch_size', 'context_window', 'log_level', 'live_server_autostart', 'projects_dir', 'backups_dir'];

function load() {
  form = {};
  for (const k of KEYS) form[k] = S()[k];
  form.default_provider = provs().default || S().default_provider || '';
}

const same = () => KEYS.every((k) => form[k] === S()[k]) && form.default_provider === (provs().default || S().default_provider || '');

function paint() {
  const items = provs().items || [];
  const sel = (key, opts) => `<div class="in sel"><select data-k="${key}">${opts}</select>${svg('chev', 'chev')}</div>`;
  const langs = (getState().languages || []).map(([l]) => `<option${l === form.target_language ? ' selected' : ''}>${esc(l)}</option>`).join('');
  const pOpts = items.map((p) => `<option value="${esc(p.id)}"${p.id === form.default_provider ? ' selected' : ''}>${esc(p.label || p.id)}</option>`).join('');
  const seg = LOG_LEVELS.slice().reverse().map((l) => `<button data-level="${l}"${l === form.log_level ? ' class="on"' : ''}>${LEVEL_LABEL[l]}</button>`).join('');
  const modes = (getState().modes || []).map((m) => `<button data-mode="${esc(m)}"${m === form.mode ? ' class="on"' : ''}>${esc(MODE_LABEL[m] || m)}</button>`).join('');
  ctx.el.innerHTML = '<div class="pform setform">' +
    `<div class="field"><label>Translate into</label>${sel('target_language', langs)}</div>` +
    `<div class="field"><label>Mode</label><div class="seg">${modes}</div><div class="help">Any language also turns English or mixed lines into the target. Japanese only leaves lines without Japanese alone.</div></div>` +
    `<div class="field"><label>Lines per batch</label><div class="in"><input data-k="batch_size" type="number" min="1" max="200" value="${esc(form.batch_size)}"></div><div class="help">1 to 200. Smaller is safer for small models.</div></div>` +
    `<div class="field"><label>Lines before, as context</label><div class="in"><input data-k="context_window" type="number" min="0" max="50" value="${esc(form.context_window)}"></div><div class="help">Helps the model with who is talking.</div></div>` +
    `<div class="field"><label>Log detail</label><div class="seg">${seg}</div><div class="help">Full also lists every line as it is translated.</div></div>` +
    `<div class="field"><label>Live server</label><label class="tog"><input type="checkbox" data-k="live_server_autostart"${form.live_server_autostart ? ' checked' : ''}><span></span>Start with the app</label><div class="help">Unity games translate as soon as you press Play.</div></div>` +
    `<div class="field"><label>Default provider</label>${items.length ? sel('default_provider', pOpts) : '<div class="in ro">No providers yet</div>'}<div class="help">What translate runs use. Add or change them under Providers.</div></div>` +
    `<div class="field full"><label>Games start in</label><div class="in"><input data-k="projects_dir" value="${esc(form.projects_dir)}" placeholder="Blank: where Windows opens them" autocomplete="off"></div><div class="help">Folder pickers start here. A game's project is always saved in its own _rpgt folder.</div></div>` +
    `<div class="field full"><label>Backups folder</label><div class="in"><input data-k="backups_dir" value="${esc(form.backups_dir)}" placeholder="Blank: inside each game" autocomplete="off"></div><div class="help">Where Patch keeps the original files for Roll back.</div></div></div>`;
  sync();
}

function sync() {
  if (saveBtn) saveBtn.disabled = busy || same();
}

function read(t) {
  const k = t.dataset.k;
  if (!k) return;
  if (t.type === 'checkbox') form[k] = t.checked;
  else if (t.type === 'number') form[k] = t.value === '' ? '' : Number(t.value);
  else form[k] = t.value;
  sync();
}

async function save() {
  busy = true;
  sync();
  try {
    const patch = {};
    for (const k of KEYS) if (form[k] !== S()[k]) patch[k] = form[k];
    if (Object.keys(patch).length) {
      const s = await call('set_settings', patch);
      Object.assign(getState().settings, s);
    }
    if (form.default_provider && form.default_provider !== provs().default) await call('set_default_provider', form.default_provider);
    await refresh();
    toast('Settings saved', 'ok', 2500);
  } catch (e) {
    toast(errText(e), 'error');
  }
  busy = false;
  load();          // show what was stored (numbers are clamped)
  paint();
}

registerPage('settings', {
  mount(c) {
    ctx = c;
    saveBtn = document.createElement('button');
    saveBtn.className = 'btn primary';
    saveBtn.textContent = 'Save';
    saveBtn.addEventListener('click', save);
    c.actions.appendChild(saveBtn);
    c.el.addEventListener('input', (e) => read(e.target));
    c.el.addEventListener('change', (e) => read(e.target));
    c.el.addEventListener('click', (e) => {
      const b = e.target.closest('[data-level],[data-mode]');
      if (!b) return;
      const key = b.dataset.level ? 'level' : 'mode';
      form[key === 'level' ? 'log_level' : 'mode'] = b.dataset[key];
      for (const x of c.el.querySelectorAll(`[data-${key}]`)) x.classList.toggle('on', x === b);
      sync();
    });
    // events from elsewhere (the log switch on Translate saves log_level): follow unless editing
    let lastSig = '';
    onState(() => {
      const sig = JSON.stringify([S(), provs().items, provs().default, getState().languages, getState().modes]);
      if (sig === lastSig) return;
      lastSig = sig;
      const typing = c.el.contains(document.activeElement) && document.activeElement.matches('input,select,textarea');
      if (visible() && !busy && !typing && same()) { load(); paint(); }
    });
  },
  show() {
    load();
    paint();
  },
});
