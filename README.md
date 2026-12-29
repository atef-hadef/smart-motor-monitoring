# Smart Motor Monitoring

**From PLC to machine learning: a virtual controller runs an electric motor, publishes it over OPC UA, and a detector warns about faults before the PLC trips.**

[Version française](README.fr.md) · [Guide de compréhension (FR)](docs/GUIDE_FR.md)

![Dashboard with an early warning](assets/dashboard.png)

> All data is **simulated**. No physical motor or PLC was used.

## Architecture

```mermaid
flowchart LR
    M["Motor model<br/>7.5 kW, 4 faults"] <--> P["Virtual PLC<br/>state machine, protections"]
    P <-->|OPC UA| C["Collector"]
    C --> D["Residual detector"]
    D --> H[("SQLite historian")]
    H --> S["Streamlit supervision"]
    S -->|commands, OPC UA| P
```

| Layer | File |
|---|---|
| Motor physics and faults | `src/smm/motor.py` |
| PLC logic (Python twin) | `src/smm/plc.py` |
| PLC logic (IEC 61131-3 Structured Text) | `plc/FB_MotorControl.st` |
| OPC UA server | `src/smm/server.py` |
| OPC UA client, scoring, alarm journal | `src/smm/collector.py` |
| Features and detectors | `src/smm/detection.py` |
| Training and evaluation | `src/smm/evaluate.py` |
| Supervision screen | `src/smm/dashboard.py` |

## Results

Test set: 40 faulty runs (10 per fault) and 59.3 h of healthy operation, on machines never used for training, calibration or method selection. Each fault grows from 0 to severe in 90 minutes.

| Method | Faults detected | Median delay: bearing | cooling | overload | phase imbalance | False alarms (59.3 h healthy) |
|---|---|---|---|---|---|---|
| Fixed warning limits | 40/40 | 32.4 min | 45.4 min | 50.9 min | 76.8 min | 0 |
| Isolation Forest, raw signals | 7/40 | not detected | not detected | 52.7 min | 109.8 min | 0 |
| Isolation Forest, residuals | 25/40 | 34.3 min | 26.7 min | 21.6 min | 34.6 min | 1 |
| **Mahalanobis distance, residuals** | **40/40** | **9.1 min** | **22.2 min** | **42.8 min** | **11.0 min** | **3** |

Delays only count detected runs, so the Isolation Forest medians cover a few cases. The chosen detector also raised an alarm before the fault began in 4 of the 40 faulty runs.

**Takeaways**

- Earlier warnings come at a price: 3 false alarms, against 0 for fixed limits. Both are useful, so the PLC limits stay active.
- Isolation Forest did worse than simple limits. Its score saturates outside the training range, exactly where faults are.
- The gain comes from the features: the detector looks at what the load does **not** explain.

![Cooling failure example](assets/cooling_failure.png)

Here the winding is only at 60 °C when the detector reacts. That is normal in absolute terms, but too hot for the current load.

## Run it

Python 3.11 or later.

```bash
git clone https://github.com/atef-hadef/smart-motor-monitoring.git
cd smart-motor-monitoring
python -m venv .venv
.venv\Scripts\activate          # Windows. Linux/macOS: source .venv/bin/activate
pip install -e ".[dev]"
python -m smm.demo              # trains the detector on first run, then opens the dashboard
```

Press **Start**, wait about 30 s for the detector to arm, then inject a fault. The demo runs 5 times faster than real time.

```bash
python -m smm.evaluate          # reproduces reports/metrics.json (about 1 min)
pytest                          # 21 tests
```

## Design choices

- **Safety stays in the PLC.** Machine learning only warns. Trips, the emergency stop and the reset interlock are deterministic.
- **Fail-safe emergency stop.** The input is normally closed, so a cut wire stops the motor.
- **One feature code path.** Offline evaluation and the live collector share the same class, and a test checks that their scores match.
- **Healthy data only.** Training needs no fault example, which matches what a factory usually has.
- **Split by machine.** Train, calibration, development and test runs use different simulated machines.

## Limits

- The features fit the simulator's thermal behaviour well. Performance on a real motor would be lower and must be measured.
- The Structured Text block is checked by a parser and its limits are compared with the Python twin. It has **not** been run in CODESYS or TIA Portal yet.
- The OPC UA server has no authentication or encryption and listens on localhost only. A plant deployment needs certificates and user roles.
- The software emergency stop is a demonstration. A real one is hard-wired and certified.

## Related

[industrial-pdm-copilot](https://github.com/atef-hadef/industrial-pdm-copilot): remaining useful life prediction with an LSTM on NASA C-MAPSS.

MIT License.
