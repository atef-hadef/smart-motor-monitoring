"""Anomaly detection shared by the offline evaluation and the live collector."""

from __future__ import annotations

from collections import deque
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.covariance import EmpiricalCovariance
from sklearn.ensemble import IsolationForest
from sklearn.linear_model import Ridge
from sklearn.preprocessing import StandardScaler

from .diagnosis import Diagnosis, diagnose
from .motor import NOMINAL_CURRENT_A, NOMINAL_SPEED_RPM
from .plc import Limits, State

THERMAL_TAUS = (120.0, 600.0, 1800.0)  # s
SMOOTHING = 30.0  # s
WARMUP = 120  # s in RUNNING before the detector is armed
PERSISTENCE = 60  # s: an alarm needs a full minute above threshold
N_SIGNALS = 5  # first feature columns: smoothed signals. The rest: heating history.


class FeatureExtractor:
    """Streaming features at 1 Hz. The same code runs offline and live (no train/serve skew)."""

    names = (
        "speed",
        "current",
        "temp_rise",
        "vibration",
        "unbalance",
        *(f"heat_{int(t)}" for t in THERMAL_TAUS),
    )

    def __init__(self) -> None:
        self.heat = np.zeros(len(THERMAL_TAUS))
        self.smooth: np.ndarray | None = None
        self.running = 0

    def update(self, s: dict) -> np.ndarray | None:
        """Returns a feature vector, or None while stopped or warming up."""
        amps = s["current"] / NOMINAL_CURRENT_A
        # Low-pass filtered I2: what the winding temperature should follow.
        self.heat += (amps**2 - self.heat) / np.array(THERMAL_TAUS)
        x = np.array(
            [
                s["speed"] / NOMINAL_SPEED_RPM,
                amps,
                s["temperature"] - s["ambient"],
                s["vibration"],
                s["unbalance"],
            ]
        )
        self.running = self.running + 1 if s["state"] == State.RUNNING else 0
        if self.running <= 1 or self.smooth is None:
            self.smooth = x
        else:
            self.smooth = self.smooth + (x - self.smooth) / SMOOTHING
        if self.running < WARMUP:
            return None
        return np.concatenate([self.smooth, self.heat])


def extract(df: pd.DataFrame) -> tuple[np.ndarray, np.ndarray]:
    """Feature matrix and the row index of each vector."""
    fx = FeatureExtractor()
    feats, idx = [], []
    for i, row in enumerate(df.to_dict("records")):
        f = fx.update(row)
        if f is not None:
            feats.append(f)
            idx.append(i)
    return np.array(feats).reshape(-1, len(fx.names)), np.array(idx, dtype=int)


class Detector:
    """Anomaly detector trained on healthy data only.

    kind:
      iforest_raw            Isolation Forest on the smoothed signals
      iforest_residuals      Isolation Forest on what the load does not explain
      mahalanobis_residuals  distance to the healthy cloud, on the same residuals
    """

    kinds = ("iforest_raw", "iforest_residuals", "mahalanobis_residuals")

    def __init__(self, kind: str = "mahalanobis_residuals") -> None:
        if kind not in self.kinds:
            raise ValueError(f"unknown detector: {kind}")
        self.kind = kind
        self.temp_model = Ridge(alpha=1e-3)
        self.vib_model = Ridge(alpha=1e-3)
        self.scaler = StandardScaler()
        if kind == "mahalanobis_residuals":
            self.model = EmpiricalCovariance()
        else:
            self.model = IsolationForest(n_estimators=200, max_samples=1024, random_state=0)
        self.threshold = float("inf")

    def residuals(self, x: np.ndarray) -> np.ndarray:
        """Current ratio, unexplained temperature (K), unexplained vibration, unbalance (%)."""
        temp_res = x[:, 2] - self.temp_model.predict(x[:, N_SIGNALS:])
        vib_res = x[:, 3] - self.vib_model.predict(x[:, :2])
        return np.column_stack([x[:, 1], temp_res, vib_res, x[:, 4]])

    def _inputs(self, x: np.ndarray) -> np.ndarray:
        return x[:, :N_SIGNALS] if self.kind == "iforest_raw" else self.residuals(x)

    def fit(self, x: np.ndarray) -> Detector:
        """x: healthy data only. No fault example is needed."""
        self.temp_model.fit(x[:, N_SIGNALS:], x[:, 2])
        self.vib_model.fit(x[:, :2], x[:, 3])
        self.model.fit(self.scaler.fit_transform(self._inputs(x)))
        return self

    def score(self, x: np.ndarray) -> np.ndarray:
        """Higher = more abnormal."""
        z = self.scaler.transform(self._inputs(x))
        if self.kind == "mahalanobis_residuals":
            return np.sqrt(self.model.mahalanobis(z))
        return -self.model.score_samples(z)

    def explain(self, x: np.ndarray) -> Diagnosis:
        """Probable cause for one feature vector."""
        res = self.residuals(x.reshape(1, -1))
        return diagnose(res[0], self.scaler.transform(res)[0])

    def calibrate(self, x: np.ndarray, quantile: float = 0.999) -> None:
        """Threshold from healthy machines that were not used for training."""
        self.threshold = float(np.quantile(self.score(x), quantile))

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        joblib.dump(self, path)

    @staticmethod
    def load(path: Path) -> Detector:
        return joblib.load(path)


class Persistence:
    """Alarm only when the condition holds for `length` consecutive samples."""

    def __init__(self, length: int = PERSISTENCE) -> None:
        self.window: deque[bool] = deque(maxlen=length)

    def update(self, above: bool) -> bool:
        self.window.append(bool(above))
        return len(self.window) == self.window.maxlen and all(self.window)


def rule_flags(x: np.ndarray, ambient: np.ndarray, limits: Limits | None = None) -> np.ndarray:
    """Baseline: the fixed warning limits a PLC would use, on the same smoothed signals."""
    lim = limits or Limits()
    return (
        (x[:, 1] * NOMINAL_CURRENT_A > lim.current_warn)
        | (x[:, 2] + ambient > lim.temperature_warn)
        | (x[:, 3] > lim.vibration_warn)
    )
