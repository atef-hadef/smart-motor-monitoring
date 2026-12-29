"""Workshop description: machines, their costs and the demo scenario."""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass
from pathlib import Path

DEFAULT = Path(__file__).parents[2] / "config" / "plant.toml"


@dataclass(frozen=True)
class Machine:
    id: str
    name: str
    seed: int
    downtime_cost: float
    emergency_hours: float
    planned_hours: float
    emergency_repair: float
    planned_repair: float

    @property
    def avoidable_cost(self) -> float:
        """What a planned repair saves compared with a breakdown."""
        hours = self.emergency_hours - self.planned_hours
        return self.downtime_cost * hours + self.emergency_repair - self.planned_repair


@dataclass(frozen=True)
class FaultPlan:
    machine: str
    fault: str
    onset: float
    ramp: float


def load(path: Path | str | None = None) -> tuple[list[Machine], list[FaultPlan]]:
    path = Path(path or os.environ.get("SMM_CONFIG", DEFAULT))
    raw = tomllib.loads(path.read_text(encoding="utf-8"))
    machines = [Machine(**m) for m in raw["machine"]]
    plans = [FaultPlan(**s) for s in raw.get("scenario", [])]
    ids = [m.id for m in machines]
    if len(set(ids)) != len(ids):
        raise ValueError("duplicate machine id")
    if unknown := {p.machine for p in plans} - set(ids):
        raise ValueError(f"scenario on unknown machine: {unknown}")
    return machines, plans
