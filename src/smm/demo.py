"""Start everything: virtual PLC, collector and dashboard."""

from __future__ import annotations

import argparse
import subprocess
import sys
import time
from pathlib import Path


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--speedup", type=float, default=5.0, help="process seconds per real second")
    args = ap.parse_args()
    if not 0 < args.speedup <= 5:
        # Nodes refresh every 0.2 s: beyond x5 the 1 Hz sampling would lose data.
        ap.error("--speedup must be between 0 and 5")
    py = [sys.executable, "-m"]
    if not Path("models/detector.joblib").exists():
        print("Training the detector (about 30 s)...")
        subprocess.run([*py, "smm.evaluate", "--train-only"], check=True)
    speed = ["--speedup", str(args.speedup)]
    app = str(Path(__file__).with_name("dashboard.py"))
    procs = [subprocess.Popen([*py, "smm.server", *speed])]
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
