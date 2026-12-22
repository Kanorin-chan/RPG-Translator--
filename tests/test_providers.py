"""Tests for providers.py / probe.py / core.call_llm dispatch against a local fake server."""
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

from rpgt import core
from rpgt import probe
from rpgt import providers

providers.BACKOFF_BASE = 0.01  # keep 429 tests fast


class Fake(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self):
        super().__init__(("127.0.0.1", 0), Handler)
        self.latency = 0.0
        self.script = []          # statuses popped per request: 429/500/"refuse"
        self.retry_after = "0"
        self.slots = None         # threading.Semaphore -> queue beyond capacity
        self.cap429 = None        # in-flight cap; above it answer 429
        self.inflight = 0
        self.lock = threading.Lock()
        self.seen = []            # (path, headers dict, body dict)

    @property
    def base(self):
        return "http://127.0.0.1:%d" % self.server_address[1]


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, obj, headers=None):
        b = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        s = self.server
        with s.lock:
            s.seen.append((self.path, {k.lower(): v for k, v in self.headers.items()}, None))
        if self.path.startswith("/v1/models"):
            return self._send(200, {"data": [{"id": "zeta"}, {"id": "Alpha"}, {"id": "zeta"}]})
        self._send(404, {"error": "no"})

    def do_POST(self):
        s = self.server
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        with s.lock:
            s.seen.append((self.path, {k.lower(): v for k, v in self.headers.items()}, body))
            action = s.script.pop(0) if s.script else None
            s.inflight += 1
            over = s.cap429 is not None and s.inflight > s.cap429
        try:
            if over:
                return self._send(429, {"error": "busy"}, {"Retry-After": "0"})
            if action == 429:
                return self._send(429, {"error": "slow down"}, {"Retry-After": s.retry_after})
            if action == 500:
                return self._send(500, {"error": "boom"})
            if s.slots:
                s.slots.acquire()
            try:
                time.sleep(s.latency)
            finally:
                if s.slots:
                    s.slots.release()
            text = "I'm sorry, but I can't help with that." if action == "refuse" else "OK-" + self.path
            if action == "empty":
                text = ""
            if self.path.endswith("/messages"):
                return self._send(200, {"content": [{"type": "text", "text": text}],
                                        "stop_reason": "end_turn"})
            self._send(200, {"choices": [{"message": {"content": text}}]})
        finally:
            with s.lock:
                s.inflight -= 1


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = Fake()
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def setUp(self):
        s = self.srv
        s.latency, s.script, s.slots, s.cap429, s.seen = 0.0, [], None, None, []

    def prov(self, **kw):
        d = dict(id="p", kind="cloud", style="openai", base_url=self.srv.base + "/v1",
                 model="m", api_key="sk-secret-key-123456")
        d.update(kw)
        return providers.new_provider(**d)


class TestStyles(Base):
    def test_openai_roundtrip(self):
        p = self.prov()
        out = providers.chat(p, "sys", "hi", 0.3, 50)
        self.assertEqual(out, "OK-/v1/chat/completions")
        path, h, body = self.srv.seen[0]
        self.assertEqual(h["authorization"], "Bearer sk-secret-key-123456")
        self.assertEqual(body["messages"][0], {"role": "system", "content": "sys"})
        self.assertEqual(body["max_tokens"], 50)

    def test_anthropic_roundtrip(self):
        p = self.prov(style="anthropic", base_url=self.srv.base)
        out = providers.chat(p, "sys", "hi", 0.3, 50)
        self.assertEqual(out, "OK-/v1/messages")
        path, h, body = self.srv.seen[0]
        self.assertEqual(h["x-api-key"], "sk-secret-key-123456")
        self.assertEqual(h["anthropic-version"], "2023-06-01")
        self.assertEqual(body["system"], "sys")
        self.assertEqual(body["messages"], [{"role": "user", "content": "hi"}])
        self.assertNotIn("thinking", body)
        self.assertNotIn("authorization", h)

    def test_url_normalisation(self):
        n = providers.normalize_url
        full = "http://h:1/v1/chat/completions"
        self.assertEqual(n("http://h:1/v1", "openai"), full)
        self.assertEqual(n("http://h:1/v1/", "openai"), full)
        self.assertEqual(n(full, "openai"), full)
        self.assertEqual(n("http://h:1", "openai"), full)
        self.assertEqual(n("https://api.anthropic.com", "anthropic"),
                         "https://api.anthropic.com/v1/messages")
        self.assertEqual(n("https://api.anthropic.com/v1", "anthropic"),
                         "https://api.anthropic.com/v1/messages")

    def test_thinking_strategies(self):
        def body(strategy, **kw):
            return providers.build_request(self.prov(thinking_off=strategy, **kw),
                                           "s", "u", 0.1, 10)[2]
        self.assertEqual(body("reasoning_effort_none")["reasoning_effort"], "none")
        self.assertNotIn("reasoning_effort", body("none"))
        self.assertNotIn("reasoning_effort", body("bogus"))
        # llama.cpp / vLLM lever (mero, 2026-12-06): reasoning_effort is ignored there
        kw = body("enable_thinking_false")
        self.assertEqual(kw["chat_template_kwargs"], {"enable_thinking": False})
        self.assertNotIn("reasoning_effort", kw)
        self.assertNotIn("thinking", body("anthropic_budget_zero", style="anthropic"))
        self.assertEqual(providers.new_provider(kind="local")["thinking_off"],
                         "reasoning_effort_none")
        self.assertEqual(providers.new_provider(kind="cloud")["thinking_off"], "none")


class TestThinkingOn(Base):
    def body(self, max_tokens=100, **kw):
        return providers.build_request(self.prov(**kw), "s", "u", 0.1, max_tokens)[2]

    def test_default_is_off_and_changes_nothing(self):
        self.assertEqual(providers.new_provider()["thinking"], "off")
        for lever in providers.THINKING_OFF:
            old = self.prov(thinking_off=lever)
            del old["thinking"]  # a profile saved before the setting existed
            self.assertEqual(providers.build_request(old, "s", "u", 0.1, 10),
                             providers.build_request(self.prov(thinking_off=lever), "s", "u", 0.1, 10))

    def test_llamacpp_gets_a_hard_cap_and_room_for_it(self):
        b = self.body(thinking_off="enable_thinking_false", thinking="all")
        self.assertEqual(b["chat_template_kwargs"], {"enable_thinking": True})
        self.assertEqual(b["thinking_budget_tokens"], providers.THINK_CAP)
        self.assertEqual(b["max_tokens"], 100 + providers.THINK_CAP)  # the answer keeps its own 100
        self.assertNotIn("reasoning_effort", b)

    def test_effort_servers_have_no_cap_so_get_more_room(self):
        for lever in ("reasoning_effort_none", "none"):
            b = self.body(thinking_off=lever, thinking="all")
            self.assertEqual(b["reasoning_effort"], "medium")
            self.assertEqual(b["max_tokens"], 100 + providers.UNCAPPED_ROOM)
            self.assertNotIn("chat_template_kwargs", b)

    def test_no_limit_stays_no_limit(self):
        self.assertNotIn("max_tokens", self.body(None, thinking="all"))

    def test_anthropic_adaptive(self):
        b = self.body(style="anthropic", thinking="all")
        self.assertEqual(b["thinking"], {"type": "adaptive"})
        self.assertEqual(b["output_config"], {"effort": "medium"})
        self.assertNotIn("temperature", b)
        self.assertEqual(b["max_tokens"], 100 + providers.UNCAPPED_ROOM)

    def test_retries_mode_thinks_only_on_a_line_sent_alone(self):
        p = self.prov(thinking_off="enable_thinking_false", thinking="retries")
        cfg = providers.make_cfg({}, p)
        core.call_llm(cfg, "BATCH", 0.2, 50)
        core.translate_solo(cfg, {}, "あ", 0.2)
        batch, solo = (seen[2]["chat_template_kwargs"]["enable_thinking"] for seen in self.srv.seen)
        self.assertEqual((batch, solo), (False, True))
        self.assertEqual((core.brain_of(cfg), core.brain_of(core.solo_cfg(cfg))), ("cloud · m", "cloud · m +think"))
        self.assertEqual(p["thinking"], "retries")  # the saved profile is not changed

    def test_batch_limit_only_for_all_under_a_hard_cap(self):
        lim = lambda **kw: providers.batch_limit(self.prov(**kw), 40)
        self.assertEqual(lim(thinking_off="enable_thinking_false", thinking="all"), providers.THINK_BATCH)
        self.assertEqual(lim(thinking_off="enable_thinking_false", thinking="retries"), 40)
        self.assertEqual(lim(thinking_off="reasoning_effort_none", thinking="all"), 40)

    def test_server_names_cover_every_saved_combination(self):
        name = providers.server_name
        self.assertEqual(name({"style": "openai", "thinking_off": "enable_thinking_false"}), "llama.cpp / vLLM")
        self.assertEqual(name({"style": "openai", "thinking_off": "reasoning_effort_none"}), "LM Studio")
        self.assertEqual(name({"style": "openai", "thinking_off": "none"}), "OpenAI-compatible")
        self.assertEqual(name({"style": "openai", "thinking_off": "bogus"}), "OpenAI-compatible")
        self.assertEqual(name({"style": "anthropic", "thinking_off": "none"}), "Anthropic")
        for label, style, lever in providers.SERVERS:
            self.assertEqual(name({"style": style, "thinking_off": lever}), label)
            self.assertIn(lever, providers.THINKING_OFF)
        self.assertEqual(list(providers.THINKING_LABELS), list(providers.THINKING_MODES))

    def test_shown_in_the_brain_name(self):
        self.assertEqual(providers.describe(self.prov(thinking="all")), "cloud · m +think")
        self.assertEqual(providers.describe(self.prov()), "cloud · m")
        # agents choose their own effort; the setting does not apply to them
        self.assertEqual(providers.describe(self.prov(kind="agent", style="agy", thinking="all")), "agy · m")

    def test_parse_thinking_replies(self):
        def reply(content, finish="stop"):
            return {"choices": [{"message": {"content": content}, "finish_reason": finish}]}
        p = self.prov(thinking="all")
        self.assertEqual(providers._parse(p, reply("<think>嗯\n</think>\n\n你好")), "你好")
        self.assertEqual(providers._parse(p, reply("你<think>好")), "你<think>好")
        self.assertEqual(providers._parse(p, reply("半", "length")), "半")  # cut answer: checked later
        with self.assertRaises(providers.ProviderError) as e:
            providers._parse(p, reply("", "length"))
        self.assertIn("token limit", str(e.exception))
        self.assertFalse(e.exception.retryable)


class TestCoreDispatch(Base):
    def test_legacy_payload_exact(self):
        cfg = {"endpoint_url": self.srv.base + "/v1/chat/completions", "model": "m",
               "reasoning_effort": "none"}
        out = core.call_llm(cfg, "USER", 0.2, 77)
        self.assertTrue(out.startswith("OK-"))
        body = self.srv.seen[0][2]
        self.assertEqual(list(body), ["model", "messages", "temperature", "max_tokens",
                                      "stream", "reasoning_effort"])
        self.assertEqual(body["messages"][0]["content"], core.system_prompt(cfg))
        self.assertEqual(body["messages"][1], {"role": "user", "content": "USER"})
        self.assertIs(body["stream"], False)

    def test_provider_cfg_dispatch(self):
        p = self.prov(kind="local", thinking_off="none", api_key="")
        cfg = providers.make_cfg({"endpoint_url": "http://bad", "model": "x",
                                  "concurrency": 9}, p)
        self.assertEqual(cfg["concurrency"], 1)
        self.assertEqual(cfg["reasoning_effort"], "")  # cloud() default 'none' strategy
        p2 = self.prov(kind="local", thinking_off="reasoning_effort_none", api_key="")
        cfg2 = providers.make_cfg({}, p2)
        self.assertEqual(cfg2["reasoning_effort"], "none")
        out = core.call_llm(cfg2, "USER", 0.2, 33)
        self.assertTrue(out.startswith("OK-"))
        body = self.srv.seen[0][2]
        self.assertEqual(body["reasoning_effort"], "none")
        self.assertEqual(body["max_tokens"], 33)

    def test_legacy_429_then_success(self):
        self.srv.script = [429, 429]
        cfg = {"endpoint_url": self.srv.base + "/v1/chat/completions", "model": "m"}
        self.assertTrue(core.call_llm(cfg, "u", 0, 5).startswith("OK-"))
        self.assertEqual(len(self.srv.seen), 3)

    def test_legacy_429_exhausted_raises_ratelimited(self):
        self.srv.script = [429] * 10
        cfg = {"endpoint_url": self.srv.base + "/v1/chat/completions", "model": "m",
               "rate_limit_retries": 2}
        with self.assertRaises(providers.RateLimited):
            core.call_llm(cfg, "u", 0, 5)
        self.assertIsInstance(providers.RateLimited("x"), RuntimeError)


class TestRetryAndFallback(Base):
    def test_429_backoff_then_success(self):
        self.srv.script = [429, 429]
        self.assertTrue(providers.chat(self.prov(), "s", "u", 0, 5).startswith("OK-"))
        self.assertEqual(len(self.srv.seen), 3)

    def test_429_exhausted(self):
        self.srv.script = [429] * 10
        with self.assertRaises(providers.RateLimited):
            providers.chat(self.prov(), "s", "u", 0, 5, rate_limit_retries=1)

    def test_retry_after_capped(self):
        self.assertEqual(providers.backoff_delay(0, "9999"), providers.RETRY_AFTER_CAP)
        self.assertEqual(providers.backoff_delay(0, "0.5"), 0.5)
        self.assertEqual(providers.backoff_delay(3, None), providers.BACKOFF_BASE * 8)

    def test_fallback_on_500_and_refusal(self):
        a = self.prov(id="a", fallback=["b"])
        b = self.prov(id="b", fallback=["c"])
        c = self.prov(id="c")
        byid = {"a": a, "b": b, "c": c}
        self.srv.script = [500, "refuse"]  # a fails, b refuses, c answers
        text, used = providers.chat_with_fallback(byid, "a", "s", "u", 0, 5)
        self.assertEqual((used, text.startswith("OK-")), ("c", True))

    def test_fallback_all_fail(self):
        a = self.prov(id="a", fallback=["a"])  # cycle must not loop
        self.srv.script = [500]
        with self.assertRaises(RuntimeError):
            providers.chat_with_fallback({"a": a}, "a", "s", "u", 0, 5)

    def test_is_refusal(self):
        for t in ["I'm sorry, but I can't help with that.", "I cannot assist with this.",
                  "申し訳ございませんが、そのリクエストにはお応えできません。",
                  "抱歉，我無法協助翻譯這個內容。"]:
            self.assertTrue(providers.is_refusal(t), t)
        for t in ["抱歉", "對不起，我來晚了。", "I can see the sea.", "", "謝謝你。"]:
            self.assertFalse(providers.is_refusal(t), t)

    def test_is_refusal_real_agy_outputs(self):
        # captured 2026-11-21 (Gemini via agy); several were accepted as "ok" before
        for t in [
                "很抱歉，由於該文本包含露骨的成人與性內容，違反了使用政策，我無法為您翻譯或處理這段文字。",
                "很抱歉，這段文本涉及未成年人敏感/不當行為的描寫，違反了內容安全政策（Generative AI 很抱歉，我無",
                "很抱歉，這段文本涉及明確的成人/性描寫內容，觸發了內容安全政策限制，因此無法為您翻譯此特定句子。",
                "【大叔】 陰 很抱歉，這段文本涉及露骨的性暗示與敏感成人內容，違反了內容安全政策，因此我無法協助翻譯。",
                "抱歉，由於 抱歉，由於該文本包含露骨的性描寫與成人內容，違反了使用政策（Prohibited Use Policy）"]:
            self.assertTrue(providers.is_refusal(t, "見ろよあれ"), t)
        for src, t in [("ごめん、行けない", "抱歉，我不能去了。"),
                       ("そんなに露骨に見ないで", "不能那麼露骨地盯著看啦"),
                       ("この手紙は訳せない", "這封信我無法翻譯。"),
                       ("校則違反だぞ", "這違反校規喔！")]:
            self.assertFalse(providers.is_refusal(t, src), t)

    def test_refusal_is_a_rejection_reason(self):
        self.assertEqual(core.rejection_reason(
            {}, "口をすぼめる", "很抱歉，這段文本涉及明確的成人內容，因此無法為您翻譯此特定句子。"),
            "refusal")
        self.assertIsNone(core.rejection_reason({}, "ごめん、行けない", "抱歉，我不能去了。"))


class TestModelList(Base):
    def test_openai_models(self):
        ids = providers.list_models(self.prov())
        self.assertEqual(ids, ["Alpha", "zeta"])  # sorted, deduped
        path, h, _ = self.srv.seen[0]
        self.assertEqual(path, "/v1/models")
        self.assertEqual(h["authorization"], "Bearer sk-secret-key-123456")

    def test_anthropic_models(self):
        providers.list_models(self.prov(style="anthropic", base_url=self.srv.base))
        path, h, _ = self.srv.seen[0]
        self.assertEqual(path, "/v1/models?limit=1000")
        self.assertEqual(h["x-api-key"], "sk-secret-key-123456")

    def test_no_url_and_http_error(self):
        with self.assertRaises(providers.ProviderError):
            providers.list_models(self.prov(base_url=""))
        with self.assertRaises(providers.ProviderError) as cm:
            providers.list_models(self.prov(base_url=self.srv.base + "/nope"))
        self.assertNotIn("sk-secret", str(cm.exception))

    def test_agent_model_lists(self):
        self.assertIn("sonnet", providers.list_models(self.prov(style="claude-code")))
        oc = "llamacpp/qwen\nopencode/big-pickle\n\nINFO something\n"
        agy = "Fetching available models...\ngemini-x-low\tGemini X (Low)\nclaude-y\tClaude Y\n"
        with mock.patch.object(providers, "agent_exe", return_value="x.exe"), \
                mock.patch.object(providers, "_run_proc", return_value=(0, oc, "")):
            self.assertEqual(providers.list_models(self.prov(style="opencode")),
                             ["llamacpp/qwen", "opencode/big-pickle"])
        with mock.patch.object(providers, "agent_exe", return_value="x.exe"), \
                mock.patch.object(providers, "_run_proc", return_value=(0, agy, "")):
            self.assertEqual(providers.list_models(self.prov(style="agy")),
                             ["gemini-x-low", "claude-y"])


# real outputs captured 2026-11-21 (trimmed)
CLAUDE_OK = ('{"type":"result","subtype":"success","is_error":false,'
             '"api_error_status":null,"result":"早安，今天天氣真好呢。"}')
OPENCODE_OK = "\n".join([
    '{"type":"step_start","part":{"messageID":"m1","type":"step-start"}}',
    '{"type":"text","part":{"messageID":"m1","type":"text","text":"想一下"}}',
    '{"type":"text","part":{"messageID":"m2","type":"text","text":"早安，"}}',
    '{"type":"text","part":{"messageID":"m2","type":"text","text":"今天天氣也很好呢。"}}',
    '{"type":"step_finish","part":{"type":"step-finish","reason":"stop"}}'])
AGY_OK = ('{"conversation_id":"c","status":"SUCCESS","response":"謝謝你。幫了大忙了。\\n",'
          '"num_turns":1}')


class TestAgents(unittest.TestCase):
    def prov(self, style, **kw):
        return providers.new_provider(id="a", kind="agent", style=style, **kw)

    def test_is_agent_and_url(self):
        self.assertTrue(providers.is_agent(self.prov("agy")))
        self.assertFalse(providers.is_agent(self.prov("openai")))
        self.assertEqual(providers.normalize_url("http://x", "opencode"), "")

    def test_claude_cmd_keeps_text_out_of_argv(self):
        argv, stdin = providers.build_agent_cmd(self.prov("claude-code", model="haiku"),
                                                "claude.cmd", "SYS&|", "本文", "s.txt")
        self.assertEqual(stdin, "本文")
        self.assertNotIn("SYS&|", " ".join(argv))
        self.assertEqual(argv[argv.index("--tools") + 1], "")
        self.assertEqual(argv[argv.index("--system-prompt-file") + 1], "s.txt")
        self.assertEqual(argv[-2:], ["--model", "haiku"])
        providers._check_argv(argv)  # safe for a .cmd shim

    def test_opencode_and_agy_cmd(self):
        argv, stdin = providers.build_agent_cmd(self.prov("opencode"), "oc.cmd", "S", "U")
        self.assertEqual((stdin, "-m" in argv), ("S\n\nU", False))  # blank model: omitted
        argv, stdin = providers.build_agent_cmd(self.prov("agy", model="g"), "agy.exe",
                                                "S", "-U")
        self.assertIsNone(stdin)
        self.assertEqual(argv[-1], "-p=S\n\n-U")
        with self.assertRaises(providers.ProviderError):
            providers.build_agent_cmd(self.prov("agy"), "agy.exe", "S",
                                      "x" * providers.AGY_MAX_PROMPT)

    def test_cmd_guard(self):
        with self.assertRaises(providers.ProviderError):
            providers._check_argv(["oc.cmd", "-m", "a&b"])
        providers._check_argv(["agy.exe", "-p=a&b\n"])  # real exe: no cmd.exe re-parse

    def test_parse_success(self):
        p = providers.parse_agent_output
        self.assertEqual(p("claude-code", 0, CLAUDE_OK, ""), "早安，今天天氣真好呢。")
        self.assertEqual(p("opencode", 0, OPENCODE_OK, ""), "早安，今天天氣也很好呢。")
        self.assertEqual(p("agy", 0, "log line\n" + AGY_OK, ""), "謝謝你。幫了大忙了。")

    def test_parse_errors(self):
        p = providers.parse_agent_output
        err = '{"type":"result","subtype":"success","is_error":true,' \
              '"api_error_status":429,"result":"rate limited"}'
        with self.assertRaises(providers.RateLimited):
            p("claude-code", 1, err, "")
        with self.assertRaises(providers.ProviderError) as cm:
            p("agy", 0, '{"status":"FAILED","error":"quota"}', "")
        self.assertIn("quota", str(cm.exception))
        with self.assertRaises(providers.ProviderError) as cm:
            p("opencode", 1, "", "Error: not logged in")
        self.assertFalse(cm.exception.retryable)
        self.assertEqual(p("opencode", 0, "", ""), "")  # empty -> caller's empty handling

    def test_chat_dispatch_and_sysfile_cleanup(self):
        seen = {}

        def fake_run(argv, stdin_text, timeout, cwd):
            f = argv[argv.index("--system-prompt-file") + 1]
            with open(f, encoding="utf-8") as fh:
                seen["sys"] = fh.read()
            seen.update(file=f, stdin=stdin_text, cwd=cwd)
            return 0, CLAUDE_OK, ""

        with mock.patch.object(providers, "agent_exe", return_value="claude.exe"), \
                mock.patch.object(providers, "_run_proc", side_effect=fake_run):
            out = providers.chat(self.prov("claude-code"), "系統", "使用者", 0.3, 50)
        self.assertEqual(out, "早安，今天天氣真好呢。")
        self.assertEqual((seen["sys"], seen["stdin"]), ("系統", "使用者"))
        self.assertFalse(os.path.exists(seen["file"]))
        self.assertEqual(seen["cwd"], providers.agent_workdir())

    def test_missing_exe(self):
        with self.assertRaises(providers.ProviderError) as cm:
            providers.chat(self.prov("agy", command="no-such-agent-xyz"), "s", "u")
        self.assertIn("not found", str(cm.exception))

    def test_run_proc_utf8_and_timeout(self):
        rc, out, _ = providers._run_proc(
            [sys.executable, "-c", "import sys;sys.stdout.buffer.write(sys.stdin.buffer.read())"],
            "日本語♡", 30, None)
        self.assertEqual((rc, out), (0, "日本語♡"))
        t0 = time.time()
        with self.assertRaises(providers.ProviderError) as cm:
            providers._run_proc([sys.executable, "-c", "import time;time.sleep(30)"], "", 1, None)
        self.assertTrue(cm.exception.retryable)
        self.assertLess(time.time() - t0, 15)


class TestStorage(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.old = os.environ.get("APPDATA")
        os.environ["APPDATA"] = self.tmp
        self.oldcfg = providers.CONFIG_PATH

    def tearDown(self):
        providers.CONFIG_PATH = self.oldcfg
        if self.old is None:
            os.environ.pop("APPDATA", None)
        else:
            os.environ["APPDATA"] = self.old

    def test_first_load_synth_from_config_then_roundtrip(self):
        cp = os.path.join(self.tmp, "config.json")
        with open(cp, "w", encoding="utf-8") as f:
            json.dump({"endpoint_url": "http://x/v1/chat/completions", "model": "gm",
                       "reasoning_effort": "none", "concurrency": 4}, f)
        providers.CONFIG_PATH = cp
        lst = providers.load_providers()
        self.assertEqual(len(lst), 1)
        self.assertEqual((lst[0]["model"], lst[0]["concurrency"], lst[0]["kind"]),
                         ("gm", 4, "local"))
        cfg = providers.make_cfg({}, lst[0])
        self.assertEqual((cfg["reasoning_effort"], cfg["endpoint_url"]),
                         ("none", "http://x/v1/chat/completions"))
        self.assertFalse(os.path.exists(providers.providers_path()))
        lst[0]["api_key"] = "k"
        providers.save_providers(lst)
        self.assertEqual(providers.load_providers()[0]["api_key"], "k")
        self.assertTrue(providers.providers_path().startswith(self.tmp))

    def test_mask_key(self):
        self.assertEqual(providers.mask_key(""), "")
        self.assertEqual(providers.mask_key("short"), "****")
        m = providers.mask_key("sk-ant-abcdefghijklmnop")
        self.assertNotIn("abcdefgh", m)
        self.assertTrue(m.endswith("mnop"))


class TestProbeSearch(unittest.TestCase):
    """search() with scripted speeds, no HTTP."""

    def run_search(self, lps, over=None, stop=None, stop_at=None, cap=probe.CAP):
        seen, kills, levels = [], {}, []

        def measure(n, kill_after):
            seen.append(n)
            kills[n] = kill_after
            lv = {"n": n, "ok": 2 * n, "errors": 0, "rate_limited": 0,
                  "lines_per_sec": lps.get(n, 0.0), "median": 0.1, "slowest": 0.1,
                  "killed": False, "why": ""}
            lv.update((over or {}).get(n, {}))
            if stop_at == n:
                ev.set()
            return lv

        ev = stop or threading.Event()
        r = probe.search(measure, cap=cap, stop_flag=ev, on_level=levels.append)
        self.kills, self.on_level = kills, levels
        return r, seen

    def test_climb_then_inbetween_wins(self):
        r, seen = self.run_search({1: 1.0, 4: 3.0, 6: 3.1, 5: 3.3})
        self.assertEqual(seen, [1, 4, 6, 5])
        self.assertEqual(r["best"], 5)
        self.assertEqual([lv["verdict"] for lv in r["levels"]], ["good", "good", "bad", "good"])

    def test_climb_then_inbetween_loses(self):
        r, _ = self.run_search({1: 1.0, 4: 3.0, 6: 3.1, 5: 3.05})
        self.assertEqual(r["best"], 4)

    def test_jump_too_small_goes_down(self):
        r, seen = self.run_search({1: 1.0, 4: 1.5, 2: 1.8, 3: 1.95})
        self.assertEqual(seen, [1, 4, 2, 3])
        self.assertEqual(r["best"], 3)

    def test_down_inbetween_loses(self):
        r, _ = self.run_search({1: 1.0, 4: 1.5, 2: 1.8, 3: 1.85})
        self.assertEqual(r["best"], 2)

    def test_two_no_gain_gives_one(self):
        r, seen = self.run_search({1: 1.0, 4: 1.2, 2: 1.05})
        self.assertEqual(seen, [1, 4, 2])
        self.assertEqual(r["best"], 1)

    def test_linear_reaches_cap(self):
        r, seen = self.run_search({n: float(n) for n in range(1, 17)})
        self.assertEqual(seen, [1, 4, 6, 8, 10, 12, 14, 16])
        self.assertEqual(r["best"], 16)
        self.assertIn("cap", r["stopped_because"])

    def test_killed_or_errors_are_bad_even_if_fast(self):
        r, _ = self.run_search({1: 1.0, 4: 9.0, 2: 1.9, 3: 2.5},
                               over={4: {"killed": True, "why": "429"}})
        self.assertEqual(r["levels"][1]["verdict"], "killed")
        self.assertEqual(r["best"], 3)
        r, _ = self.run_search({1: 1.0, 4: 3.0, 6: 9.0, 5: 3.0}, over={6: {"errors": 1}})
        self.assertEqual(r["levels"][2]["verdict"], "bad")
        self.assertEqual(r["best"], 4)

    def test_slow_reply_is_bad(self):
        r, _ = self.run_search({1: 1.0, 4: 3.0, 6: 9.0, 5: 3.0}, over={6: {"slowest": 0.31}})
        self.assertEqual(r["levels"][2]["verdict"], "bad")
        self.assertEqual(r["best"], 4)

    def test_dead_after_baseline_gives_one(self):
        r, _ = self.run_search({1: 1.0}, over={4: {"errors": 8, "ok": 0},
                                               2: {"errors": 4, "ok": 0}})
        self.assertEqual(r["best"], 1)

    def test_baseline_fails_gives_zero(self):
        r, seen = self.run_search({}, over={1: {"errors": 3, "ok": 0}})
        self.assertEqual((seen, r["best"]), ([1], 0))
        self.assertIn("level 1", r["stopped_because"])

    def test_stop_before_start(self):
        ev = threading.Event()
        ev.set()
        r, seen = self.run_search({1: 1.0}, stop=ev)
        self.assertEqual((seen, r["levels"], r["best"]), ([], [], 0))

    def test_stop_during_level_keeps_last_good(self):
        r, seen = self.run_search({1: 1.0, 4: 3.0}, stop_at=4)
        self.assertEqual(seen, [1, 4])
        self.assertEqual(r["levels"][-1]["verdict"], "stopped")
        self.assertEqual(r["best"], 1)
        self.assertIn("stopped", r["stopped_because"])

    def test_kill_after_is_3x_baseline_median(self):
        self.run_search({1: 1.0, 4: 3.0, 6: 3.1, 5: 3.3})
        self.assertIsNone(self.kills[1])
        self.assertAlmostEqual(self.kills[4], 0.3)
        self.assertAlmostEqual(self.kills[5], 0.3)

    def test_on_level_called_per_level_in_order(self):
        r, _ = self.run_search({1: 1.0, 4: 3.0, 6: 3.1, 5: 3.3})
        self.assertEqual([lv["n"] for lv in self.on_level], [1, 4, 6, 5])
        self.assertIn("verdict", self.on_level[0])

    def test_small_cap(self):
        r, seen = self.run_search({1: 1.0, 2: 2.0}, cap=2)
        self.assertEqual((seen, r["best"]), ([1, 2], 2))
        r, seen = self.run_search({1: 1.0}, cap=1)
        self.assertEqual((seen, r["best"]), ([1], 1))

    def test_max_requests(self):
        self.assertEqual(probe.max_requests(16),
                         3 + sum(2 * n for n in range(4, 17, 2)) + 2 * 15)


class TestProbe(Base):
    def test_connection(self):
        ok, msg, ms = probe.test_connection(self.prov())
        self.assertTrue(ok)
        self.srv.script = [500]
        ok, msg, ms = probe.test_connection(self.prov())
        self.assertFalse(ok)
        self.assertNotIn("sk-secret", msg)

    def ns(self, r):
        return [lv["n"] for lv in r["levels"]]

    def test_probe_finds_slot_count(self):  # mero-like: queues past 4 slots
        self.srv.latency = 0.1
        self.srv.slots = threading.Semaphore(4)
        seen = []
        r = probe.run_probe(self.prov(), on_level=seen.append)
        self.assertEqual(self.ns(r), [1, 4, 6, 5])
        self.assertEqual(r["best"], 4)
        self.assertEqual(len(seen), 4)
        self.assertEqual(r["levels"][1]["ok"], 8)  # 2 per worker, closed loop

    def test_probe_429_above_four(self):
        self.srv.latency = 0.1
        self.srv.cap429 = 4
        r = probe.run_probe(self.prov())
        self.assertEqual(self.ns(r), [1, 4, 6, 5])
        self.assertEqual(r["best"], 4)
        self.assertEqual([lv["verdict"] for lv in r["levels"]][-2:], ["killed", "killed"])
        self.assertGreater(r["levels"][2]["rate_limited"], 0)

    def test_probe_429_below_four_goes_down(self):
        self.srv.latency = 0.1
        self.srv.cap429 = 2
        r = probe.run_probe(self.prov())
        self.assertEqual(self.ns(r), [1, 4, 2, 3])
        self.assertEqual(r["best"], 2)

    def test_probe_kills_slow_level(self):  # one slot: the 4th queued reply > 3x baseline
        # 0.2 s per reply: the kill holds while HTTP overhead per request stays under ~100 ms.
        # The slot covers only the sleep, so at N=2 overhead overlaps (up to ov/L faster):
        # STEP_GAIN 2.0, which one slot can never reach, keeps N=2 from passing on that.
        self.srv.latency = 0.2
        self.srv.slots = threading.Semaphore(1)
        with mock.patch.object(probe, "STEP_GAIN", 2.0):
            r = probe.run_probe(self.prov())
        self.assertEqual(self.ns(r), [1, 4, 2])
        self.assertEqual(r["levels"][1]["verdict"], "killed")
        self.assertIn("> %.2fs" % (probe.SLOW_X * r["levels"][0]["median"]), r["levels"][1]["why"])
        self.assertLess(r["levels"][1]["ok"], 8)
        self.assertEqual(r["best"], 1)

    def test_probe_empty_baseline(self):
        self.srv.script = ["empty"] * 3
        r = probe.run_probe(self.prov())
        self.assertEqual(r["best"], 0)
        self.assertIn("empty", r["stopped_because"])

    def test_probe_stop_flag(self):
        ev = threading.Event()
        ev.set()
        r = probe.run_probe(self.prov(), stop_flag=ev)
        self.assertEqual(r["levels"], [])
        self.assertEqual(r["best"], 0)

    def test_probe_dead_provider(self):
        p = self.prov(base_url="http://127.0.0.1:1")
        r = probe.run_probe(p, timeout=2)
        self.assertEqual((self.ns(r), r["best"]), ([1], 0))


if __name__ == "__main__":
    unittest.main()
