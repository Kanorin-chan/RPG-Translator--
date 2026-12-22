// Library: the continue card, search, sort, three views and one card per remembered game.
// Everything about a game (name, path, engine label) is untrusted text: esc() in markup.
// Play is off while a game started with Play runs; a card's More menu has Set .exe, Show folder.
import { call } from '../api.js';
import { $, $$, esc, langAttr, num, pct, gameTile, svg, errText } from '../dom.js';
import { registerPage } from '../router.js';
import { addGame, applyRunLock, getState, onState, openGame, playBlocked, refresh, setExe, showFolder, toast } from '../shell.js';
import { confirmDialog, menu } from '../modal.js';

const VIEWS = ['grid', 'compact', 'list'];
const SORTS = ['recent', 'name', 'progress'];
const LAYOUT_CLS = { grid: '', compact: ' compact', list: ' list' };
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

let ctx = null;
let query = '';
let host = null;

const settings = () => getState().settings || {};
const view = () => (VIEWS.includes(settings().library_view) ? settings().library_view : 'grid');
const sort = () => (SORTS.includes(settings().library_sort) ? settings().library_sort : 'recent');

// "2026-12-21 08:07" -> "today, 08:07" / "yesterday, 08:07" / "Dec 19, 22:48"
export function fmtWhen(s) {
  const m = /^(\d{4})-(\d\d)-(\d\d)[ T](\d\d):(\d\d)/.exec(s || '');
  if (!m) return '';
  const d = new Date(+m[1], +m[2] - 1, +m[3]);
  const t = new Date();
  const days = Math.round((new Date(t.getFullYear(), t.getMonth(), t.getDate()) - d) / 86400000);
  const hm = `${m[4]}:${m[5]}`;
  if (days === 0) return `today, ${hm}`;
  if (days === 1) return `yesterday, ${hm}`;
  return `${MONTHS[+m[2] - 1]} ${+m[3]}, ${hm}`;
}

// status of a game for its chip and bar: {text, cls, color, width}
export function gameStatus(g) {
  if (g.kind === 'unity') return { chip: '', cls: '', color: 'var(--sky)', width: 0 };
  if (!g.lines) return { chip: 'Not extracted', cls: '', color: 'var(--peony)', width: 0 };
  const width = pct(g.done, g.lines);
  if (g.patched) return { chip: 'Patched', cls: 'jade', color: 'var(--jade)', width };
  if (g.done >= g.lines) return { chip: 'Translated', cls: 'jade', color: 'var(--jade)', width };
  if (g.done > 0) return { chip: 'Translating', cls: 'peony', color: 'var(--peony)', width };
  return { chip: 'Extracted', cls: '', color: 'var(--peony)', width: 0 };
}

// "Wolf RPG Editor (Data folder or .wolf archives)" -> "Wolf RPG Editor"
const shortLabel = (l) => (l || '').replace(/\s*\(.*$/, '');
const progressOf = (g) => (g.lines ? g.done / g.lines : -1);

export function arrange(games, q, by) {
  const needle = (q || '').trim().toLowerCase();
  let out = games.filter((g) => !needle || (g.name || '').toLowerCase().includes(needle));
  if (by === 'name') out = [...out].sort((a, b) => (a.name || '').localeCompare(b.name || '', 'ja'));
  else if (by === 'progress') out = [...out].sort((a, b) => progressOf(b) - progressOf(a));
  else out = [...out].sort((a, b) => ((a.opened || '') < (b.opened || '') ? 1 : -1));
  return out;
}

// Play's disabled + title attributes while a game runs
function playAttrs() {
  const why = playBlocked();
  return why ? ` disabled title="${esc(why)}"` : '';
}

function continueCard(g) {
  const st = gameStatus(g);
  const unity = g.kind === 'unity';
  const chips = [];
  if (g.patched) chips.push(`<span class="chip jade">${svg('check')}Patched</span>`);
  if (g.lines && g.done < g.lines) chips.push(`<span class="chip">${num(g.lines - g.done)} lines left</span>`);
  if (!unity && !g.lines) chips.push('<span class="chip">Not extracted</span>');
  if (unity) chips.push('<span class="chip">Translated live</span>');
  const line = unity ? 'Translated live while you play'
    : g.lines ? `${num(g.done)} of ${num(g.lines)} lines translated` : 'Open the project and extract it to begin';
  const when = fmtWhen(g.opened);
  return `<div class="continue" data-root="${esc(g.root)}">
    ${gameTile(g, 'cover', `<em>${esc(shortLabel(g.label))}</em>`)}
    <div>
      <div class="faint" style="font-size:12.5px">${when ? 'Last opened ' + esc(when) : 'Not opened yet'}</div>
      <h3${langAttr(g.name)}>${esc(g.name)}</h3>
      <div class="meta">${chips.join('')}</div>
      <div class="bar"><i style="width:${st.width}%;background:${st.color}"></i></div>
      <div class="faint" style="font-size:12.5px;margin-top:6px">${esc(line)}</div>
    </div>
    <div class="actions">
      <button class="btn go" data-act="play" style="height:40px;padding:0 20px"${playAttrs()}>${svg('play')}Play</button>
      <button class="btn" data-run data-act="open">Open project</button>
    </div></div>`;
}

function card(g) {
  const root = esc(g.root);
  if (g.missing) {
    return `<div class="card missing" data-root="${root}">
      ${gameTile(g, 'cover')}
      <div class="body"><div class="t"${langAttr(g.name)} title="${root}">${esc(g.name)}</div>
        <div class="row">Folder missing<span class="sp"></span></div>
        <div class="faint">Moved or on a drive that is not connected.</div>
        <div class="acts"><button class="btn sm" data-act="find">Find folder</button>
          <button class="btn sm ghost" data-act="remove">Remove</button></div></div></div>`;
  }
  const st = gameStatus(g);
  const unity = g.kind === 'unity';
  const label = unity ? 'Unity, translated live' : shortLabel(g.label) || 'Unknown engine';
  return `<div class="card" data-root="${root}">
    ${gameTile(g, 'cover')}
    <div class="body"><div class="t"${langAttr(g.name)} title="${root}">${esc(g.name)}</div>
      <div class="row">${esc(label)}<span class="sp"></span>${st.chip ? `<span class="chip ${st.cls}">${esc(st.chip)}</span>` : ''}</div>
      <div class="bar"><i style="width:${st.width}%;background:${st.color}"></i></div>
      <div class="acts"><button class="btn sm go" data-act="play"${playAttrs()}>Play</button>
        <button class="btn sm" data-run data-act="open">Open</button>
        <button class="btn sm ghost more" data-act="more" title="More" aria-label="More for ${esc(g.name)}">${svg('more')}</button></div></div></div>`;
}

const ADD_TILE = `<button class="card empty" data-act="add">${svg('plus')}Add a game folder
  <span style="font-size:12px">or drop one anywhere</span></button>`;

function shellMarkup() {
  const lay = (name, title, icon) =>
    `<button data-lay="${name}" title="${title}" aria-label="${title}">${icon}</button>`;
  return `<div class="lib-continue"></div>
  <div class="lib-tools"><h2>All games</h2><span class="sp" style="flex:1"></span>
    <label class="search">${svg('search')}<input type="search" placeholder="Find a game" aria-label="Find a game"></label>
    <div class="seg sortseg" role="group" aria-label="Sort">
      <button data-sort="recent">Recent</button><button data-sort="name">Name</button><button data-sort="progress">Progress</button></div>
    <div class="seg viewseg" role="group" aria-label="View">
      ${lay('grid', 'Grid', '<svg viewBox="0 0 24 24"><rect x="3" y="3" width="8" height="8" rx="2"/><rect x="13" y="3" width="8" height="8" rx="2"/><rect x="3" y="13" width="8" height="8" rx="2"/><rect x="13" y="13" width="8" height="8" rx="2"/></svg>')}
      ${lay('compact', 'Compact grid', '<svg viewBox="0 0 24 24"><rect x="3" y="3" width="5" height="5" rx="1"/><rect x="10" y="3" width="5" height="5" rx="1"/><rect x="17" y="3" width="4" height="5" rx="1"/><rect x="3" y="10" width="5" height="5" rx="1"/><rect x="10" y="10" width="5" height="5" rx="1"/><rect x="17" y="10" width="4" height="5" rx="1"/><rect x="3" y="17" width="5" height="4" rx="1"/><rect x="10" y="17" width="5" height="4" rx="1"/></svg>')}
      ${lay('list', 'List', '<svg viewBox="0 0 24 24"><path d="M8 6h13M8 12h13M8 18h13M3 6h.01M3 12h.01M3 18h.01"/></svg>')}
    </div></div>
  <div class="grid"></div>`;
}

let lastSig = '';
const sigOf = (st) => JSON.stringify([st.games, st.settings.library_view, st.settings.library_sort,
  st.running && st.running.root]);

function render() {
  if (!host) return;
  lastSig = sigOf(getState());
  const games = getState().games || [];
  const recent = arrange(games.filter((g) => !g.missing), '', 'recent')[0];
  const cont = $('.lib-continue', host);
  cont.innerHTML = recent ? continueCard(recent) : '';
  cont.dataset.root = recent ? recent.root : '';
  for (const b of $$('.sortseg button', host)) b.classList.toggle('on', b.dataset.sort === sort());
  for (const b of $$('.viewseg button', host)) b.classList.toggle('on', b.dataset.lay === view());
  const grid = $('.grid', host);
  grid.className = 'grid' + LAYOUT_CLS[view()];
  const shown = arrange(games, query, sort());
  let html = shown.map(card).join('');
  if (!shown.length && games.length) html = '<div class="lib-empty" style="grid-column:1/-1">No game matches that name.</div>';
  grid.innerHTML = html + ADD_TILE;
  applyRunLock(host);
}

async function save(patch) {
  try {
    Object.assign(settings(), patch);          // show it now; Python keeps the truth
    render();
    await call('set_settings', patch);
  } catch (e) {
    toast(errText(e), 'error');
  }
}

async function play(root) {
  try {
    await call('play', root);
  } catch (e) {
    toast(errText(e), 'error');
  }
}

// a moved game: point its entry at the new folder (its .exe and project settings come along)
async function findFolder(root) {
  try {
    const row = await call('find_folder', root, null);
    if (!row) return;
    await refresh();
    toast(`Found ${row.name}. Its .exe and project settings are kept.`, 'ok');
  } catch (e) {
    toast(errText(e), 'error');
  }
}

async function more(btn, root) {
  const g = (getState().games || []).find((x) => x.root === root);
  if (!g) return;
  const act = await menu(btn, [
    { label: 'Set the .exe Play starts…', value: 'exe' },
    { label: 'Show folder', value: 'folder' },
    { label: 'Remove from the library', value: 'remove' },
  ]);
  if (act === 'exe') setExe(root);
  else if (act === 'folder') showFolder(root);
  else if (act === 'remove' && await confirmDialog(`Remove ${g.name}?`,
    'Only the library entry goes. The game, its project and its backups stay where they are.', 'Remove')) {
    removeGame(root);
  }
}

async function removeGame(root) {
  try {
    await call('remove_game', root);
    await refresh();
  } catch (e) {
    toast(errText(e), 'error');
  }
}

function onClick(e) {
  const el = e.target.closest('[data-act]');
  const seg = e.target.closest('[data-sort],[data-lay]');
  if (seg) {
    if (seg.dataset.sort) save({ library_sort: seg.dataset.sort });
    else save({ library_view: seg.dataset.lay });
    return;
  }
  if (!el || el.disabled) return;
  const root = (el.closest('[data-root]') || {}).dataset?.root;
  const act = el.dataset.act;
  if (act === 'add') addGame(null);
  else if (act === 'play') play(root);
  else if (act === 'open') openGame(root);
  else if (act === 'find') findFolder(root);
  else if (act === 'remove') removeGame(root);
  else if (act === 'more') more(el, root);
}

registerPage('library', {
  mount(c) {
    ctx = c;
    host = c.el;
    host.innerHTML = shellMarkup();
    c.actions.innerHTML = `<button class="btn" data-top="add">${svg('plus')}Add game</button>`;
    $('[data-top=add]', c.actions).addEventListener('click', () => addGame(null));
    host.addEventListener('click', onClick);
    $('.search input', host).addEventListener('input', (e) => {
      query = e.target.value;
      render();
    });
    // repaint only when what the cards show changed (the search box is never replaced)
    onState((st) => {
      if (ctx && ctx.section.classList.contains('on') && sigOf(st) !== lastSig) render();
    });
  },
  show() {
    render();
  },
});
