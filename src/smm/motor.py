"""Physical model of a 7.5 kW induction motor (simplified, first-order)."""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

NOMINAL_CURRENT_A = 15.0
NOMINAL_SPEED_RPM = 1450.0
FAULTS = ("none", "bearing_wear", "cooling_failure", "overload", "phase_imbalance")


@dataclass(frozen=True)
class Measurements:
    speed: float  # rpm
    current: float  # A
    temperature: float  # degC, winding
    ambient: float  # degC
    vibration: float  # mm/s RMS
    unbalance: float = 1.0  # %, current unbalance between phases


class Motor:
    """Each instance is a slightly different machine: parameters vary with the seed."""

    def __init__(self, seed: int = 0) -> None:
        self.rng = np.random.default_rng(seed)
        vary = self.rng.uniform
        self.thermal_tau = 600.0 * vary(0.85, 1.15)
        self.temp_rise = 65.0 * vary(0.93, 1.07)
        self.base_vibration = 0.55 * vary(0.85, 1.15)
        self.base_unbalance = vary(0.6, 1.4)
        self.ambient_mean = vary(18.0, 32.0)
        self.load_phase = vary(0.0, 2 * math.pi)
        self.load_period = vary(1800.0, 4200.0)
        self.load_noise = 0.0
        self.time = 0.0
        self.speed = 0.0
        self.temperature = self.ambient_mean
        self.current = 0.0
        self.vibration = 0.0
        self.fault = "none"
        self.severity = 0.0  # 0 = healthy, 1 = severe

    def set_fault(self, fault: str, severity: float) -> None:
        if fault not in FAULTS:
            raise ValueError(f"unknown fault: {fault}")
        self.fault = fault
        self.severity = 0.0 if fault == "none" else float(np.clip(severity, 0.0, 1.0))

    def _sev(self, fault: str) -> float:
        return self.severity if self.fault == fault else 0.0

    def step(self, dt: float, run: bool, speed_ref: float) -> None:
        self.time += dt
        target = speed_ref if run else 0.0
        accel = (target - self.speed) / 2.0
        self.speed += accel * dt
        ratio = self.speed / NOMINAL_SPEED_RPM

        # Process load: slow cycle plus correlated noise, always within 0.4 .. 0.95.
        self.load_noise += -self.load_noise * dt / 60 + 0.012 * math.sqrt(dt) * self.rng.normal()
        cycle = math.sin(2 * math.pi * self.time / self.load_period + self.load_phase)
        load = float(np.clip(0.68 + 0.17 * cycle + self.load_noise, 0.4, 0.95))
        load *= 1 + 0.6 * self._sev("overload")

        if run or self.speed > 5:
            amps = math.hypot(0.35, 0.94 * load) * min(1.0, 0.3 + 0.7 * ratio)
            amps += max(0.0, accel) / NOMINAL_SPEED_RPM * 2.0  # inrush while accelerating
            amps *= 1 + 0.18 * self._sev("phase_imbalance") + 0.04 * self._sev("bearing_wear")
            self.current = amps * NOMINAL_CURRENT_A if run else 0.0
        else:
            self.current = 0.0

        heating = self.temp_rise * (self.current / NOMINAL_CURRENT_A) ** 2
        heating *= 1 + 1.3 * self._sev("cooling_failure") + 0.10 * self._sev("bearing_wear")
        heating *= 1 + 0.15 * self._sev("phase_imbalance")
        steady = self.ambient_mean + heating
        self.temperature += (steady - self.temperature) * dt / self.thermal_tau

        self.vibration = ratio * (
            self.base_vibration
            + 0.45 * load
            + 4.5 * self._sev("bearing_wear") ** 1.5
            + 1.1 * self._sev("phase_imbalance")
        )

    def read(self) -> Measurements:
        """Sensor values: true state plus measurement noise."""
        n = self.rng.normal
        return Measurements(
            speed=max(0.0, self.speed + n(0, 3.0)),
            current=max(0.0, self.current + n(0, 0.15)),
            temperature=self.temperature + n(0, 0.3),
            ambient=self.ambient_mean + n(0, 0.3),
            vibration=max(0.0, self.vibration * (1 + n(0, 0.06)) + abs(n(0, 0.02))),
            unbalance=max(0.0, self.base_unbalance + 12 * self._sev("phase_imbalance") + n(0, 0.1)),
        )
