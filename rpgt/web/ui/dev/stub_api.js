// Dev stand-in for window.pywebview.api: every public Api method (rpgt/web/api*.py) answering
// with the v4 mockup's data, so the UI runs in a browser without Python, games or a model.
// Jobs are timers that push the same events Python does. Page tasks extend the data here.
// test_web_contract checks the method list below against Api, both ways.

const dev = { runMs: 5000, jobMs: 2500, steps: 5, gameMs: 8000, rollbackChanged: false, liveMs: 2500 };   // window.rpgtDev: tune from the console
const clone = (v) => (v === undefined ? null : structuredClone(v));
const fail = (message) => { throw new Error(message); };
const push = (...events) => setTimeout(() => window.rpgt && window.rpgt.events(events), 0);
const pad = (n) => String(n).padStart(2, '0');
function now() {
  const d = new Date();
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

// ------------------------------------------------------------------ settings (ui.json)
const SETTINGS = {
  target_language: 'Traditional Chinese', mode: 'dynamic', context_window: 4, batch_size: 40,
  theme: 'dark', projects_dir: '', backups_dir: '', default_provider: 'gemma4-mero',
  log_level: 'normal', live_server_autostart: true, library_view: 'grid', library_sort: 'recent',
};

// ------------------------------------------------------------------ games (games.json)
const LABELS = {
  rpgmmv: 'RPG Maker MV / MZ', rpgmruby: 'RPG Maker XP/VX/VX Ace',
  wolf: 'Wolf RPG Editor (Data folder or .wolf archives)', unity: 'Unity',
};
const game = (name, engine, extra = {}) => ({
  root: 'D:\\Games\\' + name, name, engine, label: LABELS[engine],
  kind: engine === 'unity' ? 'unity' : 'rpg', lines: 0, done: 0, patched: false, opened: '',
  exe: 'Game.exe', missing: false, icon: null, ...extra,
});
const GAMES = [
  game('カノジョ体験', 'rpgmmv', { root: 'D:\\Games\\カノジョ体験_ver1.00', lines: 13156, done: 12921, patched: true, opened: '2026-12-21 08:07' }),
  game('ネコノコノマチ', 'rpgmmv', { lines: 9412, done: 3859, opened: '2026-12-20 23:40' }),
  game('妹のいる生活', 'wolf', { opened: '2026-12-20 21:02' }),
  game('kokageASMR', 'unity', { exe: 'kokageASMR.exe', opened: '2026-12-19 18:30' }),
  game('魔法少女ミルキー', 'rpgmruby', { opened: '2026-12-18 12:00' }),
  game('雪国の湯けむり旅館', 'rpgmmv', { lines: 8210, done: 8210, patched: true, opened: '2026-12-15 20:11' }),
  game('なつやすみ日記', 'wolf', { lines: 6020, done: 722, opened: '2026-12-12 09:45' }),
  game('Nekomimi', 'unity', { exe: 'Nekomimi.exe', missing: true, opened: '2026-12-06 22:15' }),
];
const BACKUPS = {};          // game root -> backup rows, newest first (patch/rollback edit them)
function backupsOf(g) {
  if (!BACKUPS[g.root]) {
    BACKUPS[g.root] = g.patched ? [
      { created: '2026-12-19 22:48:03', files: 134, status: 'applied', path: g.root + '\\_rpgt_backups\\20261219-224803', in_game: true },
      { created: '2026-12-19 21:12:40', files: 132, status: 'rolled_back', path: g.root + '\\_rpgt_backups\\20261219-211240', in_game: true },
    ] : [];
  }
  return BACKUPS[g.root];
}
const findGame = (root) => GAMES.find((g) => g.root === root) || fail('Not in the games list: ' + root);

let current = null;          // the open game (get_state().current)
let running = null;          // the game started with Play
let job = null;              // the one running job

function unityDetect(g) {
  return { ok: true, root: g.root, exe: g.exe, data_dir: g.root + '\\' + g.name + '_Data',
    engine: 'mono', arch: 'x64', supported: true, variant: 'mono-x64', experimental: false,
    label: 'mono/x64', error: null };
}

function openRow(g, projectPath) {
  if (g.missing) fail('Folder not found: ' + g.root);
  const unity = g.kind === 'unity';
  g.opened = now();
  current = {
    root: g.root, name: g.name, kind: g.kind, engine: g.engine,
    label: unity ? 'mono/x64' : g.label, patched: unity ? null : g.patched, warning: '',
    unity: unity ? unityDetect(g) : null,
    project_path: unity ? null : projectPath || g.root + '\\_rpgt\\project.json',
    has_project: !unity && g.lines > 0, lines: unity ? 0 : LINES.length,
  };
  if (chatRoot !== current.root) chatReset();
  push({ type: 'games.changed' });
  return { ...clone(current), log: current.has_project ? [`Loaded existing project (${g.lines} lines).`] : [] };
}

// ------------------------------------------------------------------ the open project's lines
const line = (n, speaker, source, translation, status, why = '', extra = {}) => ({
  id: `CommonEvents:148#${n}`, n, scene: 'CommonEvents:148', speaker, source, translation, status,
  why, flagged: status === 'kept', rejected: '', by: 'gemma4-mero', file: 'data/CommonEvents.json',
  ...extra,
});
const LINES = [
  line(2045, 'リコ', 'リコ、相変わらず距離が近いな……', '莉子還是一樣距離好近啊……', 'ok'),
  line(2046, '葉月', '『ねぇ？ 半分払うから全身の葉月ぱんつ見せてー』', '『ねぇ？ 半分払うから全身の葉月ぱんつ見せてー』', 'kept', 'Japanese left: ー',
    { rejected: '『吶？我付一半的錢，所以讓我看葉月全身的內褲嘛ー』' }),
  line(2047, 'リコ', 'おしっこ～漏れちゃう……', '尿尿～要漏出來了……', 'ok'),
  line(2048, '', '上手く駅員を避けられない場合は、ホームにいる老人に10万円を払って…', '上手く駅員を避けられない場合は、ホームにいる老人に10万円を払って…', 'kept', 'Looks like a refusal'),
  line(2049, 'リコ', 'お風呂…💗', '洗澡…💗', 'ok'),
  line(2050, 'タクヤ', 'リコじゃん…俺、どうするの？', '是莉子嘛…我該怎麼辦？', 'edited', '', { by: 'hand' }),
  line(2051, '', '2階のさっきの部屋で制服に着替えるか', '去二樓剛才那間房間換上制服吧', 'ok'),
  line(2052, 'リコ', '家に帰って寝るか', '回家睡覺吧', 'ok'),
];
// a 13,000-line project for the Review scroll check: the 8 above, then generated ones
const POOL = [
  ['おはよう、先輩。今日もいい天気ですね', '早安，學長。今天天氣也很好呢'],
  ['リコ、相変わらず距離が近いな……', '莉子還是一樣距離好近啊……'],
  ['……あのね、ちょっと相談があるの', '……那個啊，我有點事想找你商量'],
  ['今日はもう帰ろうかな', '今天差不多該回家了吧'],
  ['どうして黙ってたの？', '為什麼一直不說話？'],
  ['リコのこと、ずっと見てたよ', '我一直都在看著莉子喔'],
  ['お風呂、先に入るね', '我先去洗澡囉'],
  ['この続きは、また明日ね', '剩下的明天再說吧'],
];
const SPEAKERS = ['リコ', '葉月', 'タクヤ', '', '', '先生'];
for (let n = 2053; n <= 15060; n++) {
  const [src, tr] = POOL[n % POOL.length];
  const kept = n % 1100 === 0, fresh = !kept && n % 33 === 0, edited = !kept && !fresh && n % 211 === 0;
  LINES.push({
    id: `Map${pad(n % 40)}:ev${n % 7}#${n}`, n, scene: `Map${pad(n % 40)}:ev${n % 7}`,
    speaker: SPEAKERS[n % SPEAKERS.length], source: src + (n % 5 === 0 ? '……' + n : ''),
    translation: kept ? src : fresh ? '' : tr, status: kept ? 'kept' : fresh ? 'new' : edited ? 'edited' : 'ok',
    why: kept ? 'Japanese left: ー' : '', flagged: kept || n % 997 === 0,
    rejected: kept ? tr + 'ー' : '', by: edited ? 'hand' : 'gemma4-mero', file: 'data/Map.json',
  });
}
const prevEdit = new Map();  // id -> [translation, status, by] before the last edit
let replaceUndo = null;
const shown = (l) => (l.flagged && l.status !== 'kept' ? 'flagged' : l.status);
const row = (l) => ({ id: l.id, n: l.n, scene: l.scene, speaker: l.speaker, source: l.source,
  translation: l.translation, status: shown(l), why: l.why, flagged: !!l.flagged, off: lineOff(l) });
const needProject = () => (current && current.has_project ? LINES : fail('No project is open'));
const lineById = (id) => needProject().find((l) => l.id === id) || fail('No such line: ' + id);

function filtered(status, scene, text) {
  const sc = (scene || '').trim().toLowerCase();
  const tx = (text || '').trim().toLowerCase();
  return needProject().filter((l) => (status === 'all' || (status === 'flagged' ? l.flagged : status === 'offlist' ? lineOff(l).length : l.status === status))
    && (!sc || l.scene.toLowerCase().includes(sc))
    && (!tx || (l.source + '\n' + l.translation).toLowerCase().includes(tx)));
}

function replacePlan(find, repl, status, scene, text) {
  if (!find || find === repl) fail('Type the wrong text and what it should be');
  const hits = filtered(status, scene, text).filter((l) => ['ok', 'edited'].includes(l.status) && l.translation.includes(find));
  const places = hits.reduce((n, l) => n + l.translation.split(find).length - 1, 0);
  return { hits, places };
}

function setLine(l, translation) {
  prevEdit.set(l.id, [l.translation, l.status, l.by]);
  Object.assign(l, { translation, status: 'edited', by: 'hand', why: '' });
}

// ------------------------------------------------------------------ providers (providers.json)
const prov = (id, label, kind, extra = {}) => ({
  id, label, kind, style: 'openai', base_url: '', command: '', api_key: '', model: '',
  temperature: null, max_tokens: null, thinking_off: 'none', thinking: 'off', concurrency: 1,
  rpm: 0, enabled: true, fallback: [], speed_test: null, ...extra,
});
const level = (n, lps, verdict = 'good') => ({ n, ok: n * 4, errors: verdict === 'good' ? 0 : 3,
  rate_limited: 0, lines_per_sec: lps, median: +(n / lps).toFixed(2), verdict });
const PROVIDERS = [
  prov('gemma4-mero', 'gemma4-mero', 'local', {
    base_url: 'http://127.0.0.1:8000/v1', model: 'gemma', thinking_off: 'enable_thinking_false',
    thinking: 'retries', concurrency: 8, fallback: ['lm-studio'],
    speed_test: { date: '2026-12-19 21:40', best: 8, levels: [level(1, 0.9), level(2, 1.7),
      level(4, 3.1), level(6, 4.4), level(8, 5.9), level(12, 2.4, 'bad')] },
  }),
  prov('lm-studio', 'LM Studio', 'local', { base_url: 'http://127.0.0.1:8123/v1',
    model: 'gemma4-12b-qat-uncensored-hauhaucs-balanced', thinking_off: 'reasoning_effort_none' }),
  prov('glm', 'GLM', 'cloud', { base_url: 'https://open.bigmodel.cn/api/paas/v4', model: 'glm-4.6',
    api_key: 'sk-0123456789abcdef' }),
  prov('gemini-hydrogen', 'Gemini Hydrogen', 'agent', { style: 'agy', model: 'gemini-3-pro' }),
];
const SERVERS = ['llama.cpp / vLLM', 'LM Studio', 'OpenAI-compatible', 'Anthropic'];
const SERVER_LEVERS = [{ style: 'openai', thinking_off: 'enable_thinking_false' }, { style: 'openai', thinking_off: 'reasoning_effort_none' },
  { style: 'openai', thinking_off: 'none' }, { style: 'anthropic', thinking_off: 'anthropic_budget_zero' }];
const SERVER_BY_LEVER = { enable_thinking_false: 0, reasoning_effort_none: 1, none: 2, anthropic_budget_zero: 3 };
const THINKING = { off: 'Off', retries: 'Retries only', all: 'Every line (slow)' };
const mask = (k) => (!k ? '' : k.length < 12 ? '****' : k.slice(0, 3) + '****' + k.slice(-4));
const findProv = (id) => PROVIDERS.find((p) => p.id === id) || fail('No such provider: ' + id);
const provRow = (p) => ({
  ...clone(p), api_key: mask(p.api_key),
  describe: `${p.kind === 'agent' ? p.style : p.kind} · ${p.model || 'default model'}${p.thinking === 'all' ? ' +think' : ''}`,
  server: p.kind === 'agent' ? p.style : SERVERS[SERVER_BY_LEVER[p.thinking_off] ?? 2],
  status: 'unknown',
});
const slug = (s) => s.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '') || 'provider';
function uniqueId(label) {
  let id = slug(label);
  for (let n = 2; PROVIDERS.some((p) => p.id === id); n++) id = `${slug(label)}-${n}`;
  return id;
}

// ------------------------------------------------------------------ live server, Unity
const LIVE = { running: true, external: false, port: 4404, provider: 'gemma4-mero',
  stats: { cached: 1204, hits: 458, misses: 746, avg_ms_new: 1100, provider: 'gemma4-mero' } };
const SEEN = [
  { source: 'おやすみなさい、先輩', translation: '晚安，學長', edited: false, kept: false, reason: '' },
  { source: '耳元でささやいてあげる…', translation: '我在你耳邊悄悄說…', edited: false, kept: false, reason: '' },
  { source: '先輩、こっち向いて', translation: '學長，看這邊', edited: false, kept: false, reason: '' },
  { source: 'んっ…ふぁ…', translation: '', edited: false, kept: true, reason: 'Japanese left: ふぁ' },
  { source: 'Settings', translation: '設定', edited: false, kept: false, reason: '' },
];
// 260 more, so Lines seen has a second page to scroll to
for (let n = 1; n <= 260; n++) {
  const [src, tr] = POOL[n % POOL.length];
  SEEN.push({ source: `${src}（${n}）`, translation: `${tr}（${n}）`, edited: n % 50 === 0, kept: false, reason: '' });
}
let seenUndo = null;

// ------------------------------------------------------------------ word list and helper
const WORDS = {};               // game root -> words
const wordsOf = () => {
  if (!current) fail('No game is open');
  WORDS[current.root] ||= [
    { source: 'リコ', target: '莉子', kind: 'person', old: [], fine: [] },
    { source: '制服', target: '校服', kind: 'item', old: ['制服'], fine: [] }];
  return WORDS[current.root];
};
const isUnity = () => current && current.kind === 'unity';
const wItems = () => (isUnity() ? SEEN : LINES).map((l, i) => ({
  l, key: isUnity() ? l.source : l.id, n: isUnity() ? i + 1 : l.n, source: l.source, translation: l.translation,
  edited: isUnity() ? l.edited : l.status === 'edited', done: isUnity() ? !l.kept : ['ok', 'edited'].includes(l.status) }));
const offOf = (source, translation, key) => wordsOf().filter((w) =>
  source.includes(w.source) && !translation.includes(w.target) && !w.fine.includes(key)).map((w) => w.source);
const lineOff = (l) => (['ok', 'edited'].includes(l.status) ? offOf(l.source, l.translation, l.id) : []);
let wordsUndo = null;
function wPlan(words, withEdited = false, skip = []) {
  const has = wItems().filter((x) => x.done && words.some((w) => x.source.includes(w.source)));
  const bad = has.filter((x) => words.some((w) => x.source.includes(w.source) && !x.translation.includes(w.target)
    && !(w.fine || []).includes(x.key)));
  const todo = bad.filter((x) => (withEdited || !x.edited) && !skip.includes(x.key));
  const swap = todo.filter((x) => words.some((w) => w.old.some((o) => x.translation.includes(o))));
  return { todo, info: { total: has.length, follow: has.length - bad.length, edited: bad.filter((x) => x.edited).length,
    swap: swap.length, retry: todo.length - swap.length, names: 0, waiting: !!(running && running.kind === 'unity'),
    lines: todo.slice(0, 200).map(({ key, n, source, translation }) => ({ key, n, source, translation })) } };
}
function wFix(words, withEdited, skip, onDone) {
  const { todo } = wPlan(words, withEdited, skip);
  const tick = (i, steps) => [{ type: 'translate.progress', done: Math.round((todo.length * i) / steps), total: todo.length, counts: {}, eta_s: null }];
  return startJob('wordfix', 'Fix words', tick, () => {
    wordsUndo = todo.map((x) => [x.l, x.translation]);
    for (const x of todo) {
      let t = x.translation;
      for (const w of words) {
        if (!x.source.includes(w.source) || t.includes(w.target)) continue;
        const o = w.old.find((v) => t.includes(v));
        t = o ? t.split(o).join(w.target) : t + w.target;
      }
      x.l.translation = t;
    }
    const r = { fixed: todo.length, not_fixed: [], waiting: 0, stopped: false, patched: !!current.patched, edited: 0, names: 0 };
    if (onDone) onDone(r);
    return r;
  });
}
let chat = [], thinking = false, chatRoot = null, chatGen = 0;
const said = (who, text, extra = {}) => chat.push({ id: Math.random().toString(16).slice(2, 10), who, text, ...extra });
const cardOf = (type, data) => said('card', '', { type, status: 'open', data, result: '', can_undo: false });
const chatChanged = () => push({ type: 'helper.changed' });
function chatReset() { chat = []; thinking = false; chatGen += 1; chatRoot = current && current.root; chatChanged(); }
const cardWord = (source, target, kind, old) => ({ source, target, kind, was: old, old, lines: wPlan([{ source, target, old }]).info.total, fix: 0, short: source.length === 1 });
function chatAnswer(text, key) {
  if (/先輩/.test(text)) {
    const w = cardWord('先輩', '前輩', 'person', ['學長']);
    said('ai', '先輩 is translated as 學長 now.');
    cardOf('words', { words: [w], plan: wPlan([w]).info, blocked: '' });
  } else if (/names and items/i.test(text)) {
    const ws = [cardWord('葉月', '葉月', 'person', []), cardWord('お風呂', '浴室', 'place', ['洗澡']), cardWord('駅', '車站', 'place', [])];
    said('ai', 'These come up often.');
    cardOf('words', { words: ws, plan: wPlan(ws).info, blocked: '' });
  } else if (/line/i.test(text) && key) {
    const x = wItems().find((v) => v.key === key);
    cardOf('line', { key, n: x.n, source: x.source, old: x.translation, text: x.translation + '！' });
  } else if (/again/i.test(text)) {
    const ls = wItems().slice(0, 3);
    cardOf('retranslate', { edited: 0, lines: ls.map(({ key: k, n, source, translation }) => ({ key: k, n, source, translation })) });
  } else said('ai', '<b>Scripted</b> answers only: try "先輩 should be 前輩".');
}
const UNITY_INSTALLED = {};      // game root -> installed? (unity_install / uninstall flip it)
const unityOn = (g) => (g.root in UNITY_INSTALLED ? UNITY_INSTALLED[g.root] : true);
// what the live server says it is showing: a cycle of lines incl. cached, kept and skipped ones
const LIVE_LINES = [
  ['今日もいい天気だね', '今天天氣也很好呢', 0, true, 'ok'],
  ['耳元でささやいてあげる…', '我在你耳邊悄悄說…', 1210, false, 'ok'],
  ['Settings', '設定', 0, true, 'ok'],
  ['おやすみなさい、先輩', '晚安，學長', 940, false, 'ok'],
  ['んっ…ふぁ…', 'んっ…ふぁ…', 1800, false, 'fail'],
  ['Version 1.02', 'Version 1.02', 0, false, 'skip'],
  ['先輩、こっち向いて', '學長，看這邊', 310, false, 'ok'],
];
let liveSeq = 0;
setInterval(() => {
  if (!LIVE.running) return;
  const [source, translation, ms, cached, status] = LIVE_LINES[liveSeq++ % LIVE_LINES.length];
  const d = new Date();
  LIVE.stats.cached += cached || status !== 'ok' ? 0 : 1;
  LIVE.stats[cached ? 'hits' : 'misses'] += 1;
  push({ type: 'live.line', time: `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`, source,
    translation, ms, cached, status });
  if (liveSeq % 3 === 0) push({ type: 'live.status', ...clone(LIVE) });
}, dev.liveMs);
const MTOOL_LAST = {
  path: 'D:\\MTool\\ネコノコノマチ\\ManualTransFile.json',
  out_path: 'D:\\MTool\\ネコノコノマチ\\ManualTransFile.translated.json',
  summary: { out_path: 'D:\\MTool\\ネコノコノマチ\\ManualTransFile.translated.json', mode: 'dynamic', src_count: 9412,
    total_translatable: 6037, todo: 6037, total_batches: 151, batches_done: 151, failures: 6, elapsed: 1380.4,
    stopped: false, concurrency: 8 },
};
let mtoolLast = clone(MTOOL_LAST);

// ------------------------------------------------------------------ jobs
// a timer standing in for a JobRunner job: job.started, `tick(i, steps)` events, then job.done
function startJob(kind, label, tick, result, opts = {}) {
  const ms = opts.ms || dev.jobMs, steps = opts.steps || dev.steps;
  if (job) fail('busy');
  const id = Math.random().toString(16).slice(2, 10);
  job = { id, kind, label };
  push({ type: 'job.started', job: id, kind, label });
  for (let i = 1; i <= steps; i++) {
    setTimeout(() => {
      if (!job || job.id !== id) return;
      push({ type: 'job.log', job: id, text: `${label}: step ${i} of ${steps}`, level: 'normal' },
        ...(tick ? tick(i, steps).map((e) => ({ job: id, ...e })) : []));
    }, (ms * i) / (steps + 1));
  }
  setTimeout(() => finishJob(id, result), ms);
  return id;
}

// a job that fails after a moment, like Python's ApiError(message, code)
function failJob(label, message, code) {
  if (job) fail('busy');
  const id = Math.random().toString(16).slice(2, 10);
  job = { id, kind: 'rollback', label };
  push({ type: 'job.started', job: id, kind: 'rollback', label });
  setTimeout(() => {
    job = null;
    push({ type: 'job.error', job: id, message, code });
  }, dev.jobMs / 2);
  return id;
}

function finishJob(id, result, stopped = false) {
  if (!job || job.id !== id) return;
  job = null;
  const r = typeof result === 'function' ? result() : result ?? null;
  push({ type: 'job.done', job: id, result: stopped && r && typeof r === 'object' ? { ...r, stopped } : r });
}

// a fake translate run over `ids` (default: the first 20 "new" lines): progress, two lines per
// tick that really change the stub's LINES, and log lines at all three levels
function fakeRun(ids, ms = 5000, steps = 10) {
  const todo = (ids ? ids.map(lineById) : LINES.filter((l) => l.status === 'new').slice(0, 20));
  const per = Math.ceil(todo.length / steps);
  const counts = { ok: 0, kept: 0, failed: 0, skipped: 0 };
  let k = 0;
  const tick = (i) => {
    const out = [];
    const batch = todo.slice((i - 1) * per, i * per);
    out.push({ type: 'job.log', text: `batch ${i}/${steps} · ${batch.length} lines sent`, level: 'normal' });
    for (const l of batch) {
      k += 1;
      const keep = k % 7 === 0, thought = !keep && k % 4 === 0;
      const tr = POOL[l.n % POOL.length][1] + (ids ? '（再翻）' : '');
      if (keep) Object.assign(l, { translation: l.source, status: 'kept', why: 'Looks like a refusal', rejected: tr });
      else Object.assign(l, { translation: tr, status: 'ok', why: '', by: thought ? 'gemma4-mero+think' : 'gemma4-mero' });
      counts[keep ? 'kept' : 'ok'] += 1;
      out.push({ type: 'translate.line', id: l.id, n: l.n, kind: 'dialogue', speaker: l.speaker, source: l.source,
        translation: l.translation, status: l.status, why: l.why, thought });
      out.push({ type: 'job.log', level: 'full', text: `#${l.n} ${l.source.slice(0, 30)} > ${l.translation.slice(0, 30)}` });
    }
    out.push({ type: 'job.log', level: 'less', text: `${Math.min(i * per, todo.length)} of ${todo.length} done, ${counts.kept} kept so far` });
    out.push({ type: 'translate.progress', done: Math.min(i * per, todo.length), total: todo.length, counts: { ...counts },
      eta_s: ((steps - i) * ms) / (steps + 1) / 1000 });
    return out;
  };
  return { tick, steps, ms, result: () => ({ ...counts, stopped: false }) };
}

const progress = (total) => (i, steps) => {
  const done = Math.round((total * i) / steps);
  return [{ type: 'translate.progress', done, total, counts: { ok: done - 1, kept: 1, failed: 0, skipped: 0 },
    eta_s: ((steps - i) * dev.jobMs) / (steps + 1) / 1000 }];
};

// ------------------------------------------------------------------ the Api
export const api = {
  // library: state, settings, games, play
  get_state() {
    return { settings: clone(SETTINGS), games: api.list_games(), current: clone(current),
      busy: job && { ...job }, running: clone(running), live: clone(LIVE),
      languages: [['Traditional Chinese', 'zh-Hant'], ['Simplified Chinese', 'zh-Hans'], ['English', 'en']],
      modes: ['dynamic', 'strict_ja'] };
  },
  set_settings(patch) {
    for (const [k, v] of Object.entries(patch || {})) {
      if (!(k in SETTINGS)) fail('unknown setting: ' + k);
      SETTINGS[k] = v;
    }
    return clone(SETTINGS);
  },
  list_games() {
    return clone([...GAMES].sort((a, b) => (a.opened < b.opened ? 1 : -1)));
  },
  add_game(path = null) {
    const root = path || 'D:\\Games\\新しいゲーム';     // null: the folder dialog "chose" this
    let g = GAMES.find((x) => x.root === root);
    if (!g) {
      g = game(root.split('\\').pop(), 'rpgmmv', { root });
      GAMES.push(g);
    }
    const cur = job ? null : openRow(g);
    if (!cur) g.opened = now();
    push({ type: 'games.changed' });
    return { game: clone(g), opened: !!cur, current: cur };
  },
  find_folder(root, path = null) {
    const g = findGame(root);
    const to = path || g.root.replace(/[^\\]+$/, (n) => n + ' (moved)');   // null: the dialog "chose" this
    Object.assign(g, { root: to, name: to.split('\\').pop(), missing: false });
    push({ type: 'games.changed' });
    return clone(g);
  },
  remove_game(root) {
    GAMES.splice(GAMES.indexOf(findGame(root)), 1);
    push({ type: 'games.changed' });
  },
  open_game(root) {
    if (job) fail('busy');
    return openRow(findGame(root));
  },
  open_project_file(path = null) {
    if (job) fail('busy');
    return openRow(GAMES[0], path || 'D:\\Backup\\カノジョ体験\\project.json');
  },
  save_project_copy(path = null) {
    if (!current || !current.has_project) fail('No project is open');
    return path || 'D:\\Backup\\project-copy.json';
  },
  play(root) {
    if (running) fail(`${running.name} is still running. Close it first.`);
    const g = findGame(root);
    if (g.kind === 'unity' && !LIVE.running) api.live_start();   // Play makes sure it runs
    running = { root: g.root, name: g.name, kind: g.kind, pid: 4321 };
    push({ type: 'game.started', ...running });
    setTimeout(() => {
      running = null;
      push({ type: 'game.exited', root: g.root });
    }, dev.gameMs);
    return clone(running);
  },
  set_exe(root, path = null) {
    const g = findGame(root);
    g.exe = path ? path.split('\\').pop() : g.exe;
    return g.exe;
  },
  show_folder(root) {
    findGame(root);
    return null;
  },

  // the open game's Overview and its jobs
  overview() {
    if (!current) fail('No game is open');
    const g = findGame(current.root);
    return {
      counts: current.has_project ? { lines: 13390, ok: 12920, edited: 1, kept: 12, skipped: 234, new: 395,
        flagged: 3, translatable: 13156, done: 12921 } : null,
      patched: g.patched, warn_patched: g.patched,
      extract: current.has_project ? { lines: 13390, extracted_at: '2026-12-21 08:07:12', new_since_last: 395 } : null,
      coverage: current.has_project ? [
        { where: 'Set variable text', n: 181, example: '"なし"', drawn: true },
        { where: 'Script text', n: 136, example: 'skt_learn(2, "エロスキル"…', drawn: true },
        { where: 'Achievement categories', n: 7, example: 'プロローグ', drawn: true },
        { where: 'Variable limits, labels', n: 6, example: 'メス欲', drawn: true },
        { where: 'Comments and editor labels', n: 12584, example: '◆イベント', drawn: false },
      ] : [],
      backups: clone(backupsOf(g)),
    };
  },
  extract() {
    if (!current) fail('No game is open');
    return startJob('extract', 'Extract', null, { lines: 13390 });
  },
  translate() {
    if (!current || !current.has_project) fail('Extract the game first');
    const r = fakeRun(null, dev.runMs);
    return startJob('translate', 'Translate', r.tick, r.result, { ms: r.ms, steps: r.steps });
  },
  retranslate(ids) {
    if (!ids || !ids.length) fail('No lines selected');
    ids.forEach(lineById);
    const r = fakeRun(ids, Math.min(dev.runMs, 1500 + ids.length * 200), Math.min(ids.length, 6));
    return startJob('retranslate', `Re-translate ${ids.length} line(s)`, r.tick, r.result, { ms: r.ms, steps: r.steps });
  },
  stop() {
    if (job) {
      const id = job.id;
      setTimeout(() => finishJob(id, { stopped: true }, true), 300);
    }
    return null;
  },
  patch() {
    if (!current || !current.has_project) fail('Extract the game first');
    const g = findGame(current.root);
    return startJob('patch', 'Patch', null, () => {
      g.patched = true;
      current.patched = true;
      backupsOf(g).unshift({ created: now() + ':00', files: 134, status: 'applied',
        path: g.root + '\\_rpgt_backups\\' + Date.now(), in_game: true });
      return { status: 'applied', files: ['data/Map001.json', 'data/CommonEvents.json'] };
    });
  },
  rollback(backup_path, force = false) {
    if (!current) fail('No game is open');
    const g = findGame(current.root);
    const b = backupsOf(g).find((x) => x.path === backup_path) || fail('No such backup: ' + backup_path);
    if (dev.rollbackChanged && !force) return failJob('Roll back', 'Roll back refused: 3 file(s) changed since patch', 'changed');
    return startJob('rollback', 'Roll back', null, () => {
      b.status = 'rolled_back';
      g.patched = backupsOf(g).some((x) => x.status === 'applied');
      current.patched = g.patched;
      return { files: b.files, force };
    });
  },

  // Review
  review_lines(status = 'all', scene = '', text = '', offset = 0, limit = 200) {
    const all = needProject();
    const shownRows = filtered(status, scene, text);
    const count = (s) => all.filter((l) => l.status === s).length;
    return { total: shownRows.length,
      counts: { all: all.length, kept: count('kept'), edited: count('edited'), new: count('new'),
        flagged: all.filter((l) => l.flagged).length, offlist: all.filter((l) => lineOff(l).length).length },
      rows: shownRows.slice(offset, offset + Math.min(limit, 500)).map(row) };
  },
  line_detail(id) {
    const l = lineById(id);
    const i = LINES.indexOf(l);
    const k = SETTINGS.context_window;
    return { ...row(l), file: l.file, rejected: l.status === 'kept' ? l.rejected : '', by: l.by,
      context: LINES.slice(Math.max(0, i - k), i).map((p) => [p.source, p.translation]) };
  },
  save_line(id, text) {
    if (job) fail('busy');
    const l = lineById(id);
    if (text !== l.translation) setLine(l, text);
    return row(l);
  },
  use_rejected(id) {
    if (job) fail('busy');
    const l = lineById(id);
    if (!l.rejected) fail('This line has no rejected answer');
    setLine(l, l.rejected);
    return row(l);
  },
  toggle_flag(ids) {
    if (job) fail('busy');
    const ls = (ids || []).map(lineById);
    const flag = !ls.every((l) => l.flagged);
    ls.forEach((l) => { l.flagged = flag; });
    return ls.map(row);
  },
  revert_line(id) {
    if (job) fail('busy');
    const l = lineById(id);
    const prev = prevEdit.get(id) || fail('Nothing to revert for this line');
    prevEdit.delete(id);
    [l.translation, l.status, l.by] = prev;
    return row(l);
  },
  replace_preview(find, repl, status = 'all', scene = '', text = '') {
    const { hits, places } = replacePlan(find, repl, status, scene, text);
    return { lines: hits.length, places, names: 0 };
  },
  replace_all(find, repl, status = 'all', scene = '', text = '') {
    if (job) fail('busy');
    const { hits, places } = replacePlan(find, repl, status, scene, text);
    if (hits.length) {
      replaceUndo = hits.map((l) => [l, l.translation, l.status, l.by]);
      hits.forEach((l) => Object.assign(l, { translation: l.translation.split(find).join(repl), status: 'edited', by: 'hand' }));
    }
    return { lines: hits.length, places, names: 0 };
  },
  undo_replace() {
    if (job) fail('busy');
    const undo = replaceUndo;
    replaceUndo = null;
    if (!undo) return 0;
    undo.forEach(([l, t, s, b]) => Object.assign(l, { translation: t, status: s, by: b }));
    return undo.length;
  },

  // Providers
  list_providers() {
    const def = PROVIDERS.find((p) => p.id === SETTINGS.default_provider) || PROVIDERS.find((p) => p.enabled !== false);
    return { items: PROVIDERS.map(provRow), default: def ? def.id : '',
      servers: SERVERS.map((name, i) => ({ name, ...SERVER_LEVERS[i] })), thinking: { ...THINKING },
      kinds: ['local', 'cloud', 'agent'], agent_styles: ['claude-code', 'opencode', 'agy'],
      http_styles: ['openai', 'anthropic'], max_requests: 62 };
  },
  save_provider(profile) {
    const p = findProv(profile && profile.id);
    for (const [k, v] of Object.entries(profile)) {
      if (k === 'api_key' && v === mask(p.api_key)) continue;     // the masked echo keeps the key
      if (k in p && k !== 'id' && k !== 'speed_test') p[k] = v;
    }
    push({ type: 'providers.changed' });
    return provRow(p);
  },
  add_provider() {
    const p = prov(uniqueId('New provider'), 'New provider', 'cloud', { base_url: 'https://api.openai.com/v1' });
    PROVIDERS.push(p);
    push({ type: 'providers.changed' });
    return provRow(p);
  },
  duplicate_provider(id) {
    const src = findProv(id);
    const label = src.label + ' copy';
    const p = { ...clone(src), id: uniqueId(label), label, speed_test: null };
    PROVIDERS.push(p);
    push({ type: 'providers.changed' });
    return provRow(p);
  },
  delete_provider(id) {
    PROVIDERS.splice(PROVIDERS.indexOf(findProv(id)), 1);
    PROVIDERS.forEach((q) => { q.fallback = q.fallback.filter((x) => x !== id); });
    push({ type: 'providers.changed' });
    return null;
  },
  set_default_provider(id) {
    findProv(id);
    SETTINGS.default_provider = id;
    push({ type: 'providers.changed' });
    return null;
  },
  list_models(id) {
    const p = findProv(id);
    return p.kind === 'agent' ? ['gemini-3-pro', 'gemini-3-flash'] : [p.model || 'gemma'];
  },
  test_connection(id) {
    const p = findProv(id);
    return p.id === 'gemma4-mero' ? { ok: true, message: 'Online, G4-MeroMero-v2-31B', ms: 412 }
      : { ok: false, message: 'Connection refused', ms: 0 };
  },
  speed_test(id) {
    const p = findProv(id);
    const levels = p.speed_test ? p.speed_test.levels : [level(1, 1), level(2, 1.9)];
    return startJob('speed_test', 'Speed test: ' + p.label,
      (i) => (levels[i - 1] ? [{ type: 'speed.level', ...levels[i - 1] }] : []),
      () => ({ id, best: 8, stopped_because: '', speed_test: clone(p.speed_test) }));
  },
  apply_speed(id) {
    const p = findProv(id);
    const best = (p.speed_test && p.speed_test.best) || fail('No speed test result to apply');
    p.concurrency = best;
    push({ type: 'providers.changed' });
    return best;
  },

  // Unity games
  unity_info(root) {
    const g = findGame(root);
    const on = unityOn(g);
    return { detected: unityDetect(g), installed: on, lang: on ? 'zh-Hant' : '', font_fallback: on,
      lines_file: on ? g.root + '\\BepInEx\\Translation\\zh-Hant\\Text\\_AutoGeneratedTranslations.txt' : null,
      seen: on ? SEEN.filter((r) => !r.kept).length + liveSeq : 0 };
  },
  unity_install(root, lang = 'zh-Hant') {
    findGame(root);
    return startJob('unity_install', 'unity_install ' + root, (i) => [{ type: 'job.log', level: 'normal', text: ['copying BepInEx', 'copying XUnity AutoTranslator', 'writing the server address', 'adding the font fallback', 'done'][i - 1] }],
      () => { UNITY_INSTALLED[root] = true; return { root, lang }; });
  },
  unity_reinstall(root, lang = 'zh-Hant') {
    findGame(root);
    return startJob('unity_reinstall', 'unity_reinstall ' + root, null, () => { UNITY_INSTALLED[root] = true; return { root, lang }; });
  },
  unity_reconfigure(root, lang = 'zh-Hant') {
    findGame(root);
    return startJob('unity_reconfigure', 'unity_reconfigure ' + root, null,
      { root, lang, url: 'http://127.0.0.1:4404/translate' });
  },
  unity_uninstall(root) {
    findGame(root);
    return startJob('unity_uninstall', 'unity_uninstall ' + root, null, () => { UNITY_INSTALLED[root] = false; return { root }; });
  },
  lines_seen(root, filter = 'all', text = '', offset = 0, limit = 200) {
    findGame(root);
    const counts = { all: SEEN.length, kept: SEEN.filter((r) => r.kept).length, edited: SEEN.filter((r) => r.edited).length,
      offlist: SEEN.filter((r) => offOf(r.source, r.translation, r.source).length && !r.kept).length };
    let rows = SEEN.filter((r) => filter === 'all' || (filter === 'kept' ? r.kept : filter === 'offlist' ? !r.kept && offOf(r.source, r.translation, r.source).length : r.edited));
    const key = (text || '').trim().toLowerCase();
    if (key) rows = rows.filter((r) => (r.source + '\n' + r.translation).toLowerCase().includes(key));
    return { total: rows.length, counts, rows: clone(rows.slice(offset, offset + Math.min(limit, 500)))
      .map((r) => ({ ...r, off: r.kept ? [] : offOf(r.source, r.translation, r.source) })) };
  },
  save_seen(root, source, translation) {
    if (job) fail('busy');
    findGame(root);
    const r = SEEN.find((x) => x.source === source) || fail('Nothing to save');
    Object.assign(r, { translation, edited: true, kept: false, reason: '' });
    seenUndo = null;
    return { ...clone(r), posted: true, off: offOf(source, translation, source) };
  },
  seen_replace_preview(root, find, repl) {
    findGame(root);
    if (!find) fail('Nothing to find');
    const hits = SEEN.filter((r) => r.translation.includes(find));
    return { lines: hits.length, places: hits.reduce((n, r) => n + r.translation.split(find).length - 1, 0) };
  },
  seen_replace_all(root, find, repl) {
    if (job) fail('busy');
    const res = api.seen_replace_preview(root, find, repl);
    const hits = SEEN.filter((r) => r.translation.includes(find));
    seenUndo = hits.map((r) => [r, r.translation, r.edited]);
    hits.forEach((r) => Object.assign(r, { translation: r.translation.split(find).join(repl), edited: true }));
    return { ...res, posted: true };
  },
  seen_undo(root) {
    if (job) fail('busy');
    findGame(root);
    const undo = seenUndo;
    seenUndo = null;
    if (!undo) return 0;
    undo.forEach(([r, t, e]) => Object.assign(r, { translation: t, edited: e }));
    return undo.length;
  },

  // MTool export
  mtool_translate(path = null) {
    const p = path || MTOOL_LAST.path;
    const total = 151;
    return startJob('mtool', 'MTool translate: ' + p.split('\\').pop(),
      (i, steps) => {
        const done = Math.round((total * i) / steps);
        return [{ type: 'mtool.progress', done, total },
          { type: 'job.log', level: 'full', text: `#${i * 3} 行きましょう > 走吧` },
          { type: 'job.log', level: 'normal', text: `batch ${done}/${total} · ${i === 3 ? 1 : 0} failures` },
          { type: 'job.log', level: 'less', text: `${done} of ${total} batches done` }];
      },
      () => {
        const out = p.replace(/\.json$/i, '.translated.json');
        mtoolLast = { path: p, out_path: out, summary: { ...clone(MTOOL_LAST.summary), out_path: out } };
        return mtoolLast.summary;
      });
  },
  mtool_last() {
    return clone(mtoolLast);
  },
  open_output_folder() {
    if (!mtoolLast) fail('No output yet');
    return null;
  },

  // live server
  live_status() {
    return clone(LIVE);
  },
  live_start() {
    LIVE.running = true;
    LIVE.error = undefined;
    push({ type: 'live.status', ...clone(LIVE) });
    return clone(LIVE);
  },
  live_stop() {
    LIVE.running = false;
    push({ type: 'live.status', ...clone(LIVE) });
    return null;
  },

  // word list
  words_list() {
    const all = wItems().filter((x) => x.done);
    const words = wordsOf().map((w) => ({ ...clone(w),
      lines: all.filter((x) => x.source.includes(w.source)).length,
      off: all.filter((x) => x.source.includes(w.source) && !x.translation.includes(w.target) && !w.fine.includes(x.key)).length, names: 0 }));
    return { lang: 'zh-Hant', words, off_total: all.filter((x) => offOf(x.source, x.translation, x.key).length).length, blocked: '' };
  },
  words_put(source, target, kind = 'other', was = null) {
    if (!source.trim() || !target.trim()) fail('The word is empty');
    const ws = wordsOf();
    let w = ws.find((x) => x.source === source);
    if (!w) ws.push(w = { source, target, kind, old: [], fine: [] });
    if (w.target !== target) { w.old.push(w.target); w.fine = []; }
    w.old = [...new Set([...w.old, ...(was || [])])].filter((o) => o !== target);
    Object.assign(w, { target, kind });
    return { entry: clone(w), plan: wPlan([w]).info };
  },
  words_remove(source) {
    const ws = wordsOf(), i = ws.findIndex((w) => w.source === source);
    if (i >= 0) ws.splice(i, 1);
    return i >= 0;
  },
  words_plan(sources, include_edited = false) {
    return wPlan(wordsOf().filter((w) => sources.includes(w.source)), include_edited).info;
  },
  words_fix(sources, include_edited = false, skip = null) {
    return wFix(wordsOf().filter((w) => sources.includes(w.source)), include_edited, skip || []);
  },
  words_undo() {
    if (job) fail('busy');
    const undo = wordsUndo || [];
    wordsUndo = null;
    undo.forEach(([l, t]) => { l.translation = t; });
    return undo.length;
  },
  words_fine(source, keys, fine = true) {
    const w = wordsOf().find((x) => x.source === source);
    w.fine = fine ? [...w.fine, ...keys] : w.fine.filter((k) => !keys.includes(k));
    return null;
  },

  // helper chat, scripted
  helper_state() { return { items: clone(chat), thinking }; },
  helper_clear() { chatReset(); return null; },
  helper_send(text, page = '', open_key = '') {
    if (job) fail('busy');
    if (thinking) fail('Wait for the answer first');
    said('me', text);
    thinking = true;
    chatChanged();
    const gen = chatGen;
    setTimeout(() => {
      if (gen !== chatGen) return;
      thinking = false;
      chatAnswer(text, open_key);
      chatChanged();
    }, 700);
    return null;
  },
  helper_card(id, action, options = null) {
    const c = chat.find((x) => x.id === id) || fail('This card is gone');
    const o = options || {};
    const done = (result, undo = false) => { Object.assign(c, { status: 'done', result, can_undo: undo }); chatChanged(); return null; };
    if (action === 'undo') return done(`Undone: ${api.words_undo()} lines back as before. The word list is unchanged.`);
    if (action === 'cancel') { c.status = 'cancelled'; chatChanged(); return null; }
    if (job) fail('busy');
    if (c.type === 'line') {
      if (isUnity()) api.save_seen(current.root, c.data.key, c.data.text); else api.save_line(c.data.key, c.data.text);
      return done('Saved. The line counts as edited by you.');
    }
    if (c.type === 'retranslate') {
      c.status = 'running';
      c.job = wFix([], false, [], () => done('Fixed 3 lines.'));
      chatChanged();
      return null;
    }
    const ws = c.data.words.filter((w) => !o.words || o.words.includes(w.source));
    if (!ws.length) fail('Tick at least one word');
    ws.forEach((w) => api.words_put(w.source, w.target, w.kind, w.was));
    if (action !== 'apply_fix') return done('Added. Old lines are unchanged.');
    c.status = 'running';
    c.job = wFix(ws, o.include_edited, o.skip || [], (r) => done(`Added. Fixed ${r.fixed} lines.`, r.fixed > 0));
    chatChanged();
    return null;
  },
};

openRow(GAMES[0]);                       // the dev page starts with カノジョ体験 open
window.rpgtStub = api;
window.rpgtDev = dev;
