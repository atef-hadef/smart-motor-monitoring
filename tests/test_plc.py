import re
from pathlib import Path

import pytest

from smm.motor import Measurements
from smm.plc import Commands, Limits, MotorController, State, Trip

OK = dict(speed=1450.0, current=12.0, temperature=60.0, ambient=25.0, vibration=0.9)
ST = Path(__file__).parents[1] / "plc" / "FB_MotorControl.st"


def m(**kw):
    return Measurements(**{**OK, **kw})


def running():
    plc = MotorController()
    plc.scan(Commands(start=True), m(speed=0), 0.1)
    plc.scan(Commands(), m(), 0.1)
    assert plc.state == State.RUNNING
    return plc


def scan(plc, seconds, cmd=None, **kw):
    for _ in range(round(seconds * 10)):
        plc.scan(cmd or Commands(), m(**kw), 0.1)


def test_normal_cycle():
    plc = running()
    plc.scan(Commands(stop=True), m(), 0.1)
    assert plc.state == State.STOPPING and not plc.run_output
    plc.scan(Commands(), m(speed=5), 0.1)
    assert plc.state == State.IDLE


@pytest.mark.parametrize(
    ("signal", "value", "delay", "trip"),
    [
        ("current", 25.0, 10.0, Trip.OVERCURRENT),
        ("temperature", 105.0, 2.0, Trip.OVERTEMPERATURE),
        ("vibration", 6.0, 5.0, Trip.VIBRATION),
    ],
)
def test_protection_waits_for_its_delay_then_trips(signal, value, delay, trip):
    plc = running()
    scan(plc, delay - 0.5, **{signal: value})
    assert plc.state == State.RUNNING
    scan(plc, 1.0, **{signal: value})
    assert plc.state == State.FAULT and plc.trip == trip and not plc.run_output


def test_short_spike_does_not_trip():
    plc = running()
    for _ in range(5):
        scan(plc, 3, vibration=6.0)
        scan(plc, 0.1)
    assert plc.state == State.RUNNING


def test_emergency_stop_is_immediate():
    plc = running()
    plc.scan(Commands(estop_ok=False), m(), 0.1)
    assert plc.trip == Trip.EMERGENCY_STOP and not plc.run_output


def test_fault_is_latched_and_reset_needs_the_cause_gone():
    plc = running()
    scan(plc, 3, temperature=105.0)
    plc.scan(Commands(reset=True), m(temperature=105.0), 0.1)
    assert plc.state == State.FAULT
    plc.scan(Commands(), m(), 0.1)
    assert plc.state == State.FAULT
    plc.scan(Commands(reset=True), m(), 0.1)
    assert plc.state == State.IDLE


def test_no_restart_when_start_is_held_through_a_reset():
    plc = running()
    held = dict(start=True)
    plc.scan(Commands(**held, estop_ok=False), m(), 0.1)
    plc.scan(Commands(**held, reset=True), m(), 0.1)
    scan(plc, 1, Commands(**held))
    assert plc.state == State.IDLE


def test_start_timeout_on_blocked_rotor():
    plc = MotorController()
    plc.scan(Commands(start=True), m(speed=0), 0.1)
    scan(plc, 16, speed=0)
    assert plc.trip == Trip.START_TIMEOUT


def test_structured_text_parses():
    blark = pytest.importorskip("blark")
    blark.parse_source_code(ST.read_text())


def test_structured_text_uses_the_same_limits_as_the_python_twin():
    text, lim = ST.read_text(), Limits()
    const = {k: float(v) for k, v in re.findall(r"(\w+)\s*:\s*REAL\s*:=\s*([\d.]+)", text)}
    assert const["CURRENT_TRIP"] == lim.current_trip
    assert const["TEMPERATURE_TRIP"] == lim.temperature_trip
    assert const["VIBRATION_TRIP"] == lim.vibration_trip
    delays = {k: float(v) for k, v in re.findall(r"(ton\w+)\(.*?PT := T#(\d+)S\)", text)}
    assert delays == {
        "tonCurrent": lim.current_delay,
        "tonTemp": lim.temperature_delay,
        "tonVib": lim.vibration_delay,
        "tonStart": lim.start_timeout,
    }
