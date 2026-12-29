"""Train on healthy machines, calibrate on others, test on unseen ones."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np

from .detection import Detector, Persistence, extract, rule_flags
from .diagnosis import SIGNATURES, TimeToTrip
from .motor import FAULTS
from .simulation import Scenario, run_scenario

METHODS = ("fixed_thresholds", *Detector.kinds)
LIVE_KIND = "mahalanobis_residuals"

# Disjoint seeds = different machines. "dev" was used to choose the method;
# "test" machines are only used for the published numbers.
TRAIN_SEED, CAL_SEED = 1000, 2000
SPLIT_SEEDS = {"dev": (3000, 4000), "test": (18000, 19000)}


def alarms(flags: np.ndarray) -> np.ndarray:
    p = Persistence()
    return np.array([p.update(f) for f in flags], dtype=bool)


def prepare(sc: Scenario) -> dict:
    df = run_scenario(sc)
    x, idx = extract(df)
    return {"sc": sc, "df": df, "x": x, "idx": idx}


def train(n_train: int = 12, n_cal: int = 8) -> dict[str, Detector]:
    x_train = np.vstack([prepare(Scenario(TRAIN_SEED + i))["x"] for i in range(n_train)])
    x_cal = np.vstack([prepare(Scenario(CAL_SEED + i))["x"] for i in range(n_cal)])
    out = {}
    for kind in Detector.kinds:
        det = Detector(kind).fit(x_train)
        det.calibrate(x_cal)
        out[kind] = det
    return out


def flags_for(name: str, run: dict, detectors: dict[str, Detector]) -> np.ndarray:
    if name == "fixed_thresholds":
        return rule_flags(run["x"], run["df"]["ambient"].to_numpy()[run["idx"]])
    det = detectors[name]
    return det.score(run["x"]) > det.threshold


def evaluate(
    detectors: dict[str, Detector], split: str = "test", n_healthy: int = 20, n_fault: int = 10
) -> dict:
    healthy_seed, fault_seed = SPLIT_SEEDS[split]
    healthy = [prepare(Scenario(healthy_seed + i)) for i in range(n_healthy)]
    faulty = [
        prepare(Scenario(fault_seed + 100 * f + i, fault=fault))
        for f, fault in enumerate(FAULTS[1:])
        for i in range(n_fault)
    ]
    hours = sum(len(r["x"]) for r in healthy) / 3600
    result: dict = {
        "split": split,
        "healthy_hours": round(hours, 1),
        "runs_per_fault": n_fault,
        "methods": {},
    }
    for name in METHODS:
        # A false alarm is a rising edge of the alarm on a healthy machine.
        false_alarms = 0
        for r in healthy:
            a = alarms(flags_for(name, r, detectors)).astype(int)
            false_alarms += int((np.diff(a, prepend=0) == 1).sum())
        per_fault: dict = {}
        for r in faulty:
            sc, df = r["sc"], r["df"]
            t = df["time"].to_numpy()[r["idx"]]
            a = alarms(flags_for(name, r, detectors))
            early = bool(a[t < sc.onset].any())
            hit = t[a & (t >= sc.onset)]
            tripped = bool(df["trip"].iloc[-1] != 0)
            entry = per_fault.setdefault(
                sc.fault,
                {"detected": 0, "alarm_before_onset": 0, "plc_trips": 0, "_delay": [], "_lead": []},
            )
            entry["alarm_before_onset"] += early
            entry["plc_trips"] += tripped
            if len(hit):
                entry["detected"] += 1
                entry["_delay"].append(hit[0] - sc.onset)
                if tripped:
                    entry["_lead"].append(t[-1] - hit[0])
        for e in per_fault.values():
            delay, lead = e.pop("_delay"), e.pop("_lead")
            e["median_delay_min"] = round(float(np.median(delay)) / 60, 1) if delay else None
            e["median_lead_before_trip_min"] = round(float(np.median(lead)) / 60, 1) if lead else None
        result["methods"][name] = {
            "false_alarms": false_alarms,
            "false_alarms_per_100h": round(100 * false_alarms / hours, 1),
            "faults": per_fault,
        }
    return result


def evaluate_diagnosis(detector: Detector, split: str = "test", n_fault: int = 10) -> dict:
    """Is the named cause right, and how good is the time estimate?"""
    fault_seed = SPLIT_SEEDS[split][1]
    checks = {"at_alarm": 0, "30_min_later": 1800}
    confusion = {c: {f: dict.fromkeys(SIGNATURES, 0) for f in FAULTS[1:]} for c in checks}
    errors: dict[str, list[float]] = {c: [] for c in checks}
    for f, fault in enumerate(FAULTS[1:]):
        for i in range(n_fault):
            r = prepare(Scenario(fault_seed + 100 * f + i, fault=fault))
            t = r["df"]["time"].to_numpy()[r["idx"]]
            a = alarms(detector.score(r["x"]) > detector.threshold) & (t >= r["sc"].onset)
            if not a.any():
                continue
            first = int(a.argmax())
            trend, rows = TimeToTrip(), r["df"].iloc[r["idx"]].to_dict("records")
            estimates = []
            for row in rows:
                trend.update(row)
                estimates.append(trend.estimate())
            for name, wait in checks.items():
                k = first + wait
                if k >= len(rows):
                    continue
                confusion[name][fault][detector.explain(r["x"][k]).fault] += 1
                if r["df"]["trip"].iloc[-1] and estimates[k] is not None:
                    real = (t[-1] - t[k]) / 60
                    errors[name].append(abs(estimates[k] - real))
    out = {}
    for name, table in confusion.items():
        total = sum(sum(row.values()) for row in table.values())
        right = sum(table[f][f] for f in table)
        out[name] = {
            "cases": total,
            "correct_cause": right,
            "time_estimates": len(errors[name]),
            "median_abs_error_min": round(float(np.median(errors[name])), 1) if errors[name] else None,
            "confusion": table,
        }
    return out


def plot(detectors: dict[str, Detector], path: Path) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    r = prepare(Scenario(19100, fault="cooling_failure"))
    det = detectors[LIVE_KIND]
    t = r["df"]["time"] / 60
    ts = t.to_numpy()[r["idx"]]
    fig, ax = plt.subplots(2, 1, figsize=(9, 5.5), sharex=True, layout="constrained")
    ax[0].plot(t, r["df"]["temperature"], color="#2a6fbb", lw=1)
    ax[0].axhline(85, color="#c98500", ls="--", lw=1, label="PLC warning (85 °C)")
    ax[0].axhline(100, color="#c0392b", ls="--", lw=1, label="PLC trip (100 °C)")
    ax[0].set_ylabel("Winding temperature (°C)")
    ax[1].plot(ts, det.score(r["x"]), color="#444", lw=1)
    ax[1].axhline(det.threshold, color="#c98500", ls="--", lw=1, label="Calibrated threshold")
    ax[1].set_ylabel("Anomaly score")
    ax[1].set_xlabel("Time (min)")
    first = {
        "Fixed thresholds alarm": ("fixed_thresholds", "#c98500"),
        "Residual detector alarm": (LIVE_KIND, "#1e8449"),
    }
    for label, (name, color) in first.items():
        a = alarms(flags_for(name, r, detectors)) & (ts * 60 >= 3600)
        if a.any():
            for axis in ax:
                axis.axvline(ts[a][0], color=color, lw=1.5, label=label if axis is ax[0] else None)
    for axis in ax:
        axis.axvspan(60, t.iloc[-1], color="#c0392b", alpha=0.06)
        axis.legend(loc="upper left", fontsize=8)
        axis.spines[["top", "right"]].set_visible(False)
    fig.suptitle("Cooling failure starting at 60 min (simulated)")
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, dpi=140)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--model", type=Path, default=Path("models/detector.joblib"))
    ap.add_argument("--reports", type=Path, default=Path("reports"))
    ap.add_argument("--split", choices=SPLIT_SEEDS, default="test")
    ap.add_argument("--train-only", action="store_true")
    args = ap.parse_args()
    detectors = train()
    detectors[LIVE_KIND].save(args.model)
    print(f"model saved to {args.model}")
    if args.train_only:
        return
    result = evaluate(detectors, args.split)
    result["diagnosis"] = evaluate_diagnosis(detectors[LIVE_KIND], args.split)
    args.reports.mkdir(exist_ok=True)
    (args.reports / "metrics.json").write_text(json.dumps(result, indent=2) + "\n")
    plot(detectors, Path("assets/cooling_failure.png"))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
