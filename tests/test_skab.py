import numpy as np

from smm.skab import TRAIN, detect, metrics


def test_metrics():
    truth = np.array([0, 0, 1, 1], dtype=bool)
    assert metrics(truth, truth) == {"f1": 1.0, "far_percent": 0.0, "mar_percent": 0.0}
    assert metrics(np.array([1, 0, 1, 0], dtype=bool), truth)["far_percent"] == 50.0


def test_detects_a_shift_and_never_looks_ahead():
    x = np.random.default_rng(0).normal(size=(900, 8))
    x[600:, 2] += 4
    score, threshold = detect(x)
    assert (score[TRAIN:600] <= threshold).mean() > 0.95
    assert (score[660:] > threshold).all()
    np.testing.assert_allclose(detect(x[:700])[0], score[:700])
