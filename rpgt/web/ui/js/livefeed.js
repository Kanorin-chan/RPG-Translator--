// The live server's "on screen" feed, shared by the Live server page and the Unity Overview.
// Listens from import on, so lines that arrived while another page was open are still here.
// Newest first, last 100. Text goes through esc(): it comes from a game.
import { on } from './api.js';
import { esc, langAttr, trLang } from './dom.js';
import { getState } from './shell.js';

export const FEED_MAX = 100;
const feed = [];
const fns = new Set();

on('live.line', (ev) => {
  feed.unshift(ev);
  if (feed.length > FEED_MAX) feed.length = FEED_MAX;
  for (const fn of [...fns]) {
    try { fn(feed); } catch (e) { console.error('live feed listener failed', e); }
  }
});

export const lines = () => feed;
export function onFeed(fn) {
  fns.add(fn);
  return () => fns.delete(fn);
}

export function fmtMs(ms) {
  const n = Number(ms) || 0;
  return n >= 1000 ? `${(n / 1000).toFixed(1)} s` : `${Math.round(n)} ms`;
}

export function hitHtml(ev) {
  if (ev.cached) return '<span class="hit c">cache</span>';
  if (ev.status === 'fail') return '<span class="hit bad">kept</span>';
  if (ev.status === 'skip') return '<span class="hit">skipped</span>';
  return `<span class="hit">${esc(fmtMs(ev.ms))}</span>`;
}

export function rowHtml(ev) {
  const target = getState().settings.target_language;
  return `<div class="lv${ev.status === 'fail' ? ' fail' : ''}"><span class="t">${esc(ev.time)}</span>` +
    `<span${langAttr(ev.source)}>${esc(ev.source)}</span>` +
    `<span${trLang(ev.translation, target)}>${esc(ev.translation)}</span>${hitHtml(ev)}</div>`;
}

export const feedHtml = (max = FEED_MAX) => feed.slice(0, max).map(rowHtml).join('');

// "38%": answered from cache, from the server's counters (null until it has seen a line)
export function cacheShare(stats) {
  const t = stats ? (stats.hits || 0) + (stats.misses || 0) : 0;
  return t ? Math.round(((stats.hits || 0) / t) * 100) : null;
}
