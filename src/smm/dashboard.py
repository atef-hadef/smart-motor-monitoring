"""Maintenance screen (Streamlit, in French): workshop, machine, work orders, validation."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from asyncua.sync import Client
from plotly.subplots import make_subplots

from smm.config import load
from smm.detection import Detector
from smm.diagnosis import ACTIONS, LABELS
from smm.motor import FAULTS
from smm.plc import Limits, State, Trip
from smm.server import ENDPOINT, NAMESPACE, node_id
from smm.storage import Historian

ROOT = Path(__file__).parents[2]
DB = Path(os.environ.get("SMM_DB", "data/historian.db"))
MODEL = Path(os.environ.get("SMM_MODEL", "models/detector.joblib"))
URL = os.environ.get("SMM_ENDPOINT", ENDPOINT)
EMBEDDED = os.environ.get("SMM_EMBEDDED") == "1"
TEAL, AMBER, RED = "#1f6f78", "#b97700", "#c0392b"
STATES = {
    State.IDLE: "À l'arrêt",
    State.STARTING: "Démarrage",
    State.RUNNING: "En marche",
    State.STOPPING: "Arrêt en cours",
    State.FAULT: "En défaut",
}
TRIPS = {
    Trip.EMERGENCY_STOP: "arrêt d'urgence",
    Trip.OVERCURRENT: "surintensité",
    Trip.OVERTEMPERATURE: "surchauffe",
    Trip.VIBRATION: "vibration excessive",
    Trip.START_TIMEOUT: "démarrage trop long",
}
URGENCY = {1: ":red[**Immédiat**]", 2: ":orange[**Aujourd'hui**]", 3: ":blue[**À planifier**]"}

st.set_page_config(page_title="Atelier | Maintenance prédictive", layout="wide")


@st.cache_resource(show_spinner="Préparation de l'atelier simulé (environ 30 s)...")
def start_embedded():
    from smm.embedded import start

    DB.unlink(missing_ok=True)
    return start(DB, MODEL)


if EMBEDDED:
    start_embedded()

MACHINES = {m.id: m for m in load()[0]}


@st.cache_resource
def threshold() -> float:
    return Detector.load(MODEL).threshold


def money(value: float) -> str:
    return f"{value:,.0f} TND".replace(",", " ")


def duration(minutes: float | None) -> str:
    if minutes is None or pd.isna(minutes):
        return "non estimable"
    if minutes < 1:
        return "arrêtée"
    return f"≈ {minutes:.0f} min" if minutes < 90 else f"≈ {minutes / 60:.1f} h".replace(".", ",")


def write(machine: str, **values) -> bool:
    """Write OPC UA nodes, like an HMI does."""
    try:
        with Client(URL) as client:
            ns = client.get_namespace_index(NAMESPACE)
            for name, value in values.items():
                client.get_node(node_id(machine, name, ns)).write_value(value)
    except Exception as exc:  # any link failure must be shown to the operator
        st.error(f"Automate injoignable : {type(exc).__name__}")
        return False
    return True


def query(method: str, *args, **kwargs):
    store = Historian(DB)
    try:
        return getattr(store, method)(*args, **kwargs)
    finally:
        store.close()


def set_status(order: dict, status: str) -> None:
    # On the simulated plant, finishing the job also repairs the motor.
    if status == "done" and not write(order["machine"], SimRepair=True):
        return
    query("set_status", order["id"], status)


@st.fragment(run_every=2)
def workshop() -> None:
    latest, orders, total = query("latest"), query("orders", active=True), query("summary")
    if latest.empty:
        st.info("En attente des premières mesures...")
        return
    by_machine = {o["machine"]: o for o in orders.to_dict("records")}
    running = int((latest["state"] == State.RUNNING).sum())
    cols = st.columns(4)
    cols[0].metric("Machines en marche", f"{running} / {len(MACHINES)}")
    cols[1].metric("Interventions ouvertes", total["active"])
    cols[2].metric("Coût évitable en jeu", money(total["at_stake"]))
    cols[3].metric("Coût évité (confirmé)", money(total["saved"]))
    if orders.empty:
        st.success("Aucune anomalie dans l'atelier.")
    else:
        top = orders.iloc[0]
        st.warning(
            f"**À traiter en premier : {MACHINES[top['machine']].name}.** "
            f"{LABELS[top['fault']]}. {ACTIONS[top['fault']]}"
        )
    grid = st.columns(3)
    rows = {r["machine"]: r for r in latest.to_dict("records")}
    for i, (mid, machine) in enumerate(MACHINES.items()):
        r, order = rows.get(mid), by_machine.get(mid)
        with grid[i % 3].container(border=True):
            st.markdown(f"**{machine.name}** · {mid}")
            if r is None:
                st.caption("Aucune donnée")
                continue
            if r["state"] == State.FAULT:
                st.markdown(f":red[**En défaut**] : {TRIPS[Trip(r['trip'])]}")
            elif order:
                st.markdown(f":orange[**Alerte**] : {LABELS[order['fault']].lower()}")
            elif r["state"] == State.RUNNING:
                st.markdown(":green[**Normal**]")
            else:
                st.markdown(STATES[State(r["state"])])
            st.caption(f"{r['current']:.1f} A · {r['temperature']:.0f} °C · {r['vibration']:.2f} mm/s")
            left = duration(order["minutes_left"]) if order else "aucune dérive"
            st.caption(f"Avant arrêt automate : {left}")


@st.fragment(run_every=2)
def trends(mid: str) -> None:
    df, events, lim = query("samples", mid), query("events", mid), Limits()
    if df.empty:
        st.info("En attente des premières mesures...")
        return
    last = df.iloc[-1]
    cols = st.columns(5)
    cols[0].metric("État", STATES[State(int(last["state"]))])
    cols[1].metric("Courant", f"{last['current']:.1f} A")
    cols[2].metric("Bobinage", f"{last['temperature']:.1f} °C")
    cols[3].metric("Vibration", f"{last['vibration']:.2f} mm/s")
    score = last["score"]
    cols[4].metric("Score d'anomalie", "n/d" if pd.isna(score) else f"{score:.1f}")
    fig = make_subplots(
        rows=2,
        cols=2,
        shared_xaxes=True,
        vertical_spacing=0.14,
        horizontal_spacing=0.07,
        subplot_titles=("Courant (A)", "Température bobinage (°C)", "Vibration (mm/s)", "Score"),
    )
    panels = (
        ("current", 1, 1, lim.current_warn, lim.current_trip),
        ("temperature", 1, 2, lim.temperature_warn, lim.temperature_trip),
        ("vibration", 2, 1, lim.vibration_warn, lim.vibration_trip),
        ("score", 2, 2, threshold(), None),
    )
    x = df["time"] / 60
    for col, r, c, warn, trip in panels:
        y = pd.to_numeric(df[col])
        fig.add_trace(go.Scatter(x=x, y=y, line={"color": TEAL, "width": 1.5}), row=r, col=c)
        fig.add_hline(y=warn, line={"color": AMBER, "dash": "dash", "width": 1}, row=r, col=c)
        if trip:
            fig.update_yaxes(range=[0, trip * 1.15], row=r, col=c)
            fig.add_hline(y=trip, line={"color": RED, "dash": "dash", "width": 1}, row=r, col=c)
    fig.update_xaxes(title_text="Temps process (min)", row=2)
    fig.update_layout(height=480, showlegend=False, margin={"l": 10, "r": 10, "t": 30, "b": 10})
    st.plotly_chart(fig, width="stretch", key=f"trend-{mid}")
    st.caption("Pointillés : orange = seuil d'alerte, rouge = arrêt par l'automate.")
    view = events.assign(minute=(events["time"] / 60).round(1))[["minute", "kind", "message"]]
    view.columns = ["Minute", "Type", "Message"]
    st.dataframe(view, hide_index=True, width="stretch", height=240)


@st.fragment(run_every=2)
def work_orders() -> None:
    orders = query("orders", active=True).to_dict("records")
    if not orders:
        st.success("Aucune intervention en attente.")
    for o in orders:
        machine = MACHINES[o["machine"]]
        with st.container(border=True):
            left, right = st.columns([3, 1])
            left.markdown(f"{URGENCY[o['priority']]} · **{machine.name}** · {LABELS[o['fault']]}")
            left.markdown(f"Constat : {o['evidence']}")
            left.markdown(f"Action : {ACTIONS[o['fault']]}")
            left.caption(f"Temps avant arrêt automate : {duration(o['minutes_left'])}")
            if o["tripped"]:
                right.metric("Panne survenue", "trop tard")
            else:
                right.metric("Coût évitable", money(o["cost"]))
            b = st.columns(3)
            if o["status"] == "open":
                b[0].button(
                    "Prendre en charge", key=f"go{o['id']}", on_click=set_status,
                    args=(o, "in_progress"), width="stretch",
                )  # fmt: skip
            else:
                b[0].markdown(":blue[Technicien sur place]")
            b[1].button(
                "Réparation terminée", key=f"ok{o['id']}", on_click=set_status,
                args=(o, "done"), width="stretch", type="primary",
            )  # fmt: skip
            b[2].button(
                "Fausse alerte", key=f"no{o['id']}", on_click=set_status,
                args=(o, "false_alarm"), width="stretch",
            )  # fmt: skip
    total, closed = query("summary"), query("orders", active=False)
    judged = total["confirmed"] + total["false_alarms"]
    if judged:
        st.subheader("Historique")
        st.caption(
            f"{total['confirmed']} alerte(s) confirmée(s) sur {judged} jugée(s) par les techniciens."
        )
        closed["machine"] = closed["machine"].map(lambda m: MACHINES[m].name)
        closed["fault"] = closed["fault"].map(LABELS)
        closed["status"] = closed["status"].map({"done": "Réparée", "false_alarm": "Fausse alerte"})
        closed["tripped"] = closed["tripped"].map({0: "avant la panne", 1: "après la panne"})
        view = closed[["machine", "fault", "status", "tripped", "closed"]]
        view.columns = ["Machine", "Cause", "Résultat", "Moment", "Clôture (UTC)"]
        st.dataframe(view, hide_index=True, width="stretch")


def machine_page() -> None:
    mid = st.selectbox("Machine", MACHINES, format_func=lambda m: f"{MACHINES[m].name} ({m})")
    with st.expander("Commandes et injection de panne (simulation)"):
        cols = st.columns(5)
        actions = {
            "Marche": {"CmdStart": True},
            "Arrêt": {"CmdStop": True},
            "Acquitter": {"CmdReset": True},
            "Arrêt d'urgence": {"EStopOk": False},
            "Réarmer l'urgence": {"EStopOk": True},
        }
        for col, (label, values) in zip(cols, actions.items(), strict=True):
            if col.button(label, width="stretch") and write(mid, **values):
                st.toast("Commande envoyée")
        a, b, c = st.columns([2, 2, 1], vertical_alignment="bottom")
        fault = a.selectbox("Panne", FAULTS, format_func=lambda f: LABELS.get(f, "Aucune"))
        severity = b.slider("Gravité", 0.0, 1.0, 0.3, 0.05)
        if c.button("Injecter", width="stretch") and write(
            mid, SimFault=fault, SimSeverity=float(severity)
        ):
            st.toast("Panne injectée")
    trends(mid)


def validation_page() -> None:
    skab = json.loads((ROOT / "reports" / "skab.json").read_text())
    sim = json.loads((ROOT / "reports" / "metrics.json").read_text())
    st.subheader("Sur un banc d'essai réel (moteur et pompe)")
    names = {"mahalanobis": "Méthode du projet", "three_sigma": "Seuils à 3 écarts-types"}
    rows = [
        {
            "Méthode": label,
            "F1 (toutes)": skab[key]["all"]["f1"],
            "F1 (hors réglage)": skab[key]["held_out_valve2_other"]["f1"],
            "Fausses alarmes (%)": skab[key]["all"]["far_percent"],
            "Anomalies manquées (%)": skab[key]["all"]["mar_percent"],
        }
        for key, label in names.items()
    ]
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
    st.caption(f"Jeu de données public SKAB, {skab['experiments']} expériences, une mesure par seconde.")
    st.image(str(ROOT / "assets" / "skab.png"))
    st.subheader("Sur l'atelier simulé")
    labels = {"fixed_thresholds": "Seuils fixes", "mahalanobis_residuals": "Méthode du projet"}
    rows = []
    for key, label in labels.items():
        m = sim["methods"][key]
        delays = {LABELS[f]: v["median_delay_min"] for f, v in m["faults"].items()}
        rows.append({"Délai médian (min)": label, **delays, "Fausses alarmes": m["false_alarms"]})
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")


st.title("Atelier")
st.caption("Atelier simulé, coûts fictifs. Quelle machine réparer en premier ?")
tabs = st.tabs(["Vue d'ensemble", "Machine", "Interventions", "Validation"])
with tabs[0]:
    workshop()
with tabs[1]:
    machine_page()
with tabs[2]:
    work_orders()
with tabs[3]:
    validation_page()
