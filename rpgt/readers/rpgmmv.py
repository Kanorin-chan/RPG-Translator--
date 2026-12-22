#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""RPG Maker MV / MZ reader: data/*.json event commands + database + plugins.js."""

import json
import os
import re

from rpgt.core import KANA_RE
from rpgt.project import Line
from rpgt.readers.base import PatchError, Reader as _Base

_CJK = re.compile(r"[぀-ヿ㐀-鿿ｦ-ﾟ]")
_ASSET = re.compile(r"\.(png|jpe?g|webp|ogg|m4a|wav|mp3|json|js|webm|mp4)$", re.I)
_MAP = re.compile(r"^Map\d+\.json$")
_NAME_TAG = re.compile(r"\\N<([^>\n]*)>")  # name-window tag at the start of a message

# file -> [(field, kind)]
_DB = {
    "Actors.json": [("name", "name"), ("nickname", "name"), ("profile", "desc")],
    "Classes.json": [("name", "name")],
    "Skills.json": [("name", "name"), ("description", "desc"),
                    ("message1", "term"), ("message2", "term")],
    "Items.json": [("name", "name"), ("description", "desc")],
    "Weapons.json": [("name", "name"), ("description", "desc")],
    "Armors.json": [("name", "name"), ("description", "desc")],
    "Enemies.json": [("name", "name")],
    "States.json": [("name", "name")] + [("message%d" % n, "term") for n in (1, 2, 3, 4)],
}
_SYS_LISTS = ("armorTypes", "equipTypes", "skillTypes", "weaponTypes", "elementTypes")


# ---------- file io with byte-faithful re-encoding ----------

def _encode(data, st):
    asc = st["ascii"]
    if st["kind"] == "lines" and isinstance(data, list):
        s = "[\n" + ",\n".join(json.dumps(e, ensure_ascii=asc, separators=(",", ":"))
                               for e in data) + "\n]"
    elif st["kind"] in ("indent2", "indent4", "tab"):
        ind = {"indent2": 2, "indent4": 4, "tab": "\t"}[st["kind"]]
        s = json.dumps(data, ensure_ascii=asc, indent=ind)
    else:
        s = json.dumps(data, ensure_ascii=asc, separators=(",", ":"))
    if st["nl"] != "\n":
        s = s.replace("\n", st["nl"])  # raw newlines are structure only; string ones are escaped
    return s


def _rb(path):
    with open(path, "rb") as f:
        return f.read()


def _load(path):
    raw = _rb(path).decode("utf-8")
    bom = raw.startswith("﻿")
    if bom:
        raw = raw[1:]
    body = raw.rstrip(" \t\r\n")
    data = json.loads(body)
    nl = "\r\n" if "\r\n" in raw else "\n"
    st = {"bom": bom, "nl": nl, "trail": raw[len(body):], "ascii": False, "kind": "compact"}
    # pick the first style that reproduces the file exactly; else compact
    for asc in (False, True):
        for kind in ("compact", "lines", "indent2", "indent4", "tab"):
            cand = dict(st, ascii=asc, kind=kind)
            if _encode(data, cand) == body:
                return data, cand
    return data, st


def _save(path, data, st):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    s = ("﻿" if st["bom"] else "") + _encode(data, st) + st["trail"]
    with open(path, "wb") as f:
        f.write(s.encode("utf-8"))


# ---------- plugins.js span scanner (edits strings in place, rest untouched) ----------

def _ws(t, i):
    while t[i] in " \t\r\n":
        i += 1
    return i


def _walk(t, i, path, out):
    i = _ws(t, i)
    c = t[i]
    if c == '"':
        j = i + 1
        while t[j] != '"':
            j += 2 if t[j] == "\\" else 1
        out.append((path, i, j + 1))
        return j + 1
    if c in "[{":
        close = "]" if c == "[" else "}"
        i = _ws(t, i + 1)
        if t[i] == close:
            return i + 1
        n = 0
        while True:
            if c == "[":
                key = n
            else:
                j = i + 1
                while t[j] != '"':
                    j += 2 if t[j] == "\\" else 1
                key = json.loads(t[i:j + 1])
                i = _ws(t, j + 1)
                if t[i] != ":":
                    raise ValueError("expected ':' at %d" % i)
                i += 1
            i = _walk(t, i, path + [key], out)
            i = _ws(t, i)
            if t[i] == ",":
                i = _ws(t, i + 1)
                n += 1
                continue
            if t[i] == close:
                return i + 1
            raise ValueError("bad array/object at %d" % i)
    while t[i] not in ",]} \t\r\n":
        i += 1
    return i


def _scan_plugins(text):
    m = re.search(r"var\s+\$plugins\s*=\s*", text)
    if not m:
        raise ValueError("no $plugins")
    start = text.index("[", m.end())
    out = []
    _walk(text, start, [], out)
    return out


# ---------- which plugin arguments are text ----------

_TAG = re.compile(r"^[ \t*]*@(param|command|arg|help|type)\b[ \t]*(.*?)[ \t]*$", re.M)
_BLOCK = re.compile(r"/\*(?:~struct~(\w+))?:(.*?)\*/", re.S)
_STRUCT = re.compile(r"struct<(\w+)>", re.I)
_NOT_TEXT = ("select", "combo", "file", "dir")  # @type values the plugin compares or loads, never draws
# Struct fields read as display text. @type cannot tell a title from an id (both are "string"), so
# this is a convention, kept narrow: a field missing here stays untranslated and coverage() lists it,
# while a wrong entry would translate an id and break the plugin.
_SHOWN_FIELDS = ("title", "description", "desc", "text", "message", "hint", "help", "caption")


def _header_types(text):
    """{(command or None, arg/param name): declared @type, "" when undeclared} from a plugin header.
    Fields of /*~struct~Name: blocks are keyed ("~Name", field)."""
    out = {}
    for struct, block in _BLOCK.findall(text):
        cmd = cur = None
        for tag, val in _TAG.findall(block.replace("\r", "")):
            if tag == "type":
                if cur and not out[cur]:
                    out[cur] = val
                continue
            cur = None
            if tag == "command":
                cmd = val
            elif tag in ("param", "arg"):
                cur = ("~" + struct if struct else cmd if tag == "arg" else None, val)
                out.setdefault(cur, "")
    return out


def _nested_fields(v, out):
    """Collect {field: {values}} from a plugin parameter holding JSON-in-a-string lists/structs."""
    if isinstance(v, str) and v.lstrip().startswith(("[", "{")):
        try:
            v = json.loads(v)
        except ValueError:
            return
    if isinstance(v, list):
        for x in v:
            _nested_fields(x, out)
    elif isinstance(v, dict):
        for k, x in v.items():
            if isinstance(x, str):
                out.setdefault(k, set()).add(x.strip())
            _nested_fields(x, out)


def _pack(v):
    return json.dumps(v, ensure_ascii=False, separators=(",", ":"))  # same bytes as JSON.stringify


def _nested_edit(v, sub, old, new):
    """Replace `old` with `new` at path `sub` inside JSON-in-a-string data, re-packing each level.
    Raises ValueError/KeyError/IndexError/TypeError when `old` is not there."""
    if not sub:
        if v != old:
            raise ValueError("expected %r, found %r" % (old, v))
        return new
    d = json.loads(v) if isinstance(v, str) else v
    d[sub[0]] = _nested_edit(d[sub[0]], sub[1:], old, new)
    return _pack(d) if isinstance(v, str) else d


class _PluginInfo:
    """Tells display text from identifiers, using what the game's own plugins declare."""

    def __init__(self, root, rel):
        self._js = os.path.join(root, *(os.path.dirname(rel) + "/js").lstrip("/").split("/"))
        self._types, self._names, self._fields = {}, {}, {}
        p = os.path.join(self._js, "plugins.js")
        if not os.path.isfile(p):
            return
        text = _rb(p).decode("utf-8-sig")
        try:
            spans = _scan_plugins(text)
        except (ValueError, IndexError):
            return
        for path, a, b in spans:
            if len(path) == 2 and path[1] == "name":
                self._names[path[0]] = json.loads(text[a:b])
        for path, a, b in spans:
            if len(path) == 3 and path[1] == "parameters":
                _nested_fields(json.loads(text[a:b]),
                               self._fields.setdefault(self._names.get(path[0]), {}))

    def _type(self, plugin, command, arg):
        if plugin not in self._types:
            p = os.path.join(self._js, "plugins", *("%s.js" % plugin).split("/"))
            self._types[plugin] = (_header_types(_rb(p).decode("utf-8-sig", "replace"))
                                   if os.path.isfile(p) else {})
        return self._types[plugin].get((command, arg))

    def plugin_name(self, index):
        return self._names.get(index, "?")

    def is_text(self, plugin, command, arg, value):
        """command=None asks about a plugins.js parameter; plugin may be its index there."""
        plugin = self._names.get(plugin, plugin)
        t = self._type(plugin, command, arg)
        if t is not None and t.lower().startswith(_NOT_TEXT):
            return False
        if command is None:
            return True
        # an undeclared command argument is nearly always a name/tag the plugin looks up, and one
        # equal to the same-named field in the plugin's own config is a lookup key (achievement id)
        return t != "" and value.strip() not in self._fields.get(plugin, {}).get(arg, ())

    def nested_text(self, index, param, value):
        """[(sub path, text)] of display fields inside a plugins.js struct parameter."""
        plugin = self._names.get(index)
        out = []

        def walk(v, sub, declared):
            m = _STRUCT.match(declared or "")
            if not m:
                return
            if isinstance(v, str):
                try:
                    v = json.loads(v)
                except ValueError:
                    return
            if isinstance(v, list):
                for i, x in enumerate(v):
                    walk(x, sub + [i], declared)
            elif isinstance(v, dict):
                for k, x in v.items():
                    t = self._type(plugin, "~" + m.group(1), k) or ""
                    if _STRUCT.match(t):
                        walk(x, sub + [k], t)
                    elif (isinstance(x, str) and k.lower() in _SHOWN_FIELDS and _CJK.search(x)
                          and t.lower() in ("string", "multiline_string")):
                        out.append((sub + [k], x))

        walk(value, [], self._type(plugin, None, param))
        # only text that can be written back without disturbing a byte around it
        return [(s, x) for s, x in out if _nested_edit(value, s, x, x) == value]


# ---------- coverage report ----------

_CODES = {101: "speaker name", 102: "choices", 111: "condition", 122: "set variable", 320: "change name",
          324: "change nickname", 325: "change profile", 355: "script", 655: "script",
          356: "plugin command", 401: "message", 405: "scroll text", 108: "comment", 408: "comment",
          118: "label", 119: "jump to label", 402: "choice branch", 657: "editor note"}
_EDITOR_CODES = {108, 408, 118, 119, 402, 657}  # kept in the file for the editor or flow control, never drawn
_EDITOR_NAMES = ("CommonEvents", "MapInfos", "Tilesets", "Animations", "Troops", "Map")  # "name" = editor label


# ---------- the reader ----------

class Reader(_Base):
    name = "rpgmmv"
    label = "RPG Maker MV / MZ"

    @staticmethod
    def _data_rel(root):
        for rel in ("www/data", "data"):
            d = os.path.join(root, *rel.split("/"))
            if (os.path.isfile(os.path.join(d, "System.json"))
                    and os.path.isfile(os.path.join(d, "MapInfos.json"))):
                return rel
        return None

    @classmethod
    def detect(cls, root):
        return cls._data_rel(root) is not None

    # --- extract ---

    def extract(self, root):
        rel = self._data_rel(root)
        if rel is None:
            raise PatchError("not an RPG Maker MV/MZ folder: %s" % root)
        self._lines = []
        self._info = _PluginInfo(root, rel)
        dd = os.path.join(root, *rel.split("/"))

        def has(n):
            return os.path.isfile(os.path.join(dd, n))

        self._system(root, rel, dd)
        for n in self._map_files(dd):
            self._map(rel, dd, n)
        if has("CommonEvents.json"):
            data, _ = _load(os.path.join(dd, "CommonEvents.json"))
            for i, ce in enumerate(data):
                if ce:
                    self._cmds(rel + "/CommonEvents.json", "CommonEvents:%s" % ce.get("id", i),
                               [i, "list"], ce.get("list") or [])
        if has("Troops.json"):
            data, _ = _load(os.path.join(dd, "Troops.json"))
            for i, tr in enumerate(data):
                for p, page in enumerate((tr or {}).get("pages") or []):
                    self._cmds(rel + "/Troops.json", "Troops:%s" % tr.get("id", i),
                               [i, "pages", p, "list"], page.get("list") or [])
        for fn, fields in _DB.items():
            if has(fn):
                data, _ = _load(os.path.join(dd, fn))
                for i, obj in enumerate(data):
                    for f, kind in fields:
                        v = (obj or {}).get(f)
                        if isinstance(v, str):
                            self._add(rel + "/" + fn, fn[:-5], kind, v, [i, f])
        self._plugins(root, rel)
        for n, l in enumerate(self._lines):
            l.order = n
        out, self._lines = self._lines, []
        return out

    def _map_files(self, dd):
        names = {n for n in os.listdir(dd) if _MAP.match(n)}
        order = []
        try:
            infos, _ = _load(os.path.join(dd, "MapInfos.json"))
            kids = {}
            for m in infos:
                if m:
                    kids.setdefault(m.get("parentId", 0), []).append(m)

            def dfs(pid, seen):
                for m in sorted(kids.get(pid, []), key=lambda m: (m.get("order", 0), m["id"])):
                    if m["id"] in seen:
                        continue
                    seen.add(m["id"])
                    order.append("Map%03d.json" % m["id"])
                    dfs(m["id"], seen)
            dfs(0, set())
        except (ValueError, KeyError, TypeError):
            order = []
        res = [n for n in order if n in names]
        return res + sorted(names - set(res))

    def _add(self, file, scene, kind, source, path, speaker="", **loc):
        if not source.strip():
            return None
        line = Line(id="%s#%s" % (file, "/".join(str(p) for p in path)), file=file,
                    scene=scene, order=0, kind=kind, source=source, speaker=speaker,
                    locator=dict(path=list(path), **loc))
        self._lines.append(line)
        return line

    def _system(self, root, rel, dd):
        f = rel + "/System.json"
        s, _ = _load(os.path.join(dd, "System.json"))
        for k, kind in (("gameTitle", "name"), ("currencyUnit", "term")):
            if isinstance(s.get(k), str):
                self._add(f, "System", kind, s[k], [k])
        for k in _SYS_LISTS:
            for i, v in enumerate(s.get(k) or []):
                if isinstance(v, str):
                    self._add(f, "System", "term", v, [k, i])
        t = s.get("terms") or {}
        for k, v in t.items():
            if isinstance(v, list):
                for i, x in enumerate(v):
                    if isinstance(x, str):
                        self._add(f, "System", "term", x, ["terms", k, i])
            elif isinstance(v, dict):
                for mk, x in v.items():
                    if isinstance(x, str):
                        self._add(f, "System", "term", x, ["terms", k, mk])

    def _map(self, rel, dd, n):
        f = rel + "/" + n
        m, _ = _load(os.path.join(dd, n))
        if isinstance(m.get("displayName"), str):
            self._add(f, n[:-5], "name", m["displayName"], ["displayName"])
        for i, ev in enumerate(m.get("events") or []):
            if not ev:
                continue
            for p, page in enumerate(ev.get("pages") or []):
                self._cmds(f, "%s:ev%s" % (n[:-5], ev.get("id", i)),
                           ["events", i, "pages", p, "list"], page.get("list") or [])

    def _cmds(self, f, scene, lpath, cmds):
        i = 0
        while i < len(cmds):
            c = cmds[i]
            code = c.get("code") if isinstance(c, dict) else None
            params = c.get("parameters") or [] if isinstance(c, dict) else []
            if code in (101, 105):
                cont = 401 if code == 101 else 405
                j, texts = i + 1, []
                while (j < len(cmds) and cmds[j].get("code") == cont
                       and cmds[j].get("parameters")
                       and isinstance(cmds[j]["parameters"][0], str)):
                    texts.append(cmds[j]["parameters"][0])
                    j += 1
                spk = params[4] if code == 101 and len(params) > 4 and isinstance(params[4], str) else ""
                text, tag = "\n".join(texts), ""
                m = _NAME_TAG.match(text) if code == 101 else None
                if m and m.group(1).strip() and text[m.end():].strip():
                    tag, spk, text = m.group(0), m.group(1), text[m.end():]  # tag stays out of the source
                # namebox: MZ keeps the name in its own parameter instead of inside the message
                extra = {"tag": tag} if tag else {"namebox": True} if spk.strip() else {}
                ln = self._add(f, scene, "dialogue", text, lpath + [i], speaker=spk,
                               list=lpath, start=i, head=code, cont=cont, n=len(texts), **extra)
                if ln and code == 105:  # scroll text is on-screen but the spec says skip
                    ln.status, ln.note = "skipped", "scroll text (105/405)"
                i = j
                continue
            if code == 102 and params and isinstance(params[0], list):
                for k, ch in enumerate(params[0]):
                    if isinstance(ch, str):
                        self._add(f, scene, "choice", ch, lpath + [i, "parameters", 0, k])
            elif code == 357 and len(params) > 3 and isinstance(params[3], dict):
                for k, v in params[3].items():
                    if (isinstance(v, str) and _CJK.search(v) and not v.lstrip().startswith(("[", "{"))
                            and self._info.is_text(params[0], params[1], k, v)):
                        self._add(f, scene, "plugin", v, lpath + [i, "parameters", 3, k])
            i += 1

    def _plugins(self, root, rel):
        prel = (os.path.dirname(rel) + "/js/plugins.js").lstrip("/")
        p = os.path.join(root, *prel.split("/"))
        if not os.path.isfile(p):
            return
        text = _rb(p).decode("utf-8-sig")
        try:
            spans = _scan_plugins(text)
        except (ValueError, IndexError):
            return  # unparseable plugins.js: leave it alone
        for path, a, b in spans:
            if len(path) == 3 and path[1] == "parameters":
                v = json.loads(text[a:b])
                for sub, x in self._info.nested_text(path[0], path[2], v):
                    self._add(prel, "plugins", "plugin", x, path + sub, plugins_js=True)
                if (_CJK.search(v) and not _ASSET.search(v)
                        and not v.lstrip().startswith(("[", "{"))
                        and self._info.is_text(path[0], None, path[2], v)):
                    self._add(prel, "plugins", "plugin", v, path, plugins_js=True)

    # --- coverage ---

    def coverage(self, root, lines):
        rel = self._data_rel(root)
        info = _PluginInfo(root, rel)
        seen = {}  # file -> paths some line covers
        for l in lines:
            loc, s = l.locator, seen.setdefault(l.file, set())
            if "start" in loc:
                base = tuple(loc["list"])
                s.update(base + (loc["start"] + 1 + k, "parameters", 0) for k in range(loc["n"]))
                if loc.get("namebox"):
                    s.add(base + (loc["start"], "parameters", 4))
            else:
                s.add(tuple(loc["path"]))
        found = {}

        def hit(file, path, text, where, drawn):
            if KANA_RE.search(text) and path not in seen.get(file, ()):
                found.setdefault((where, drawn), [0, text])[0] += 1

        def walk(v, file, path, where, drawn, nested=False):
            if nested and isinstance(v, str) and v.lstrip().startswith(("[", "{")):
                try:
                    v = json.loads(v)
                except ValueError:
                    pass
            if isinstance(v, str):
                hit(file, path, v, where, drawn)
            elif isinstance(v, list):
                for i, x in enumerate(v):
                    walk(x, file, path + (i,), where, drawn, nested)
            elif isinstance(v, dict) and isinstance(v.get("code"), int) and isinstance(v.get("parameters"), list):
                command(v["code"], v["parameters"], file, path + ("parameters",))
            elif isinstance(v, dict):
                for k, x in v.items():
                    top = where.split(" / ")[0]
                    label = ((k == "name" and top in _EDITOR_NAMES)
                             or (where == "System" and k in ("variables", "switches")))
                    walk(x, file, path + (k,), "%s / %s" % (top, k) if not nested
                         else "%s.%s" % (where, k), drawn and not label, nested)

        def command(code, params, file, path):
            if code == 357 and len(params) > 3 and isinstance(params[3], dict):
                hit(file, path + (2,), str(params[2]), "event command 357 (editor note)", False)
                for k, x in params[3].items():
                    ok = not isinstance(x, str) or info.is_text(params[0], params[1], k, x)
                    walk(x, file, path + (3, k), "%s %s / %s%s" % (
                        params[0], params[1], k, "" if ok else " (identifier)"), ok, True)
                return
            name = _CODES.get(code)
            for i, x in enumerate(params):
                walk(x, file, path + (i,), "event command %d%s" % (code, " (%s)" % name if name else ""),
                     code not in _EDITOR_CODES)

        dd = os.path.join(root, *rel.split("/"))
        for fn in sorted(os.listdir(dd)):
            if fn.endswith(".json"):
                try:
                    data, _ = _load(os.path.join(dd, fn))
                except ValueError:
                    continue
                walk(data, rel + "/" + fn, (), "Map" if _MAP.match(fn) else fn[:-5], True)
        prel = (os.path.dirname(rel) + "/js/plugins.js").lstrip("/")
        p = os.path.join(root, *prel.split("/"))
        if os.path.isfile(p):
            text = _rb(p).decode("utf-8-sig")
            try:
                spans = _scan_plugins(text)
            except (ValueError, IndexError):
                spans = []
            for path, a, b in spans:
                if len(path) == 3 and path[1] == "parameters":
                    v = json.loads(text[a:b])
                    ok = info.is_text(path[0], None, path[2], v)
                    walk(v, prel, tuple(path), "plugins.js / %s / %s%s" % (
                        info.plugin_name(path[0]), path[2], "" if ok else " (identifier)"), ok, True)
        return sorted(((w, n, ex, d) for (w, d), (n, ex) in found.items()), key=lambda r: -r[1])

    # --- apply ---

    @staticmethod
    def _new_speaker(l):
        """The translated name this line's command should get, or None when it stays."""
        st = l.locator.get("speaker_tr")
        ok = st and st != l.speaker and "\n" not in st and not (l.locator.get("tag") and ">" in st)
        return st if ok and (l.locator.get("tag") or l.locator.get("namebox")) else None

    def apply(self, root, out_root, lines):
        self._info = _PluginInfo(root, self._data_rel(root) or "data")
        by_file = {}
        for l in lines:
            if l.locator.get("path") is not None and (
                    (l.translation and l.translation != l.source) or self._new_speaker(l)):
                by_file.setdefault(l.file, []).append(l)
        written = []
        for file, ls in sorted(by_file.items()):
            src = os.path.join(root, *file.split("/"))
            if not os.path.isfile(src):
                raise PatchError("missing file: %s" % file)
            if all(l.locator.get("plugins_js") for l in ls):
                self._apply_plugins(src, os.path.join(out_root, *file.split("/")), ls)
            else:
                data, st = _load(src)
                self._apply_json(data, ls)
                _save(os.path.join(out_root, *file.split("/")), data, st)
            written.append(file)
        return written

    @staticmethod
    def _get(data, path):
        for k in path:
            data = data[k]
        return data

    def _apply_json(self, data, ls):
        msgs = [l for l in ls if "start" in l.locator]
        try:
            for l in ls:
                if "start" in l.locator:
                    continue
                path = l.locator["path"]
                parent = self._get(data, path[:-1])
                if parent[path[-1]] != l.source:
                    raise PatchError("stale locator for %s" % l.id)
                if l.kind == "plugin":  # projects saved before is_text() may hold translated ids
                    args = self._get(data, path[:-2])
                    if not self._info.is_text(args[0], args[1], path[-1], l.source):
                        continue
                parent[path[-1]] = l.translation
            # highest start first so earlier indices stay valid after re-splits
            msgs.sort(key=lambda l: l.locator["start"], reverse=True)
            msgs.sort(key=lambda l: str(l.locator["list"]))
            for l in msgs:
                self._apply_msg(data, l)
        except (KeyError, IndexError, TypeError) as e:
            raise PatchError("stale locator (%s: %r)" % (l.id, e))

    def _apply_msg(self, data, l):
        loc = l.locator
        cmds = self._get(data, loc["list"])
        s, n = loc["start"], loc["n"]
        if cmds[s]["code"] != loc["head"] or any(
                cmds[s + 1 + k]["code"] != loc["cont"] for k in range(n)):
            raise PatchError("stale locator for %s" % l.id)
        if s + 1 + n < len(cmds) and cmds[s + 1 + n]["code"] == loc["cont"]:
            raise PatchError("stale locator for %s (group grew)" % l.id)
        tag = loc.get("tag", "")
        if "\n".join(cmds[s + 1 + k]["parameters"][0] for k in range(n)) != tag + l.source:
            raise PatchError("stale locator for %s" % l.id)
        st = self._new_speaker(l)
        if loc.get("namebox"):
            if cmds[s]["parameters"][4] != l.speaker:
                raise PatchError("stale locator for %s (speaker changed)" % l.id)
            if st:
                cmds[s]["parameters"][4] = st
        elif st:
            tag = "\\N<%s>" % st
        new = (tag + (l.translation or l.source)).split("\n")
        old = cmds[s + 1:s + 1 + n]
        indent = cmds[s].get("indent", 0)
        out = []
        for k, t in enumerate(new):
            if k < len(old):
                c = old[k]
            else:  # extra line: clone the last 4xx command's shape
                tmpl = old[-1] if old else {"code": loc["cont"], "indent": indent, "parameters": [""]}
                c = json.loads(json.dumps(tmpl))
            c["parameters"][0] = t
            out.append(c)
        cmds[s + 1:s + 1 + n] = out

    def _apply_plugins(self, src, dst, ls):
        text = _rb(src).decode("utf-8")
        bom = "﻿" if text.startswith("﻿") else ""
        text = text[len(bom):]
        try:
            spans = {tuple(p): (a, b) for p, a, b in _scan_plugins(text)}
        except (ValueError, IndexError) as e:
            raise PatchError("plugins.js unparseable: %s" % e)
        new = {}  # parameter path -> value; one parameter can hold many nested lines
        for l in ls:
            path = l.locator["path"]
            key, sub = tuple(path[:3]), path[3:]
            try:
                a, b = spans[key]
                val = _nested_edit(new[key] if key in new else json.loads(text[a:b]),
                                   sub, l.source, l.translation)
            except (KeyError, IndexError, TypeError, ValueError):
                raise PatchError("stale locator for %s" % l.id)
            if sub or self._info.is_text(path[0], None, path[2], l.source):
                new[key] = val
        for (a, b), val in sorted(((spans[k], v) for k, v in new.items()), reverse=True):
            text = text[:a] + json.dumps(val, ensure_ascii=False) + text[b:]
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        with open(dst, "wb") as f:
            f.write((bom + text).encode("utf-8"))


READER = Reader
