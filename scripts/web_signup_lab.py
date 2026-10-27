#!/usr/bin/env python3
"""Atalho — lab web em scripts/web_signup/."""
from __future__ import annotations

import runpy
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent
TARGET = SCRIPTS / "web_signup" / "web_signup_lab.py"

sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(SCRIPTS / "web_signup"))

runpy.run_path(str(TARGET), run_name="__main__")
