"""Entry point for an online demo: the simulated workshop runs inside this process."""

import os
import runpy
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "src"))
os.environ.setdefault("SMM_EMBEDDED", "1")
runpy.run_module("smm.dashboard", run_name="__main__")
