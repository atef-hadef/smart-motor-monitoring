"""From residuals to a probable cause, an action and a time estimate."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass

import numpy as np

from .plc import Limits, Trip

# One residual column per fault signature, same order as Detector.residuals().
SIGNATURES = ("overload", "cooling_failure", "bearing_wear", "phase_imbalance")

LABELS = {
    "overload": "Surcharge mécanique",
    "cooling_failure": "Refroidissement insuffisant",
    "bearing_wear": "Usure de roulement",
    "phase_imbalance": "Déséquilibre de phases",
    "unknown": "Cause à déterminer",
}
ACTIONS = {
    "overload": "Vérifier la charge entraînée : blocage, serrage, produit accumulé.",
    "cooling_failure": "Nettoyer les ailettes et la grille, contrôler le ventilateur du moteur.",
    "bearing_wear": "Contrôler le roulement et le graissage, préparer un roulement de rechange.",
    "phase_imbalance": "Mesurer les trois phases, resserrer les bornes, contrôler le contacteur.",
    "unknown": "Inspecter la machine avant tout redémarrage.",
}
FAULT_OF_TRIP = {
    Trip.OVERCURRENT: "overload",
    Trip.OVERTEMPERATURE: "cooling_failure",
    Trip.VIBRATION: "bearing_wear",
}


@dataclass(frozen=True)
class Diagnosis:
    fault: str
    evidence: str


def diagnose(residuals: np.ndarray, z: np.ndarray) -> Diagnosis:
    """The residual furthest above its healthy level points to the cause."""
    i = int(np.argmax(z))
    evidence = (
        f"courant à {residuals[0]:.0%} du nominal",
        f"température {residuals[1]:+.1f} °C par rapport à l'attendu",
        f"vibration {residuals[2]:+.2f} mm/s par rapport à l'attendu",
        f"déséquilibre de courant {residuals[3]:.1f} %",
    )[i]
    return Diagnosis(SIGNATURES[i], evidence)


class TimeToTrip:
    """Linear extrapolation of one-minute averages up to the PLC trip limits."""

    WINDOW, MINIMUM, HORIZON = 15, 8, 480.0  # minutes

    def __init__(self, limits: Limits | None = None) -> None:
        lim = limits or Limits()
        self.trips = np.array([lim.current_trip, lim.temperature_trip, lim.vibration_trip])
        self.minutes: deque[np.ndarray] = deque(maxlen=self.WINDOW)
        self.bucket: list[tuple[float, float, float]] = []

    def update(self, s: dict) -> None:
        self.bucket.append((s["current"], s["temperature"], s["vibration"]))
        if len(self.bucket) == 60:
            self.minutes.append(np.mean(self.bucket, axis=0))
            self.bucket = []

    def estimate(self) -> float | None:
        """Minutes before the first trip, or None when no limit is being approached."""
        if len(self.minutes) < self.MINIMUM:
            return None
        y = np.array(self.minutes)
        slope = np.polyfit(np.arange(len(y)), y, 1)[0]
        # Ignore slopes too small to matter: under 0.05 % of the limit per minute.
        rising = slope > 5e-4 * self.trips
        if not rising.any():
            return None
        left = float(np.min(np.clip(self.trips - y[-1], 0, None)[rising] / slope[rising]))
        return left if left <= self.HORIZON else None


def priority(minutes: float | None, tripped: bool) -> int:
    """1 = now, 2 = today, 3 = plan it."""
    if tripped or (minutes is not None and minutes < 60):
        return 1
    return 2 if minutes is not None and minutes < 240 else 3
