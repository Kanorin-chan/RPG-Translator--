// Small DOM helpers and the mockup's icons, shared by the shell and the pages.

export const $ = (sel, root = document) => root.querySelector(sel);
export const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];

const ESC = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };
export const esc = (v) => String(v ?? '').replace(/[&<>"']/g, (c) => ESC[c]);

const CJK = /[\u3040-\u30ff\u3400-\u9fff\uf900-\ufaff\uff66-\uff9f]/;
export const hasCJK = (s) => CJK.test(s || '');
// game names and lines: the Japanese font when the text has CJK in it
export const langAttr = (s) => (hasCJK(s) ? ' lang="ja"' : '');

// the lang attribute for a translation: Japanese when it still has kana (a kept line), else the
// target language ("Traditional Chinese" -> zh-Hant) so the right CJK font is picked
export function trLang(text, target = '') {
  if (/[\u3040-\u30ff]/.test(text || '')) return ' lang="ja"';
  const t = String(target || '').toLowerCase();
  if (t.includes('chinese')) return t.includes('simplified') ? ' lang="zh-Hans"' : ' lang="zh-Hant"';
  return langAttr(text);
}

export const num = (n) => Number(n || 0).toLocaleString('en-US');

// fn at most once per `ms`; a call inside the gap runs once at its end
export function throttle(fn, ms) {
  let last = 0, timer = 0;
  return () => {
    const wait = last + ms - Date.now();
    if (wait <= 0) { last = Date.now(); fn(); return; }
    if (!timer) timer = setTimeout(() => { timer = 0; last = Date.now(); fn(); }, wait);
  };
}
export const pct = (done, total) => (total ? Math.round((done / total) * 100) : 0);
export const errText = (e) => (e && e.message) || String(e);

// letter tiles for games without an icon file: the mockup's gradients, picked by folder path
const TILES = [['#e46f9f', '#8a4fd1'], ['#f0a35c', '#d4566a'], ['#4fb6c9', '#3d63c9'],
  ['#5bc28f', '#2f7f86'], ['#b06ad8', '#5c4bd1'], ['#e0b04f', '#c06b3a'], ['#5f9ad8', '#3a4fa8']];
const MISSING_TILE = ['#7b7a86', '#4a4955'];

export function tileBackground(key, missing = false) {
  let h = 0;
  for (const ch of String(key || '')) h = (h * 31 + ch.codePointAt(0)) >>> 0;
  const [a, b] = missing ? MISSING_TILE : TILES[h % TILES.length];
  return `linear-gradient(140deg,${a},${b})`;
}

// a game's icon (data URL from list_games) or its first letter; cls: "gi" (picker) or "cover"
export function gameTile(game, cls = 'gi', extra = '') {
  if (game.icon) return `<span class="${cls}">${extra}<img src="${esc(game.icon)}" alt=""></span>`;
  const ch = [...(game.name || '?')][0].toUpperCase();
  const font = hasCJK(ch) ? '' : ';font-family:var(--ui)';
  return `<span class="${cls}" style="background:${tileBackground(game.root, game.missing)}${font}"` +
    `${langAttr(ch)}>${esc(ch)}${extra}</span>`;
}

const PATHS = {
  library: '<rect x="3" y="3" width="7" height="7" rx="2"/><rect x="14" y="3" width="7" height="7" rx="2"/><rect x="3" y="14" width="7" height="7" rx="2"/><rect x="14" y="14" width="7" height="7" rx="2"/>',
  overview: '<path d="M3 12h4l3 8 4-16 3 8h4"/>',
  translate: '<path d="m5 8 6 6M4 14l6-6 2-3M2 5h12M7 2h1M22 22l-5-10-5 10M14 18h6"/>',
  review: '<path d="M9 11l3 3L22 4"/><path d="M21 12v7a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11"/>',
  providers: '<rect x="6" y="6" width="12" height="12" rx="2.5"/><path d="M9 2v4M15 2v4M9 18v4M15 18v4M2 9h4M2 15h4M18 9h4M18 15h4"/>',
  live: '<path d="M4.9 19.1a10 10 0 0 1 0-14.2M19.1 4.9a10 10 0 0 1 0 14.2M7.8 16.2a6 6 0 0 1 0-8.4M16.2 7.8a6 6 0 0 1 0 8.4"/><circle cx="12" cy="12" r="1.6"/>',
  file: '<path d="M14 3v5h5M5 3h9l5 5v13H5z"/>',
  settings: '<circle cx="12" cy="12" r="3"/><path d="M12 2v3M12 19v3M4.2 4.2l2.1 2.1M17.7 17.7l2.1 2.1M2 12h3M19 12h3M4.2 19.8l2.1-2.1M17.7 6.3l2.1-2.1"/>',
  chev: '<path d="m6 9 6 6 6-6"/>',
  play: '<path d="M7 4v16l13-8z" fill="currentColor"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  stop: '<rect x="6" y="6" width="12" height="12" rx="2"/>',
  check: '<path d="M20 6 9 17l-5-5"/>',
  warn: '<path d="M12 9v4M12 17h.01M10.3 3.9 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z"/>',
  search: '<circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/>',
  undo: '<path d="M3 12a9 9 0 1 0 3-6.7L3 8M3 3v5h5"/>',
  replace: '<path d="M4 7h11M4 7l3-3M4 7l3 3M20 17H9M20 17l-3-3M20 17l-3 3"/>',
  more: '<circle cx="5" cy="12" r="1.3" fill="currentColor"/><circle cx="12" cy="12" r="1.3" fill="currentColor"/><circle cx="19" cy="12" r="1.3" fill="currentColor"/>',
};

export const ICON_NAMES = Object.keys(PATHS);
export const svg = (name, cls = '') =>
  `<svg${cls ? ` class="${cls}"` : ''} viewBox="0 0 24 24">${PATHS[name] || ''}</svg>`;
