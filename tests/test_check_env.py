# -*- coding: utf-8 -*-
"""check_env.py: the install hint names the very interpreter that runs the app.
Run from the repo root: PYTHONUTF8=1 python -m unittest tests.test_check_env"""
import builtins
import contextlib
import io
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import check_env  # noqa: E402

_import = builtins.__import__


def no_webview(name, *a, **k):
    if name == "webview":
        raise ImportError(name)
    return _import(name, *a, **k)


class TestCheckEnv(unittest.TestCase):
    def test_pywebview_hint_uses_the_full_interpreter_path(self):
        out = io.StringIO()
        with mock.patch.object(builtins, "__import__", side_effect=no_webview), \
                contextlib.redirect_stdout(out):
            self.assertEqual(check_env.main(want_web=True), 1)
        self.assertIn('"%s" -m pip install pywebview' % sys.executable, out.getvalue())


if __name__ == "__main__":
    unittest.main()
