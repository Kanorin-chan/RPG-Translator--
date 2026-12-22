// The views. Each is a <section class="view"> with its own top bar (title, sub, status chips,
// actions) and a scrolling .content. A page module registers itself:
//   registerPage('library', { mount(ctx) {}, show(ctx, params) {}, hide(ctx) {} })
// mount runs once, before the first show; ctx = { name, el (.content), actions (top bar, right),
// top, section, setTitle(text), setSub(text) }. A view with no page shows a placeholder.
import { $, esc, langAttr } from './dom.js';

// kind: a game page, shown only while a game of that kind is open; fill: no padding, full height
export const VIEWS = {
  library: { title: 'All games' },
  'g-overview': { title: 'Overview', kind: 'rpg' },
  'g-translate': { title: 'Translate', kind: 'rpg' },
  'g-review': { title: 'Review', kind: 'rpg', fill: true },
  'u-overview': { title: 'Overview', kind: 'unity' },
  'u-lines': { title: 'Lines seen', kind: 'unity', fill: true },
  providers: { title: 'Providers', sub: 'The model servers and agents that translate' },
  live: { title: 'Live server', sub: 'for Unity games with XUnity' },
  mtool: { title: 'MTool export', sub: "Translate MTool's text file without opening the game" },
  settings: { title: 'Settings' },
};

const pages = {};
const ctxs = {};
const routeFns = new Set();
let cur = null;
let guard = (name) => name;   // the shell redirects game pages when no such game is open

export function registerPage(name, page) {
  if (!(name in VIEWS)) throw new Error('Unknown view: ' + name);
  pages[name] = page;
}

export const current = () => cur;
export const view = (name) => ctxs[name];
export const setGuard = (fn) => { guard = fn; };

export function onRoute(fn) {
  routeFns.add(fn);
  return () => routeFns.delete(fn);
}

function makeCtx(name, section) {
  return {
    name, section,
    el: $('.content', section),
    top: $('.top', section),
    actions: $('.acts', section),
    setTitle(text) { $('h1', section).textContent = text; },
    setSub(text) {
      const s = $('.sub', section);
      s.textContent = text || '';
      if (langAttr(text)) s.setAttribute('lang', 'ja'); else s.removeAttribute('lang');
    },
    mounted: false,
  };
}

export function initRouter(main) {
  for (const [name, v] of Object.entries(VIEWS)) {
    const s = document.createElement('section');
    s.className = 'view' + (v.fill ? ' fill' : '');
    s.dataset.view = name;
    s.innerHTML = `<header class="top"><div class="tools"></div><h1>${esc(v.title)}</h1>` +
      `<span class="sub">${esc(v.sub || '')}</span><span class="sp"></span>` +
      '<div class="status"></div><div class="acts"></div></header><div class="content"></div>';
    main.appendChild(s);
    ctxs[name] = makeCtx(name, s);
  }
}

function safely(what, fn) {
  try {
    fn();
  } catch (e) {
    console.error(what, e);
  }
}

export function go(name, params = {}) {
  name = guard(name in VIEWS ? name : 'library');
  const prev = cur;
  if (prev && prev !== name && pages[prev] && pages[prev].hide) {
    safely('hide ' + prev, () => pages[prev].hide(ctxs[prev]));
  }
  for (const c of Object.values(ctxs)) c.section.classList.toggle('on', c.name === name);
  cur = name;
  const ctx = ctxs[name];
  const page = pages[name];
  if (!ctx.mounted) {
    ctx.mounted = true;
    if (page && page.mount) safely('mount ' + name, () => page.mount(ctx));
    else if (!page) placeholder(ctx);
  }
  if (page && page.show) safely('show ' + name, () => page.show(ctx, params));
  for (const fn of [...routeFns]) safely('route', () => fn(name, prev));
  return name;
}

function placeholder(ctx) {
  ctx.el.innerHTML = `<div class="stub"><h2>${esc(VIEWS[ctx.name].title)}</h2>` +
    '<p>This page is not built yet.</p></div>';
}
