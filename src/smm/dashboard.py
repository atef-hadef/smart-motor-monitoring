"""Supervision screen (Streamlit): state, trends, alarm journal, commands."""

from __future__ import annotations

import os

import plotly.graph_objects as go
import streamlit as st
from asyncua.sync import Client
from plotly.subplots import make_subplots

from smm.detection import Detector
from smm.motor import FAULTS
from smm.plc import Limits, State, Trip
from smm.server import ENDPOINT, NAMESPACE, node_id
from smm.storage import Historian

DB = os.environ.get("SMM_DB", "data/historian.db")
MODEL = os.environ.get("SMM_MODEL", "models/detector.joblib")
URL = os.environ.get("SMM_ENDPOINT", ENDPOINT)
BLUE, AMBER, RED = "#2a6fbb", "#b97700", "#c0392b"

st.set_page_config(page_title="Smart Motor Monitoring", layout="wide")


@st.cache_resource
def threshold() -> float:
    return Detector.load(MODEL).threshold


def write(**values) -> None:
    """Write OPC UA nodes, like an HMI does."""
    try:
        with Client(URL) as client:
            ns = client.get_namespace_index(NAMESPACE)
            for name, value in values.items():
                client.get_node(node_id(name, ns)).write_value(value)
        st.toast("Command sent")
    except Exception as exc:  # any link failure must be shown to the operator
        st.error(f"PLC unreachable: {type(exc).__name__}")


with st.sidebar:
    st.header("Commands")
    a, b, c = st.columns(3)
    if a.button("Start", width="stretch"):
        write(CmdStart=True)
    if b.button("Stop", width="stretch"):
        write(CmdStop=True)
    if c.button("Reset", width="stretch"):
        write(CmdReset=True)
    if st.button("Emergency stop", type="primary", width="stretch"):
        write(EStopOk=False)
    if st.button("Release emergency stop", width="stretch"):
        write(EStopOk=True)
    st.header("Fault injection")
    st.caption("Simulation only")
    fault = st.selectbox("Fault", FAULTS, format_func=lambda f: f.replace("_", " "))
    severity = st.slider("Severity", 0.0, 1.0, 0.3, 0.05)
    if st.button("Apply", width="stretch"):
        write(SimFault=fault, SimSeverity=float(severity))

st.title("Motor M1")


@st.fragment(run_every=2)
def live() -> None:
    store = Historian(DB)
    df, events = store.samples(), store.events()
    store.close()
    if df.empty:
        st.info("No data yet. Is the collector running?")
        return
    last, lim = df.iloc[-1], Limits()
    state = State(int(last["state"]))
    if state == State.FAULT:
        st.error(f"FAULT: {Trip(int(last['trip'])).name.replace('_', ' ')}")
    elif last["anomaly"]:
        early = events[events["kind"] == "anomaly"]
        st.warning(early.iloc[0]["message"] if len(early) else "Early warning")
    else:
        st.success(f"{state.name}: no anomaly")
    cols = st.columns(5)
    cols[0].metric("Speed", f"{last['speed']:.0f} rpm")
    cols[1].metric("Current", f"{last['current']:.1f} A")
    cols[2].metric("Winding", f"{last['temperature']:.1f} °C")
    cols[3].metric("Vibration", f"{last['vibration']:.2f} mm/s")
    score = last["score"]
    cols[4].metric("Anomaly score", "n/a" if score is None or score != score else f"{score:.1f}")

    fig = make_subplots(
        rows=2, cols=2, shared_xaxes=True, vertical_spacing=0.14, horizontal_spacing=0.07,
        subplot_titles=("Current (A)", "Winding temperature (°C)", "Vibration (mm/s)", "Anomaly score"),
    )  # fmt: skip
    panels = (
        ("current", 1, 1, lim.current_warn, lim.current_trip),
        ("temperature", 1, 2, lim.temperature_warn, lim.temperature_trip),
        ("vibration", 2, 1, lim.vibration_warn, lim.vibration_trip),
        ("score", 2, 2, threshold(), None),
    )
    x = df["time"] / 60
    for col, r, c, warn, trip in panels:
        fig.add_trace(go.Scatter(x=x, y=df[col], line={"color": BLUE, "width": 1.5}), row=r, col=c)
        fig.add_hline(y=warn, line={"color": AMBER, "dash": "dash", "width": 1}, row=r, col=c)
        if trip:
            fig.update_yaxes(range=[0, trip * 1.1], row=r, col=c)
            fig.add_hline(y=trip, line={"color": RED, "dash": "dash", "width": 1}, row=r, col=c)
    fig.update_xaxes(title_text="Process time (min)", row=2)
    fig.update_layout(height=520, showlegend=False, margin={"l": 10, "r": 10, "t": 30, "b": 10})
    st.plotly_chart(fig, width="stretch")
    st.caption("Dashed lines: amber = warning, red = PLC trip.")
    st.subheader("Alarm journal")
    view = events.assign(minute=(events["time"] / 60).round(1))[["minute", "kind", "message"]]
    st.dataframe(view, hide_index=True, width="stretch")


live()
