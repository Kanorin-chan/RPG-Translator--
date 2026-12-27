# -*- coding: utf-8 -*-
"""Project operations shared by the Tk UI and the web UI. No tkinter. Stdlib only."""
import hashlib
import os
import sys
import time

from rpgt import core
from rpgt import patcher
from rpgt import project as project_mod
from rpgt import providers
from rpgt.ui_logic import LANG_BY_LABEL, LANG_CHOICES, coverage_text


UNREADABLE = ("The saved project could not be read. Extract keeps a copy of it next to it "
              "(project.json.unreadable-<date>) and starts a new project.")


class GamePatched(Exception):
    """Extract refused: the game on disk holds our own translation, not the original."""


def project_path(root):
    """Where a game's project is saved by default."""
    return os.path.join(root, "_rpgt", "project.json")


def backup_dir(settings, game_root):
    """Backups folder for game_root from Settings; None = patcher default <game>\\_rpgt_backups."""
    b = (settings.get("backups_dir") or "").strip()
    if not b or not game_root:
        return None
    tag = hashlib.sha1(os.path.abspath(game_root).lower().encode("utf-8")).hexdigest()[:6]
    return os.path.join(b, "%s-%s" % (os.path.basename(game_root.rstrip("\\/")) or "game", tag))


def patched_state(root, backup_dir):
    """patcher.is_patched, or None when a backup manifest cannot be read."""
    try:
        return patcher.is_patched(root, backup_dir)
    except (OSError, ValueError):
        return None


def archive_status_of(root):
    """'archive-encrypted' if any loaded reader reports an undecryptable archive."""
    for name in ("rpgmmv", "rpgmruby", "wolf"):
        mod = sys.modules.get("rpgt.readers." + name)
        fn = getattr(mod, "archive_status", None)
        if fn:
            try:
                if fn(root) == "archive-encrypted":
                    return "archive-encrypted"
            except Exception:
                pass
    return None


def no_reader_warning(archive):
    """Why no reader opens a folder, for the user."""
    if archive == "archive-encrypted":
        return ("This game's data is in an encrypted archive. "
                "Extract it with an external tool first; the program does not decrypt archives.")
    return ("No supported engine found in this folder "
            "(RPG Maker MV/MZ/VX/VXAce/XP, or extracted Wolf data).")


def detect_folder(root, proj_path, backup_dir):
    """What Open finds in a game folder. Returns {reader (class|None), patched (bool|None),
    archive (str|None, only without a reader), project (saved Project|None), log [str]}."""
    from rpgt import readers  # here: a broken reader module must not stop a UI from starting
    cls = readers.detect(root)
    loaded, log = None, []
    if os.path.isfile(proj_path):
        try:
            loaded = project_mod.Project.load(proj_path)
        except Exception as e:
            log.append("existing project file unreadable: %r" % e)
    return {"reader": cls, "patched": patched_state(root, backup_dir),
            "archive": None if cls else archive_status_of(root), "project": loaded, "log": log}


def extract_project(reader_cls, root, proj_path, old, backup_dir):
    """Extract `root`, carry translations over from `old` by stable id, save to proj_path.
    A file at proj_path the caller did not load is carried over too, or (unreadable) kept as
    <proj_path>.unreadable-<date>: never overwritten. Returns (project, log lines).
    Raises GamePatched when the game is patched."""
    if patcher.is_patched(root, backup_dir):
        # its text is our own translation now: extracting it would overwrite the project
        # with that as the "source" and drop every saved translation
        raise GamePatched("extract stopped: this game is patched. Roll back first, "
                          "then Extract (your translations are kept).")
    unreadable = False
    if old is None and os.path.isfile(proj_path):
        try:
            old = project_mod.Project.load(proj_path)
        except Exception:
            unreadable = True
    reader = reader_cls()
    lines = reader.extract(root)
    log = ["warning %s: %s" % (fname, msg) for fname, msg in getattr(reader, "warnings", []) or []]
    kept = 0
    if old is not None:   # carry translations over by stable id
        prev = old.by_id()
        for l in lines:
            o = prev.get(l.id)
            if o is not None and o.source == l.source and (o.translation or o.status != "new"):
                l.translation, l.status = o.translation, o.status
                l.flagged, l.note, l.rejected, l.by = o.flagged, o.note, o.rejected, o.by
                kept += 1
    meta = dict(old.meta) if old is not None else {}
    report = reader.coverage(root, lines)
    # what the Overview shows without extracting again: the coverage report and the extract stats
    meta["coverage"] = None if report is None else [
        {"where": w, "n": n, "example": ex, "drawn": bool(d)} for w, n, ex, d in report]
    meta["extract"] = {"lines": len(lines), "extracted_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                       "new_since_last": (len(lines) - kept) if old is not None else len(lines)}
    proj = project_mod.Project(root, reader_cls.name, lines, meta)
    os.makedirs(os.path.dirname(proj_path), exist_ok=True)
    if unreadable:
        copy = "%s.unreadable-%s" % (proj_path, time.strftime("%Y%m%d-%H%M%S"))
        os.replace(proj_path, copy)
        log.append("The old project file could not be read. It is kept as %s." % copy)
    proj.save(proj_path)
    log.append("Extracted %d lines (%d kept from the previous project)." % (len(lines), kept))
    log += coverage_text(report)
    return proj, log


def build_cfgs(settings, provider_items, prov):
    """[primary cfg, fallback cfgs...] from config.json + Settings + provider profiles."""
    base = core.load_config()
    s = settings
    base.update(target_language=LANG_BY_LABEL.get(s["target_language"], LANG_CHOICES[0])[1],
                mode=s["mode"], context_window=s["context_window"],
                batch_size=s["batch_size"], context_enabled=s["context_window"] > 0)
    by_id = {p["id"]: p for p in provider_items}
    order, seen, todo = [], set(), [prov["id"]]
    while todo:
        pid = todo.pop(0)
        if pid in seen or pid not in by_id:
            continue
        seen.add(pid)
        if pid == prov["id"] or by_id[pid].get("enabled", True):
            order.append(pid)
        todo.extend(by_id[pid].get("fallback") or [])
    return [providers.make_cfg(base, by_id[pid]) for pid in order]


def default_provider(settings, provider_items):
    """The provider a run uses: settings["default_provider"], else the first enabled one."""
    want = settings.get("default_provider")
    for p in provider_items:
        if p["id"] == want:
            return p
    return next((p for p in provider_items if p.get("enabled", True)), None)


def provider_problem(prov):
    """(title, message) saying why prov cannot run a job, or None when it can."""
    if not prov:
        return ("No provider", "Add a provider on the Providers page first.")
    if providers.is_agent(prov):
        return None      # a local program: no address, and its own default model
    if not prov.get("base_url") or not prov.get("model"):
        return ("Provider incomplete",
                "'%s' needs a base URL and a model." % (prov.get("label") or prov["id"]))
    return None


def run_line(what, cfgs, conc=None):
    """The header a run logs: which brain, how parallel, which fallbacks."""
    p = cfgs[0]["provider"]
    s = "%s: '%s' = %s" % (what, p.get("label") or p["id"], core.brain_of(cfgs[0]))
    if conc is not None:
        s += ", concurrency %d" % conc
    return s + ", fallbacks: %s" % (", ".join(core.brain_of(c) for c in cfgs[1:]) or "none")
