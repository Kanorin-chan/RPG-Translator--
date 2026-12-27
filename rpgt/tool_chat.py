# -*- coding: utf-8 -*-
"""One chat request that may ask for actions, on any provider: native tool calling where the
server has it, else the menu is written into the prompt and the model answers in JSON.

Messages: {"role": "user", "text"} · {"role": "assistant", "text", "calls"} ·
{"role": "tool", "id", "name", "text"}. A call: {"id", "name", "args"}, plus "error" when the
model's request could not be read."""
import json
import re
import threading
import uuid

from rpgt import providers

_text_only = set()        # (provider id, model) whose server refused native tools
_lock = threading.Lock()
_NO_FALLBACK = (401, 403, 429)
_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)```", re.S)
_CUT = "Your answer was too long and was cut off. Send fewer items in one request (at most 15)."
_BAD_JSON = "The request was not valid JSON. Send it again."

_TEXT_MODE = """

You can ask the app to do these actions (JSON schema of the arguments after each name):
%s

To use actions, answer with ONE JSON object and nothing else:
{"say": "short text for the user, may be empty", "actions": [{"name": "...", "args": {...}}]}
You then get the results. When you need no action, answer with plain text."""


def ask(provider, system, messages, tools, max_tokens=4096, timeout=180):
    """Returns {"text", "calls"} (+ "raw" to send back as is). Raises providers.ProviderError."""
    provider = dict(provider, thinking="off")
    key = (provider.get("id"), provider.get("model"))
    if providers.is_agent(provider) or key in _text_only:
        return _ask_text(provider, system, messages, tools, max_tokens, timeout)
    try:
        return _ask_native(provider, system, messages, tools, max_tokens, timeout)
    except providers.ProviderError as e:
        if e.status is None or e.status in _NO_FALLBACK:
            raise
        out = _ask_text(provider, system, messages, tools, max_tokens, timeout)
        with _lock:
            _text_only.add(key)
        return out


# ------------------------------------------------------------------ native
def _ask_native(provider, system, messages, tools, max_tokens, timeout):
    url, headers, payload = providers.build_request(provider, system, "", None, max_tokens)
    anthropic = provider.get("style") == "anthropic"
    if anthropic:
        payload["messages"] = _anthropic_messages(messages, provider.get("model"))
        payload["tools"] = [{"name": t["name"], "description": t["description"],
                             "input_schema": t["parameters"]} for t in tools]
    else:
        payload["messages"] = [{"role": "system", "content": system}] + _openai_messages(messages)
        payload["tools"] = [{"type": "function", "function": t} for t in tools]
    data = providers.with_backoff(lambda: providers.post(provider, url, headers, payload, timeout))
    try:
        out = _from_anthropic(data, provider.get("model")) if anthropic else _from_openai(data)
    except (KeyError, IndexError, TypeError, AttributeError) as e:
        raise providers.ProviderError("unexpected response shape: %r" % (e,))
    if not out["calls"]:      # some local models write the call as text
        text, calls = parse_text(out["text"])
        if calls:
            out = {"text": text, "calls": calls}
    return out


def _openai_messages(messages):
    out = []
    for m in messages:
        if m["role"] == "tool":
            out.append({"role": "tool", "tool_call_id": m["id"], "content": m["text"]})
        elif m.get("calls"):
            out.append({"role": "assistant", "content": m["text"] or None, "tool_calls": [
                {"id": c["id"], "type": "function", "function": {
                    "name": c["name"], "arguments": json.dumps(c["args"], ensure_ascii=False)}}
                for c in m["calls"]]})
        else:
            out.append({"role": m["role"], "content": m["text"]})
    return out


def _from_openai(data):
    msg = data["choices"][0]["message"]
    calls = []
    for c in msg.get("tool_calls") or []:
        fn, args, bad = c["function"], {}, ""
        try:
            args = fn.get("arguments") or {}
            args = json.loads(args) if isinstance(args, str) else args
        except ValueError:
            cut = data["choices"][0].get("finish_reason") == "length"
            args, bad = {}, _CUT if cut else _BAD_JSON
        calls.append(_call(fn["name"], args, c.get("id"), bad))
    return {"text": providers.strip_thinking(msg.get("content") or "").strip(), "calls": calls}


def _anthropic_messages(messages, model):
    """Tool results and the next user text share one user message, results first."""
    out = []
    for m in messages:
        if m["role"] == "assistant":
            raw = m.get("raw") or {}
            if raw.get("model") == model:
                content = raw["content"]        # unchanged: it may hold signed blocks
            else:
                content = ([{"type": "text", "text": m["text"]}] if m["text"] else []) + [
                    {"type": "tool_use", "id": c["id"], "name": c["name"], "input": c["args"]}
                    for c in m.get("calls") or []]
            if content:
                out.append({"role": "assistant", "content": content})
            continue
        block = {"type": "text", "text": m["text"]} if m["role"] == "user" else \
            {"type": "tool_result", "tool_use_id": m["id"], "content": m["text"]}
        if out and out[-1]["role"] == "user":
            out[-1]["content"].append(block)
        else:
            out.append({"role": "user", "content": [block]})
    return out


def _from_anthropic(data, model):
    content = data["content"]
    calls = [_call(b["name"], b.get("input"), b["id"]) for b in content if b.get("type") == "tool_use"]
    if calls and data.get("stop_reason") == "max_tokens":
        calls[-1]["error"] = _CUT          # only the last block can be incomplete
    return {"text": "".join(b["text"] for b in content if b.get("type") == "text").strip(),
            "calls": calls,
            "raw": {"model": model, "content": content}}


def _call(name, args, id=None, error=""):
    if not isinstance(args, dict):
        args, error = {}, error or _BAD_JSON
    c = {"id": id or "call_" + uuid.uuid4().hex[:10], "name": str(name or ""), "args": args}
    return dict(c, error=error) if error else c


# ------------------------------------------------------------------ text mode
def _ask_text(provider, system, messages, tools, max_tokens, timeout):
    menu = "\n".join("- %s: %s %s" % (t["name"], t["description"],
                                      json.dumps(t["parameters"], ensure_ascii=False)) for t in tools)
    parts = []
    for m in messages:
        if m["role"] == "user":
            parts.append("User: " + m["text"])
        elif m["role"] == "tool":
            parts.append("Result of %s: %s" % (m["name"], m["text"]))
        else:
            did = [{"name": c["name"], "args": c["args"]} for c in m.get("calls") or []]
            parts.append("You: " + (json.dumps({"say": m["text"], "actions": did}, ensure_ascii=False)
                                    if did else m["text"]))
    raw = providers.chat(provider, system + _TEXT_MODE % menu, "\n\n".join(parts), None, max_tokens,
                         timeout)
    text, calls = parse_text(raw)
    return {"text": text, "calls": calls}


def _first_object(text):
    """The first JSON object in `text` that is ours, and what stands before it."""
    dec, i = json.JSONDecoder(), text.find("{")
    while i >= 0:
        try:
            obj, _ = dec.raw_decode(text, i)
            if isinstance(obj, dict) and ({"say", "actions", "name"} & set(obj)):
                return obj, text[:i]
        except ValueError:
            pass
        i = text.find("{", i + 1)
        if i > 0 and '"actions"' in text[:i]:
            break            # inside a broken request: its inner objects are not requests
    return None, ""


def parse_text(raw):
    """(text for the user, calls) from a plain answer that may hold a request."""
    raw = (raw or "").strip()
    m = _FENCE_RE.search(raw)
    obj, before = _first_object(m.group(1) if m else raw)
    if obj is None:
        if '"actions"' in raw:
            return "", [_call("", {}, error=_BAD_JSON)]
        return raw, []
    if "actions" not in obj and "name" in obj:
        obj = {"actions": [obj]}
    calls = []
    for a in obj.get("actions") if isinstance(obj.get("actions"), list) else []:
        if isinstance(a, dict):
            args = next((a[k] for k in ("args", "arguments", "parameters") if k in a), {})
            calls.append(_call(a.get("name"), args))
        else:
            calls.append(_call("", {}, error=_BAD_JSON))
    say = obj.get("say")
    return (say if isinstance(say, str) and say else "" if m else before).strip(), calls
