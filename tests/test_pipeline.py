import asyncio
import socket

import numpy as np
import pytest
from asyncua import Client

from smm.collector import Pipeline, collect
from smm.config import load
from smm.evaluate import alarms, prepare, train
from smm.motor import Measurements
from smm.plc import State
from smm.server import NAMESPACE, PlantServer, node_id
from smm.simulation import Plant, Scenario
from smm.storage import Historian

MACHINES, _ = load()


@pytest.fixture(scope="module")
def detector():
    return train(n_train=4, n_cal=3)["mahalanobis_residuals"]


@pytest.fixture
def store(tmp_path):
    s = Historian(tmp_path / "h.db")
    yield s
    s.close()


def order(**kw):
    base = dict(
        machine="P101", time=1.0, fault="bearing_wear", evidence="", priority=2,
        minutes_left=100, tripped=0, cost=1000.0,
    )  # fmt: skip
    return base | kw


def play(pipe, scenario):
    r = prepare(scenario)
    return r, [pipe.process(s) for s in r["df"].drop(columns="severity").to_dict("records")]


def test_live_pipeline_matches_offline_and_opens_one_order(detector, store):
    pipe = Pipeline(MACHINES[0], detector, store)
    r, rows = play(pipe, Scenario(77, fault="bearing_wear", duration=4500, onset=600))
    live = np.array([rows[i]["score"] for i in r["idx"]])
    offline = detector.score(r["x"])
    np.testing.assert_allclose(live, offline)
    expected = alarms(offline > detector.threshold)
    np.testing.assert_array_equal([bool(rows[i]["anomaly"]) for i in r["idx"]], expected)
    orders = store.orders(active=True)
    assert len(orders) == 1
    assert orders.iloc[0]["fault"] == "bearing_wear" and orders.iloc[0]["tripped"] == 0
    assert orders.iloc[0]["cost"] == MACHINES[0].avoidable_cost


def test_order_is_marked_when_the_machine_trips_first(detector, store):
    pipe = Pipeline(MACHINES[0], detector, store)
    r, _ = play(pipe, Scenario(77, fault="bearing_wear", onset=600))
    assert r["df"]["trip"].iloc[-1] != 0
    active = store.active_order("P101")
    assert active["tripped"] == 1 and active["priority"] == 1
    store.set_status(active["id"], "done")
    assert store.summary()["saved"] == 0  # repaired after the breakdown: nothing was saved


def test_healthy_machine_opens_no_order(detector, store):
    play(Pipeline(MACHINES[0], detector, store), Scenario(5, duration=3600))
    assert store.orders(active=True).empty


def test_savings_need_a_confirmed_repair(store):
    store.open_order(order())
    store.open_order(order(cost=5.0))  # ignored: one active order per machine
    assert store.summary()["at_stake"] == 1000 and store.summary()["saved"] == 0
    store.set_status(store.active_order("P101")["id"], "false_alarm")
    assert store.summary()["saved"] == 0 and store.summary()["false_alarms"] == 1
    store.open_order(order())
    first = store.active_order("P101")["id"]
    store.set_status(first, "done")
    store.set_status(first, "false_alarm")  # a closed order cannot change
    assert store.summary()["saved"] == 1000 and store.summary()["confirmed"] == 1


def test_prune_keeps_the_latest_samples_of_each_machine(detector, store):
    m = dict(vars(Measurements(0, 0, 25, 25, 0)), state=0, trip=0)
    for machine in MACHINES[:2]:
        pipe = Pipeline(machine, detector, store)
        for t in range(50):
            pipe.process({**m, "time": float(t)})
    store.prune("P101", keep=10)
    assert store.samples("P101")["time"].tolist() == [float(t) for t in range(40, 50)]
    assert len(store.samples("C201")) == 50


def test_repair_restarts_a_tripped_machine():
    plant = Plant(1)
    plant.cmd.start = True
    plant.motor.set_fault("bearing_wear", 1.0)
    while plant.plc.state != State.FAULT:
        plant.step(0.1)
    plant.repair()
    for _ in range(300):
        plant.step(0.1)
    assert plant.plc.state == State.RUNNING and plant.motor.severity == 0


def test_config_rejects_unknown_machine(tmp_path):
    text = '[[scenario]]\nmachine="X"\nfault="overload"\nonset=1\nramp=1\n'
    path = tmp_path / "p.toml"
    path.write_text("machine = []\n" + text)
    with pytest.raises(ValueError):
        load(path)


def test_opcua_round_trip(detector, store):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        url = f"opc.tcp://127.0.0.1:{s.getsockname()[1]}/smm"
    machines = MACHINES[:2]
    pipes = [Pipeline(m, detector, store) for m in machines]

    async def scenario():
        server = asyncio.create_task(PlantServer(machines, endpoint=url, speedup=5).run())
        await asyncio.sleep(1.5)
        assert not server.done(), server.exception()
        async with Client(url) as client:
            ns = await client.get_namespace_index(NAMESPACE)
            start = client.get_node(node_id("P101", "CmdStart", ns))
            await start.write_value(True)
            await asyncio.wait_for(collect(url, pipes, period=0.2, max_samples=20), 30)
            assert await start.read_value() is False
            await client.get_node(node_id("P101", "EStopOk", ns)).write_value(False)
            await asyncio.sleep(0.6)
            await asyncio.wait_for(collect(url, pipes, period=0.2, max_samples=2), 30)
        server.cancel()

    asyncio.run(scenario())
    states = store.samples("P101")["state"].tolist()
    assert State.RUNNING in states and states[-1] == State.FAULT
    assert set(store.samples("C201")["state"]) == {State.IDLE}  # machines are independent
    assert "EMERGENCY_STOP" in store.events("P101")["message"].tolist()
    assert store.orders(active=True).empty  # an operator stop is not a breakdown
