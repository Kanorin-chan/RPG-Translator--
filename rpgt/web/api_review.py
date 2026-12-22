# -*- coding: utf-8 -*-
"""Api mixin: the Review page. Filter and page through every line, edit / flag / revert one,
Replace all with one level of undo. Edits are refused while a job runs (a translate run is
writing the same project) and every edit saves the project."""
import collections

from rpgt import runner, ui_logic
from rpgt.web.api_base import ApiBase, ApiError

MAX_LIMIT = 500   # rows per review_lines call
NO_PROJECT = "No project is open"


def _row(l):
    return {"id": l.id, "n": l.order + 1, "scene": l.scene, "speaker": l.speaker,
            "source": l.source, "translation": l.translation,
            "status": ui_logic.shown_status(l), "why": runner.why(l), "flagged": bool(l.flagged)}


class ReviewApi(ApiBase):
    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self._rv_project = None   # the Project the two undo stores below belong to
        self._rv_prev = {}        # line id -> (translation, status, by) before the last edit
        self._rv_undo = None      # what the last Replace all changed

    # ---------------------------------------------------------------- helpers
    def _rv_open(self):
        """The open Project; forgets the undo state when it is a different one."""
        with self._lock:
            proj = self._project
            if proj is None:
                raise ApiError(NO_PROJECT)
            if proj is not self._rv_project:
                self._rv_project, self._rv_prev, self._rv_undo = proj, {}, None
            return proj

    def _rv_line(self, proj, line_id, by_id=None):
        l = (by_id if by_id is not None else proj.by_id()).get(line_id)
        if l is None:
            raise ApiError("No such line: %s" % line_id)
        return l

    @staticmethod
    def _rv_filtered(proj, status, scene, text):
        lines = sorted(proj.lines, key=lambda l: l.order)
        return [lines[i] for i in ui_logic.filter_lines(lines, status, scene, text)]

    # ---------------------------------------------------------------- reading
    def review_lines(self, status: str = "all", scene: str = "", text: str = "",
                     offset: int = 0, limit: int = 200) -> dict:
        """One page of the lines the filter shows, plus counts for the whole project."""
        proj = self._rv_open()
        offset = max(0, int(offset))
        limit = max(0, min(int(limit), MAX_LIMIT))
        with self._lock:
            shown = self._rv_filtered(proj, status, scene, text)
            n_flagged = sum(1 for l in proj.lines if l.flagged)
            c = collections.Counter(l.status for l in proj.lines)
            counts = {"all": len(proj.lines), "kept": c.get("kept", 0),
                      "edited": c.get("edited", 0), "new": c.get("new", 0),
                      "flagged": n_flagged}
            return {"total": len(shown), "counts": counts,
                    "rows": [_row(l) for l in shown[offset:offset + limit]]}

    def line_detail(self, id: str) -> dict:
        proj = self._rv_open()
        with self._lock:
            l = self._rv_line(proj, id)
            try:
                k = max(0, int(self._settings.get("context_window", 0)))
            except (TypeError, ValueError):
                k = 0
            d = _row(l)
            d.update(file=l.file, rejected=l.rejected if l.status == "kept" else "",
                     by=l.by,
                     context=[[s, t] for s, t in proj.context_before(l, k)] if k else [])
            return d

    # ---------------------------------------------------------------- one line
    def _rv_set(self, l, translation):
        self._rv_prev[l.id] = (l.translation, l.status, l.by)
        l.translation, l.status, l.by = translation, "edited", "hand"

    def save_line(self, id: str, text: str) -> dict:
        self._require_idle()
        proj = self._rv_open()
        if not isinstance(text, str):
            raise ApiError("The translation must be text")
        with self._lock:
            l = self._rv_line(proj, id)
            if text == l.translation:
                return _row(l)
            self._rv_set(l, text)
            row = _row(l)
        self._save_project()
        return row

    def use_rejected(self, id: str) -> dict:
        """Take the answer that failed the check as the translation (marked edited)."""
        self._require_idle()
        proj = self._rv_open()
        with self._lock:
            l = self._rv_line(proj, id)
            if not l.rejected:
                raise ApiError("This line has no rejected answer")
            self._rv_set(l, l.rejected)
            row = _row(l)
        self._save_project()
        return row

    def toggle_flag(self, ids: list) -> list:
        """Any unflagged line in `ids` -> flag them all, else unflag them all."""
        self._require_idle()
        proj = self._rv_open()
        with self._lock:
            by_id = proj.by_id()
            lines = [self._rv_line(proj, i, by_id) for i in ids]
            if lines:
                new = not all(l.flagged for l in lines)
                for l in lines:
                    l.flagged = new
            rows = [_row(l) for l in lines]
        if lines:
            self._save_project()
        return rows

    def revert_line(self, id: str) -> dict:
        self._require_idle()
        proj = self._rv_open()
        with self._lock:
            l = self._rv_line(proj, id)
            prev = self._rv_prev.pop(l.id, None)
            if prev is None:
                raise ApiError("Nothing to revert for this line")
            l.translation, l.status, l.by = prev
            row = _row(l)
        self._save_project()
        return row

    # ---------------------------------------------------------------- Replace all
    def _rv_plan(self, find, repl, status, scene, text):
        proj = self._rv_open()
        if not isinstance(find, str) or not isinstance(repl, str) or not find or find == repl:
            raise ApiError("Type the wrong text and what it should be")
        hits, places, name_hits = ui_logic.plan_replace(
            self._rv_filtered(proj, status, scene, text), proj, find, repl)
        return proj, hits, places, name_hits

    def replace_preview(self, find: str, repl: str, status: str = "all", scene: str = "",
                        text: str = "") -> dict:
        with self._lock:
            _, hits, places, names = self._rv_plan(find, repl, status, scene, text)
            return {"lines": len(hits), "places": places, "names": len(names)}

    def replace_all(self, find: str, repl: str, status: str = "all", scene: str = "",
                    text: str = "") -> dict:
        self._require_idle()
        with self._lock:
            proj, hits, places, names = self._rv_plan(find, repl, status, scene, text)
            if hits or names:
                self._rv_undo = ui_logic.apply_replace(proj, hits, names)
        if hits or names:
            self._save_project()
        return {"lines": len(hits), "places": places, "names": len(names)}

    def undo_replace(self) -> int:
        """Put back the last Replace all; returns how many lines it restored (0 = nothing)."""
        self._require_idle()
        proj = self._rv_open()
        with self._lock:
            undo, self._rv_undo = self._rv_undo, None
            if not undo:
                return 0
            n = len(ui_logic.undo_replace(proj, undo))
        self._save_project()
        return n
