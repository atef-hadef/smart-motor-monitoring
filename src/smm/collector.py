"""OPC UA client: reads every PLC, scores samples, stores them and opens work orders."""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import logging
from pathlib import Path

from asyncua import Client, ua

from .config import Machine, load
from .detection import Detector, FeatureExtractor, Persistence
from .diagnosis import FAULT_OF_TRIP, LABELS, Diagnosis, TimeToTrip, priority
from .motor import Measurements
from .plc import State, Trip, warnings
from .server import ENDPOINT, NAMESPACE, node_id
from .storage import Historian

FIELDS = {
    "time": "Time", "state": "State", "trip": "Trip", "speed": "Speed", "current": "Current",
    "temperature": "Temperature", "ambient": "Ambient", "vibration": "Vibration",
    "unbalance": "Unbalance",
}  # fmt: skip
SIGNALS = ("speed", "current", "temperature", "ambient", "vibration", "unbalance")
REFRESH = 60  # samples between two updates of an open work order
PRUNE = 1000
log = logging.getLogger("smm.collector")


class Pipeline:
    """One machine: raw samples in, scored rows, events and work orders out."""

    def __init__(self, machine: Machine, detector: Detector, store: Historian) -> None:
        self.machine, self.detector, self.store = machine, detector, store
        self._reset_detection()
        self.features = FeatureExtractor()
        self.state: int | None = None
        self.trip = 0
        self.warned: set[str] = set()
        self.count = 0

    def _reset_detection(self) -> None:
        self.persistence, self.trend, self.anomaly = Persistence(), TimeToTrip(), False

    def process(self, s: dict) -> dict:
        self.count += 1
        x = self.features.update(s)
        score, minutes, was = None, None, self.anomaly
        if x is None:
            self._reset_detection()
        else:
            score = float(self.detector.score(x.reshape(1, -1))[0])
            self.anomaly = self.persistence.update(score > self.detector.threshold)
            self.trend.update(s)
            minutes = self.trend.estimate() if self.anomaly else None
        row = {
            **s, "machine": self.machine.id, "score": score,
            "anomaly": int(self.anomaly), "minutes_left": minutes,
        }  # fmt: skip
        self.store.add_sample(row)
        self._journal(s)
        self._work_order(s, x, was, minutes)
        self.state, self.trip = s["state"], s["trip"]
        if self.count % PRUNE == 0:
            self.store.prune(self.machine.id)
        return row

    def _event(self, s: dict, kind: str, message: str) -> None:
        self.store.add_event(self.machine.id, s["time"], kind, message)

    def _journal(self, s: dict) -> None:
        if s["state"] != self.state:
            self._event(s, "état", State(s["state"]).name)
        if s["trip"] and s["trip"] != self.trip:
            self._event(s, "arrêt automate", Trip(s["trip"]).name)
        # Limits are journalled once per run, so noise around one cannot flood the log.
        if s["state"] != State.RUNNING:
            self.warned = set()
        for name in set(warnings(s["state"], Measurements(*(s[k] for k in SIGNALS)))) - self.warned:
            self._event(s, "seuil", f"{name} élevé")
            self.warned.add(name)

    def _work_order(self, s: dict, x, was: bool, minutes: float | None) -> None:
        # An emergency stop is an operator decision, not a breakdown.
        tripped = bool(s["trip"]) and s["trip"] != Trip.EMERGENCY_STOP
        new_alarm = self.anomaly and not was
        new_trip = tripped and s["trip"] != self.trip
        if not (new_alarm or new_trip or self.count % REFRESH == 0):
            return
        order = self.store.active_order(self.machine.id)
        if order:
            if new_trip or (tripped and not order["tripped"]):
                self.store.refresh_order(order["id"], tripped=1, priority=1, minutes_left=0)
            elif self.anomaly:
                d = self.detector.explain(x)
                self.store.refresh_order(
                    order["id"], fault=d.fault, evidence=d.evidence, minutes_left=minutes,
                    priority=priority(minutes, bool(order["tripped"])),
                )  # fmt: skip
        elif new_alarm or new_trip:
            if new_trip:
                fault = FAULT_OF_TRIP.get(Trip(s["trip"]), "unknown")
                d = Diagnosis(fault, f"arrêt par l'automate : {Trip(s['trip']).name}")
            else:
                d = self.detector.explain(x)
                self._event(s, "alerte précoce", f"{LABELS[d.fault]} : {d.evidence}")
            self.store.open_order(
                {
                    "machine": self.machine.id, "time": s["time"], "fault": d.fault,
                    "evidence": d.evidence, "priority": priority(minutes, new_trip),
                    "minutes_left": 0 if new_trip else minutes, "tripped": int(new_trip),
                    "cost": self.machine.avoidable_cost,
                }
            )  # fmt: skip


async def collect(
    endpoint: str, pipelines: list[Pipeline], period: float = 1.0, max_samples: int | None = None
) -> None:
    """One sample per process second. A stalled heartbeat raises ConnectionError."""
    width = len(FIELDS)
    store = pipelines[0].store
    async with Client(endpoint) as client:
        ns = await client.get_namespace_index(NAMESPACE)
        nodes = [
            client.get_node(node_id(p.machine.id, name, ns))
            for p in pipelines
            for name in FIELDS.values()
        ]
        log.info("connected to %s, %d machines", endpoint, len(pipelines))
        last_time, stalled, count = -1.0, 0.0, 0
        loop = asyncio.get_running_loop()
        deadline = loop.time()
        while max_samples is None or count < max_samples:
            values = await client.read_values(nodes)  # one request for the whole workshop
            if values[0] - last_time >= 0.95:
                for i, pipe in enumerate(pipelines):
                    chunk = values[i * width : (i + 1) * width]
                    pipe.process(dict(zip(FIELDS, chunk, strict=True)))
                store.commit()
                last_time, stalled, count = values[0], 0.0, count + 1
            else:
                stalled += period
                if stalled > max(5.0, 5 * period):
                    raise ConnectionError("PLC heartbeat stalled")
            deadline = max(deadline + period, loop.time())
            await asyncio.sleep(deadline - loop.time())


async def run_forever(endpoint: str, pipelines: list[Pipeline], period: float) -> None:
    while True:
        try:
            await collect(endpoint, pipelines, period)
        except (OSError, ConnectionError, TimeoutError, ua.UaError) as exc:
            log.warning("link lost (%s), retrying in 3 s", exc or type(exc).__name__)
            await asyncio.sleep(3)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--endpoint", default=ENDPOINT)
    ap.add_argument("--config", help="plant description (TOML)")
    ap.add_argument("--db", type=Path, default=Path("data/historian.db"))
    ap.add_argument("--model", type=Path, default=Path("models/detector.joblib"))
    ap.add_argument("--speedup", type=float, default=1.0, help="must match the server")
    args = ap.parse_args()
    if not args.model.exists():
        ap.error(f"{args.model} not found, run: python -m smm.evaluate --train-only")
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(name)s %(message)s")
    log.setLevel(logging.INFO)
    store, detector = Historian(args.db), Detector.load(args.model)
    pipelines = [Pipeline(m, detector, store) for m in load(args.config)[0]]
    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(run_forever(args.endpoint, pipelines, 1.0 / args.speedup))


if __name__ == "__main__":
    main()
