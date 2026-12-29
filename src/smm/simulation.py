"""Motor + PLC in closed loop, and offline scenario generation for training/evaluation."""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from .motor import Measurements, Motor
from .plc import Commands, MotorController, State


class Plant:
    def __init__(self, seed: int = 0) -> None:
        self.motor = Motor(seed)
        self.plc = MotorController()
        self.cmd = Commands()
        self.last: Measurements = self.motor.read()

    def step(self, dt: float) -> Measurements:
        self.motor.step(dt, self.plc.run_output, self.cmd.speed_ref)
        self.last = self.motor.read()
        self.plc.scan(self.cmd, self.last, dt)
        # Momentary commands are consumed by the PLC, as with HMI push buttons.
        self.cmd.start = self.cmd.stop = self.cmd.reset = False
        return self.last


@dataclass(frozen=True)
class Scenario:
    seed: int
    fault: str = "none"
    duration: float = 3 * 3600.0  # s
    onset: float = 3600.0  # s
    ramp: float = 5400.0  # s, time for severity to go from 0 to 1


def run_scenario(sc: Scenario, dt: float = 0.5) -> pd.DataFrame:
    """1 Hz log of one run. Stops at the PLC trip, as the machine would."""
    plant = Plant(sc.seed)
    plant.cmd.start = True
    per_sample = round(1 / dt)
    rows = []
    for k in range(int(sc.duration)):
        severity = 0.0
        if sc.fault != "none" and k >= sc.onset:
            severity = min(1.0, (k - sc.onset) / sc.ramp)
            plant.motor.set_fault(sc.fault, severity)
        for _ in range(per_sample):
            m = plant.step(dt)
        rows.append(
            {
                "time": float(k + 1),
                "state": int(plant.plc.state),
                "trip": int(plant.plc.trip),
                "speed": m.speed,
                "current": m.current,
                "temperature": m.temperature,
                "ambient": m.ambient,
                "vibration": m.vibration,
                "severity": severity,
            }
        )
        if plant.plc.state == State.FAULT:
            break
    return pd.DataFrame(rows)
