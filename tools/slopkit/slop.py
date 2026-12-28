#!/usr/bin/env python3

from __future__ import annotations

import os
import runpy
import sys
from pathlib import Path

sys.pycache_prefix = os.devnull
sys.dont_write_bytecode = True
runpy.run_path(str(Path(__file__).with_name("slop_cli.py")), run_name="__main__")
