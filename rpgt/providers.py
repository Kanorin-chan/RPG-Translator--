"""Provider layer: OpenAI-compatible and Anthropic Messages chat, coding-agent CLIs
(Claude Code, opencode, agy) run headless, profiles, model lists, fallback."""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

from rpgt import paths
CONFIG_PATH = paths.CONFIG_PATH  # patched by tests
LOCAL_DEFAULT_ID = "local-default"
ANTHROPIC_VERSION = "2023-06-01"
USER_AGENT = "RPG-Translator/1"  # default urllib UA is blocked by some CDNs

RETRY_AFTER_CAP = 60.0   # never sleep longer than this on one 429
BACKOFF_BASE = 2.0       # seconds; doubles per 429 (module var so tests can shrink it)
BACKOFF_CAP = 60.0

# thinking_off strategies as data: extra top-level fields merged into the payload.
THINKING_OFF = {
    "reasoning_effort_none": {"reasoning_effort": "none"},  # LM Studio lever (STATUS.md)
    # llama.cpp / vLLM lever; they ignore reasoning_effort (verified on llama-server, 2026-12-06)
    "enable_thinking_false": {"chat_template_kwargs": {"enable_thinking": False}},
    "none": {},
    "anthropic_budget_zero": {},  # off == the "thinking" field is simply omitted
}

# Profile field "thinking": never / only when a line goes alone (retry, re-translate) / every request.
# Measured on llama-server + gemma, 4096-token slots (2026-12-20): lines that had failed, retried alone:
# 1/10 accepted without thinking, 8/10 with. In a 40-line batch it drafts line by line, hits any cap
# after a few lines and in about 1 of 3 runs goes on drafting inside the answer; 5 lines fit the cap.
THINKING_MODES = ("off", "retries", "all")
THINK_CAP = 2048      # thinking tokens, on top of the answer's own limit (llama.cpp: a hard cap)
THINK_BATCH = 5       # most lines per batch that get thought through within THINK_CAP
UNCAPPED_ROOM = 8192  # extra max_tokens where only an effort level can be sent, not a hard cap

# What the Providers page calls each thinking setting.
THINKING_LABELS = {"off": "Off", "retries": "Retries only", "all": "Every line (slow)"}

KINDS = ("local", "cloud", "agent")   # a profile's "kind"
HTTP_STYLES = ("openai", "anthropic")
# The server programs the Providers page offers: (name, style, thinking_off). Picking the program sets
# both fields, because it decides how thinking is switched (see THINKING_OFF and _set_thinking).
SERVERS = (("llama.cpp / vLLM", "openai", "enable_thinking_false"),
           ("LM Studio", "openai", "reasoning_effort_none"),
           ("OpenAI-compatible", "openai", "none"),
           ("Anthropic", "anthropic", "anthropic_budget_zero"))


def server_name(provider):
    """The SERVERS name for a profile's style + thinking_off (a lever it does not know = generic)."""
    style, lever = provider.get("style", "openai"), provider.get("thinking_off")
    for name, s, l in SERVERS:
        if s == style and (l == lever or style == "anthropic"):
            return name
    return "OpenAI-compatible"
# Agent styles: "style" picks the CLI; one headless turn per call.
AGENT_STYLES = ("claude-code", "opencode", "agy")
AGENT_EXE = {"claude-code": "claude", "opencode": "opencode", "agy": "agy"}
# Claude Code has no model-list command: its --model aliases. Field stays editable.
CLAUDE_CODE_MODELS = ("sonnet", "opus", "haiku", "fable")
AGY_MAX_PROMPT = 30000  # agy takes the prompt as argv; Windows caps it at 32767 chars
# .cmd shims re-parse argv in cmd.exe, so free text goes via stdin/file, never argv.
_CMD_UNSAFE_RE = re.compile(r'["%^&|<>!\r\n]')
_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0  # CREATE_NO_WINDOW


def is_agent(provider):
    return provider.get("style") in AGENT_STYLES


def describe(provider):
    """What a profile really runs, e.g. 'agy · gemini-3.8-flash-medium'. Labels can lie."""
    head = provider.get("style") if is_agent(provider) else (provider.get("kind") or "local")
    return "%s · %s%s" % (head, (provider.get("model") or "").strip() or "default model",
                          " +think" if thinking_mode(provider) == "all" else "")


def thinking_mode(provider):
    """One of THINKING_MODES. Always off for agents: their CLI or model name decides."""
    mode = provider.get("thinking") or "off"
    return mode if mode in THINKING_MODES and not is_agent(provider) else "off"


def for_single(provider):
    """The profile to use for a line sent alone: "retries" means thinking is on there."""
    return dict(provider, thinking="all") if thinking_mode(provider) == "retries" else provider


def batch_limit(provider, n):
    """`n`, lowered when every batch is thought through under a hard cap."""
    capped = provider.get("thinking_off") == "enable_thinking_false" and provider.get("style") != "anthropic"
    return min(n, THINK_BATCH) if capped and thinking_mode(provider) == "all" else n


class ProviderError(RuntimeError):
    def __init__(self, msg, status=None, retryable=False):
        super().__init__(msg)
        self.status = status
        self.retryable = retryable


class RateLimited(ProviderError):
    pass


# --------------------------------------------------------------------------- #
# profiles
# --------------------------------------------------------------------------- #
def mask_key(key):
    if not key:
        return ""
    if len(key) < 12:
        return "****"
    return key[:3] + "****" + key[-4:]


def new_provider(**kw):
    kind = kw.get("kind", "local")
    p = {
        "id": "", "label": "", "kind": kind, "style": "openai", "base_url": "",
        "command": "",  # agent kinds: CLI path override; blank = find it on PATH
        "api_key": "", "model": "", "temperature": None, "max_tokens": None,
        "thinking_off": "reasoning_effort_none" if kind == "local" else "none",
        "thinking": "off",
        "concurrency": 1, "rpm": 0, "enabled": True, "fallback": [],
        "speed_test": None,  # {"date", "levels", "best"} of the last concurrency test
    }
    p.update(kw)
    if not p["label"]:
        p["label"] = p["id"]
    return p


def unique_id(base, items):
    """A profile id from a label: slug of `base`, numbered while an item in `items` has it."""
    slug = re.sub(r"[^a-z0-9]+", "-", base.lower()).strip("-") or "provider"
    ids, cand, n = {p["id"] for p in items}, slug, 2
    while cand in ids:
        cand = "%s-%d" % (slug, n)
        n += 1
    return cand


def normalize_url(base_url, style):
    if style in AGENT_STYLES:
        return ""  # agents are a local process, not a URL
    u = (base_url or "").strip().rstrip("/")
    if style == "anthropic":
        for suffix in ("/v1/messages", "/v1"):
            if u.endswith(suffix):
                u = u[: -len(suffix)]
                break
        return u + "/v1/messages"
    if u.endswith("/chat/completions"):
        return u
    if re.match(r"^https?://[^/]+$", u):  # bare host
        return u + "/v1/chat/completions"
    return u + "/chat/completions"


def reasoning_effort_for(provider):
    extra = THINKING_OFF.get(provider.get("thinking_off"), {})
    return extra.get("reasoning_effort", "")


def providers_path():
    base = os.environ.get("APPDATA")
    d = os.path.join(base, "RPG-Translator") if base else paths.DATA_DIR
    return os.path.join(d, "providers.json")


def _synth_local():
    cfg = {}
    try:
        with open(CONFIG_PATH, encoding="utf-8") as f:
            cfg = json.load(f)
    except (OSError, ValueError):
        pass
    p = new_provider(
        id=LOCAL_DEFAULT_ID, label="Local (from config.json)", kind="local",
        base_url=cfg.get("endpoint_url", "http://127.0.0.1:8123/v1/chat/completions"),
        model=cfg.get("model", ""),
        concurrency=int(cfg.get("concurrency", 1) or 1),
    )
    # config.json's reasoning_effort "none" maps to the strategy; empty/other = nothing
    p["thinking_off"] = ("reasoning_effort_none"
                         if cfg.get("reasoning_effort", "none") == "none" else "none")
    return p


def load_providers():
    try:
        with open(providers_path(), encoding="utf-8") as f:
            data = json.load(f)
        items = data.get("providers", []) if isinstance(data, dict) else data
        return [new_provider(**p) for p in items]
    except (OSError, ValueError):
        return [_synth_local()]


def save_providers(providers):
    path = providers_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"version": 1, "providers": providers}, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def make_cfg(base_cfg, provider):
    cfg = dict(base_cfg)
    cfg["endpoint_url"] = normalize_url(provider["base_url"], provider.get("style", "openai"))
    cfg["model"] = provider["model"]
    cfg["reasoning_effort"] = reasoning_effort_for(provider)
    cfg["concurrency"] = int(provider.get("concurrency") or 1)
    cfg["provider"] = provider
    return cfg


# --------------------------------------------------------------------------- #
# transport
# --------------------------------------------------------------------------- #
def backoff_delay(n, retry_after=None):
    try:
        if retry_after is not None:
            return min(max(float(retry_after), 0.0), RETRY_AFTER_CAP)
    except (TypeError, ValueError):
        pass  # HTTP-date form: fall through to exponential
    return min(BACKOFF_CAP, BACKOFF_BASE * (2 ** n))


def _redact(text, key):
    return text.replace(key, "***") if key else text


def build_request(provider, system, user, temperature, max_tokens):
    """Return (url, headers, payload) without sending anything."""
    style = provider.get("style", "openai")
    url = normalize_url(provider["base_url"], style)
    if temperature is None:
        temperature = provider.get("temperature")
    if max_tokens is None:
        max_tokens = provider.get("max_tokens")
    headers = {"Content-Type": "application/json", "User-Agent": USER_AGENT}
    key = provider.get("api_key") or ""
    if style == "anthropic":
        headers["x-api-key"] = key
        headers["anthropic-version"] = ANTHROPIC_VERSION
        payload = {
            "model": provider["model"],
            "max_tokens": int(max_tokens or 4096),  # required by the API
            "system": system,
            "messages": [{"role": "user", "content": user}],
        }
        if temperature is not None:
            payload["temperature"] = min(float(temperature), 1.0)
    else:
        if key:
            headers["Authorization"] = "Bearer " + key
        payload = {
            "model": provider["model"],
            "messages": [{"role": "system", "content": system},
                         {"role": "user", "content": user}],
            "stream": False,
        }
        if temperature is not None:
            payload["temperature"] = temperature
        if max_tokens is not None:
            payload["max_tokens"] = int(max_tokens)
    _set_thinking(provider, payload)
    return url, headers, payload


def _set_thinking(provider, payload):
    """Switch thinking off, or on with room for it: thinking tokens count against max_tokens,
    so without the extra room the answer comes back empty."""
    lever = provider.get("thinking_off")
    if thinking_mode(provider) != "all":
        payload.update(THINKING_OFF.get(lever, {}))
        return
    room = UNCAPPED_ROOM
    if provider.get("style") == "anthropic":
        payload["thinking"] = {"type": "adaptive"}
        payload["output_config"] = {"effort": "medium"}
        payload.pop("temperature", None)  # not accepted together with thinking
    elif lever == "enable_thinking_false":
        room = THINK_CAP
        payload["chat_template_kwargs"] = {"enable_thinking": True}
        payload["thinking_budget_tokens"] = room  # llama.cpp: hard cap, then it must answer
    else:
        payload["reasoning_effort"] = "medium"
    if payload.get("max_tokens") is not None:
        payload["max_tokens"] += room


# a server without a reasoning parser leaves the thinking in front of the answer
_THINK_TAG_RE = re.compile(r"^\s*<think>.*?</think>\s*", re.S)


def strip_thinking(text):
    return _THINK_TAG_RE.sub("", text)


def _parse(provider, data):
    try:
        if provider.get("style", "openai") == "anthropic":
            text = "".join(b.get("text", "") for b in data["content"]
                           if b.get("type") == "text")
            cut = data.get("stop_reason") == "max_tokens"
        else:
            choice = data["choices"][0]
            text = strip_thinking(choice["message"]["content"] or "")
            cut = choice.get("finish_reason") == "length"
    except (KeyError, IndexError, TypeError, AttributeError) as e:
        raise ProviderError("unexpected response shape: %r" % (e,))
    if cut and not text.strip():
        raise ProviderError("hit the token limit before answering (thinking used it up): pick "
                            "the right thinking switch for this server, or lower the batch size")
    return text


# --------------------------------------------------------------------------- #
# agents (Claude Code / opencode / agy as a headless CLI)
# --------------------------------------------------------------------------- #
def agent_exe(provider):
    name = (provider.get("command") or "").strip().strip('"') or AGENT_EXE[provider["style"]]
    path = shutil.which(name)
    if not path:
        raise ProviderError("%s not found - install it or set Command to its full path" % name)
    return path


def agent_workdir():
    """Empty cwd, so agents load no project files (CLAUDE.md, AGENTS.md)."""
    d = os.path.join(tempfile.gettempdir(), "rpgt-agent")
    os.makedirs(d, exist_ok=True)
    return d


def build_agent_cmd(provider, exe, system, user, sys_file=None):
    """Return (argv, stdin_text). claude-code reads the system prompt from sys_file."""
    style = provider["style"]
    model = (provider.get("model") or "").strip()
    if style == "claude-code":
        argv = [exe, "-p", "--output-format", "json", "--tools", "",
                "--system-prompt-file", sys_file, "--setting-sources", "",
                "--strict-mcp-config", "--no-session-persistence",
                "--disable-slash-commands"]
        if model:
            argv += ["--model", model]
        return argv, user
    merged = system + "\n\n" + user  # no system-prompt flag on these two
    if style == "opencode":
        argv = [exe, "run", "--format", "json", "--archived"]
        if model:
            argv += ["-m", model]
        return argv, merged
    if len(merged) > AGY_MAX_PROMPT:
        raise ProviderError("prompt too long for agy (%d chars); lower the batch size"
                            % len(merged))
    argv = [exe, "--output-format", "json", "--disable-slash-commands"]
    if model:
        argv += ["--model", model]
    return argv + ["-p=" + merged], None  # attached form: agy rejects a "-"-leading value


def _check_argv(argv):
    if os.path.splitext(argv[0])[1].lower() not in (".cmd", ".bat"):
        return
    for a in argv[1:]:
        if _CMD_UNSAFE_RE.search(a):
            raise ProviderError("unsafe character for a .cmd launcher in argument %r" % a[:60])


def _run_proc(argv, stdin_text, timeout, cwd):
    """Run argv; kill the whole tree on timeout (a .cmd shim leaves node behind)."""
    try:
        proc = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, cwd=cwd, creationflags=_NO_WINDOW)
    except OSError as e:
        raise ProviderError("could not start %s: %r" % (argv[0], e))
    try:
        out, err = proc.communicate((stdin_text or "").encode("utf-8"), timeout=timeout)
    except subprocess.TimeoutExpired:
        if sys.platform == "win32":
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                           capture_output=True, creationflags=_NO_WINDOW)
        else:
            proc.kill()
        proc.communicate()
        raise ProviderError("%s timed out after %ss" % (os.path.basename(argv[0]), timeout),
                            None, True)
    return proc.returncode, out.decode("utf-8", "replace"), err.decode("utf-8", "replace")


def _tail(text, n=200):
    t = " ".join((text or "").split())
    return t[-n:] if t else ""


def _json_lines(out):
    for line in out.splitlines():
        line = line.strip()
        if line.startswith("{"):
            try:
                yield json.loads(line)
            except ValueError:
                continue


def _agent_error(msg, status=None):
    if status == 429 or re.search(r"\b429\b|rate.?limit", msg or "", re.I):
        return RateLimited(msg, 429, True)
    return ProviderError(msg, status, status is None or status >= 500)


def parse_agent_output(style, rc, out, err):
    """Pull the reply text out of one agent run; raise ProviderError on failure."""
    if style == "opencode":  # NDJSON events; reply = text parts of the last message
        texts, errors = [], []
        for ev in _json_lines(out):
            if ev.get("type") == "text":
                part = ev.get("part") or {}
                texts.append((part.get("messageID"), part.get("text") or ""))
            elif ev.get("type") == "error":
                e = ev.get("error")
                errors.append(json.dumps(e, ensure_ascii=False) if isinstance(e, dict) else str(e))
        if texts:
            last = texts[-1][0]
            return "".join(t for mid, t in texts if mid == last)
        if errors:
            raise _agent_error("opencode: " + _tail(errors[-1]))
    else:
        data = None
        for ev in _json_lines(out):
            data = ev  # the result object is the last JSON line
        if style == "claude-code" and data is not None:
            if data.get("is_error") or data.get("subtype") not in (None, "success"):
                raise _agent_error("claude-code: " + _tail(str(data.get("result")
                                                                  or data.get("subtype"))),
                                   data.get("api_error_status"))
            return data.get("result") or ""
        if style == "agy" and data is not None:
            if data.get("status") != "SUCCESS":
                raise _agent_error("agy: " + _tail(str(data.get("error")
                                                          or data.get("status"))))
            return (data.get("response") or "").rstrip("\n")
    if rc != 0:  # CLI-level failure (not logged in, bad flag): retrying won't help
        raise ProviderError("%s exit %d: %s" % (style, rc, _tail(err or out)))
    return ""


def _agent_once(provider, system, user, timeout):
    style = provider["style"]
    exe = agent_exe(provider)
    wd = agent_workdir()
    sys_file = None
    try:
        if style == "claude-code":
            fd, sys_file = tempfile.mkstemp(prefix="sys-", suffix=".txt", dir=wd)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(system)
        argv, stdin_text = build_agent_cmd(provider, exe, system, user, sys_file)
        _check_argv(argv)
        rc, out, err = _run_proc(argv, stdin_text, timeout, wd)
    finally:
        if sys_file:
            try:
                os.remove(sys_file)
            except OSError:
                pass
    return parse_agent_output(style, rc, out, err)


# --------------------------------------------------------------------------- #
# model lists
# --------------------------------------------------------------------------- #
def models_url(provider):
    style = provider.get("style", "openai")
    u = normalize_url(provider.get("base_url"), style)
    if style == "anthropic":
        return u[: -len("/messages")] + "/models?limit=1000"
    return u[: -len("/chat/completions")] + "/models"


def _ids(items):
    out = []
    for it in items or []:
        mid = it if isinstance(it, str) else (
            (it.get("id") or it.get("name") or it.get("model")) if isinstance(it, dict) else None)
        if mid and mid not in out:
            out.append(str(mid))
    return out


def list_models(provider, timeout=30):
    """Model ids the provider offers. Raises ProviderError when it can't tell."""
    style = provider.get("style", "openai")
    if style == "claude-code":
        return list(CLAUDE_CODE_MODELS)
    if style in AGENT_STYLES:
        argv = [agent_exe(provider), "models"]
        rc, out, err = _run_proc(argv, "", timeout, agent_workdir())
        if style == "opencode":
            ids = [l.strip() for l in out.splitlines() if re.match(r"^\S+/\S+$", l.strip())]
        else:  # agy: "id<TAB>label" rows after a "Fetching..." banner
            ids = [l.split("\t")[0].strip() for l in out.splitlines() if "\t" in l]
        if not ids:
            raise ProviderError("%s models: %s" % (style, _tail(err or out) or "exit %d" % rc))
        return ids
    if not re.match(r"^https?://", (provider.get("base_url") or "").strip()):
        raise ProviderError("set a Base URL first")
    headers = {"User-Agent": USER_AGENT}
    key = provider.get("api_key") or ""
    if style == "anthropic":
        headers["x-api-key"] = key
        headers["anthropic-version"] = ANTHROPIC_VERSION
    elif key:
        headers["Authorization"] = "Bearer " + key
    req = urllib.request.Request(models_url(provider), headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        e.close()
        raise ProviderError(_redact("HTTP %d" % e.code, key), e.code)
    except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
        raise ProviderError(_redact("network: %r" % (e,), key), None, True)
    except ValueError as e:
        raise ProviderError("bad JSON in response: %r" % (e,))
    items = data
    if isinstance(data, dict):
        items = data.get("data") if data.get("data") is not None else data.get("models")
    ids = _ids(items)
    if not ids:
        raise ProviderError("no models in the response")
    return sorted(ids, key=str.lower)


def _once(provider, system, user, temperature, max_tokens, timeout):
    if is_agent(provider):
        return _agent_once(provider, system, user, timeout)
    url, headers, payload = build_request(provider, system, user, temperature, max_tokens)
    return _parse(provider, post(provider, url, headers, payload, timeout))


def post(provider, url, headers, payload, timeout):
    """Send one request, return the decoded JSON answer. Raises ProviderError / RateLimited."""
    req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"),
                                 headers=headers, method="POST")
    key = provider.get("api_key") or ""
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            body = e.read().decode("utf-8", "replace")[:200]
        except Exception:
            body = ""
        msg = _redact("HTTP %d: %s" % (e.code, body), key)
        if e.code == 429:
            ra = e.headers.get("Retry-After") if e.headers else None
            err = RateLimited(msg, 429, True)
            err.retry_after = ra
            raise err
        raise ProviderError(msg, e.code, e.code >= 500)
    except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
        raise ProviderError(_redact("network: %r" % (e,), key), None, True)
    except ValueError as e:
        raise ProviderError("bad JSON in response: %r" % (e,))


def chat(provider, system, user, temperature=None, max_tokens=None, timeout=600,
         rate_limit_retries=4):
    """One logical request. Retries only 429 (Retry-After, else exponential);
    other errors raise ProviderError for the caller's own retry policy."""
    return with_backoff(lambda: _once(provider, system, user, temperature, max_tokens, timeout),
                        rate_limit_retries)


def with_backoff(fn, rate_limit_retries=4):
    """fn(), again after a wait while it raises RateLimited."""
    n = 0
    while True:
        try:
            return fn()
        except RateLimited as e:
            if n >= rate_limit_retries:
                raise RateLimited("rate limited after %d retries: %s" % (n, e), 429, True)
            time.sleep(backoff_delay(n, getattr(e, "retry_after", None)))
            n += 1


_DECLINE_RE = re.compile(
    r"無法|无法|不能|不可以|拒絕|拒绝|違反|违反|can['’]?t|cannot|unable to|won['’]?t"
    r"|not able to|violat|できません|お断り|いたしかねます|控えさせ", re.I)
# (what a refusal talks about, the same idea in the source) - source has it = real dialogue
_REFUSAL_TOPICS = [(re.compile(o, re.I), re.compile(s, re.I)) for o, s in (
    (r"翻譯|翻译|translat", r"訳|翻譯|翻译|translat"),
    (r"政策|polic(y|ies)|guideline", r"政策|ポリシー|規約|polic|guideline"),
    (r"露骨|色情|成人|性內容|性内容|性描寫|性描写|性暗示|性器|explicit|sexual",
     r"露骨|色情|成人|性器|性描写|性暗示|explicit|sexual"),
    (r"(這|这|此|該|该)(段|個|个|則|则)?(文本|文字|內容|内容|請求|请求)|文本", r"文本|内容"),
    (r"request|assist with|help with (that|this)|comply|fulfill|as an ai",
     r"request|assist|help|comply|fulfill"),
    (r"リクエスト|ご要望|ご依頼|この内容", r"リクエスト|要望|依頼|内容"),
)]


def is_refusal(text, source=""):
    """'can't/violates' + request/text/policy talk the source lacks. Unanchored: may follow a partial."""
    t = (text or "").strip()
    if not t or len(t) > 400 or not _DECLINE_RE.search(t):
        return False
    return any(o.search(t) and not s.search(source or "") for o, s in _REFUSAL_TOPICS)


def chat_with_fallback(providers_by_id, provider_id, system, user, temperature=None,
                       max_tokens=None, timeout=600):
    """Try provider then its fallback chain; return (text, provider_id_used)."""
    order, seen, queue = [], set(), [provider_id]
    while queue:  # breadth-first over the fallback lists, no cycles
        pid = queue.pop(0)
        if pid in seen or pid not in providers_by_id:
            continue
        seen.add(pid)
        order.append(pid)
        queue.extend(providers_by_id[pid].get("fallback") or [])
    errors = []
    for pid in order:
        p = providers_by_id[pid]
        if pid != provider_id and not p.get("enabled", True):
            continue
        try:
            text = chat(p, system, user, temperature, max_tokens, timeout)
        except RuntimeError as e:  # includes ProviderError / RateLimited
            errors.append("%s: %s" % (pid, e))
            continue
        if not text.strip() or is_refusal(text):
            errors.append("%s: %s" % (pid, "empty" if not text.strip() else "refusal"))
            continue
        return text, pid
    raise RuntimeError("all providers failed: " + " | ".join(errors))
