"""OPC UA server exposing one virtual PLC per machine."""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import logging

from asyncua import Server, ua

from .config import FaultPlan, Machine, load
from .motor import FAULTS, NOMINAL_SPEED_RPM
from .simulation import Plant

ENDPOINT = "opc.tcp://127.0.0.1:4840/smm"
NAMESPACE = "urn:smart-motor-monitoring"
MEASUREMENTS = ("Speed", "Current", "Temperature", "Ambient", "Vibration", "Unbalance")
SCAN = 0.1  # s, PLC cycle
PUBLISH = 0.2  # s, wall-clock refresh of the OPC UA nodes
MAX_SPEEDUP = 5.0  # beyond this, 1 Hz sampling would miss refreshes
log = logging.getLogger("smm.server")


def node_id(machine: str, name: str, ns: int) -> ua.NodeId:
    return ua.NodeId(f"{machine}.{name}", ns)


class Station:
    """One machine: its plant and its OPC UA nodes."""

    def __init__(self, machine: Machine, plan: FaultPlan | None) -> None:
        self.machine, self.plan = machine, plan
        self.plant = Plant(machine.seed)
        self.nodes: dict = {}

    async def setup(self, server: Server, ns: int) -> None:
        mid = self.machine.id
        parent = await server.nodes.objects.add_object_with_id(
            ua.NodeId(mid, ns), ua.QualifiedName(mid, ns)
        )

        async def add(name: str, value, vtype: ua.VariantType, writable: bool = False) -> None:
            node = await parent.add_variable_with_id(
                node_id(mid, name, ns), ua.QualifiedName(name, ns), ua.Variant(value, vtype)
            )
            if writable:
                await node.set_writable()
            self.nodes[name] = node

        for name in MEASUREMENTS:
            await add(name, 0.0, ua.VariantType.Double)
        await add("State", 0, ua.VariantType.Int32)
        await add("Trip", 0, ua.VariantType.Int32)
        await add("Time", 0.0, ua.VariantType.Double)  # process time, also a heartbeat
        for name in ("CmdStart", "CmdStop", "CmdReset"):
            await add(name, False, ua.VariantType.Boolean, writable=True)
        await add("EStopOk", True, ua.VariantType.Boolean, writable=True)
        await add("SpeedRef", NOMINAL_SPEED_RPM, ua.VariantType.Double, writable=True)
        # Simulation only: a real PLC has no such nodes.
        await add("SimFault", "", ua.VariantType.String, writable=True)
        await add("SimSeverity", 0.0, ua.VariantType.Double, writable=True)
        await add("SimRepair", False, ua.VariantType.Boolean, writable=True)

    async def _take(self, name: str) -> bool:
        """Read a push button and acknowledge it."""
        pressed = await self.nodes[name].read_value()
        if pressed:
            await self.nodes[name].write_value(False)
        return pressed

    async def read_commands(self) -> None:
        cmd, motor = self.plant.cmd, self.plant.motor
        cmd.start = await self._take("CmdStart") or cmd.start
        cmd.stop = await self._take("CmdStop") or cmd.stop
        cmd.reset = await self._take("CmdReset") or cmd.reset
        cmd.estop_ok = await self.nodes["EStopOk"].read_value()
        cmd.speed_ref = await self.nodes["SpeedRef"].read_value()
        if await self._take("SimRepair"):
            self.plan = None
            await self.nodes["SimFault"].write_value("")
            self.plant.repair()
        fault = await self.nodes["SimFault"].read_value()
        if fault in FAULTS:  # manual injection overrides the scenario
            self.plan = None
            motor.set_fault(fault, await self.nodes["SimSeverity"].read_value())
        elif self.plan and motor.time >= self.plan.onset:
            motor.set_fault(self.plan.fault, (motor.time - self.plan.onset) / self.plan.ramp)

    async def publish(self) -> None:
        m, plc = self.plant.last, self.plant.plc
        values = (m.speed, m.current, m.temperature, m.ambient, m.vibration, m.unbalance)
        for name, value in zip(MEASUREMENTS, values, strict=True):
            await self.nodes[name].write_value(float(value))
        await self.nodes["State"].write_value(int(plc.state), ua.VariantType.Int32)
        await self.nodes["Trip"].write_value(int(plc.trip), ua.VariantType.Int32)
        await self.nodes["Time"].write_value(float(self.plant.motor.time))


class PlantServer:
    def __init__(
        self,
        machines: list[Machine],
        plans: list[FaultPlan] = (),
        endpoint: str = ENDPOINT,
        speedup: float = 1.0,
        autostart: bool = False,
    ) -> None:
        by_machine = {p.machine: p for p in plans}
        self.stations = [Station(m, by_machine.get(m.id)) for m in machines]
        self.endpoint, self.speedup = endpoint, speedup
        self.server = Server()
        self._backlog = 0.0
        for st in self.stations:
            st.plant.cmd.start = autostart

    async def setup(self) -> None:
        await self.server.init()
        self.server.set_endpoint(self.endpoint)
        self.server.set_server_name("Smart Motor Virtual PLCs")
        # Local demo only: no encryption or authentication (see README, Limits).
        self.server.set_security_policy([ua.SecurityPolicyType.NoSecurity])
        ns = await self.server.register_namespace(NAMESPACE)
        for st in self.stations:
            await st.setup(self.server, ns)

    async def cycle(self) -> None:
        self._backlog += PUBLISH * self.speedup
        steps = int((self._backlog + 1e-9) / SCAN)
        self._backlog -= steps * SCAN
        for st in self.stations:
            await st.read_commands()
            for _ in range(steps):
                st.plant.step(SCAN)
            await st.publish()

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
    ap.add_argument("--config", help="plant description (TOML)")
    ap.add_argument("--speedup", type=float, default=1.0, help="process seconds per real second")
    ap.add_argument("--demo", action="store_true", help="start the machines and run the scenario")
    args = ap.parse_args()
    if not 0 < args.speedup <= MAX_SPEEDUP:
        ap.error(f"--speedup must be between 0 and {MAX_SPEEDUP:g}")
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(name)s %(message)s")
    log.setLevel(logging.INFO)
    machines, plans = load(args.config)
    server = PlantServer(
        machines, plans if args.demo else [], args.endpoint, args.speedup, autostart=args.demo
    )
    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(server.run())


if __name__ == "__main__":
    main()
