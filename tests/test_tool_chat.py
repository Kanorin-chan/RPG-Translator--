# -*- coding: utf-8 -*-
"""tool_chat.ask: native tool calling (OpenAI style, Anthropic) and the plain-text fallback.
A scripted local HTTP server; no real model."""
import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

from rpgt import providers, tool_chat

TOOLS = [{"name": "find_lines", "description": "Find lines",
          "parameters": {"type": "object", "properties": {"text": {"type": "string"}},
                         "required": ["text"]}}]
ME = [{"role": "user", "text": "聖剣?"}]


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        s = self.server
        s.seen.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
        code, obj = s.script.pop(0)
        b = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)


def oai(content=None, calls=None):
    m = {"content": content}
    if calls:
        m["tool_calls"] = [{"id": i, "type": "function", "function": {"name": n, "arguments": a}}
                           for i, n, a in calls]
    return 200, {"choices": [{"message": m, "finish_reason": "stop"}]}


class AskBase(unittest.TestCase):
    def setUp(self):
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.srv.seen, self.srv.script = [], []
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)
        tool_chat._text_only.clear()

    def prov(self, **kw):
        return providers.new_provider(**dict(dict(
            id="p", base_url="http://127.0.0.1:%d/v1" % self.srv.server_address[1], model="m"), **kw))

    def ask(self, prov, messages=ME, *replies):
        self.srv.script += replies
        return tool_chat.ask(prov, "SYS", messages, TOOLS)


class AskTest(AskBase):
    def test_openai_request_and_reply(self):
        r = self.ask(self.prov(), ME, oai("看看", [("c1", "find_lines", '{"text": "聖剣"}')]))
        self.assertEqual((r["text"], r["calls"]),
                         ("看看", [{"id": "c1", "name": "find_lines", "args": {"text": "聖剣"}}]))
        body = self.srv.seen[0]
        self.assertEqual(body["tools"][0]["function"]["name"], "find_lines")
        self.assertEqual(body["messages"], [{"role": "system", "content": "SYS"},
                                            {"role": "user", "content": "聖剣?"}])
        self.ask(self.prov(), ME + [dict(r, role="assistant"),
                                    {"role": "tool", "id": "c1", "name": "find_lines", "text": "14"}],
                 oai("ok"))
        a, t = self.srv.seen[1]["messages"][2:]
        self.assertEqual(json.loads(a["tool_calls"][0]["function"]["arguments"]), {"text": "聖剣"})
        self.assertEqual((t["role"], t["tool_call_id"], t["content"]), ("tool", "c1", "14"))

    def test_broken_arguments_are_reported_not_raised(self):
        r = self.ask(self.prov(), ME, oai(None, [("c1", "find_lines", "{oops")]))
        self.assertIn("JSON", r["calls"][0]["error"])

    def test_anthropic_request_and_reply(self):
        content = [{"type": "thinking", "thinking": "hm", "signature": "s"}, {"type": "text", "text": "看看"},
                   {"type": "tool_use", "id": "t1", "name": "find_lines", "input": {"text": "聖剣"}}]
        p = self.prov(kind="cloud", style="anthropic", api_key="k", thinking_off="anthropic_budget_zero")
        r = self.ask(p, ME, (200, {"content": content, "stop_reason": "tool_use"}))
        self.assertEqual((r["text"], r["calls"][0]["args"]), ("看看", {"text": "聖剣"}))
        self.assertEqual(self.srv.seen[0]["tools"][0]["input_schema"], TOOLS[0]["parameters"])
        self.ask(p, ME + [dict(r, role="assistant"),
                          {"role": "tool", "id": "t1", "name": "find_lines", "text": "14"},
                          {"role": "user", "text": "next"}],
                 (200, {"content": [{"type": "text", "text": "ok"}], "stop_reason": "end_turn"}))
        msgs = self.srv.seen[1]["messages"]
        self.assertEqual(msgs[1]["content"], content)         # sent back unchanged
        self.assertEqual(msgs[2], {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "t1", "content": "14"}, {"type": "text", "text": "next"}]})
        self.assertEqual(len(msgs), 3)

    def test_thinking_is_off(self):
        self.ask(self.prov(thinking="all", thinking_off="enable_thinking_false"), ME, oai("ok"))
        self.assertEqual(self.srv.seen[0]["chat_template_kwargs"], {"enable_thinking": False})

    def test_server_without_tools_falls_back_and_is_remembered(self):
        no = (500, {"error": "tools param requires --jinja flag"})
        r = self.ask(self.prov(), ME, no, oai('{"say": "看看", "actions": [{"name": "find_lines", "args": {"text": "a"}}]}'))
        self.assertEqual((r["text"], r["calls"][0]["name"]), ("看看", "find_lines"))
        self.ask(self.prov(), ME, oai("hi"))
        self.assertNotIn("tools", self.srv.seen[1])
        self.assertNotIn("tools", self.srv.seen[2])

    def test_401_and_offline_do_not_fall_back(self):
        with self.assertRaises(providers.ProviderError):
            self.ask(self.prov(), ME, (401, {"error": "key"}))
        self.assertEqual(len(self.srv.seen), 1)
        with self.assertRaises(providers.ProviderError):
            self.ask(self.prov(base_url="http://127.0.0.1:1/v1"))
        self.assertEqual(tool_chat._text_only, set())

    def test_agent_uses_text_mode(self):
        with mock.patch.object(providers, "chat", return_value="你好") as chat:
            r = self.ask(self.prov(kind="agent", style="agy", base_url=""), ME + [
                {"role": "assistant", "text": "", "calls": [{"id": "1", "name": "find_lines", "args": {"text": "a"}}]},
                {"role": "tool", "id": "1", "name": "find_lines", "text": "RESULT14"}])
        self.assertEqual((r["text"], r["calls"]), ("你好", []))
        _p, system, user = chat.call_args[0][:3]
        self.assertIn("find_lines", system)
        self.assertIn("聖剣?", user)
        self.assertIn("RESULT14", user)

    def test_json_written_as_text_in_native_mode_is_a_call(self):
        r = self.ask(self.prov(), ME, oai('```json\n{"actions": [{"name": "find_lines", "args": {"text": "a"}}]}\n```'))
        self.assertEqual(r["calls"][0]["args"], {"text": "a"})


class CutOffTest(AskBase):
    def test_cut_off_calls_are_named(self):
        code, data = oai(None, [("c1", "find_lines", '{"text": "聖')])
        data["choices"][0]["finish_reason"] = "length"
        self.assertIn("cut off", self.ask(self.prov(), ME, (code, data))["calls"][0]["error"])
        p = self.prov(kind="cloud", style="anthropic", api_key="k")
        r = self.ask(p, ME, (200, {"stop_reason": "max_tokens", "content": [
            {"type": "tool_use", "id": "t1", "name": "find_lines", "input": {}}]}))
        self.assertIn("cut off", r["calls"][0]["error"])


class ParseTest(unittest.TestCase):
    def test_text_mode_parsing(self):
        act = '{"say": "好", "actions": [{"name": "x", "args": {"a": 1}}]}'
        for raw in (act, "```json\n" + act + "\n```", "Sure, here:\n" + act):
            say, calls = tool_chat.parse_text(raw)
            self.assertEqual((say, calls[0]["name"], calls[0]["args"]), ("好", "x", {"a": 1}), raw)
        self.assertEqual(tool_chat.parse_text("just {words}"), ("just {words}", []))
        self.assertEqual(tool_chat.parse_text('{"say": "嗨"}'), ("嗨", []))
        self.assertEqual(tool_chat.parse_text('{"name": "x", "arguments": {"a": 1}}')[1][0]["args"], {"a": 1})
        self.assertIn("error", tool_chat.parse_text('{"say": "a", "actions": [{"name": "x"')[1][0])


if __name__ == "__main__":
    unittest.main()
