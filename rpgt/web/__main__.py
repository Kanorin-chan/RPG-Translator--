# -*- coding: utf-8 -*-
"""Web UI entry: python -m rpgt.web (= python -m rpgt). RPGT_WEB_SMOKE=1 closes the window after
2 s and prints what the page shows (testing); RPGT_WEB_DEBUG=1 opens the dev tools."""
from rpgt.web.app import run

if __name__ == "__main__":
    run()
