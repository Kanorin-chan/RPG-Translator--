#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Games page: every game folder opened in the app, remembered across runs (rpgt.library).
Open one on the Projects page, or start the game itself."""

import os
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from rpgt import library, paths
from rpgt.gui.app_common import make_table


class GamesPage(ttk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent, padding=12)
        self.app = app
        self._rows = {}            # tree iid -> game entry
        self.columnconfigure(0, weight=1)
        self.rowconfigure(2, weight=1)

        ttk.Label(self, text="Games", style="Title.TLabel").grid(row=0, column=0, sticky="w", pady=(0, 8))
        tb = ttk.Frame(self)
        tb.grid(row=1, column=0, sticky="ew", pady=(0, 8))
        ttk.Button(tb, text="Add game…", command=self.add).pack(side="left", padx=(0, 6))
        ttk.Button(tb, text="Open", style="Accent.TButton", command=self.open_selected).pack(
            side="left", padx=(0, 6))
        ttk.Button(tb, text="Play ▶", command=self.play_selected).pack(side="left", padx=(0, 6))
        ttk.Separator(tb, orient="vertical").pack(side="left", fill="y", padx=6)
        ttk.Button(tb, text="Set .exe…", command=self.set_exe).pack(side="left", padx=(0, 6))
        ttk.Button(tb, text="Show folder", command=self.show_folder).pack(side="left", padx=(0, 6))
        ttk.Button(tb, text="Remove from list", command=self.remove_selected).pack(side="left")

        fr, self.tree = make_table(self, [
            ("name", "Game", 300, "w"), ("engine", "Engine", 80, "w"),
            ("progress", "Translated", 150, "w"), ("patched", "Patched", 70, "w"),
            ("opened", "Last opened", 130, "w")], height=14)
        fr.grid(row=2, column=0, sticky="nsew")
        self.tree.bind("<Double-1>", lambda _e: self.open_selected())
        self.tree.bind("<Return>", lambda _e: self.open_selected())
        self.tree.bind("<<TreeviewSelect>>", lambda _e: self._show_detail())
        self.v_detail = tk.StringVar()
        ttk.Label(self, textvariable=self.v_detail, style="Muted.TLabel", justify="left").grid(
            row=3, column=0, sticky="w", pady=(6, 0))
        self.refresh()

    # ---------------------------------------------------------------- list
    def refresh(self):
        keep = self._selected()
        self.tree.delete(*self.tree.get_children())
        self._rows = {}
        for n, e in enumerate(library.ordered(self.app.games)):
            iid = "g%d" % n
            self._rows[iid] = e
            here = os.path.isdir(e["root"])
            self.tree.insert("", "end", iid=iid, values=(
                e.get("name") or e["root"], e.get("engine") or "-",
                library.progress_text(e) if here else "folder missing",
                "yes" if e.get("patched") else "", e.get("opened") or ""))
            if keep is not None and e is keep:
                self.tree.selection_set(iid)
        if not self._rows:
            self.v_detail.set("No games yet. Add game…, or open one on the Projects page: "
                              "every game you open is remembered here.")
        else:
            self._show_detail()

    def _selected(self):
        sel = self.tree.selection()
        return self._rows.get(sel[0]) if sel else None

    def _show_detail(self):
        e = self._selected()
        if e is None:
            self.v_detail.set("%d game(s). Double-click one to open it." % len(self._rows))
            return
        self.v_detail.set("%s\nStarts: %s" % (e["root"], e.get("exe") or "not chosen yet (Play guesses)"))

    def _need(self):
        e = self._selected()
        if e is None:
            self.app.set_status("Select a game first")
        return e

    # ---------------------------------------------------------------- actions
    def add(self):
        d = filedialog.askdirectory(title="Add a game folder", parent=self,
                                    initialdir=self.app.settings.get("projects_dir") or None)
        if not d:
            return
        if self.app.projects.busy:  # a run is going: remember it, open it later
            self.app.games_touch(d, opened=True)
        else:
            self.app.projects.open_game(d)
        self.app.set_status("Added %s" % os.path.basename(os.path.normpath(d)))

    def open_selected(self):
        e = self._need()
        if e is None:
            return
        if self.app.projects.busy:
            self.app.set_status("Busy: wait for the current run to finish")
            return
        if not os.path.isdir(e["root"]):
            messagebox.showerror("Open", "The folder no longer exists:\n%s" % e["root"], parent=self)
            return
        self.app.show_page("projects")
        self.app.projects.open_game(e["root"])

    def _pick_exe(self, e):
        f = filedialog.askopenfilename(title="Which .exe starts %s?" % e.get("name"), parent=self,
                                       initialdir=e["root"], filetypes=[("Programs", "*.exe")])
        return library.exe_value(e["root"], f) if f else None

    def play_selected(self):
        e = self._need()
        if e is None:
            return
        exe = e.get("exe")
        if not exe or not os.path.isfile(os.path.join(e["root"], exe)):
            exe = library.best_exe(e["root"]) or self._pick_exe(e)
            if not exe:
                return
            e = self.app.games_touch(e["root"], exe=exe)
        try:
            library.launch(e)
        except OSError as err:
            messagebox.showerror("Play", "Could not start %s:\n%s" % (exe, err), parent=self)
            return
        self.app.set_status("Started %s" % e.get("name"))

    def set_exe(self):
        e = self._need()
        if e is None:
            return
        exe = self._pick_exe(e)
        if exe:
            self.app.games_touch(e["root"], exe=exe)

    def show_folder(self):
        e = self._need()
        if e is not None and os.path.isdir(e["root"]):
            paths.open_path(e["root"])

    def remove_selected(self):
        e = self._need()
        if e is None:
            return
        if messagebox.askyesno("Remove from list", "Forget %s?\n\nOnly the entry in this list is "
                               "removed. The game, its project and backups stay where they are."
                               % e.get("name"), parent=self):
            library.remove(self.app.games, e["root"])
            library.save(self.app.games)
            self.refresh()
