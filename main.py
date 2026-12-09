"""Entrypoint for the pump.fun 6H paper sprint bot (Python 3.13, stdlib only).

Thin wrapper: the strategy lives in strategy.py, the wire protocol in
vendor/makefun_bot.py. The grader runs `python3 -P -s main.py` with
PYTHONHASHSEED=0; stdout carries replies only, diagnostics go to stderr.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bot  # noqa: E402
from strategy import on_batch  # noqa: E402

if __name__ == "__main__":
    makefun_bot.run(on_batch)
