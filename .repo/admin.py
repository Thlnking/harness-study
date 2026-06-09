#!/usr/bin/env python3

import runpy
import sys
from pathlib import Path


SCRIPT = Path(__file__).resolve().parents[1] / "tools" / "repo-admin.py"
if not SCRIPT.exists():
    print(f"Missing repo admin script: {SCRIPT}", file=sys.stderr)
    raise SystemExit(1)

runpy.run_path(str(SCRIPT), run_name="__main__")
