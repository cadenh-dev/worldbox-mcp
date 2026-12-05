"""Shared setup for the scenario tests."""

from __future__ import annotations

import sys
from pathlib import Path

# `rules_support.py` lives one folder up, in `tests/rules`.
_RULES_DIR = Path(__file__).resolve().parent.parent
if str(_RULES_DIR) not in sys.path:
    sys.path.insert(0, str(_RULES_DIR))
