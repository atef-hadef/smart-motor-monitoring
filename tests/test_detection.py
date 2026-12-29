import numpy as np
import pytest

from smm.detection import WARMUP, Detector, Persistence, extract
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


def test_save_and_load_give_the_same_scores(detector, tmp_path):
    x = prepare(Scenario(9, duration=600))["x"]
    detector.save(tmp_path / "d.joblib")
    np.testing.assert_allclose(Detector.load(tmp_path / "d.joblib").score(x), detector.score(x))
