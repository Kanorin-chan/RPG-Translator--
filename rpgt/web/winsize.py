# -*- coding: utf-8 -*-
"""The window keeps the UI's shape. The page draws at SIZE and scales to fit (ui/js/stage.js);
this snaps the window to SIZE's ratio once a resize settles and remembers the size (ui.json).
Snapper runs on injected callables, so tests need no window; Win32Window is the real one."""
import ctypes
import logging
import sys
import threading
import time

SIZE = (1280, 720)          # the page's design size: app.css --stage-w / --stage-h
MIN_SIZE = (960, 540)       # same ratio as SIZE (16:9)
FIRST_SHARE = 0.9           # first start: the window fits this share of the work area
SETTLE_S = 0.3              # a resize is over this long after its last event
SLACK = 2                   # px: logical <-> physical rounding is not a resize

log = logging.getLogger(__name__)


def near(a, b, slack=SLACK):
    return all(abs(p - q) <= slack for p, q in zip(a, b))


def snap_size(w, h, work_w, work_h, frame=(0, 0), keep="width", ratio=SIZE, min_size=MIN_SIZE):
    """The window size whose page area (window minus `frame`) has `ratio`, from the user's w x h.
    keep="width" keeps w, "height" keeps h. Fits the work area; min_size wins on a smaller screen."""
    fw, fh = frame
    rw, rh = ratio
    lo = max(min_size[0] - fw, (min_size[1] - fh) * rw / rh)      # page width bounds
    hi = min(work_w - fw, (work_h - fh) * rw / rh)
    cw = (h - fh) * rw / rh if keep == "height" else w - fw
    cw = max(lo, min(cw, hi))
    return int(round(cw + fw)), int(round(cw * rh / rw + fh))


def keep_side(before, after):
    """"height" when a drag moved only the top or bottom edge, else "width"."""
    if before is None:
        return "width"
    same_w = abs(after[0] - before[0]) <= SLACK
    return "height" if same_w and abs(after[1] - before[1]) > SLACK else "width"


def fit_on_screen(rect, size, work):
    """(x, y) after a snap resized `rect` to `size`: back by at most what the snap pushed past the
    work area's right or bottom edge, and the title bar never above the work area."""
    x, y, w, h = rect
    wx, wy, ww, wh = work

    def back(p, old, new, lo, span):
        over = p + new - (lo + span)
        if new > old and over > 0:
            p = max(p - min(over, new - old), min(p, lo))
        return p

    return back(x, w, size[0], wx, ww), max(back(y, h, size[1], wy, wh), wy)


def fill_content(work, frame, share=FIRST_SHARE, ratio=SIZE):
    """The largest page area (w, h) of `ratio` whose window (page + frame) fits `share` of `work` (x, y, w, h)."""
    rw, rh = ratio
    cw = min(work[2] * share - frame[0], (work[3] * share - frame[1]) * rw / rh)
    cw = max(cw, MIN_SIZE[0] - frame[0], (MIN_SIZE[1] - frame[1]) * rw / rh)
    return int(cw), int(cw * rh / rw)


def start_size(saved):
    """The size to open the window at: the saved one (else SIZE), never below MIN_SIZE. The first
    settle snaps it to 16:9 and the work area; a first start is sized by kick(fill=...)."""
    w, h = saved or SIZE
    return max(w, MIN_SIZE[0]), max(h, MIN_SIZE[1])


FRAME_GUESS = (16, 39)      # a Windows 11 window's borders + title bar, logical px: before it exists


def start_window(saved, work, frame=FRAME_GUESS, share=FIRST_SHARE):
    """(x, y, w, h) to create the window at, centred in `work` (x, y, w, h): a first start fills
    `share` of it at SIZE's ratio; a saved size is snapped to that ratio and fitted to it.
    Windowed always. Without a work area: (None, None, w, h) and the first settle fits it."""
    if work is None:
        w, h = start_size(saved)
        return None, None, w, h
    if saved:
        w, h = snap_size(saved[0], saved[1], work[2], work[3], frame=frame)
    else:
        cw, ch = fill_content(work, frame, share)
        w, h = cw + frame[0], ch + frame[1]
    return work[0] + (work[2] - w) // 2, work[1] + (work[3] - h) // 2, w, h


def primary_work_area(query=None):
    """The primary monitor's work area (x, y, w, h) in logical px, or None. `query` returns
    (left, top, right, bottom, dpi) for tests; the default asks Win32 (physical px / system DPI)."""
    try:
        if query is None:
            if sys.platform != "win32":
                return None
            query = _query_work_area
        l, t, r, b, dpi = query()
    except Exception:  # noqa: BLE001 - no work area: the first settle fits the window
        return None
    k = (dpi or 96) / 96
    return int(l / k), int(t / k), int((r - l) / k), int((b - t) / k)


def _query_work_area():
    u = ctypes.WinDLL("user32")
    r = _RECT()
    if not u.SystemParametersInfoW(0x0030, 0, ctypes.byref(r), 0):     # SPI_GETWORKAREA
        raise OSError("SPI_GETWORKAREA")
    getdpi = getattr(u, "GetDpiForSystem", None)
    return r.left, r.top, r.right, r.bottom, (getdpi() if getdpi else 96)


class Snapper:
    """Snaps the window to SIZE's ratio SETTLE_S after its last resize event, then saves its size.
    Not while an edge is held, nor maximised / minimised / arranged; its own resize is ignored.
    native: rect(), client(), work() of its screen, state(), sizing(); all logical px."""

    def __init__(self, native, resize, move, save=None, settle_s=SETTLE_S, clock=time.monotonic):
        self._native, self._resize, self._move, self._save = native, resize, move, save
        self._settle_s, self._clock = settle_s, clock
        self._cv = threading.Condition()
        self._due = None        # clock time to settle at; None: nothing pending
        self._expect = None     # (w, h) the last snap left: resize events of that size are ours
        self._content = None    # kick(content=): the page area wanted at the next settle
        self._fill = None       # kick(fill=): share of the work area the next settle fills
        self._last = None       # the window's rect after the last settle
        self._saved = None
        self._closed = False
        self._thread = None

    # ---------------------------------------------------------------- events (any thread)
    def on_resized(self, width, height):
        """pywebview's resized event."""
        with self._cv:
            if self._closed or (self._expect and near((width, height), self._expect)):
                return
            self._expect = None
            self._arm(self._settle_s)

    def kick(self, content=None, fill=None):
        """Settle now (start-up). content=(w, h): size the window so its page area is that.
        fill=share: the largest SIZE-shaped window within that share of the work area."""
        with self._cv:
            if self._closed:
                return
            self._content, self._fill = content, fill
            self._arm(0)

    def _arm(self, delay):      # caller holds _cv
        self._due = self._clock() + delay
        self._cv.notify()

    def pending(self) -> bool:
        with self._cv:
            return self._due is not None

    # ---------------------------------------------------------------- settle
    def step(self):
        """Settle if due. Returns seconds until the next settle, None when nothing is pending."""
        with self._cv:
            if self._closed or self._due is None:
                return None
            left = self._due - self._clock()
            if left > 0:
                return left
            self._due = None
        try:
            self.settle()
        except Exception:  # noqa: BLE001 - window closing: the next resize tries again
            log.debug("window snap failed", exc_info=True)
        with self._cv:
            return None if self._due is None else max(0.0, self._due - self._clock())

    def settle(self):
        n = self._native
        if n.state() != "normal":
            return
        if n.sizing():                      # the user still holds the edge: look again later
            with self._cv:
                if not self._closed:
                    self._arm(self._settle_s)
            return
        rect = tuple(n.rect())
        with self._cv:
            content, self._content = self._content, None
            fill, self._fill = self._fill, None
        if content is None and fill is None and self._last is not None and near(rect, self._last):
            return                          # unchanged since the last settle: nothing to redo
        x, y, w, h = rect
        cw, ch = n.client()
        frame = (w - cw, h - ch)
        work = tuple(n.work())
        if fill is not None:
            content = fill_content(work, frame, fill)
        if content is not None:
            w, keep = content[0] + frame[0], "width"
        else:
            keep = keep_side(self._last[2:] if self._last else None, (w, h))
        size = snap_size(w, h, work[2], work[3], frame=frame, keep=keep)
        if not near(size, rect[2:]):
            with self._cv:
                if self._closed:
                    return
                self._expect = size
            self._resize(*size)
            pos = fit_on_screen(rect, size, work)
            if pos != (x, y):
                self._move(*pos)
            rect = tuple(n.rect())
            with self._cv:
                self._expect = rect[2:]     # what the OS gave: its events are ours too
        self._last = rect
        self._persist(rect[2:])

    def _persist(self, size):
        if self._save is None or size == self._saved:
            return
        try:
            self._save(*size)
        except Exception as e:  # noqa: BLE001 - a lost size is not worth an error
            log.warning("could not save the window size: %s", e)
            return
        self._saved = size

    # ---------------------------------------------------------------- thread
    def start(self):
        self._thread = threading.Thread(target=self._loop, daemon=True, name="rpgt-window-snap")
        self._thread.start()

    def _loop(self):
        while True:
            with self._cv:
                if self._closed:
                    return
                if self._due is None:
                    self._cv.wait()
                    continue
                left = self._due - self._clock()
                if left > 0:
                    self._cv.wait(left)
                    continue
            self.step()

    def alive(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def stop(self, wait=True, timeout=1.0):
        """No more snaps. wait=False on the GUI thread: a snap in flight needs it to finish."""
        with self._cv:
            self._closed = True
            self._due = None
            self._cv.notify_all()
        t = self._thread
        if wait and t is not None and t is not threading.current_thread():
            t.join(timeout)


# ---------------------------------------------------------------- the real window (Windows)
class Win32Window:
    """The window's geometry and state from Win32, in pywebview's logical px (physical / DPI)."""

    @classmethod
    def of(cls, window):
        """For a pywebview window on Windows (WinForms), else None: then nothing snaps."""
        if sys.platform != "win32":
            return None
        try:
            hwnd = int(window.native.Handle.ToInt64())
        except Exception:  # noqa: BLE001 - another backend, or no window yet
            return None
        return cls(hwnd) if hwnd else None

    def __init__(self, hwnd):
        self._hwnd = hwnd
        self._u = _user32()

    def _scale(self):
        return (self._u.GetDpiForWindow(self._hwnd) or 96) / 96

    def rect(self):
        r, s = _RECT(), self._scale()
        self._u.GetWindowRect(self._hwnd, ctypes.byref(r))
        return int(r.left / s), int(r.top / s), int((r.right - r.left) / s), int((r.bottom - r.top) / s)

    def client(self):
        r, s = _RECT(), self._scale()
        self._u.GetClientRect(self._hwnd, ctypes.byref(r))
        return int(r.right / s), int(r.bottom / s)

    def work(self):
        mi, s = _MONITORINFO(), self._scale()
        mi.cbSize = ctypes.sizeof(mi)
        self._u.GetMonitorInfoW(self._u.MonitorFromWindow(self._hwnd, 2), ctypes.byref(mi))  # nearest
        r = mi.rcWork
        return int(r.left / s), int(r.top / s), int((r.right - r.left) / s), int((r.bottom - r.top) / s)

    def state(self):
        if self._u.IsIconic(self._hwnd):
            return "minimized"
        if self._u.IsZoomed(self._hwnd):        # also pywebview's fullscreen
            return "maximized"
        arranged = getattr(self._u, "IsWindowArranged", None)   # Windows snap layouts (Win 10+)
        if arranged is not None and arranged(self._hwnd):
            return "arranged"
        return "normal"

    def sizing(self):
        """True while the window is in its move/size loop (an edge or the title bar is held)."""
        info = _GUITHREADINFO()
        info.cbSize = ctypes.sizeof(info)
        tid = self._u.GetWindowThreadProcessId(self._hwnd, None)
        if not tid or not self._u.GetGUIThreadInfo(tid, ctypes.byref(info)):
            return False
        return bool(info.flags & 0x2)           # GUI_INMOVESIZE


if sys.platform == "win32":
    from ctypes import wintypes

    class _RECT(ctypes.Structure):
        _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                    ("right", ctypes.c_long), ("bottom", ctypes.c_long)]

    class _MONITORINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", _RECT), ("rcWork", _RECT),
                    ("dwFlags", wintypes.DWORD)]

    class _GUITHREADINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("flags", wintypes.DWORD),
                    ("hwndActive", wintypes.HWND), ("hwndFocus", wintypes.HWND),
                    ("hwndCapture", wintypes.HWND), ("hwndMenuOwner", wintypes.HWND),
                    ("hwndMoveSize", wintypes.HWND), ("hwndCaret", wintypes.HWND),
                    ("rcCaret", _RECT)]

_U32 = None


def _user32():
    """user32 with 64-bit-safe signatures (a HWND does not fit ctypes' default int)."""
    global _U32
    if _U32 is None:
        u = ctypes.WinDLL("user32")
        H, B, P = wintypes.HWND, wintypes.BOOL, ctypes.POINTER
        sigs = {"GetDpiForWindow": ([H], wintypes.UINT),
                "GetWindowRect": ([H, P(_RECT)], B), "GetClientRect": ([H, P(_RECT)], B),
                "MonitorFromWindow": ([H, wintypes.DWORD], wintypes.HMONITOR),
                "GetMonitorInfoW": ([wintypes.HMONITOR, P(_MONITORINFO)], B),
                "IsIconic": ([H], B), "IsZoomed": ([H], B), "IsWindowArranged": ([H], B),
                "GetWindowThreadProcessId": ([H, P(wintypes.DWORD)], wintypes.DWORD),
                "GetGUIThreadInfo": ([wintypes.DWORD, P(_GUITHREADINFO)], B)}
        for name, (args, res) in sigs.items():
            f = getattr(u, name, None)
            if f is not None:
                f.argtypes, f.restype = args, res
        _U32 = u
    return _U32
