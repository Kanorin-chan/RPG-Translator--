# -*- coding: utf-8 -*-
"""Api mixin: the open game's Overview and its jobs (extract, translate, re-translate, patch,
roll back). Every job runs on the JobRunner, logs to <game>/_rpgt/run.log and saves the project."""
import os
import time

from rpgt import core, patcher, project_ops, runner, terms
from rpgt.runlog import RunLog
from rpgt.ui_logic import done_text, kept_text, summary_counts
from rpgt.web.api_base import (BUSY, PROGRESS_STEPS, UNITY_RUNNING, ApiBase, ApiError,  # noqa: F401
                               first_line)
from rpgt.web.jobs import Busy

LOG_DIR = "_rpgt"      # next to project.json
LOG_NAME = "run.log"
THINK_TAG = "+think"   # providers.describe ends a brain with it when a thinking retry answered
CHANGED = "changed"    # job.error code: rollback refused because files changed since the patch


class ProjectApi(ApiBase):
    # ---------------------------------------------------------------- overview
    def overview(self) -> dict:
        """What the open game's Overview page shows."""
        with self._lock:
            game, proj = self._game, self._project
        if game is None:
            raise ApiError("No game is open")
        root = game["root"]
        state = project_ops.patched_state(root, self._backup_dir(root))
        meta = proj.meta if proj is not None else {}
        return {
            "counts": summary_counts(proj) if proj is not None else None,
            "patched": bool(state), "warn_patched": state is not False,  # None = unreadable
            "extract": meta.get("extract") if proj is not None else None,
            "coverage": (meta.get("coverage") or []) if proj is not None else [],
            "backups": self._backups(root),
        }

    def _backups(self, root):
        try:
            items = patcher.list_backups(root, self._backup_dir(root))
        except OSError:
            return []
        out = []
        for m in items:
            path = m["backup_path"]
            out.append({"created": m.get("created", ""), "files": len(m.get("files", [])),
                        "status": m.get("status", ""), "path": path,
                        "in_game": self._inside(path, root)})
        return out

    # ---------------------------------------------------------------- shared
    def _need_game(self):
        with self._lock:
            game, proj, path, reader = self._game, self._project, self._project_path, self._reader
        if game is None:
            raise ApiError("No game is open")
        return game, proj, path, reader

    def _start(self, kind, fn, label):
        """Start fn(job) as the one running job, logging to <game>/_rpgt/run.log."""
        root = self._game["root"]
        runlog = RunLog(os.path.join(root, LOG_DIR, LOG_NAME))
        try:
            return self._jobs.start(kind, fn, label=label, runlog=runlog)
        except Busy:
            raise ApiError(BUSY) from None

    def _finish(self):
        """End of any job: save the open project (also when stopped or failed)."""
        try:
            self._save_project()
        except ApiError:
            pass

    # ---------------------------------------------------------------- extract
    def extract(self) -> str:
        game, proj, path, reader = self._need_game()
        self._require_idle()
        if reader is None:
            raise ApiError("No supported engine was found in this game folder")
        root = game["root"]
        bdir = self._backup_dir(root)
        if patcher.is_patched(root, bdir):
            raise ApiError("extract stopped: this game is patched. Roll back first, "
                           "then Extract (your translations are kept).")

        def work(job):
            try:
                new, log = project_ops.extract_project(reader, root, path, proj, bdir)
            except project_ops.GamePatched as e:
                raise ApiError(str(e)) from None
            for s in log:
                job.log(s)
            self._set_current(dict(game, warning=""), new, path, reader)   # a new project now
            for s in self._adopt():
                job.log(s)
            self._sync_counts()
            return {"lines": len(new.lines)}
        return self._start("extract", work, "Extract")

    # ---------------------------------------------------------------- translate
    def translate(self) -> str:
        game, proj, path, _reader = self._need_game()
        self._require_idle()
        if proj is None or not proj.lines:
            raise ApiError("Extract the game first")
        prov, cfgs, conc = self._run_setup()
        s = self._settings
        words = terms.words(game["root"], terms.lang_code(s["target_language"]))

        def work(job):
            t = {"t0": time.time(), "step": 0}

            def on_name(done, total, name, tr):
                if name:
                    job.log("speaker name %s > %s" % (name, tr or "(failed)"), "full")
                if done == total:
                    t["t0"] = time.time()   # batches start now: do not count the names in the ETA

            def on_progress(done, total, counts):
                eta = None
                if done and total:
                    eta = max(0, total - done) * (time.time() - t["t0"]) / done
                job.emit("translate.progress", done=done, total=total, counts=dict(counts),
                         eta_s=eta)
                job.log("batch %d/%d · ok %d · kept %d · failed %d · skipped %d" % (
                    done, total, counts.get("ok", 0), counts.get("kept", 0),
                    counts.get("failed", 0), counts.get("skipped", 0)), "normal")
                step = done * PROGRESS_STEPS // total if total else 0
                if step > t["step"]:
                    t["step"] = step
                    job.log("%d of %d done, %d kept so far" % (done, total, counts.get("kept", 0)),
                            "less")

            job.log(project_ops.run_line("Translate", cfgs, conc))
            try:
                res = runner.run_project(
                    proj, cfgs, core.load_glossary(), project_path=path, concurrency=conc,
                    batch_size=s["batch_size"], context_k=s["context_window"],
                    on_progress=on_progress, on_line=lambda l: self._line(job, l),
                    stop_flag=job.stop_flag, on_name=on_name, words=words)
            finally:
                self._finish()
            self._summary(job, "translate", res, proj)
            off = self._words_off_total()
            if off:
                job.log("%d line(s) do not follow the word list (Review, Off-list)" % off, "less")
            return res
        return self._start("translate", work, "Translate")

    def retranslate(self, ids: list) -> str:
        game, proj, path, _reader = self._need_game()
        self._require_idle()
        if proj is None:
            raise ApiError("Extract the game first")
        ids = list(ids or [])
        if not ids:
            raise ApiError("No lines selected")
        prov, cfgs, _conc = self._run_setup()
        ctx = self._settings["context_window"]
        words = terms.words(game["root"], terms.lang_code(self._settings["target_language"]))

        def work(job):
            t0, seen, counts = time.time(), [0], {}

            def on_line(l):
                seen[0] += 1
                counts[l.status] = counts.get(l.status, 0) + 1
                self._line(job, l)
                eta = (len(ids) - seen[0]) * (time.time() - t0) / seen[0]
                job.emit("translate.progress", done=seen[0], total=len(ids), counts=dict(counts),
                         eta_s=eta)
            job.log(project_ops.run_line("Re-translate %d line(s)" % len(ids), cfgs))
            try:
                res = runner.retranslate_lines(
                    proj, ids, cfgs, core.load_glossary(), context_k=ctx, project_path=path,
                    on_line=on_line, stop_flag=job.stop_flag, words=words)
            finally:
                self._finish()
            self._summary(job, "retranslate", res, proj)
            return res
        return self._start("retranslate", work, "Re-translate %d line(s)" % len(ids))

    @staticmethod
    def _line(job, l):
        why = runner.why(l)
        job.emit("translate.line", id=l.id, n=l.order + 1, kind=l.kind, speaker=l.speaker,
                 source=l.source, translation=l.translation, status=l.status, why=why,
                 thought=l.by.endswith(THINK_TAG))  # a thinking retry saved this line
        head = "#%d %s" % (l.order + 1, first_line(l.source))
        if l.status in ("ok", "edited"):
            job.log("%s > %s" % (head, first_line(l.translation)), "full")
        else:
            job.log("%s  (%s)%s" % (head, l.status, ": " + why if why else ""), "full")

    @staticmethod
    def _summary(job, kind, res, proj):
        """The Tk page's closing lines: the result (also `less`), by-brain counts, kept lines."""
        msg = done_text(kind, res)
        job.log(msg, "less")
        for who, n in sorted((res.get("by") or {}).items()):
            job.log("  by %s: %d" % (who, n))
        ids = set(res.get("kept_ids") or ())
        if ids:
            for s in kept_text([l for l in proj.lines if l.id in ids]):
                job.log(s)

    def stop(self) -> None:
        self._jobs.stop()

    # ---------------------------------------------------------------- patch / rollback
    def patch(self) -> str:
        game, proj, path, reader = self._need_game()
        self._require_idle()
        if proj is None or reader is None:
            raise ApiError("Extract the game first")
        if not any(l.translation for l in proj.lines):
            raise ApiError("Nothing is translated yet")
        root = game["root"]
        bdir = self._backup_dir(root)

        def work(job):
            self._save_project()
            try:
                man = patcher.patch_game(root, reader, list(proj.lines), backup_dir=bdir,
                                         on_log=lambda m: job.log(m))
            except Exception as e:
                raise ApiError("patch failed (game left as it was): %s" % e) from None
            res = {"status": man.get("status", "?"), "files": [f["path"] for f in man["files"]]}
            job.log(done_text("patch", res), "less")
            if res["status"] == "applied":
                self._touch(root, patched=True)
            return res
        return self._start("patch", work, "Patch")

    def rollback(self, backup_path: str, force: bool = False) -> str:
        game, _proj, _path, _reader = self._need_game()
        self._require_idle()
        root = game["root"]
        want = os.path.normcase(os.path.abspath(str(backup_path or "")))
        man = next((m for m in patcher.list_backups(root, self._backup_dir(root))
                    if os.path.normcase(os.path.abspath(m["backup_path"])) == want), None)
        if man is None:
            raise ApiError("No such backup: %s" % backup_path)

        def work(job):
            try:
                done = patcher.rollback(root, man, on_log=lambda m: job.log(m), force=bool(force))
            except patcher.RollbackRefused as e:
                job.log("Roll back refused: %s" % e)
                raise ApiError(str(e), CHANGED if "changed since patch" in str(e) else "refused") \
                    from None
            except Exception as e:
                raise ApiError("roll back failed: %s" % e) from None
            job.log(done_text("rollback", len(done)), "less")
            self._touch(root, patched=bool(project_ops.patched_state(root, self._backup_dir(root))))
            return {"files": len(done)}
        return self._start("rollback", work, "Roll back")
