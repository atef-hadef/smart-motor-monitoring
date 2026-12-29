"""Virtual PLC: Python twin of plc/FB_MotorControl.st (same states, timers, limits)."""

from __future__ import annotations

from dataclasses import dataclass
from enum import IntEnum

from .motor import NOMINAL_SPEED_RPM, Measurements


class State(IntEnum):
    IDLE = 0
    STARTING = 1
    RUNNING = 2
    STOPPING = 3
    FAULT = 4


class Trip(IntEnum):
    NONE = 0
    EMERGENCY_STOP = 1
    OVERCURRENT = 2
    OVERTEMPERATURE = 3
    VIBRATION = 4
    START_TIMEOUT = 5


@dataclass(frozen=True)
class Limits:
    current_warn: float = 16.5  # A, 110 % of nominal
    current_trip: float = 19.5  # A, 130 % of nominal
    temperature_warn: float = 85.0  # degC
    temperature_trip: float = 100.0  # degC
    vibration_warn: float = 1.8  # mm/s, ISO 10816-1 class I, zone B/C
    vibration_trip: float = 4.5  # mm/s, ISO 10816-1 class I, zone C/D
    current_delay: float = 10.0  # s
    temperature_delay: float = 2.0  # s
    vibration_delay: float = 5.0  # s
    start_timeout: float = 15.0  # s


@dataclass
class Commands:
    start: bool = False
    stop: bool = False
    reset: bool = False
    estop_ok: bool = True  # normally-closed circuit: False (or a cut wire) stops the motor
    speed_ref: float = NOMINAL_SPEED_RPM


class Ton:
    """IEC 61131-3 on-delay timer."""

    def __init__(self) -> None:
        self.elapsed = 0.0

    def __call__(self, condition: bool, preset: float, dt: float) -> bool:
        self.elapsed = self.elapsed + dt if condition else 0.0
        return condition and self.elapsed >= preset


class MotorController:
    def __init__(self, limits: Limits | None = None) -> None:
        self.limits = limits or Limits()
        self.state = State.IDLE
        self.trip = Trip.NONE
        self._prev_start = False
        self._prev_reset = False
        self._t_current, self._t_temp, self._t_vib, self._t_start = Ton(), Ton(), Ton(), Ton()

    @property
    def run_output(self) -> bool:
        return self.state in (State.STARTING, State.RUNNING)

    def scan(self, cmd: Commands, m: Measurements, dt: float) -> None:
        """One PLC cycle: read inputs, evaluate protections, then the state machine."""
        lim = self.limits
        start_edge = cmd.start and not self._prev_start
        reset_edge = cmd.reset and not self._prev_reset
        self._prev_start, self._prev_reset = cmd.start, cmd.reset
        speed_ref = min(max(cmd.speed_ref, 0.0), NOMINAL_SPEED_RPM)

        # Overcurrent is masked while starting: the inrush current is normal.
        over_i = self._t_current(
            m.current > lim.current_trip and self.state == State.RUNNING, lim.current_delay, dt
        )
        over_t = self._t_temp(m.temperature > lim.temperature_trip, lim.temperature_delay, dt)
        over_v = self._t_vib(m.vibration > lim.vibration_trip, lim.vibration_delay, dt)
        timeout = self._t_start(self.state == State.STARTING, lim.start_timeout, dt)

        cause = Trip.NONE
        if not cmd.estop_ok:
            cause = Trip.EMERGENCY_STOP
        elif over_i:
            cause = Trip.OVERCURRENT
        elif over_t:
            cause = Trip.OVERTEMPERATURE
        elif over_v:
            cause = Trip.VIBRATION
        elif timeout:
            cause = Trip.START_TIMEOUT

        if self.state == State.FAULT:
            # Latched: needs a reset edge, and the cause must be gone.
            if reset_edge and cause == Trip.NONE:
                self.state, self.trip = State.IDLE, Trip.NONE
        elif cause != Trip.NONE:
            self.state, self.trip = State.FAULT, cause
        elif self.state == State.IDLE:
            if start_edge and not cmd.stop:
                self.state = State.STARTING
        elif self.state == State.STARTING:
            if cmd.stop:
                self.state = State.STOPPING
            elif m.speed >= 0.95 * speed_ref:
                self.state = State.RUNNING
        elif self.state == State.RUNNING:
            if cmd.stop:
                self.state = State.STOPPING
        elif self.state == State.STOPPING:
            if m.speed < 20.0:
                self.state = State.IDLE


def warnings(state: int, m: Measurements, limits: Limits | None = None) -> list[str]:
    """Warning limits exceeded while running. They inform the operator and never stop the motor."""
    lim = limits or Limits()
    if state != State.RUNNING:
        return []
    checks = {
        "courant": m.current > lim.current_warn,
        "température": m.temperature > lim.temperature_warn,
        "vibration": m.vibration > lim.vibration_warn,
    }
    return [name for name, active in checks.items() if active]
