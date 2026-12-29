"""OPC UA server exposing the virtual PLC, as a real controller would."""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import logging

from asyncua import Server, ua

from .motor import FAULTS
from .simulation import Plant

ENDPOINT = "opc.tcp://127.0.0.1:4840/smm"
NAMESPACE = "urn:smart-motor-monitoring"
MEASUREMENTS = ("Speed", "Current", "Temperature", "Ambient", "Vibration")
SCAN = 0.1  # s, PLC cycle
PUBLISH = 0.2  # s, wall-clock refresh of the OPC UA nodes
log = logging.getLogger("smm.server")


def node_id(name: str, ns: int) -> ua.NodeId:
    return ua.NodeId(f"Motor.{name}", ns)


class PlantServer:
    def __init__(self, endpoint: str = ENDPOINT, seed: int = 9100, speedup: float = 1.0) -> None:
        self.endpoint, self.speedup = endpoint, speedup
        self.plant = Plant(seed)
        self.server = Server()
        self.nodes: dict = {}
        self._backlog = 0.0

    async def setup(self) -> None:
        await self.server.init()
        self.server.set_endpoint(self.endpoint)
        self.server.set_server_name("Smart Motor Virtual PLC")
        # Local demo only: no encryption or authentication (see README, Limits).
        self.server.set_security_policy([ua.SecurityPolicyType.NoSecurity])
        ns = await self.server.register_namespace(NAMESPACE)
        motor = await self.server.nodes.objects.add_object_with_id(
            ua.NodeId("Motor", ns), ua.QualifiedName("Motor", ns)
        )

        async def add(name: str, value, vtype: ua.VariantType, writable: bool = False) -> None:
            node = await motor.add_variable_with_id(
                node_id(name, ns), ua.QualifiedName(name, ns), ua.Variant(value, vtype)
            )
            if writable:
                await node.set_writable()
            self.nodes[name] = node

        for name in MEASUREMENTS:
            await add(name, 0.0, ua.VariantType.Double)
        await add("State", 0, ua.VariantType.Int32)
        await add("Trip", 0, ua.VariantType.Int32)
        await add("Time", 0.0, ua.VariantType.Double)  # process time, also a heartbeat
        for name in ("Start", "Stop", "Reset"):
            await add(f"Cmd{name}", False, ua.VariantType.Boolean, writable=True)
        await add("EStopOk", True, ua.VariantType.Boolean, writable=True)
        await add("SpeedRef", self.plant.cmd.speed_ref, ua.VariantType.Double, writable=True)
        # Simulation only: a real PLC has no such nodes.
        await add("SimFault", "none", ua.VariantType.String, writable=True)
        await add("SimSeverity", 0.0, ua.VariantType.Double, writable=True)

    async def _read_commands(self) -> None:
        cmd = self.plant.cmd
        for name, attr in (("CmdStart", "start"), ("CmdStop", "stop"), ("CmdReset", "reset")):
            if await self.nodes[name].read_value():
                setattr(cmd, attr, True)
                await self.nodes[name].write_value(False)  # acknowledge the push button
        cmd.estop_ok = await self.nodes["EStopOk"].read_value()
        cmd.speed_ref = await self.nodes["SpeedRef"].read_value()
        fault = await self.nodes["SimFault"].read_value()
        if fault in FAULTS:
            self.plant.motor.set_fault(fault, await self.nodes["SimSeverity"].read_value())
        else:
            log.warning("ignored unknown fault %r", fault)
            await self.nodes["SimFault"].write_value("none")

    async def cycle(self) -> None:
        await self._read_commands()
        self._backlog += PUBLISH * self.speedup
        while self._backlog >= SCAN - 1e-9:
            self.plant.step(SCAN)
            self._backlog -= SCAN
        m, plc = self.plant.last, self.plant.plc
        values = (m.speed, m.current, m.temperature, m.ambient, m.vibration)
        for name, value in zip(MEASUREMENTS, values, strict=True):
            await self.nodes[name].write_value(float(value))
        await self.nodes["State"].write_value(int(plc.state), ua.VariantType.Int32)
        await self.nodes["Trip"].write_value(int(plc.trip), ua.VariantType.Int32)
        await self.nodes["Time"].write_value(float(self.plant.motor.time))

    async def run(self) -> None:
        await self.setup()
        async with self.server:
            log.info("OPC UA server on %s (x%g)", self.endpoint, self.speedup)
            loop = asyncio.get_running_loop()
            deadline = loop.time()
            while True:
                await self.cycle()
                deadline = max(deadline + PUBLISH, loop.time())
                await asyncio.sleep(deadline - loop.time())


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--endpoint", default=ENDPOINT)
    ap.add_argument("--seed", type=int, default=9100, help="which simulated machine to run")
    ap.add_argument("--speedup", type=float, default=1.0, help="process seconds per real second")
    args = ap.parse_args()
    if args.speedup <= 0:
        ap.error("--speedup must be positive")
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(name)s %(message)s")
    log.setLevel(logging.INFO)
    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(PlantServer(args.endpoint, args.seed, args.speedup).run())


if __name__ == "__main__":
    main()
