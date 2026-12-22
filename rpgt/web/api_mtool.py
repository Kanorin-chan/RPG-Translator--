# -*- coding: utf-8 -*-
"""Api mixin: translate an MTool export offline (the XUnity page's Offline tab). One job, logged
to <export>.run.log, output <export>.translated.json (an existing output is resumed)."""
import os
import threading

from rpgt import core, paths, project_ops, ui_state
from rpgt.mtool import translate
from rpgt.runlog import RunLog
from rpgt.ui_logic import done_text
from rpgt.web.api_base import BUSY, PROGRESS_STEPS, ApiBase, ApiError, first_line
from rpgt.web.jobs import Busy

LAST_KEY = "mtool_last"   # ui.json top level
JSON_FILES = ["MTool export (*.json)", "All files (*.*)"]


class MToolApi(ApiBase):
    def mtool_translate(self, path: "str | None" = None) -> str:
        """Translate an MTool-exported JSON; None = file dialog (None back if cancelled)."""
        if path is None:
            path = self._dialogs.pick_file("Select an MTool-exported JSON", JSON_FILES,
                                           directory="")
            if not path:
                return None
        path = os.path.normpath(str(path))
        if not os.path.isfile(path):
            raise ApiError("Not a file: %s" % path)
        self._require_idle()
        _prov, cfgs, conc = self._run_setup()
        cfg = dict(cfgs[0])      # run_translation takes one brain (the Tk tab used none of the others)
        mode = core.get_mode(cfg)
        root, ext = os.path.splitext(path)
        out_path = root + ".translated" + ext
        glossary = core.load_glossary()

        def work(job):
            t = {"step": 0, "n": 0}
            lock = threading.Lock()

            def on_line(src, tr):
                with lock:       # concurrent runs call this from worker threads
                    t["n"] += 1
                    n = t["n"]
                job.log("#%d %s > %s" % (n, first_line(src), first_line(tr)), "full")

            def on_progress(done, total, failures):
                job.emit("mtool.progress", done=done, total=total)
                job.log("batch %d/%d · %d failures" % (done, total, failures), "normal")
                step = done * PROGRESS_STEPS // total if total else 0
                if step > t["step"]:
                    t["step"] = step
                    job.log("%d of %d batches done" % (done, total), "less")

            job.log(project_ops.run_line("MTool translate", [cfg], conc))
            res = translate.run_translation(path, out_path, cfg, glossary, mode,
                                            on_progress=on_progress, on_line=on_line,
                                            stop_flag=job.stop_flag)
            job.log(done_text("mtool", res), "less")
            job.log("wrote %s" % res.get("out_path", out_path))
            with self._lock:     # a top-level ui.json key: not a Settings-page setting
                state = ui_state.load_ui_state()
                state[LAST_KEY] = {"path": path, "out_path": res.get("out_path", out_path),
                                   "summary": res}
                if not ui_state.save_ui_state(state):
                    raise ApiError("Could not write ui.json")
            return res
        try:
            return self._jobs.start("mtool", work, label="MTool translate: %s" % os.path.basename(path),
                                    runlog=RunLog(path + ".run.log"))
        except Busy:
            raise ApiError(BUSY) from None

    def mtool_last(self) -> "dict | None":
        with self._lock:
            last = ui_state.load_ui_state().get(LAST_KEY)
        return dict(last) if isinstance(last, dict) else None

    def open_output_folder(self) -> None:
        last = self.mtool_last()
        out = last and last.get("out_path")
        if not out or not os.path.exists(out):
            raise ApiError("No output yet")
        paths.open_path(os.path.dirname(os.path.abspath(out)))
