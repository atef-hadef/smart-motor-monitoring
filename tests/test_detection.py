import numpy as np
import pytest

from smm.detection import WARMUP, Detector, Persistence, extract
from smm.diagnosis import TimeToTrip, priority
from smm.evaluate import alarms, prepare, train
from smm.plc import State
from smm.simulation import Scenario, run_scenario


@pytest.fixture(scope="module")
def detector():
    return train(n_train=4, n_cal=3)["mahalanobis_residuals"]


def test_scenario_is_reproducible():
    a = run_scenario(Scenario(1, duration=300))
    assert a.equals(run_scenario(Scenario(1, duration=300)))
    assert not a.equals(run_scenario(Scenario(2, duration=300)))


def test_healthy_machine_runs_without_trip():
    df = run_scenario(Scenario(5))
    assert (df["trip"] == 0).all() and df["state"].iloc[-1] == State.RUNNING


def test_unknown_fault_is_rejected():
    with pytest.raises(ValueError):
        run_scenario(Scenario(1, fault="typo", duration=10, onset=0))


def test_no_feature_before_warmup():
    df = run_scenario(Scenario(1, duration=600))
    _, idx = extract(df)
    first_running = int((df["state"] == State.RUNNING).idxmax())
    assert idx[0] == first_running + WARMUP - 1


def test_persistence_ignores_short_bursts():
    p = Persistence(3)
    assert [p.update(v) for v in (1, 1, 0, 1, 1, 1)] == [False] * 5 + [True]


@pytest.mark.parametrize("fault", ["bearing_wear", "cooling_failure"])
def test_fault_is_detected_before_the_plc_trip(detector, fault):
    r = prepare(Scenario(77, fault=fault))
    a = alarms(detector.score(r["x"]) > detector.threshold)
    t = r["df"]["time"].to_numpy()[r["idx"]]
    assert r["df"]["trip"].iloc[-1] != 0
    assert np.any(a & (t >= 3600) & (t < t[-1] - 600))  # at least 10 min of notice
    assert detector.explain(r["x"][-600]).fault == fault


def feed(trend, minutes, temperature):
    for k in range(minutes * 60):
        trend.update({"current": 10.0, "temperature": temperature(k / 60), "vibration": 1.0})


def test_time_to_trip_on_a_known_ramp():
    trend = TimeToTrip()
    feed(trend, 5, lambda t: 60 + t)
    assert trend.estimate() is None  # not enough history yet
    feed(trend, 15, lambda t: 65 + t)  # 80 degC at the end, +1 per minute, trip at 100
    assert trend.estimate() == pytest.approx(20, abs=1)


def test_time_to_trip_is_silent_when_stable():
    trend = TimeToTrip()
    feed(trend, 20, lambda t: 60)
    assert trend.estimate() is None


def test_priority():
    assert [priority(m, False) for m in (30, 120, 400, None)] == [1, 2, 3, 3]
    assert priority(None, True) == 1


def test_save_and_load_give_the_same_scores(detector, tmp_path):
    x = prepare(Scenario(9, duration=600))["x"]
    detector.save(tmp_path / "d.joblib")
    np.testing.assert_allclose(Detector.load(tmp_path / "d.joblib").score(x), detector.score(x))
