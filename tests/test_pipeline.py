import asyncio
import socket

import numpy as np
import pytest
from asyncua import Client

from smm.collector import Pipeline, collect
from smm.evaluate import alarms, prepare, train
from smm.plc import State
from smm.server import NAMESPACE, PlantServer, node_id
from smm.simulation import Scenario
from smm.storage import Historian


@pytest.fixture(scope="module")
def detector():
    return train(n_train=4, n_cal=3)["mahalanobis_residuals"]


def test_live_pipeline_matches_offline_evaluation(detector, tmp_path):
    r = prepare(Scenario(77, fault="bearing_wear", duration=4500, onset=600))
    store = Historian(tmp_path / "h.db")
    pipe = Pipeline(detector, store)
    rows = [pipe.process(s) for s in r["df"].drop(columns="severity").to_dict("records")]
    live = np.array([rows[i]["score"] for i in r["idx"]])
    offline = detector.score(r["x"])
    np.testing.assert_allclose(live, offline)
    expected = alarms(offline > detector.threshold)
    assert expected.any()
    np.testing.assert_array_equal([bool(rows[i]["anomaly"]) for i in r["idx"]], expected)
    message = store.events().query("kind == 'anomaly'").iloc[-1]["message"]
    assert "vibration" in message


def test_opcua_round_trip(detector, tmp_path):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        url = f"opc.tcp://127.0.0.1:{s.getsockname()[1]}/smm"

    async def scenario():
        task = asyncio.create_task(PlantServer(url, seed=1, speedup=5).run())
        await asyncio.sleep(1.5)
        async with Client(url) as client:
            ns = await client.get_namespace_index(NAMESPACE)
            await client.get_node(node_id("CmdStart", ns)).write_value(True)
            store = Historian(tmp_path / "live.db")
            pipe = Pipeline(detector, store)
            await asyncio.wait_for(collect(url, pipe, period=0.2, max_samples=20), 30)
            assert await client.get_node(node_id("CmdStart", ns)).read_value() is False
            await client.get_node(node_id("EStopOk", ns)).write_value(False)
            await asyncio.sleep(0.6)
            await asyncio.wait_for(collect(url, pipe, period=0.2, max_samples=2), 30)
        task.cancel()
        return store

    store = asyncio.run(scenario())
    states = store.samples()["state"].tolist()
    assert State.RUNNING in states and states[-1] == State.FAULT
    assert "PLC trip: EMERGENCY_STOP" in store.events()["message"].tolist()
