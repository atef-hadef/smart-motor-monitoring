"""Start everything as separate processes: PLCs, collector and dashboard."""

from __future__ import annotations

import argparse
import subprocess
import sys
import time
from pathlib import Path

from .embedded import ensure_model
from .server import MAX_SPEEDUP


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--speedup", type=float, default=MAX_SPEEDUP, help="process s per real s")
    args = ap.parse_args()
    if not 0 < args.speedup <= MAX_SPEEDUP:
        ap.error(f"--speedup must be between 0 and {MAX_SPEEDUP:g}")
    print("Preparing the detector (first run only)...", flush=True)
    ensure_model(Path("models/detector.joblib"))
    py = [sys.executable, "-m"]
    speed = ["--speedup", str(args.speedup)]
    app = str(Path(__file__).with_name("dashboard.py"))
    procs = [subprocess.Popen([*py, "smm.server", "--demo", *speed])]
    time.sleep(2)
    procs.append(subprocess.Popen([*py, "smm.collector", *speed]))
    procs.append(subprocess.Popen([*py, "streamlit", "run", app, "--server.address", "127.0.0.1"]))
    try:
        while all(p.poll() is None for p in procs):
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        for p in procs:
            p.terminate()


if __name__ == "__main__":
    main()
