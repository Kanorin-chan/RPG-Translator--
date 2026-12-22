# -*- coding: utf-8 -*-
"""Providers page: profiles (local/cloud), connection test, concurrency probe.
Keys are masked in the UI and never logged. Storage: providers.save_providers."""
import copy
import threading
import time
import tkinter as tk
from tkinter import messagebox, ttk

from rpgt import probe
from rpgt import providers
from rpgt.gui.app_common import autowrap, make_table

FORM_KEYS = ("label", "kind", "style", "base_url", "command", "api_key", "model",
             "thinking", "thinking_off", "concurrency", "rpm")
THINK_NOTE = ("Server: the program running the model; it decides how the app switches thinking on and "
              "off. Thinking: \"Retries only\" thinks when a line failed its check or you press "
              "Re-translate selected, so normal batches stay fast. \"Every line\" is many times slower. "
              "The live Unity server never thinks.")
CLOUD_NOTE = ("Cloud providers and agents may refuse or block explicit text, and send "
              "your game text to a third party. Using one is your choice and your risk. "
              "Keys are stored in your user profile, not in the project. Agents "
              "(Claude Code, opencode, agy) use their own login and run in an empty "
              "folder; only Claude Code also has its tools switched off.")


class ProvidersPage(ttk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent, padding=12)
        self.app = app
        self.items = providers.load_providers()
        app.provider_items = self.items   # shared, mutated in place
        self.cur = None            # index of the profile shown in the form
        self._probe_stop = None
        self._probe_busy = False
        self._last_probe = None
        self._models = {}          # fetch key -> model ids (this session only)
        self._fetching = set()
        self.columnconfigure(0, weight=1)
        self.rowconfigure(2, weight=1)

        ttk.Label(self, text="Providers", style="Title.TLabel").grid(
            row=0, column=0, sticky="w", pady=(0, 8))
        top = ttk.Frame(self)
        top.grid(row=1, column=0, sticky="ew", pady=(0, 8))
        ttk.Label(top, text="Default provider").pack(side="left")
        self.default_var = tk.StringVar()
        self.default_cb = ttk.Combobox(top, textvariable=self.default_var,
                                       state="readonly", width=34)
        self.default_cb.pack(side="left", padx=(8, 0))
        self.default_cb.bind("<<ComboboxSelected>>", self._on_default)
        ttk.Label(top, text="Used by Projects and the live server.", style="Muted.TLabel").pack(
            side="left", padx=10)

        body = ttk.Frame(self)
        body.grid(row=2, column=0, sticky="nsew")
        body.columnconfigure(0, minsize=300)
        body.columnconfigure(1, weight=1)
        body.rowconfigure(0, weight=1)
        left = ttk.Frame(body)
        left.grid(row=0, column=0, sticky="nsew")
        left.columnconfigure(0, weight=1)
        left.rowconfigure(0, weight=1)
        fr, self.tree = make_table(left, [
            ("name", "Name", 120, "w"), ("kind", "Kind", 48, "w"),
            ("model", "Model", 100, "w"), ("conc", "N", 30, "e")], height=10)
        fr.grid(row=0, column=0, sticky="nsew")
        self.tree.column("conc", stretch=False)
        self.tree.column("kind", stretch=False)
        self.tree.bind("<<TreeviewSelect>>", self._on_select)
        lb = ttk.Frame(left)
        lb.grid(row=1, column=0, sticky="ew", pady=(6, 0))
        for text, cmd in (("Add", self._add), ("Duplicate", self._dup),
                          ("Delete", self._delete)):
            ttk.Button(lb, text=text, command=cmd).pack(side="left", padx=(0, 6))

        right = ttk.Frame(body, padding=(12, 0, 0, 0))
        right.grid(row=0, column=1, sticky="nsew")
        right.columnconfigure(0, weight=1)
        right.rowconfigure(1, weight=1)
        self._build_form(right)
        self._build_probe(right)

        self._refresh_tree()
        for k, fn in (("v_test", self._on_test), ("v_level", self._on_level),
                      ("v_probe_done", self._on_probe_done), ("v_models", self._on_models)):
            app.on(k, fn)
        want = app.settings.get("default_provider")
        sel = next((i for i, p in enumerate(self.items) if p["id"] == want), 0)
        self._select_index(sel)

    # ---------------------------------------------------------------- form
    def _build_form(self, parent):
        form = ttk.LabelFrame(parent, text="Profile")
        form.grid(row=0, column=0, sticky="ew")
        form.columnconfigure(1, weight=1)
        form.columnconfigure(3, weight=1)
        self.v = {k: tk.StringVar() for k in FORM_KEYS}
        self.v_enabled = tk.BooleanVar(value=True)
        self.v_show = tk.BooleanVar(value=False)
        self.v_style_lbl = tk.StringVar(value="Server")
        self.v_server = tk.StringVar()   # SERVERS name, or the agent CLI for agent kinds
        self.v_think = tk.StringVar()    # THINKING_LABELS text for v["thinking"]
        self.v_url_lbl = tk.StringVar(value="Base URL")
        self.v_models_n = tk.StringVar()

        def row(r, text, w, col=0, span=1):
            lbl = ttk.Label(form)
            lbl.config(**({"textvariable": text} if isinstance(text, tk.StringVar)
                          else {"text": text}))
            lbl.grid(row=r, column=col, sticky="w", padx=(0, 8), pady=3)
            w.grid(row=r, column=col + 1, columnspan=span, sticky="ew", pady=3,
                   padx=(0, 12 if col == 0 and span == 1 else 0))

        row(0, "Name", ttk.Entry(form, textvariable=self.v["label"]), span=3)
        kind_cb = ttk.Combobox(form, textvariable=self.v["kind"], values=providers.KINDS,
                               state="readonly", width=10)
        kind_cb.bind("<<ComboboxSelected>>", self._on_kind)
        row(1, "Kind", kind_cb)
        self.style_cb = ttk.Combobox(form, textvariable=self.v_server,
                                     values=[s[0] for s in providers.SERVERS], state="readonly",
                                     width=18)
        self.style_cb.bind("<<ComboboxSelected>>", self._on_server)
        row(1, self.v_style_lbl, self.style_cb, col=2)
        self.url_entry = ttk.Entry(form, textvariable=self.v["base_url"])
        self.url_entry.bind("<FocusOut>", lambda _e: self._auto_fetch())
        row(2, self.v_url_lbl, self.url_entry, span=3)
        self.key_entry = ttk.Entry(form, textvariable=self.v["api_key"], show="•")
        self.key_entry.bind("<FocusOut>", lambda _e: self._auto_fetch())
        row(3, "API key", self.key_entry, span=2)
        ttk.Checkbutton(form, text="Show", variable=self.v_show,
                        command=self._toggle_key).grid(row=3, column=3, sticky="w",
                                                       padx=(8, 0))
        self.model_cb = ttk.Combobox(form, textvariable=self.v["model"], height=20)
        row(4, "Model", self.model_cb, span=2)
        mf = ttk.Frame(form)
        mf.grid(row=4, column=3, sticky="w", padx=(8, 0))
        self.fetch_btn = ttk.Button(mf, text="Fetch", width=6,
                                    command=lambda: self._auto_fetch(force=True))
        self.fetch_btn.pack(side="left")
        ttk.Label(mf, textvariable=self.v_models_n, style="Muted.TLabel").pack(
            side="left", padx=(6, 0))
        th = ttk.Frame(form)
        self.level_cb = ttk.Combobox(th, textvariable=self.v_think, width=18, state="readonly",
                                     values=list(providers.THINKING_LABELS.values()))
        self.level_cb.bind("<<ComboboxSelected>>", self._on_think)
        self.level_cb.pack(side="left")
        row(5, "Thinking", th)
        sp = ttk.Frame(form)
        ttk.Label(sp, text="Concurrency").pack(side="left")
        ttk.Spinbox(sp, from_=1, to=64, width=4,
                    textvariable=self.v["concurrency"]).pack(side="left", padx=(6, 12))
        ttk.Label(sp, text="RPM").pack(side="left")
        ttk.Spinbox(sp, from_=0, to=100000, width=6,
                    textvariable=self.v["rpm"]).pack(side="left", padx=(6, 0))
        sp.grid(row=5, column=2, columnspan=2, sticky="w", pady=3)
        ttk.Label(form, text="Fallback chain").grid(row=6, column=0, sticky="nw",
                                                    pady=(6, 3))
        fb = ttk.Frame(form)
        fb.grid(row=6, column=1, columnspan=3, sticky="ew", pady=(6, 3))
        fb.columnconfigure(0, weight=1)
        self.fb_list = tk.Listbox(fb, selectmode="multiple", height=2,
                                  exportselection=False, relief="flat",
                                  highlightthickness=1, borderwidth=0,
                                  highlightbackground=self.app.palette["border"],
                                  highlightcolor=self.app.palette["accent"],
                                  activestyle="none")
        self.fb_list.grid(row=0, column=0, sticky="ew")
        ttk.Label(fb, text="Tried in list order when this provider errors or refuses.",
                  style="Muted.TLabel").grid(row=1, column=0, sticky="w")
        bar = ttk.Frame(form)
        bar.grid(row=7, column=0, columnspan=4, sticky="ew", pady=(8, 0))
        ttk.Button(bar, text="Save", style="Accent.TButton",
                   command=self._save).pack(side="left")
        self.test_btn = ttk.Button(bar, text="Test connection", command=self._test)
        self.test_btn.pack(side="left", padx=6)
        ttk.Checkbutton(bar, text="Enabled", variable=self.v_enabled).pack(
            side="left", padx=(14, 0))
        self.test_var = tk.StringVar()
        ttk.Label(bar, textvariable=self.test_var, style="Muted.TLabel").pack(
            side="left", padx=6)
        self.v_note = tk.StringVar(value=CLOUD_NOTE)
        note = ttk.Label(parent, textvariable=self.v_note, style="Muted.TLabel", justify="left")
        note.grid(row=3, column=0, sticky="ew", pady=(8, 0))
        autowrap(note)

    def _build_probe(self, parent):
        box = ttk.LabelFrame(parent, text="Concurrency test")
        box.grid(row=1, column=0, sticky="nsew", pady=(10, 0))
        box.columnconfigure(0, weight=1)
        box.rowconfigure(1, weight=1)
        bar = ttk.Frame(box)
        bar.grid(row=0, column=0, sticky="ew", pady=(0, 6))
        self.probe_btn = ttk.Button(bar, text="Run concurrency test",
                                    command=self._run_probe)
        self.probe_btn.pack(side="left")
        self.probe_stop_btn = ttk.Button(bar, text="Stop", state="disabled",
                                         style="Danger.TButton", command=self._stop_probe)
        self.probe_stop_btn.pack(side="left", padx=6)
        self.apply_btn = ttk.Button(bar, text="Apply", state="disabled",
                                    command=self._apply_best)
        self.apply_btn.pack(side="left")
        self.probe_var = tk.StringVar(
            value="Starts at 1, jumps to 4, then narrows in (up to %d requests)."
            % probe.max_requests())
        ttk.Label(box, textvariable=self.probe_var, style="Muted.TLabel").grid(
            row=2, column=0, sticky="w", pady=(6, 0))
        fr, self.ptree = make_table(box, [
            ("n", "N", 50, "e"), ("ok", "OK", 60, "e"), ("err", "Errors", 60, "e"),
            ("rl", "429", 60, "e"), ("lps", "Lines/s", 80, "e"),
            ("med", "Median (s)", 80, "e"), ("res", "Result", 70, "w")], height=4)
        fr.grid(row=1, column=0, sticky="nsew")

    def _toggle_key(self):
        self.key_entry.config(show="" if self.v_show.get() else "•")

    # ---------------------------------------------------------------- kind / models
    def _apply_kind_ui(self):
        """Agent kinds pick a CLI instead of an API style and need no URL, key or thinking flag."""
        agent = self.v["kind"].get() == "agent"
        self.v_note.set(THINK_NOTE if self.v["kind"].get() == "local" else CLOUD_NOTE)
        self.style_cb.config(values=providers.AGENT_STYLES if agent
                             else [s[0] for s in providers.SERVERS])
        self.v_server.set(self.v["style"].get() if agent else providers.server_name(
            {"style": self.v["style"].get(), "thinking_off": self.v["thinking_off"].get()}))
        mode = self.v["thinking"].get()
        self.v_think.set(providers.THINKING_LABELS.get(mode, providers.THINKING_LABELS["off"]))
        self.v_style_lbl.set("Agent" if agent else "Server")
        self.v_url_lbl.set("Command" if agent else "Base URL")
        self.url_entry.config(textvariable=self.v["command" if agent else "base_url"])
        self.key_entry.config(state="disabled" if agent else "normal")
        self.level_cb.config(state="disabled" if agent else "readonly")

    def _on_server(self, _e=None):
        name = self.v_server.get()
        if name in providers.AGENT_STYLES:
            self.v["style"].set(name)
        else:
            _, style, lever = next(s for s in providers.SERVERS if s[0] == name)
            self.v["style"].set(style)
            self.v["thinking_off"].set(lever)
        self._auto_fetch()

    def _on_think(self, _e=None):
        label = self.v_think.get()
        self.v["thinking"].set(next(k for k, v in providers.THINKING_LABELS.items() if v == label))

    def _on_kind(self, _e=None):
        agent = self.v["kind"].get() == "agent"
        if agent and self.v["style"].get() not in providers.AGENT_STYLES:
            self.v["style"].set(providers.AGENT_STYLES[0])
            self.v["thinking_off"].set("none")
        elif not agent and self.v["style"].get() not in providers.HTTP_STYLES:
            self.v["style"].set(providers.HTTP_STYLES[0])
        self._apply_kind_ui()
        self._auto_fetch()

    def _fetch_key(self):
        g = lambda k: self.v[k].get().strip()
        if g("style") in providers.AGENT_STYLES:
            return (g("style"), g("command"))
        return (g("style"), g("base_url"), g("api_key"))

    def _auto_fetch(self, force=False):
        """Fill the model dropdown; cached per style/URL/key, refetched on Fetch."""
        if self.cur is None:
            return
        key = self._fetch_key()
        if not force and key in self._models:
            return self._show_models(self._models[key])
        if key in self._fetching:
            return
        self._fetching.add(key)
        self.v_models_n.set("…")
        p = {"style": key[0], "kind": self.v["kind"].get()}
        p.update({"command": key[1]} if len(key) == 2 else {"base_url": key[1], "api_key": key[2]})
        self.app.run_thread(self._models_worker, key, p)

    def _models_worker(self, key, p):
        try:
            ids, msg = providers.list_models(p), ""
        except Exception as e:
            ids, msg = None, providers._redact(str(e), p.get("api_key"))
        self.app.post("v_models", key, ids, msg)

    def _on_models(self, key, ids, msg):
        self._fetching.discard(key)
        if ids is not None:
            self._models[key] = ids
        if self.cur is None or key != self._fetch_key():
            return  # form moved on to another profile
        if ids is None:
            self.v_models_n.set("failed")
            self.app.set_status("model list: %s" % msg[:200])
        else:
            self._show_models(ids)

    def _show_models(self, ids):
        self.model_cb.config(values=ids)
        self.v_models_n.set("%d models" % len(ids))

    # ---------------------------------------------------------------- profile <-> form
    def _refresh_tree(self):
        self.tree.delete(*self.tree.get_children())
        for i, p in enumerate(self.items):
            self.tree.insert("", "end", iid=str(i), values=(
                p.get("label") or p["id"], p.get("kind", ""), p.get("model", ""),
                p.get("concurrency", 1)))
        labels = [p.get("label") or p["id"] for p in self.items]
        self.default_cb.config(values=labels)
        did = self.app.settings.get("default_provider")
        idx = next((i for i, p in enumerate(self.items) if p["id"] == did), 0)
        if labels:
            self.default_var.set(labels[idx])
            self.app.settings["default_provider"] = self.items[idx]["id"]
        else:
            self.default_var.set("")
        if self.cur is not None and self.cur < len(self.items):
            self.tree.selection_set(str(self.cur))
        self.app.providers_changed()

    def _select_index(self, i):
        if not self.items:
            self.cur = None
            return
        i = max(0, min(i, len(self.items) - 1))
        self.tree.selection_set(str(i))
        self.tree.see(str(i))
        self._load_form(i)

    def _load_form(self, i):
        self.cur = i
        p = self.items[i]
        for k in FORM_KEYS:
            self.v[k].set(str(p.get(k) if p.get(k) is not None else ""))
        self._apply_kind_ui()
        self.model_cb.config(values=())
        self.v_models_n.set("")
        self.v_enabled.set(bool(p.get("enabled", True)))
        self.fb_list.delete(0, "end")
        self._fb_ids = [q["id"] for j, q in enumerate(self.items) if j != i]
        for qid in self._fb_ids:
            q = next(x for x in self.items if x["id"] == qid)
            self.fb_list.insert("end", q.get("label") or qid)
        for n, qid in enumerate(self._fb_ids):
            if qid in (p.get("fallback") or []):
                self.fb_list.selection_set(n)
        self.test_var.set("")
        self._auto_fetch()

    def _commit_form(self):
        if self.cur is None or self.cur >= len(self.items):
            return
        p = self.items[self.cur]
        for k in FORM_KEYS:
            if k not in ("concurrency", "rpm"):
                p[k] = self.v[k].get().strip()
        for k, lo in (("concurrency", 1), ("rpm", 0)):
            try:
                p[k] = max(lo, int(float(self.v[k].get())))
            except ValueError:
                p[k] = lo
        p["enabled"] = bool(self.v_enabled.get())
        p["fallback"] = [self._fb_ids[n] for n in self.fb_list.curselection()
                         if n < len(self._fb_ids)]
        iid = str(self.cur)
        if self.tree.exists(iid):
            self.tree.item(iid, values=(p["label"] or p["id"], p["kind"], p["model"],
                                        p["concurrency"]))

    def _on_select(self, _e=None):
        sel = self.tree.selection()
        if not sel:
            return
        i = int(sel[0])
        if i == self.cur:
            return
        self._commit_form()
        self._load_form(i)

    def _on_default(self, _e=None):
        idx = self.default_cb.current()
        if 0 <= idx < len(self.items):
            self.app.settings["default_provider"] = self.items[idx]["id"]
            self.app.save_settings()
            self.app.providers_changed()

    def _add(self):
        self._commit_form()
        label = "New provider"
        self.items.append(providers.new_provider(
            id=providers.unique_id(label, self.items), label=label, kind="cloud", style="openai",
            base_url="https://api.openai.com/v1", thinking_off="none"))
        self._refresh_tree()
        self._select_index(len(self.items) - 1)

    def _dup(self):
        if self.cur is None:
            return
        self._commit_form()
        q = copy.deepcopy(self.items[self.cur])
        q["label"] = (q.get("label") or q["id"]) + " copy"
        q["id"] = providers.unique_id(q["label"], self.items)
        self.items.append(q)
        self._refresh_tree()
        self._select_index(len(self.items) - 1)

    def _delete(self):
        if self.cur is None or not self.items:
            return
        p = self.items[self.cur]
        if not messagebox.askyesno("Delete provider", "Delete '%s'?" % (p.get("label") or p["id"]),
                                   parent=self):
            return
        self.items.pop(self.cur)
        for q in self.items:
            q["fallback"] = [x for x in (q.get("fallback") or []) if x != p["id"]]
        self.cur = None
        self._refresh_tree()
        self._select_index(0)

    def _save(self):
        self._commit_form()
        try:
            providers.save_providers(self.items)
        except OSError as e:
            messagebox.showerror("Save failed", str(e), parent=self)
            return False
        self.app.save_settings()
        self._refresh_tree()
        self.app.set_status("providers saved to %s" % providers.providers_path())
        return True

    # ---------------------------------------------------------------- test / probe
    def _current(self):
        self._commit_form()
        if self.cur is None:
            return None
        return copy.deepcopy(self.items[self.cur])

    def _test(self):
        p = self._current()
        if not p:
            return
        self.test_btn.config(state="disabled")
        self.test_var.set("testing…")
        self.app.run_thread(self._test_worker, p)

    def _test_worker(self, p):
        try:
            ok, msg, ms = probe.test_connection(p)
        except Exception as e:
            ok, msg, ms = False, providers._redact(repr(e), p.get("api_key")), 0
        self.app.post("v_test", ok, msg, ms)

    def _on_test(self, ok, msg, ms):
        self.test_btn.config(state="normal")
        self.test_var.set(("OK · %d ms" % ms) if ok else ("Failed: %s" % msg[:160]))

    def _run_probe(self):
        if self._probe_busy:
            return
        p = self._current()
        if not p:
            return
        if p.get("kind") != "local" and not messagebox.askokcancel(
                "Concurrency test",
                "This sends up to %d small requests to a cloud provider or agent. "
                % probe.max_requests() +
                "It may cost money or usage and can trigger rate limits. Continue?",
                parent=self):
            return
        self._probe_busy = True
        self._probe_stop = threading.Event()
        self._probe_pid = p["id"]
        self._last_probe = None
        self.ptree.delete(*self.ptree.get_children())
        self.probe_btn.config(state="disabled")
        self.probe_stop_btn.config(state="normal")
        self.apply_btn.config(state="disabled")
        self.probe_var.set("running…")
        self.app.run_thread(self._probe_worker, p, self._probe_stop)

    def _probe_worker(self, p, stop):
        try:
            res = probe.run_probe(p, stop_flag=stop,
                                  on_level=lambda lv: self.app.post("v_level", lv))
        except Exception as e:
            res = {"levels": [], "best": 0,
                   "stopped_because": providers._redact(repr(e), p.get("api_key"))}
        self.app.post("v_probe_done", res)

    def _stop_probe(self):
        if self._probe_stop:
            self._probe_stop.set()
            self.probe_stop_btn.config(state="disabled")
            self.probe_var.set("stopping…")

    def _on_level(self, lv):
        self.ptree.insert("", "end", values=(
            lv["n"], lv["ok"], lv["errors"], lv["rate_limited"],
            "%.2f" % lv["lines_per_sec"], "%.2f" % lv["median"], lv["verdict"]))

    def _on_probe_done(self, res):
        self._probe_busy = False
        self._last_probe = res
        self.probe_btn.config(state="normal")
        self.probe_stop_btn.config(state="disabled")
        best = res.get("best")
        self.probe_var.set("Recommended: N=%s    (%s)" % (best or "-",
                                                       res.get("stopped_because", "")))
        self.apply_btn.config(state="normal" if best else "disabled",
                              text=("Apply N=%d" % best) if best else "Apply")

    def _apply_best(self):
        res = self._last_probe
        if not res or not res.get("best"):
            return
        idx = next((i for i, p in enumerate(self.items) if p["id"] == self._probe_pid), None)
        if idx is None:
            return
        self.items[idx]["concurrency"] = int(res["best"])
        self.items[idx]["concurrency_tested"] = time.strftime("%Y-%m-%d %H:%M:%S")
        if idx == self.cur:
            self.v["concurrency"].set(str(res["best"]))
        self._commit_form()
        if self._save():
            self.app.set_status("concurrency %d saved to '%s'" % (res["best"], self._probe_pid))
