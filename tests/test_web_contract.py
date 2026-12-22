# -*- coding: utf-8 -*-
"""The web UI against the Api, without a window or a browser:
every call('name') in ui/js exists on Api; the dev stub (ui/dev/stub_api.js) implements every
public Api method and nothing else; the UI loads nothing from the network (fonts are bundled);
every local file the pages and modules load exists.
Run: cd tests && PYTHONUTF8=1 PYTHONPATH=.. python -m unittest test_web_contract"""
import inspect
import os
import re
import unittest

from rpgt.web import app as webapp
from rpgt.web.api import Api
from rpgt.web.winsize import SIZE

UI = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "rpgt", "web", "ui")
JS = os.path.join(UI, "js")
DEV = os.path.join(UI, "dev")
STUB = os.path.join(DEV, "stub_api.js")
FONT_WEIGHTS = (400, 500, 600, 700, 800)

CALL_RE = re.compile(r"""\bcall\(\s*['"]([A-Za-z_]\w*)['"]""")
STUB_OBJECT_RE = re.compile(r"^export const api = \{\n(.*?)^\};", re.M | re.S)
STUB_METHOD_RE = re.compile(r"^  (?:async )?([A-Za-z_]\w*)\s*\(", re.M)  # 2-space indent = a method
REMOTE_RE = re.compile(r"https?://", re.I)
# a remote URL (or a protocol-relative //host one) in a position the browser loads it from
LOAD_RE = re.compile(r"""(?:\b(?:src|href|action)\s*=\s*["']?|url\(\s*["']?|\bfrom\s*["']"""
                     r"""|\bimport\s*\(?\s*["']|\bfetch\(\s*["'])(?:https?:)?//""", re.I)
LOCAL_REF_RE = re.compile(r"""\b(?:src|href)\s*=\s*["']([^"'#?]+)["']"""
                          r"""|\bimport\s+(?:[^"';]*?\bfrom\s+)?["']([^"']+)["']"""
                          r"""|\burl\(\s*["']?([^"')]+)["']?\s*\)""")


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def ui_files(exts=(".html", ".css", ".js")):
    for d, _dirs, files in os.walk(UI):
        for f in files:
            if f.endswith(exts):
                yield os.path.join(d, f)


def strip_comments(text, ext):
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    if ext == ".html":
        text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    if ext in (".js", ".html"):
        text = re.sub(r"(?<![:\\])//[^\n]*", "", text)  # a line comment, not the // of a scheme
    return text


def api_methods():
    return {n for n, _ in inspect.getmembers(Api, inspect.isfunction) if not n.startswith("_")}


def stub_methods():
    m = STUB_OBJECT_RE.search(read(STUB))
    if m is None:
        raise AssertionError("stub_api.js must define `export const api = {` ... `};`")
    return set(STUB_METHOD_RE.findall(m.group(1)))


class TestContract(unittest.TestCase):
    def test_every_api_call_in_js_exists(self):
        public = api_methods()
        called = {}
        for path in ui_files((".js",)):
            if path.startswith(DEV + os.sep):
                continue
            for name in CALL_RE.findall(strip_comments(read(path), ".js")):
                called.setdefault(name, os.path.relpath(path, UI))
        self.assertIn("get_state", called)              # the shell reads the state at start
        missing = {n: f for n, f in called.items() if n not in public}
        self.assertEqual(missing, {}, "call('name') with no Api method of that name")

    def test_stub_implements_every_api_method(self):
        have = stub_methods()
        self.assertEqual(sorted(api_methods() - have), [], "Api methods missing in stub_api.js")
        self.assertEqual(sorted(have - api_methods()), [], "stub_api.js methods Api does not have")

    def test_live_api_is_part_of_api(self):
        self.assertTrue({"live_status", "live_start", "live_stop"} <= api_methods())


class TestNoNetwork(unittest.TestCase):
    def test_no_remote_urls_in_ui(self):
        for path in ui_files():
            ext = os.path.splitext(path)[1]
            text = strip_comments(read(path), ext)
            rel = os.path.relpath(path, UI)
            self.assertIsNone(LOAD_RE.search(read(path)), "%s loads a remote resource" % rel)
            if path.startswith(DEV + os.sep):
                continue    # stub data may hold provider addresses; it never loads them
            m = REMOTE_RE.search(text)
            self.assertIsNone(m, "%s: remote URL %r" % (rel, text[m.start():m.start() + 60] if m else ""))

    def test_fonts_bundled(self):
        css = read(os.path.join(UI, "app.css"))
        self.assertIn('"Figtree"', css)
        for w in FONT_WEIGHTS:
            name = "Figtree-%d.woff2" % w
            path = os.path.join(UI, "fonts", name)
            with open(path, "rb") as f:
                self.assertEqual(f.read(4), b"wOF2", name)
            self.assertRegex(css, r"font-weight:\s*%d;[^}]*url\(fonts/%s\)" % (w, re.escape(name)))
        self.assertTrue(os.path.isfile(os.path.join(UI, "fonts", "OFL.txt")))  # the licence ships with it

    def test_local_references_exist(self):
        """Every src/href/url()/import in the pages, the CSS and the modules points at a real file."""
        for path in ui_files():
            ext = os.path.splitext(path)[1]
            text = strip_comments(read(path), ext)
            for groups in LOCAL_REF_RE.findall(text):
                ref = next(g for g in groups if g)
                if ref.startswith(("data:", "#")) or "${" in ref:
                    continue
                target = os.path.normpath(os.path.join(os.path.dirname(path), ref))
                self.assertTrue(os.path.isfile(target),
                                "%s -> %s (missing)" % (os.path.relpath(path, UI), ref))

    def test_pages_load_the_app(self):
        index = read(os.path.join(UI, "index.html"))
        self.assertIn('src="js/main.js"', index)
        self.assertNotIn("stub_api", index)             # the real window never sees the stub
        dev = read(os.path.join(DEV, "index.html"))
        self.assertLess(dev.index("./stub_api.js"), dev.index("../js/main.js"))  # stub first


class TestStage(unittest.TestCase):
    """The page draws at winsize.SIZE in #stage and scales it to the window (js/stage.js)."""

    def test_design_size_matches_python(self):
        css = read(os.path.join(UI, "app.css"))
        w = re.search(r"--stage-w:\s*(\d+)px", css)
        h = re.search(r"--stage-h:\s*(\d+)px", css)
        self.assertEqual((int(w.group(1)), int(h.group(1))), SIZE)
        ink0 = re.search(r"--ink-0:\s*(#[0-9a-fA-F]{6})", css).group(1)
        self.assertEqual(ink0.lower(), webapp.BACKGROUND.lower())     # letterbox = window colour

    def test_both_pages_put_the_app_in_the_stage(self):
        for page in ("index.html", os.path.join("dev", "index.html")):
            html = read(os.path.join(UI, page))
            self.assertRegex(html, r'<div class="stage" id="stage">\s*<div class="app" id="app">'
                                   r'</div>\s*</div>', page)

    def test_css_sizes_from_the_stage_not_the_window(self):
        css = read(os.path.join(UI, "app.css"))
        self.assertIsNone(re.search(r"\d(vh|vw|vmin|vmax|dvh|svh|lvh)\b", css))


if __name__ == "__main__":
    unittest.main()
