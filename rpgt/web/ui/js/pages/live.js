// Live server: the XUnity server this app runs. Status card, Start with the app, Start / Stop,
// "Recently on screen" (last 100, newest first), a log. The server only reports parsed lines
// (live.line) and its status, so the log is those, at the same Full / Normal / Less switch.
import { call, on } from '../api.js';
import { $, errText, esc, num } from '../dom.js';
import { go, registerPage } from '../router.js';
import { addGame, getState, onLive, onState, toast } from '../shell.js';
import { LogBox } from '../log.js';
import { cacheShare, feedHtml, fmtMs, onFeed } from '../livefeed.js';

let ctx = null;
let box = null;
let toggle = null;       // the checkbox
let toggleBtn = null;    // Start / Stop
let lastRunning = null;
let lastError = '';
const visible = () => ctx && ctx.section.classList.contains('on');
const live = () => getState().live || { running: false };

function headHtml() {
  const l = live();
  const st = l.stats;
  const auto = getState().settings.live_server_autostart;
  if (!l.running) {
    const tail = (l.tail || []).length   // the server's last words when it died
      ? `<pre class="tail">${(l.tail || []).map(esc).join('\n')}</pre>` : '';
    return `<span class="pulse ${l.error ? 'bad' : 'off'}"></span><div style="min-width:0;flex:1"><b>${l.error ? 'The live server is not running' : 'The live server is off'}</b>` +
      `<div class="${l.error ? 'err' : 'faint'}" style="font-size:12.5px">${esc(l.error || 'Unity games with XUnity get no translations until it runs.')}</div>${tail}</div>`;
  }
  const how = l.external ? 'started outside this app' : auto ? 'started with the app' : 'started by you';
  const share = cacheShare(st);
  const who = l.provider || (st && st.provider);    // ours: the one it started with
  const prov = who ? `${esc(who)}, never thinks here. ` : '';
  const cache = st ? `${num(st.cached)} line${st.cached === 1 ? '' : 's'} in the cache.` : '';
  return `<span class="pulse"></span><div><b>Running on port ${l.port}, ${how}</b>` +
    `<div class="faint" style="font-size:12.5px">${prov}${cache}</div></div><span style="flex:1"></span>` +
    (share == null ? '' : `<div style="text-align:right"><div class="big" style="font-size:24px">${share}%</div>` +
      '<div class="faint" style="font-size:12px">answered from cache</div></div>');
}

function paintHead() {
  const l = live();
  $('[data-head]', ctx.el).innerHTML = headHtml();
  toggle.checked = !!getState().settings.live_server_autostart;
  toggleBtn.className = l.running ? 'btn danger' : 'btn go';
  toggleBtn.textContent = l.running ? 'Stop server' : 'Start server';
  toggleBtn.disabled = !!(l.running && l.external);
  toggleBtn.title = toggleBtn.disabled ? 'Started outside this app, so it cannot stop it' : '';
}

function paintFeed() {
  const f = $('[data-feed]', ctx.el);
  if (f) f.innerHTML = feedHtml();
}

// status changes go to the log once (the server also reports every 3 s while it counts lines)
function logStatus() {
  const l = live();
  const key = `${!!l.running}|${l.error || ''}`;
  if (key === `${lastRunning}|${lastError}`) return;
  lastRunning = !!l.running;
  lastError = l.error || '';
  if (l.error) {
    box.add(`live server: ${l.error}`, 'less');
    for (const t of l.tail || []) box.add(`  ${t}`, 'normal');
  }
  else box.add(l.running ? `live server running on port ${l.port}${l.external ? ' (started outside this app)' : ''}` : 'live server stopped', 'less');
}

async function startStop() {
  toggleBtn.disabled = true;
  try {
    if (live().running) await call('live_stop');
    else await call('live_start');
  } catch (e) {
    toast(errText(e), 'error');
  }
  paintHead();
}

registerPage('live', {
  mount(c) {
    ctx = c;
    const lab = document.createElement('label');
    lab.className = 'tog';
    lab.innerHTML = '<input type="checkbox"><span></span>Start with the app';
    toggle = $('input', lab);
    toggle.addEventListener('change', async () => {
      try {
        const s = await call('set_settings', { live_server_autostart: toggle.checked });
        Object.assign(getState().settings, s);
        paintHead();
      } catch (e) {
        toggle.checked = !toggle.checked;
        toast(errText(e), 'error');
      }
    });
    toggleBtn = document.createElement('button');
    toggleBtn.addEventListener('click', startStop);
    c.actions.append(lab, toggleBtn);
    const logHost = document.createElement('div');
    c.el.innerHTML = '<div class="livehead" data-head></div><h2>Recently on screen</h2>' +
      '<div class="panel livefeed" data-feed></div><div data-log></div>' +
      '<div class="two" style="margin-top:16px"><div class="panel"><h2>Install into a Unity game</h2>' +
      '<div class="muted" style="font-size:13px">Add the game folder to the library, then open it and press Install. The app picks the right plugin kit and points it at this server.</div>' +
      '<div style="margin-top:12px"><button class="btn primary" data-act="add">Choose game folder</button></div></div>' +
      '<div class="panel"><h2>MTool export</h2><div class="muted" style="font-size:13px">Translate a ManualTransFile.json from MTool without opening the game.</div>' +
      '<div style="margin-top:12px"><button class="btn" data-act="mtool">Choose export file</button></div></div></div>';
    $('[data-log]', c.el).appendChild(logHost);
    box = LogBox(logHost);
    c.el.addEventListener('click', (e) => {
      const t = e.target.closest('[data-act]');
      if (!t) return;
      if (t.dataset.act === 'add') addGame(null);
      else if (t.dataset.act === 'mtool') go('mtool');
    });
    on('live.line', (ev) => {
      box.add(`[${ev.time}] ${ev.cached ? 'cache' : ev.status === 'skip' ? 'skip' : fmtMs(ev.ms)}  ${ev.source} ${ev.status === 'fail' ? '!!' : ev.status === 'skip' ? '==' : '->'} ${ev.translation}`,
        ev.status === 'ok' ? 'normal' : 'less');
    });
    onFeed(() => { if (visible()) paintFeed(); });
    onLive(() => { logStatus(); if (visible()) paintHead(); });
    onState(() => { logStatus(); if (visible()) paintHead(); });
    logStatus();
  },
  show() {
    paintHead();
    paintFeed();
  },
});
