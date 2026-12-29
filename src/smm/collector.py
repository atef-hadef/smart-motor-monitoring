"""OPC UA client: reads the PLC, scores each sample, stores it, logs alarms."""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import logging
from pathlib import Path

from asyncua import Client, ua

from .detection import Detector, FeatureExtractor, Persistence
from .motor import Measurements
from .plc import MotorController, State, Trip
from .server import ENDPOINT, NAMESPACE, node_id
from .storage import Historian

FIELDS = {
    "time": "Time", "state": "State", "trip": "Trip", "speed": "Speed", "current": "Current",
    "temperature": "Temperature", "ambient": "Ambient", "vibration": "Vibration",
}  # fmt: skip
log = logging.getLogger("smm.collector")


class Pipeline:
    """Turns raw samples into scored rows and alarm events. No I/O except the historian."""

    def __init__(self, detector: Detector, store: Historian) -> None:
        self.detector, self.store = detector, store
        self.features, self.persistence = FeatureExtractor(), Persistence()
        self.prev = {"state": None, "trip": 0, "anomaly": False, "warnings": set()}
        self._limits = MotorController()

    def process(self, s: dict) -> dict:
        x = self.features.update(s)
        score, anomaly = None, False
        if x is None:
            self.persistence = Persistence()
        else:
            score = float(self.detector.score(x.reshape(1, -1))[0])
            anomaly = self.persistence.update(score > self.detector.threshold)
        row = {**s, "score": score, "anomaly": int(anomaly)}
        self.store.add_sample(row)
        self._events(s, x, anomaly)
        return row

    def _events(self, s: dict, x, anomaly: bool) -> None:
        t, prev = s["time"], self.prev
        if s["state"] != prev["state"]:
            self.store.add_event(t, "state", f"State: {State(s['state']).name}")
        if s["trip"] and s["trip"] != prev["trip"]:
            self.store.add_event(t, "trip", f"PLC trip: {Trip(s['trip']).name}")
        if anomaly and not prev["anomaly"]:
            self.store.add_event(t, "anomaly", f"Early warning: {self.explain(x)}")
        self._limits.state = State(s["state"])
        m = Measurements(*(s[k] for k in ("speed", "current", "temperature", "ambient", "vibration")))
        # Warnings are journalled once per run, so noise around a limit cannot flood the log.
        known = prev["warnings"] if s["state"] == State.RUNNING else set()
        for name in set(self._limits.warnings(m)) - known:
            self.store.add_event(t, "warning", f"High {name}")
            known = known | {name}
        self.prev = {"state": s["state"], "trip": s["trip"], "anomaly": anomaly, "warnings": known}

    def explain(self, x) -> str:
        """Name the residual furthest from its healthy value."""
        x = x.reshape(1, -1)
        res = self.detector.residuals(x)[0]
        z = self.detector.scaler.transform(res.reshape(1, -1))[0]
        i = int(abs(z).argmax())
        return (
            f"unusual current ({res[0]:.0%} of nominal)",
            f"temperature {res[1]:+.1f} K vs expected for this load",
            f"vibration {res[2]:+.2f} mm/s vs expected for this load",
        )[i]


async def collect(
    endpoint: str, pipeline: Pipeline, period: float = 1.0, max_samples: int | None = None
) -> None:
    """One sample per process second. A stalled heartbeat raises ConnectionError."""
    async with Client(endpoint) as client:
        ns = await client.get_namespace_index(NAMESPACE)
        nodes = [client.get_node(node_id(n, ns)) for n in FIELDS.values()]
        log.info("connected to %s", endpoint)
        last_time, stalled, count = -1.0, 0.0, 0
        while max_samples is None or count < max_samples:
            sample = dict(zip(FIELDS, await client.read_values(nodes), strict=True))
            if sample["time"] - last_time >= 0.95:
                pipeline.process(sample)
                last_time, stalled, count = sample["time"], 0.0, count + 1
            else:
                stalled += period
                if stalled > max(5.0, 5 * period):
                    raise ConnectionError("PLC heartbeat stalled")
            await asyncio.sleep(period)


async def run_forever(endpoint: str, pipeline: Pipeline, period: float) -> None:
    while True:
        try:
            await collect(endpoint, pipeline, period)
        except (OSError, ConnectionError, TimeoutError, ua.UaError) as exc:
            log.warning("link lost (%s), retrying in 3 s", exc or type(exc).__name__)
            await asyncio.sleep(3)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--endpoint", default=ENDPOINT)
    ap.add_argument("--db", type=Path, default=Path("data/historian.db"))
    ap.add_argument("--model", type=Path, default=Path("models/detector.joblib"))
    ap.add_argument("--speedup", type=float, default=1.0, help="must match the server")
    args = ap.parse_args()
    if not args.model.exists():
        ap.error(f"{args.model} not found, run: python -m smm.evaluate --train-only")
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(name)s %(message)s")
    log.setLevel(logging.INFO)
    pipeline = Pipeline(Detector.load(args.model), Historian(args.db))
    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(run_forever(args.endpoint, pipeline, 1.0 / args.speedup))


if __name__ == "__main__":
    main()
