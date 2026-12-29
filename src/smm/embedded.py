"""Whole workshop in one process, for an online demo (server and collector in a thread)."""

from __future__ import annotations

import asyncio
import threading
from pathlib import Path

from .collector import Pipeline, run_forever
from .config import load
from .detection import Detector
from .evaluate import LIVE_KIND, train
from .server import ENDPOINT, MAX_SPEEDUP, PlantServer
from .storage import Historian


def ensure_model(path: Path) -> None:
    if not path.exists():
        train()[LIVE_KIND].save(path)


async def _main(db: Path, model: Path) -> None:
    machines, plans = load()
    server = PlantServer(machines, plans, ENDPOINT, MAX_SPEEDUP, autostart=True)
    store, detector = Historian(db), Detector.load(model)
    pipelines = [Pipeline(m, detector, store) for m in machines]
    async with asyncio.TaskGroup() as tasks:
        tasks.create_task(server.run())
        await asyncio.sleep(1)
        tasks.create_task(run_forever(ENDPOINT, pipelines, 1.0 / MAX_SPEEDUP))


def start(db: Path, model: Path) -> threading.Thread:
    ensure_model(model)
    thread = threading.Thread(target=lambda: asyncio.run(_main(db, model)), daemon=True)
    thread.start()
    return thread
