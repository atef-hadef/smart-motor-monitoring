"""Validation on real sensors: the SKAB motor and pump test bench.

Data (GPL-3.0, not redistributed here):
    git clone --depth 1 https://github.com/waico/SKAB data/skab

Protocol of the public leaderboard: for each experiment the detector learns on the first
400 samples and is scored on the rest. Settings were chosen on the valve1 group only.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.covariance import LedoitWolf

TRAIN, FIT, SKIP = 400, 300, 20
SMOOTHING = 20  # s
MARGIN = 2.0  # threshold = MARGIN x highest score on the 100 calibration samples


def load(path: Path) -> tuple[np.ndarray, np.ndarray]:
    df = pd.read_csv(path, sep=";")
    return df.drop(columns=["datetime", "anomaly", "changepoint"]).to_numpy(float), (
        df["anomaly"].to_numpy() == 1
    )


def detect(x: np.ndarray) -> tuple[np.ndarray, float]:
    """Causal score for every sample, and the alarm threshold."""
    z = pd.DataFrame(x).ewm(alpha=1 / SMOOTHING, adjust=False).mean().to_numpy()
    ref = z[SKIP:FIT]
    mean, std = ref.mean(axis=0), ref.std(axis=0) + 1e-9
    cov = LedoitWolf().fit((ref - mean) / std)
    score = np.sqrt(cov.mahalanobis((z - mean) / std))
    return score, MARGIN * float(score[FIT:TRAIN].max())


def detect_limits(x: np.ndarray) -> np.ndarray:
    """Baseline: any smoothed signal outside mean +/- 3 standard deviations."""
    z = pd.DataFrame(x).ewm(alpha=1 / SMOOTHING, adjust=False).mean().to_numpy()
    ref = z[SKIP:TRAIN]
    return (np.abs(z - ref.mean(axis=0)) > 3 * ref.std(axis=0)).any(axis=1)


def metrics(pred: np.ndarray, truth: np.ndarray) -> dict:
    tp, fp = int((pred & truth).sum()), int((pred & ~truth).sum())
    fn, tn = int((~pred & truth).sum()), int((~pred & ~truth).sum())
    return {
        "f1": round(2 * tp / (2 * tp + fp + fn), 2),
        "far_percent": round(100 * fp / (fp + tn), 1),
        "mar_percent": round(100 * fn / (fn + tp), 1),
    }


def evaluate(root: Path) -> dict:
    files = {g: sorted((root / "data" / g).glob("*.csv")) for g in ("valve1", "valve2", "other")}
    if not all(files.values()):
        raise SystemExit(f"SKAB not found in {root}. See: python -m smm.skab --help")
    preds: dict = {"mahalanobis": {}, "three_sigma": {}}
    truth: dict = {}
    for group, paths in files.items():
        for p in paths:
            x, y = load(p)
            score, threshold = detect(x)
            key = (group, p.stem)
            truth[key] = y[TRAIN:]
            preds["mahalanobis"][key] = (score > threshold)[TRAIN:]
            preds["three_sigma"][key] = detect_limits(x)[TRAIN:]
    splits = {
        "tuning_valve1": lambda k: k[0] == "valve1",
        "held_out_valve2_other": lambda k: k[0] != "valve1",
        "all": lambda k: True,
    }
    out: dict = {"experiments": len(truth)}
    for name, pred in preds.items():
        out[name] = {
            split: metrics(
                np.concatenate([pred[k] for k in truth if keep(k)]),
                np.concatenate([truth[k] for k in truth if keep(k)]),
            )
            for split, keep in splits.items()
        }
    return out


def plot(path: Path, out: Path) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    x, y = load(path)
    score, threshold = detect(x)
    fig, ax = plt.subplots(figsize=(9, 3.2), layout="constrained")
    ax.plot(score, color="#1f6f78", lw=1.2, label="Anomaly score")
    ax.axhline(threshold, color="#b97700", ls="--", lw=1, label="Threshold")
    ax.fill_between(
        np.arange(len(y)), 0, 1, where=y, transform=ax.get_xaxis_transform(),
        color="#c0392b", alpha=0.12, label="Labelled anomaly",
    )  # fmt: skip
    ax.axvspan(0, TRAIN, color="#888", alpha=0.10, label="Learning phase")
    ax.set(xlabel="Time (s)", ylabel="Score", title=f"Real test bench, {path.parent.name}/{path.name}")
    ax.set_yscale("log")
    ax.spines[["top", "right"]].set_visible(False)
    ax.legend(fontsize=8, loc="upper left")
    fig.savefig(out, dpi=140)


def main() -> None:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--data", type=Path, default=Path("data/skab"))
    args = ap.parse_args()
    result = evaluate(args.data)
    Path("reports/skab.json").write_text(json.dumps(result, indent=2) + "\n")
    # First held-out experiment, not a hand-picked one.
    plot(args.data / "data" / "valve2" / "0.csv", Path("assets/skab.png"))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
