import os
import re
import tempfile
import unittest

from rpgt.runlog import LEVELS, RunLog, visible


class RunLogTests(unittest.TestCase):
    def test_runlog_file_gets_everything(self):
        p = os.path.join(tempfile.mkdtemp(), "a", "r.log")
        RunLog(p).write("deep detail", "full")
        with open(p, encoding="utf-8") as f:
            line = f.read()
        self.assertRegex(line, r"^\[\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\] deep detail")
        self.assertFalse(visible("full", "less"))
        self.assertTrue(visible("less", "normal"))
        self.assertTrue(visible("normal", "normal"))
        self.assertTrue(visible("full", "full"))
        self.assertEqual(LEVELS, ("less", "normal", "full"))

    def test_none_path_is_noop(self):
        RunLog(None).write("x")


if __name__ == "__main__":
    unittest.main()
