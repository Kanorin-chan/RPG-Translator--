# -*- coding: utf-8 -*-
"""rpgt/web/winsize.py: the window keeps the UI's 1280:720 shape. Snap maths, the settle loop on a
fake window and a fake clock, and ui.json persistence. No window, no webview.
Run: PYTHONUTF8=1 python -m unittest tests.test_winsize"""
import json
import os
import shutil
import tempfile
import time
import unittest
from unittest import mock

from rpgt import ui_state
from rpgt.web import winsize
from rpgt.web.winsize import MIN_SIZE, SIZE, SLACK, fit_on_screen, keep_side, snap_size

WORK = (0, 0, 1920, 1040)      # a 1080p screen's working area, taskbar at the bottom
FRAME = (16, 39)               # a Windows 11 window's borders + title bar at 100 %


def near(a, b):
    return all(abs(p - q) <= SLACK for p, q in zip(a, b))


class TestSnapSize(unittest.TestCase):
    def test_design_and_minimum_have_one_ratio(self):
        self.assertEqual(SIZE, (1280, 720))
        self.assertEqual(MIN_SIZE, (960, 540))
        self.assertEqual(MIN_SIZE[0] * SIZE[1], MIN_SIZE[1] * SIZE[0])

    def test_keeps_the_width(self):
        self.assertEqual(snap_size(1280, 900, 1920, 1040), (1280, 720))
        self.assertEqual(snap_size(1600, 700, 1920, 1040), (1600, 900))
        self.assertEqual(snap_size(1280, 720, 1920, 1040), (1280, 720))   # already right

    def test_the_frame_is_not_part_of_the_ratio(self):
        # the page gets the window minus its borders and title bar: that area is 1280:720
        self.assertEqual(snap_size(1296, 700, 1920, 1040, frame=FRAME), (1296, 759))
        w, h = snap_size(1500, 700, 1920, 1040, frame=FRAME)
        self.assertEqual(w, 1500)
        self.assertAlmostEqual((w - 16) / (h - 39), 16 / 9, delta=0.003)

    def test_too_tall_for_the_screen_takes_the_width_from_the_max_height(self):
        self.assertEqual(snap_size(1900, 900, 1920, 1040), (1849, 1040))
        self.assertEqual(snap_size(1900, 900, 1920, 1040, frame=FRAME), (1796, 1040))

    def test_never_wider_than_the_screen(self):
        self.assertEqual(snap_size(2500, 900, 1920, 1200), (1920, 1080))
        self.assertEqual(snap_size(2500, 900, 1920, 1300), (1920, 1080))

    def test_never_below_the_minimum(self):
        self.assertEqual(snap_size(640, 400, 1920, 1040), MIN_SIZE)
        self.assertEqual(snap_size(960, 400, 1920, 1040), MIN_SIZE)

    def test_the_minimum_wins_on_a_screen_smaller_than_it(self):
        # the OS refuses a size below min_size: asking for one would snap forever
        self.assertEqual(snap_size(960, 540, 800, 450), (960, 540))

    def test_keep_the_height(self):
        self.assertEqual(snap_size(1500, 700, 1920, 1040, keep="height"), (1244, 700))
        self.assertEqual(snap_size(1296, 739, 1920, 1040, frame=FRAME, keep="height"),
                         (1260, 739))

    def test_a_snapped_size_stays(self):
        for frame in ((0, 0), FRAME, (20, 48)):
            for w in range(700, 2300, 41):
                for h in range(400, 1400, 59):
                    for keep in ("width", "height"):
                        once = snap_size(w, h, 1920, 1040, frame=frame, keep=keep)
                        again = snap_size(*once, 1920, 1040, frame=frame, keep=keep)
                        self.assertTrue(near(again, once), (w, h, frame, keep, once, again))


class TestKeepSide(unittest.TestCase):
    def test_only_the_height_moved_keeps_the_height(self):
        self.assertEqual(keep_side((1296, 759), (1296, 739)), "height")
        self.assertEqual(keep_side((1296, 759), (1297, 950)), "height")   # DPI rounding

    def test_anything_else_keeps_the_width(self):
        self.assertEqual(keep_side((1296, 759), (1400, 839)), "width")
        self.assertEqual(keep_side((1296, 759), (1400, 950)), "width")    # a corner
        self.assertEqual(keep_side(None, (1400, 950)), "width")           # nothing to compare


class TestFitOnScreen(unittest.TestCase):
    def test_stays_where_it_is_when_it_fits(self):
        self.assertEqual(fit_on_screen((100, 100, 1280, 800), (1280, 860), WORK), (100, 100))
        self.assertEqual(fit_on_screen((100, 100, 1280, 800), (1200, 750), WORK), (100, 100))

    def test_a_snap_that_grew_past_the_bottom_moves_up(self):
        self.assertEqual(fit_on_screen((100, 200, 1280, 800), (1280, 900), WORK), (100, 140))

    def test_moves_back_at_most_by_what_the_snap_added(self):
        # already 50 px past the bottom before the snap: only the snap's own 50 px come back
        self.assertEqual(fit_on_screen((100, 290, 1280, 800), (1280, 850), WORK), (100, 240))

    def test_a_snap_that_grew_past_the_right_moves_left(self):
        self.assertEqual(fit_on_screen((800, 100, 1000, 800), (1200, 800), WORK), (720, 100))

    def test_the_title_bar_stays_reachable(self):
        self.assertEqual(fit_on_screen((100, -120, 1280, 1200), (1280, 1040), WORK), (100, 0))
        self.assertEqual(fit_on_screen((100, 10, 1280, 800), (1280, 1100), WORK), (100, 0))

    def test_never_moves_right_or_down(self):
        self.assertEqual(fit_on_screen((-300, 100, 1280, 800), (1400, 800), WORK), (-300, 100))


class FakeWin:
    """The native window and pywebview's resize/move in one; logical px like pywebview.
    Every size change is told to the snapper as pywebview's resized event does."""

    def __init__(self, x=100, y=50, w=1296, h=759, frame=FRAME, work=WORK):
        self.r = [x, y, w, h]
        self.frame, self.work_area = frame, work
        self.state_, self.sizing_ = "normal", False
        self.calls, self.snapper = [], None
        self.adjust = None      # the OS changes what resize asked for: f(w, h) -> (w, h)

    def rect(self):
        return tuple(self.r)

    def client(self):
        return self.r[2] - self.frame[0], self.r[3] - self.frame[1]

    def work(self):
        return self.work_area

    def state(self):
        return self.state_

    def sizing(self):
        return self.sizing_

    def _sized(self, w, h):
        self.r[2:] = [w, h]
        if self.snapper is not None:
            self.snapper.on_resized(w, h)

    def resize(self, w, h):
        self.calls.append(("resize", w, h))
        self._sized(*(self.adjust(w, h) if self.adjust else (w, h)))

    def move(self, x, y):
        self.calls.append(("move", x, y))
        self.r[:2] = [x, y]

    def drag(self, w, h, x=None, y=None):
        """The user resizes it."""
        if x is not None:
            self.r[:2] = [x, y]
        self._sized(w, h)


class SnapCase(unittest.TestCase):
    def setUp(self):
        self.now = 0.0
        self.saved = []
        self.win = FakeWin()
        self.snap = self.snapper(self.win)

    def snapper(self, win):
        s = winsize.Snapper(win, win.resize, win.move, save=lambda w, h: self.saved.append((w, h)),
                            clock=lambda: self.now)
        win.snapper = s
        return s

    def later(self, s=winsize.SETTLE_S):
        self.now += s
        return self.snap.step()

    def resizes(self):
        return [c[1:] for c in self.win.calls if c[0] == "resize"]


class TestFillContent(unittest.TestCase):
    def test_height_bound_screen(self):
        self.assertEqual(winsize.fill_content((0, 0, 1280, 680), (16, 39)), (1018, 573))

    def test_width_bound_screen(self):
        cw, ch = winsize.fill_content((0, 0, 1100, 1000), (16, 39))
        self.assertEqual(cw, 974)       # 1100 * .9 - 16
        self.assertEqual(ch, 547)

    def test_never_below_the_minimum(self):
        self.assertEqual(winsize.fill_content((0, 0, 800, 450), (16, 39)), (944, 531))


class TestStartWindow(unittest.TestCase):
    W720 = (0, 0, 1280, 680)        # Kano's screen: 1280x720 logical, taskbar 40

    def test_first_start_fits_90_percent_and_is_centred(self):
        x, y, w, h = winsize.start_window(None, self.W720)
        self.assertEqual((w, h), (1034, 612))
        self.assertLessEqual(w, 1280 * 0.9)
        self.assertLessEqual(h, 680 * 0.9)
        self.assertEqual((x, y), ((1280 - w) // 2, (680 - h) // 2))
        self.assertAlmostEqual((w - 16) / (h - 39), 16 / 9, delta=0.01)

    def test_a_saved_size_is_snapped_and_clamped(self):
        self.assertEqual(winsize.start_window((1296, 839), (0, 0, 1920, 1040))[2:], (1296, 759))  # 16:10 -> 16:9
        x, y, w, h = winsize.start_window((1800, 1000), self.W720)         # larger than the screen
        self.assertLessEqual(w, 1280)
        self.assertLessEqual(h, 680)

    def test_centred_in_a_work_area_that_does_not_start_at_zero(self):
        x, y, w, h = winsize.start_window(None, (1920, 30, 1920, 1010))
        self.assertEqual((x, y), (1920 + (1920 - w) // 2, 30 + (1010 - h) // 2))

    def test_no_work_area_falls_back_to_the_plain_size(self):
        self.assertEqual(winsize.start_window(None, None), (None, None) + SIZE)

    def test_work_area_is_dpi_corrected_and_injectable(self):
        self.assertEqual(winsize.primary_work_area(lambda: (0, 0, 1920, 1020, 144)), (0, 0, 1280, 680))
        self.assertEqual(winsize.primary_work_area(lambda: (0, 0, 1920, 1040, 96)), (0, 0, 1920, 1040))

    def test_a_failing_query_gives_none(self):
        def boom():
            raise OSError
        self.assertIsNone(winsize.primary_work_area(boom))


class TestSnapper(SnapCase):
    def test_snaps_once_the_resize_settles(self):
        self.win.drag(1400, 760)
        self.assertTrue(self.snap.pending())
        self.later(0.1)                                   # still inside the settle time
        self.assertEqual(self.resizes(), [])
        self.win.drag(1400, 700)                          # another event: the timer restarts
        self.later(0.25)
        self.assertEqual(self.resizes(), [])
        self.later(0.06)
        self.assertEqual(self.resizes(), [(1400, 818)])   # (1400-16) * 0.5625 + 39
        self.assertEqual(self.win.rect()[2:], (1400, 818))

    def test_ignores_its_own_resize(self):
        self.win.drag(1400, 760)
        self.later()
        self.assertEqual(len(self.resizes()), 1)
        self.assertFalse(self.snap.pending())             # the snap's own event armed nothing
        self.later(5)
        self.assertEqual(len(self.resizes()), 1)

    def test_dpi_rounding_of_its_own_resize_is_still_its_own(self):
        self.win.adjust = lambda w, h: (w - 1, h - 1)     # logical -> physical -> logical
        self.win.drag(1400, 760)
        self.later()
        self.assertFalse(self.snap.pending())
        self.later(5)
        self.assertEqual(len(self.resizes()), 1)

    def test_an_os_that_will_not_take_the_size_is_not_asked_again(self):
        self.win.adjust = lambda w, h: (w, h - 30)
        self.win.drag(1400, 760)
        for _ in range(5):
            self.later()
        self.assertEqual(len(self.resizes()), 1)

    def test_a_user_resize_after_a_snap_snaps_again(self):
        self.win.drag(1400, 760)
        self.later()
        self.win.drag(1600, 900)
        self.assertTrue(self.snap.pending())
        self.later()
        self.assertEqual(self.resizes(), [(1400, 818), (1600, 930)])

    def test_waits_while_the_edge_is_still_held(self):
        self.win.drag(1400, 760)
        self.win.sizing_ = True                           # mouse still down, not moving
        self.later()
        self.later()
        self.assertEqual(self.resizes(), [])
        self.assertTrue(self.snap.pending())
        self.win.sizing_ = False                          # let go: no new event needed
        self.later()
        self.assertEqual(self.resizes(), [(1400, 818)])

    def test_never_while_maximised_minimised_or_arranged(self):
        for state in ("maximized", "minimized", "arranged"):
            self.win.state_ = state
            self.win.drag(1920, 1040)
            self.later()
        self.assertEqual(self.win.calls, [])
        self.assertEqual(self.saved, [])

    def test_a_drag_of_only_the_bottom_edge_keeps_the_height(self):
        self.snap.kick()
        self.later(0)                                     # the size it starts at
        self.win.drag(1296, 739)
        self.later()
        self.assertEqual(self.resizes(), [(1260, 739)])

    def test_saves_the_settled_size_once(self):
        self.win.drag(1400, 760)
        self.later()
        self.later(5)
        self.snap.kick()
        self.later(0)
        self.assertEqual(self.saved, [(1400, 818)])

    def test_a_save_that_fails_does_not_stop_it(self):
        def boom(w, h):
            raise OSError("disk full")
        win = FakeWin()
        self.snap = s = winsize.Snapper(win, win.resize, win.move, save=boom, clock=lambda: self.now)
        win.snapper, self.win = s, win
        win.drag(1400, 760)
        self.later()
        win.drag(1600, 900)
        self.later()
        self.assertEqual(self.resizes(), [(1400, 818), (1600, 930)])

    def test_first_start_shows_the_ui_at_its_design_size(self):
        self.win.r = [100, 50, 1280, 800]                 # SIZE as the outer size: page too small
        self.snap.kick(content=SIZE)
        self.later(0)
        self.assertEqual(self.resizes(), [(1296, 759)])   # page area 1280 x 720
        self.assertEqual(self.saved, [(1296, 759)])

    def test_first_start_is_windowed_within_90_percent_of_the_work_area(self):
        # 1280x720 screen, 40 px taskbar: the window fits 90 % of 1280 x 680 and is 16:9
        win = FakeWin(w=1296, h=759, work=(0, 0, 1280, 680))
        self.snap = s = winsize.Snapper(win, win.resize, win.move, save=self.saved.append,
                                        clock=lambda: self.now)
        win.snapper = s
        s.kick(fill=0.9)
        self.now += 1
        s.step()
        w, h = win.rect()[2:]
        self.assertLessEqual(w, 1280 * 0.9)
        self.assertLessEqual(h, 680 * 0.9)
        self.assertAlmostEqual((w - 16) / (h - 39), 16 / 9, delta=0.01)
        self.assertEqual(w, 1034)       # height-bound: (680*.9-39) * 16/9 + 16

    def test_an_old_16_10_size_is_snapped_to_16_9(self):
        self.win.r = [100, 50, 1296, 839]
        self.snap.kick()
        self.later(0)
        self.assertEqual(self.resizes(), [(1296, 759)])

    def test_a_restored_size_is_snapped(self):
        self.win.r = [100, 50, 1504, 700]
        self.snap.kick()
        self.later(0)
        self.assertEqual(self.resizes(), [(1504, 876)])   # (1504-16) * 0.5625 + 39

    def test_a_snap_past_the_bottom_moves_the_window_up(self):
        self.win.r = [100, 130, 1296, 759]
        self.snap.kick()
        self.later(0)
        self.win.drag(1600, 759)                          # wider: the height grows to 930
        self.later()
        self.assertEqual(self.win.calls, [("resize", 1600, 930), ("move", 100, 110)])

    def test_stopped_does_nothing(self):
        self.snap.stop()
        self.win.drag(1400, 760)
        self.assertFalse(self.snap.pending())
        self.snap.kick()
        self.assertIsNone(self.later())
        self.assertEqual(self.win.calls, [])

    def test_the_thread_settles_and_stops(self):
        win = FakeWin()
        s = winsize.Snapper(win, win.resize, win.move, settle_s=0.01)
        win.snapper = s
        s.start()
        try:
            win.drag(1400, 760)
            end = time.time() + 3
            while not win.calls and time.time() < end:
                time.sleep(0.01)
        finally:
            s.stop()
        self.assertEqual(win.calls, [("resize", 1400, 818)])
        self.assertFalse(s.alive())


class TestWin32Window(unittest.TestCase):
    def test_no_native_handle_means_no_snapping(self):
        self.assertIsNone(winsize.Win32Window.of(object()))
        self.assertIsNone(winsize.Win32Window.of(mock.Mock(native=None)))


class TestPersist(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self._env = mock.patch.dict(os.environ, {"APPDATA": self.tmp})
        self._env.start()

    def tearDown(self):
        self._env.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_web_window_size_reads_only_two_whole_numbers(self):
        f = ui_state.web_window_size
        self.assertEqual(f({"web_window": {"width": 1296, "height": 759}}), (1296, 759))
        for bad in (None, "1296x759", [1296, 759], {"width": 1296}, {"width": "1296", "height": 759},
                    {"width": True, "height": 759}, {"width": 0, "height": 759},
                    {"width": 1296.5, "height": 759}, {"width": 10 ** 6, "height": 759}):
            self.assertIsNone(f({"web_window": bad}), bad)
        self.assertIsNone(f({}))
        self.assertIsNone(f({"geometry": "900x600+30+30"}))              # the Tk UI's key

    def test_start_size(self):
        self.assertEqual(winsize.start_size(None), SIZE)
        self.assertEqual(winsize.start_size((1500, 876)), (1500, 876))
        self.assertEqual(winsize.start_size((900, 500)), MIN_SIZE)
        self.assertEqual(winsize.start_size((900, 900)), (960, 900))

    def test_api_saves_the_size_and_keeps_the_rest(self):
        from rpgt.web.api import Api
        from rpgt.web.events import EventBus
        from test_web_api_library import FakeDialogs
        path = ui_state.ui_json_path()
        os.makedirs(os.path.dirname(path))
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"geometry": "900x600+30+30", "settings": {"theme": "light"},
                       "mtool_last": {"path": "x"}}, f)
        api = Api(EventBus(), FakeDialogs())
        api._save_window_size(1296, 759)
        state = ui_state.load_ui_state()
        self.assertEqual(state["web_window"], {"width": 1296, "height": 759})
        self.assertEqual(state["geometry"], "900x600+30+30")
        self.assertEqual(state["settings"], {"theme": "light"})
        self.assertEqual(state["mtool_last"], {"path": "x"})
        self.assertEqual(ui_state.web_window_size(state), (1296, 759))


if __name__ == "__main__":
    unittest.main()
