// LogBox: the Log card used by Translate, MTool and Live. A Full / Normal / Less switch decides
// which lines show (a line tagged "less" shows at every setting, "full" only at Full: the same
// rule as runlog.visible). Lines go in as text, never HTML. Keeps the last 2,000 of each level,
// so 13,000 Full lines never push out the Less milestones.
//
//   const box = LogBox(containerEl, { level: 'normal' });   // level optional: settings.log_level
//   box.add('batch 3/12 · ok 38', 'normal');                // level: 'less' | 'normal' | 'full'
//   box.clear();  box.setLevel('full');  box.level();  box.destroy();
import { call } from './api.js';
import { getState, toast } from './shell.js';
import { errText } from './dom.js';

export const LOG_LEVELS = ['less', 'normal', 'full'];
const LABELS = { full: 'Full', normal: 'Normal', less: 'Less' };
const MAX = 2000;   // per level

export function lineVisible(lineLevel, setting) {
  const i = LOG_LEVELS.indexOf(lineLevel);
  const s = LOG_LEVELS.indexOf(setting);
  return i < 0 || s < 0 || i <= s;
}

export function LogBox(el, opts = {}) {
  let level = LOG_LEVELS.includes(opts.level) ? opts.level : getState().settings.log_level;
  if (!LOG_LEVELS.includes(level)) level = 'normal';
  const rings = Object.fromEntries(LOG_LEVELS.map((lv) => [lv, []]));   // level -> [{el, level}]
  const all = () => LOG_LEVELS.flatMap((lv) => rings[lv]);

  el.innerHTML = '<div class="logbox"><div class="loghead"><b>Log</b>' +
    '<span class="faint" style="font-size:12px">saved to the project folder too</span>' +
    '<span style="flex:1"></span><div class="seg logseg"></div></div><div class="console"></div></div>';
  const seg = el.querySelector('.logseg');
  const box = el.querySelector('.console');
  for (const lv of ['full', 'normal', 'less']) {
    const b = document.createElement('button');
    b.dataset.lv = lv;
    b.textContent = LABELS[lv];
    seg.appendChild(b);
  }
  const pinned = () => box.scrollHeight - box.scrollTop - box.clientHeight < 12;
  const toEnd = () => { box.scrollTop = box.scrollHeight; };

  function paintSeg() {
    for (const b of seg.children) b.classList.toggle('on', b.dataset.lv === level);
  }

  function setLevel(lv, save = false) {
    if (!LOG_LEVELS.includes(lv)) return;
    const stick = pinned();
    level = lv;
    paintSeg();
    for (const e of all()) e.el.hidden = !lineVisible(e.level, level);
    if (stick) toEnd();
    if (save) {
      getState().settings.log_level = lv;
      call('set_settings', { log_level: lv }).catch((e) => toast(errText(e), 'error'));
    }
  }

  seg.addEventListener('click', (e) => {
    const b = e.target.closest('button[data-lv]');
    if (b) setLevel(b.dataset.lv, true);
  });
  paintSeg();

  return {
    add(text, lineLevel = 'normal') {
      const stick = pinned();
      const d = document.createElement('div');
      d.className = lineLevel === 'full' ? 's' : 'l';
      d.textContent = String(text ?? '');
      d.hidden = !lineVisible(lineLevel, level);
      box.appendChild(d);
      const ring = rings[LOG_LEVELS.includes(lineLevel) ? lineLevel : 'normal'];
      ring.push({ el: d, level: lineLevel });
      while (ring.length > MAX) ring.shift().el.remove();
      if (stick) toEnd();
    },
    clear() {
      for (const lv of LOG_LEVELS) rings[lv].length = 0;
      box.textContent = '';
    },
    setLevel: (lv) => setLevel(lv, false),
    level: () => level,
    count: () => all().length,
    destroy() { el.innerHTML = ''; for (const lv of LOG_LEVELS) rings[lv].length = 0; },
  };
}
