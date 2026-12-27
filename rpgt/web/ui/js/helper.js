// The helper: a round button at the bottom right that turns into a small chat. The chat itself
// lives in Python (helper_state) and belongs to the open game; closing only hides it. The model's
// proposals are cards: only a click changes anything. Model and game text go through esc().
import { call, on } from './api.js';
import { $, $$, errText, esc, langAttr, num, trLang } from './dom.js';
import { initWords, loadWords, resetWords } from './helper_words.js';
import { linesChanged, onOpenLine, openLine } from './openline.js';
import { current as view, onRoute } from './router.js';
import { applyRunLock, getState, isBusy, onBusy, onState, toast } from './shell.js';
import { layer } from './stage.js';

const LOW = ['g-review', 'u-lines'];     // pages with buttons in the bottom right corner
const plural = (n) => `${num(n)} line${n === 1 ? '' : 's'}`;
const target = () => getState().settings.target_language;
const J = (t) => `<span${langAttr(t)}>${esc(t)}</span>`;
const Z = (t) => `<span${trLang(t, target())}>${esc(t)}</span>`;

let el = {};
let root = null, tab = 'chat', sending = false, seq = 0;
let items = [], thinking = false;
const picks = new Map();       // card id -> what is ticked: {off: Set of words, skip: Set of keys, edited, open}
const progress = new Map();    // job id -> [done, total]
const seen = new Map();        // card id -> last status, to notice a finished one

const pick = (id) => {
  if (!picks.has(id)) picks.set(id, { off: new Set(), skip: new Set(), edited: false, open: false });
  return picks.get(id);
};

// ------------------------------------------------------------------ cards
function wordsCard(c) {
  const { words, plan, blocked } = c.data, p = pick(c.id);
  const one = words.length === 1;
  const on = words.filter((w) => !p.off.has(w.source));
  let html = one
    ? `<div><span class="w">${J(words[0].source)}<i>=</i>${Z(words[0].target)}</span><span class="k">${esc(words[0].kind)}</span></div>`
    : words.map((w) => `<label><input type="checkbox" data-word="${esc(w.source)}"${p.off.has(w.source) ? '' : ' checked'}>` +
      `<span>${J(w.source)} = ${Z(w.target)}<span class="k">${esc(w.kind)}, ${plural(w.lines)}</span></span></label>`).join('');
  if (words.some((w) => w.short)) html += '<div class="warn">One character only: it can also match inside other words.</div>';
  const todo = plan.swap + plan.retry;
  if (blocked) html += `<div class="muted">${esc(blocked)}</div>`;
  else {
    html += `<div class="muted">${plural(plan.total)} ${plan.total === 1 ? 'has' : 'have'} ${one ? 'this word' : 'these words'}, ${num(todo)} to fix.` +
      (plan.names ? ` The name box of ${plural(plan.names)} changes too.` : '') +
      (plan.waiting && plan.retry ? ` A Unity game is running: ${num(plan.swap)} can be changed now, ${num(plan.retry)} need the model and wait until you close it.` : '') + '</div>';
    if (todo) {
      const rest = todo - plan.lines.length;
      html += `<details${p.open ? ' open' : ''}><summary>Show the ${plural(todo)}</summary><div>${plan.lines.map((l) =>
        `<label><input type="checkbox" data-skip="${esc(l.key)}"${p.skip.has(l.key) ? '' : ' checked'}><span>${num(l.n)} ${Z(l.translation)}</span></label>`).join('')}` +
        `${rest > 0 ? `<span class="faint">and ${num(rest)} more</span>` : ''}</div></details>`;
    }
    if (plan.edited) html += `<label><input type="checkbox" data-edited${p.edited ? ' checked' : ''}>Include ${plural(plan.edited)} I edited</label>`;
  }
  const n = todo - p.skip.size + (p.edited ? plan.edited : 0);
  const fix = !blocked && (todo || plan.names || p.edited);
  const label = on.length === words.length ? `Add and fix ${num(n)}` : 'Add and fix';
  return html + '<div class="bt">' + (fix ? `<button class="btn sm primary" data-run data-c="apply_fix">${label}</button>` : '') +
    `<button class="btn sm${fix ? '' : ' primary'}" data-run data-c="apply">${fix ? 'Add only' : 'Add'}</button>${CANCEL}</div>`;
}
const CANCEL = '<button class="btn sm ghost" data-c="cancel">Cancel</button>';

const BODY = {
  words: wordsCard,
  remove: (c) => `<b>Take off the word list</b>${c.data.words.map((w) => `<div>${J(w.source)} = ${Z(w.target)}</div>`).join('')}` +
    `<div class="bt"><button class="btn sm primary" data-run data-c="apply">Remove</button>${CANCEL}</div>`,
  line: (c) => `<b>Line ${num(c.data.n)}</b><div class="muted">${J(c.data.source)}</div><div class="faint">${Z(c.data.old)}</div><div>${Z(c.data.text)}</div>` +
    `<div class="bt"><button class="btn sm primary" data-run data-c="apply">Use it</button>${CANCEL}</div>`,
  retranslate: (c) => {
    const p = pick(c.id), ls = c.data.lines;
    return `<b>Translate ${plural(ls.length)} again</b><details${p.open ? ' open' : ''}><summary>Show them</summary><div>${ls.map((l) =>
      `<div>${num(l.n)} ${J(l.source)}</div>`).join('')}</div></details>` +
      (c.data.edited ? `<label><input type="checkbox" data-edited${p.edited ? ' checked' : ''}>Include ${plural(c.data.edited)} I edited</label>` : '') +
      `<div class="bt"><button class="btn sm primary" data-run data-c="apply">Translate again</button>${CANCEL}</div>`;
  },
};

function runningCard(c) {
  const [done, total] = progress.get(c.job) || [0, 0];
  return `<div>${total ? `Working on ${num(done)} of ${num(total)}` : 'Working…'}</div>` +
    `<div class="pbar"><i style="width:${total ? (done / total) * 100 : 0}%"></i></div>` +
    '<div class="bt"><button class="btn sm" data-c="stop">Stop</button></div>';
}

function cardHtml(c) {
  const head = c.type === 'words' && c.status !== 'open'
    ? `<div>${c.data.words.map((w) => `${J(w.source)} = ${Z(w.target)}`).join(', ')}</div>` : '';
  const body = c.status === 'open' ? (c.result ? `<div class="warn">${esc(c.result)}</div>` : '') + BODY[c.type](c)
    : c.status === 'running' ? head + runningCard(c)
      : c.status === 'cancelled' ? '<span class="faint">Cancelled. Nothing changed.</span>'
        : `${head}<div>${esc(c.result)}</div>` +
          (c.can_undo ? '<div class="bt"><button class="btn sm" data-run data-c="undo">Undo</button></div>' : '');
  return `<div class="pc${c.status === 'done' ? ' done' : ''}" data-id="${esc(c.id)}">${body}</div>`;
}

const itemHtml = (i) => (i.who === 'card' ? cardHtml(i)
  : `<div class="${i.who === 'me' ? 'me' : i.who === 'error' ? 'ai err' : 'ai'}">${esc(i.text)}</div>`);

// ------------------------------------------------------------------ painting
function paintChat(toEnd = false) {
  const b = el.chat, end = toEnd || b.scrollTop + b.clientHeight > b.scrollHeight - 40;
  b.innerHTML = '<div class="ai dim">Tell me a word that is translated wrong, or ask about a line. I only change things when you click.</div>' +
    items.map(itemHtml).join('') + (thinking ? '<div class="ai dim">Thinking…</div>' : '');
  applyRunLock(b);
  if (end) b.scrollTop = b.scrollHeight;
}

function paintFoot() {
  const busy = isBusy(), l = LOW.includes(view()) && openLine();
  el.text.disabled = busy;
  el.text.placeholder = busy ? 'Wait for the running job' : 'Type a message';
  el.send.disabled = busy || thinking || sending;
  el.line.textContent = l ? l.label : '';
}

function paintTab() {
  for (const b of $$('[data-tab]', el.panel)) b.classList.toggle('on', b.dataset.tab === tab);
  el.chat.hidden = el.foot.hidden = tab !== 'chat';
  el.words.hidden = tab !== 'words';
  if (tab === 'words') loadWords(); else el.chat.scrollTop = el.chat.scrollHeight;
}

function place() {
  layer().classList.toggle('hb-low', !!root && LOW.includes(view()));
  layer().classList.toggle('hb-on', !!root);
  layer().classList.toggle('hp-on', !el.panel.hidden);
}

const grow = () => {
  el.text.style.height = 'auto';
  el.text.style.height = Math.min(el.text.scrollHeight + 2, 96) + 'px';
};

// ------------------------------------------------------------------ open, close
function toggle(open, focus = true) {
  el.panel.hidden = !open;
  el.bubble.hidden = open || !root;
  place();
  if (open) { paintTab(); if (tab === 'chat') el.text.focus(); } else if (focus && root) el.bubble.focus();
}

function gameChanged() {
  const cur = getState().current, now = cur ? cur.root : null;
  if (now !== root) {
    root = now;
    tab = 'chat';
    items = []; thinking = false;
    picks.clear(); progress.clear(); seen.clear();
    el.text.value = '';
    grow();
    resetWords();
    toggle(false, false);
    paintChat();
    if (root) { load(); loadWords(); }
  }
  place();
}

// ------------------------------------------------------------------ the chat
async function load() {
  const mine = ++seq;
  let s;
  try { s = await call('helper_state'); } catch (e) { return; }
  if (mine !== seq || !root) return;
  const more = s.items.length > items.length;
  items = s.items;
  thinking = s.thinking;
  let changed = false;
  for (const c of items) {
    if (c.who !== 'card') continue;
    const was = seen.get(c.id);
    if (was && (was.status !== c.status || was.result !== c.result) && c.status === 'done') changed = true;
    seen.set(c.id, { status: c.status, result: c.result });
  }
  paintChat(more);
  paintFoot();
  if (changed) { loadWords(); linesChanged(); }
}

async function send(text) {
  text = text.trim();
  if (!text || thinking || sending || isBusy()) return false;
  sending = true;
  paintFoot();
  const l = LOW.includes(view()) && openLine();
  try {
    await call('helper_send', text, $('.view.on h1').textContent, l ? l.key : '');
    return true;
  } catch (e) {
    toast(errText(e), 'error');
    return false;
  } finally {
    sending = false;
    paintFoot();
  }
}

async function sendTyped() {
  const text = el.text.value;
  if (await send(text) && el.text.value === text) { el.text.value = ''; grow(); }
}

async function cardClick(id, action) {
  if (action === 'stop') { call('stop'); return; }
  const c = items.find((x) => x.id === id), p = pick(id);
  const words = c.type === 'words' ? c.data.words.map((w) => w.source).filter((w) => !p.off.has(w)) : null;
  try {
    await call('helper_card', id, action, { words, include_edited: p.edited, skip: [...p.skip] });
  } catch (e) {
    toast(errText(e), 'error');
  }
}

function onTick(e) {
  const card = e.target.closest('.pc');
  if (!card) return;
  const p = pick(card.dataset.id), d = e.target.dataset;
  const flip = (set, key) => (e.target.checked ? set.delete(key) : set.add(key));
  if (d.word !== undefined) flip(p.off, d.word);
  else if (d.skip !== undefined) flip(p.skip, d.skip);
  else p.edited = e.target.checked;
  const at = el.chat.scrollTop, sub = $('details>div', card), subAt = sub ? sub.scrollTop : 0;
  card.outerHTML = cardHtml(items.find((x) => x.id === card.dataset.id));   // the button's number
  el.chat.scrollTop = at;
  const now = $$('.pc', el.chat).find((x) => x.dataset.id === card.dataset.id);
  const box = $$('input', now).find((x) => ['word', 'skip', 'edited'].every((k) => x.dataset[k] === d[k]));
  if (box) box.focus({ preventScroll: true });
  if (sub) $('details>div', now).scrollTop = subAt;
  applyRunLock(now);
}

export function initHelper() {
  const holder = document.createElement('div');
  holder.innerHTML = '<button class="hb" title="Helper" aria-label="Open the helper" hidden><svg viewBox="0 0 24 24"><path d="M21 12a8 8 0 0 1-8 8H4l2-3a8 8 0 1 1 15-5z"/></svg></button>' +
    '<section class="hp" aria-label="Helper" hidden><div class="hp-h"><button data-tab="chat">Chat</button>' +
    '<button data-tab="words">Words<span class="n"></span></button><span style="flex:1"></span>' +
    '<button data-close title="Close" aria-label="Close">✕</button></div>' +
    '<div class="hp-b" data-chat></div><div class="hp-b" data-words hidden></div>' +
    '<div class="hp-f"><div class="c"><span></span><button data-clear>Clear chat</button></div>' +
    '<div class="i"><textarea rows="1" aria-label="Message to the helper"></textarea><button class="btn primary" data-send>Send</button></div></div></section>';
  const panel = $('.hp', holder);
  el = { bubble: $('.hb', holder), panel, chat: $('[data-chat]', panel), words: $('[data-words]', panel),
    foot: $('.hp-f', panel), line: $('.hp-f .c span', panel), text: $('textarea', panel),
    send: $('[data-send]', panel), n: $('.n', panel) };
  layer().append(el.bubble, panel);

  el.bubble.addEventListener('click', () => toggle(true));
  $('[data-close]', panel).addEventListener('click', () => toggle(false));
  $('[data-clear]', panel).addEventListener('click', () => call('helper_clear'));
  $('.hp-h', panel).addEventListener('click', (e) => {
    const b = e.target.closest('[data-tab]');
    if (b) { tab = b.dataset.tab; paintTab(); }
  });
  el.send.addEventListener('click', sendTyped);
  el.text.addEventListener('input', grow);
  el.text.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && !e.shiftKey && !e.isComposing && e.keyCode !== 229) { e.preventDefault(); sendTyped(); }
  });
  el.chat.addEventListener('change', onTick);
  el.chat.addEventListener('toggle', (e) => {
    const card = e.target.closest('.pc');
    if (card) pick(card.dataset.id).open = e.target.open;
  }, true);
  el.chat.addEventListener('click', (e) => {
    const b = e.target.closest('[data-c]');
    if (b && !b.disabled) cardClick(b.closest('.pc').dataset.id, b.dataset.c);
  });

  // a dialog, a menu or a toast lies on top of the panel, not outside it
  document.addEventListener('mousedown', (e) => {
    if (panel.hidden || e.composedPath().some((n) => n === panel
      || (n.classList && ['modal-veil', 'menu', 'toasts'].some((c) => n.classList.contains(c))))) return;
    toggle(false, false);
  });
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && !e.isComposing && !panel.hidden) toggle(false);
  });

  initWords({
    box: el.words,
    count: (n) => { el.n.textContent = n ? num(n) : ''; },
    ask: async (text) => { if (await send(text)) { tab = 'chat'; paintTab(); } },
  });
  on('helper.changed', load);
  on('translate.progress', (ev) => {
    const c = items.find((x) => x.status === 'running' && x.job === ev.job);
    if (c) { progress.set(ev.job, [ev.done, ev.total]); paintChat(); }
  });
  onBusy(() => { paintFoot(); applyRunLock(panel); });
  onOpenLine(paintFoot);
  onRoute(() => { place(); paintFoot(); });
  onState(gameChanged);
  paintFoot();
}
