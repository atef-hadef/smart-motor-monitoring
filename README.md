# Smart Motor Monitoring

**Predictive maintenance for small factories: which machine should we fix first, and what does waiting cost?**

[Version française](README.fr.md) · [Guide de compréhension (FR)](docs/GUIDE_FR.md)

![Workshop overview](assets/dashboard.png)

## The problem

Small factories often repair motors after they stop. Fixed alarm limits warn late, and a raw anomaly score does not tell a technician what to do.

This project covers the whole chain, from the PLC to the repair:

1. **Detect** a drift before the PLC limits react.
2. **Explain** the probable cause and the action to take.
3. **Prioritise** by urgency and avoidable cost.
4. **Learn from the field:** each alert ends as "repaired" or "false alarm", and savings only count confirmed repairs.

## Results

### On a real test bench

[SKAB](https://github.com/waico/SKAB) is a public dataset recorded on a physical motor and pump, with 34 labelled experiments.

| Method | F1 | False alarm rate | Missed anomaly rate |
|---|---|---|---|
| **This project** | **0.83** | 21.8 % | 16.3 % |
| Best F1 on the public leaderboard (Conv-AE, MSET) | 0.78 | 13.6 % / 39.7 % | 28.0 % / 14.1 % |
| 3-sigma limits, same smoothing | 0.76 | 62.8 % | 5.2 % |
| Isolation Forest (leaderboard) | 0.29 | 2.6 % | 82.9 % |

Settings were chosen on the 16 `valve1` experiments. On the 18 others, F1 is **0.80**, with 28.4 % false alarms. Leaderboard figures come from the SKAB README and were not re-run here.

This checks the detection principle (smoothing, then Mahalanobis distance to healthy data). It uses the bench's own signals, not the simulator's motor-specific features.

![Score on a held-out experiment](assets/skab.png)

### On the simulated workshop

40 faulty runs and 59.3 h of healthy operation, on simulated machines never used for training or tuning. Each fault grows for 90 minutes.

| Median detection delay | Bearing wear | Cooling failure | Overload | Phase imbalance | False alarms |
|---|---|---|---|---|---|
| Fixed warning limits | 33.4 min | 53.4 min | 54.7 min | 73.8 min | 0 |
| **This project** | **10.8 min** | **22.3 min** | 54.6 min | **7.2 min** | 0 |

- Both methods detect 40/40 faults. The detector is earlier on three faults and brings **nothing on overload**.
- Zero false alarms here is partly luck: the development set, same size, had one.
- The named cause is right in **38 of 40** cases at the time of the alarm.
- The time left before a PLC stop is a rough guide: available in 24 of 40 cases, with a median error of 21 minutes.

![Work orders](assets/work_orders.png)

## Architecture

```mermaid
flowchart LR
    subgraph Workshop
    M["6 motors<br/>4 fault types"] <--> P["6 virtual PLCs<br/>protections"]
    end
    P <-->|OPC UA| C["Collector"]
    C --> D["Detection"] --> G["Diagnosis<br/>and time left"] --> W["Work orders<br/>priority, cost"]
    C --> H[("SQLite historian")]
    W --> H --> S["Maintenance screen"]
    S -->|commands, OPC UA| P
```

| Role | File |
|---|---|
| Machines, costs, demo scenario | `config/plant.toml` |
| Motor physics and faults | `src/smm/motor.py` |
| PLC logic: Python twin, Structured Text | `src/smm/plc.py`, `plc/FB_MotorControl.st` |
| OPC UA server and client | `src/smm/server.py`, `src/smm/collector.py` |
| Detection, diagnosis, time left | `src/smm/detection.py`, `src/smm/diagnosis.py` |
| Historian and work orders | `src/smm/storage.py` |
| Screen (in French) | `src/smm/dashboard.py` |
| Evaluation: simulated, real | `src/smm/evaluate.py`, `src/smm/skab.py` |

## Run it

Python 3.11 or later.

```bash
git clone https://github.com/atef-hadef/smart-motor-monitoring.git
cd smart-motor-monitoring
python -m venv .venv
.venv\Scripts\activate          # Windows. Linux/macOS: source .venv/bin/activate
pip install -e ".[dev]"
python -m smm.demo
```

The six motors start on their own, 5 times faster than real time. The first alert appears after 3 to 4 minutes. To run everything in a single process, use `streamlit run streamlit_app.py`.

Reproduce the results:

```bash
python -m smm.evaluate                                             # simulated workshop
git clone --depth 1 https://github.com/waico/SKAB data/skab        # real data, GPL-3.0
python -m smm.skab
pytest
```

## Design choices

- **Safety stays in the PLC.** The detector only advises. Trips, emergency stop and reset are deterministic.
- **Residuals, not raw values.** 60 °C can be normal under heavy load and abnormal under light load.
- **Healthy data only.** No fault example is needed for training, which is what a small factory has.
- **Simple model first.** Isolation Forest was tested and did worse: its score saturates outside the training range.
- **One feature code path.** A test checks that live scores equal offline scores.
- **Split by machine.** Training, calibration, development and test never share a machine.

## Limits

- The workshop and its costs are simulated. Real savings must be measured on site.
- A false alarm rate of about 20 % of the time on the real bench is too high for direct use. A factory needs longer healthy recordings and its own calibration.
- The Structured Text block is checked by a parser and compared with the Python twin. It has **not** been run in CODESYS or TIA Portal yet.
- OPC UA runs without authentication or encryption, on localhost only.
- The software emergency stop is a demonstration. A real one is hard-wired and certified.

## References

- Katser and Kozitsin, *Skoltech Anomaly Benchmark (SKAB)*, Kaggle, 2020, doi:10.34740/KAGGLE/DSV/1693952
- Related project: [industrial-pdm-copilot](https://github.com/atef-hadef/industrial-pdm-copilot), remaining useful life with an LSTM on NASA C-MAPSS

MIT License.
