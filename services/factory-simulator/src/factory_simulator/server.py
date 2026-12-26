"""Isolated OPC UA server and MQTT publisher simulating a factory PLC line.

WARNING: This simulator emits **simulated decision feedback only**. It is NOT a
certified machine safety controller and must never be connected to physical
machinery, safety PLCs, or emergency-stop interlocks.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import signal
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from asyncua import Server, ua
from asyncua.server.user_managers import User, UserManager, UserRole
from pydantic import BaseModel, ConfigDict, Field

SAFETY_CLASSIFICATION = "simulated_decision_feedback_only"
NAMESPACE_URI = "urn:crystalai:factory-simulator"

logger = logging.getLogger("factory_simulator")


class SimulatorConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    endpoint: str = "opc.tcp://0.0.0.0:4840/crystal/sim"
    station_id: str = "sim-line-a"
    username: str | None = None
    password: str | None = None
    certificate_path: Path | None = None
    private_key_path: Path | None = None
    allow_insecure_simulation: bool = True
    trigger_interval_seconds: float = Field(default=2.0, gt=0.05, le=300.0)
    heartbeat_interval_seconds: float = Field(default=0.5, gt=0.05, le=60.0)
    replay_dir: Path | None = None
    mqtt_host: str | None = None
    mqtt_port: int = Field(default=1883, ge=1, le=65535)
    mqtt_topic_prefix: str = "crystal/simulator"
    max_cycles: int | None = Field(default=None, ge=1)


def generate_deterministic_frame_ppm(
    *,
    product_id: str,
    sequence: int,
    epoch: int,
    width: int = 32,
    height: int = 32,
) -> bytes:
    """Create a small deterministic RGB PPM image tagged by product/sequence/epoch."""
    digest = hashlib.sha256(f"{epoch}:{sequence}:{product_id}".encode()).digest()
    base_r, base_g, base_b = digest[0], digest[1], digest[2]
    is_defect = (sequence % 5) == 0
    pixels = bytearray()
    for y in range(height):
        for x in range(width):
            if is_defect and 10 <= x < 22 and 10 <= y < 22:
                pixels.extend((240, 32, 32))
            else:
                pixels.extend(((base_r + x) % 256, (base_g + y) % 256, base_b))
    header = f"P6\n{width} {height}\n255\n".encode("ascii")
    return header + bytes(pixels)


class _StaticUserManager(UserManager):
    def __init__(self, username: str, password: str) -> None:
        self._username = username
        self._password = password

    def get_user(
        self, iserver: Any, username: str = None, password: str = None, certificate: Any = None
    ) -> User | None:  # noqa: E501
        if username == self._username and password == self._password:
            return User(role=UserRole.User, name=username)
        return None


@dataclass
class SimulatorNodes:
    trigger: Any
    ready: Any
    busy: Any
    result: Any
    ack: Any
    heartbeat: Any
    sequence: Any
    epoch: Any
    product_id: Any
    result_sequence: Any
    result_epoch: Any
    result_product_id: Any
    ack_sequence: Any
    safety_mode: Any


class _MqttTelemetryPublisher:
    def __init__(self, host: str | None, port: int, topic_prefix: str, station_id: str) -> None:
        self._host = host
        self._port = port
        self._topic = f"{topic_prefix.rstrip('/')}/{station_id}/telemetry"
        self._client: Any = None

    def connect(self) -> None:
        if not self._host:
            return
        try:
            import paho.mqtt.client as mqtt  # noqa: PLC0415

            client = mqtt.Client(
                callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
                client_id=f"crystal-factory-sim-{os.getpid()}",
            )
            client.connect(self._host, self._port, keepalive=30)
            client.loop_start()
            self._client = client
            logger.info("MQTT telemetry publisher connected to %s:%s", self._host, self._port)
        except Exception as exc:
            logger.warning("MQTT broker unavailable (%s); continuing with OPC UA only.", exc)
            self._client = None

    def publish(self, payload: dict[str, Any]) -> None:
        if self._client is None:
            return
        try:
            self._client.publish(self._topic, json.dumps(payload, sort_keys=True), qos=0)
        except Exception as exc:
            logger.warning("MQTT publish failed: %s", exc)

    def close(self) -> None:
        if self._client is None:
            return
        try:
            self._client.loop_stop()
            self._client.disconnect()
        except Exception:
            pass
        self._client = None


class FactorySimulatorServer:
    """In-process OPC UA PLC simulator with correlated MQTT telemetry."""

    def __init__(self, config: SimulatorConfig) -> None:
        self.config = config
        self.server = Server()
        self.nodes: SimulatorNodes | None = None
        self.epoch = 1
        self.sequence = 0
        self.heartbeat = 0
        self._replay_frames: list[Path] = []
        self._mqtt = _MqttTelemetryPublisher(
            host=config.mqtt_host,
            port=config.mqtt_port,
            topic_prefix=config.mqtt_topic_prefix,
            station_id=config.station_id,
        )
        self._stop_event = asyncio.Event()
        self._tasks: list[asyncio.Task[None]] = []
        self.endpoint_url: str = config.endpoint

    async def start(self) -> None:
        await self.server.init()
        self.server.set_endpoint(self.config.endpoint)
        self.server.set_server_name("CrystalAI Factory Simulator (Simulated Feedback Only)")

        policies: list[ua.SecurityPolicyType] = []
        if self.config.allow_insecure_simulation:
            policies.append(ua.SecurityPolicyType.NoSecurity)
        if self.config.certificate_path and self.config.private_key_path:
            await self.server.load_certificate(str(self.config.certificate_path))
            await self.server.load_private_key(str(self.config.private_key_path))
            policies.append(ua.SecurityPolicyType.Basic256Sha256_SignAndEncrypt)
        if not policies:
            raise ValueError("Simulator requires either certificates or allow_insecure_simulation.")
        self.server.set_security_policy(policies)

        if self.config.username and self.config.password:
            self.server.set_security_IDs(["Username"])
            self.server.iserver.set_user_manager(
                _StaticUserManager(self.config.username, self.config.password)
            )

        idx = await self.server.register_namespace(NAMESPACE_URI)
        root = await self.server.nodes.objects.add_object(idx, "Crystal")

        async def add_var(name: str, val: Any, vtype: ua.VariantType, writable: bool = True) -> Any:
            node = await root.add_variable(
                f"ns={idx};s=Crystal.{name}", name, val, varianttype=vtype
            )
            if writable:
                await node.set_writable()
            return node

        self.nodes = SimulatorNodes(
            trigger=await add_var("Trigger", False, ua.VariantType.Boolean),
            ready=await add_var("Ready", False, ua.VariantType.Boolean),
            busy=await add_var("Busy", False, ua.VariantType.Boolean),
            result=await add_var("Result", "", ua.VariantType.String),
            ack=await add_var("Ack", False, ua.VariantType.Boolean),
            heartbeat=await add_var("Heartbeat", 0, ua.VariantType.UInt64),
            sequence=await add_var("Sequence", 0, ua.VariantType.UInt64),
            epoch=await add_var("Epoch", self.epoch, ua.VariantType.UInt64),
            product_id=await add_var("ProductId", "", ua.VariantType.String),
            result_sequence=await add_var("ResultSequence", 0, ua.VariantType.UInt64),
            result_epoch=await add_var("ResultEpoch", 0, ua.VariantType.UInt64),
            result_product_id=await add_var("ResultProductId", "", ua.VariantType.String),
            ack_sequence=await add_var("AckSequence", 0, ua.VariantType.UInt64),
            safety_mode=await add_var(
                "SafetyMode",
                SAFETY_CLASSIFICATION,
                ua.VariantType.String,
                writable=False,
            ),
        )

        if self.config.replay_dir is not None and self.config.replay_dir.is_dir():
            self._replay_frames = sorted(
                p
                for p in self.config.replay_dir.iterdir()
                if p.is_file() and p.suffix.lower() in {".png", ".jpg", ".jpeg", ".ppm"}
            )

        await self.server.start()
        self._mqtt.connect()
        self.endpoint_url = self.config.endpoint
        logger.info(
            "Factory simulator listening on %s (safety=%s)",
            self.endpoint_url,
            SAFETY_CLASSIFICATION,
        )

    def node_mappings(self) -> dict[str, str]:
        assert self.nodes is not None
        return {
            "trigger": self.nodes.trigger.nodeid.to_string(),
            "ready": self.nodes.ready.nodeid.to_string(),
            "busy": self.nodes.busy.nodeid.to_string(),
            "result": self.nodes.result.nodeid.to_string(),
            "ack": self.nodes.ack.nodeid.to_string(),
            "heartbeat": self.nodes.heartbeat.nodeid.to_string(),
            "sequence": self.nodes.sequence.nodeid.to_string(),
            "epoch": self.nodes.epoch.nodeid.to_string(),
            "product_id": self.nodes.product_id.nodeid.to_string(),
            "result_sequence": self.nodes.result_sequence.nodeid.to_string(),
            "result_epoch": self.nodes.result_epoch.nodeid.to_string(),
            "result_product_id": self.nodes.result_product_id.nodeid.to_string(),
            "ack_sequence": self.nodes.ack_sequence.nodeid.to_string(),
        }

    def next_frame(self, *, product_id: str, sequence: int, epoch: int) -> tuple[str, bytes]:
        if self._replay_frames:
            path = self._replay_frames[(sequence - 1) % len(self._replay_frames)]
            return path.name, path.read_bytes()
        frame_bytes = generate_deterministic_frame_ppm(
            product_id=product_id, sequence=sequence, epoch=epoch
        )
        return f"sim-e{epoch}-s{sequence:06d}.ppm", frame_bytes

    async def tick_heartbeat(self) -> int:
        assert self.nodes is not None
        self.heartbeat += 1
        await self.nodes.heartbeat.write_value(
            ua.DataValue(ua.Variant(self.heartbeat, ua.VariantType.UInt64))
        )
        return self.heartbeat

    async def emit_trigger(
        self,
        *,
        product_id: str | None = None,
        duplicate: bool = False,
    ) -> dict[str, Any]:
        assert self.nodes is not None
        if not duplicate:
            self.sequence += 1
        pid = product_id or f"{self.config.station_id}-e{self.epoch}-p{self.sequence:06d}"
        frame_name, frame_bytes = self.next_frame(
            product_id=pid, sequence=self.sequence, epoch=self.epoch
        )
        # Toggle trigger False -> True so subscription reliably observes a rising edge.
        await self.nodes.trigger.write_value(
            ua.DataValue(ua.Variant(False, ua.VariantType.Boolean))
        )
        await self.nodes.epoch.write_value(
            ua.DataValue(ua.Variant(self.epoch, ua.VariantType.UInt64))
        )
        await self.nodes.sequence.write_value(
            ua.DataValue(ua.Variant(self.sequence, ua.VariantType.UInt64))
        )
        await self.nodes.product_id.write_value(
            ua.DataValue(ua.Variant(pid, ua.VariantType.String))
        )
        await self.nodes.trigger.write_value(ua.DataValue(ua.Variant(True, ua.VariantType.Boolean)))
        telemetry = {
            "event": "trigger",
            "station_id": self.config.station_id,
            "epoch": self.epoch,
            "sequence": self.sequence,
            "product_id": pid,
            "frame_name": frame_name,
            "frame_sha256": hashlib.sha256(frame_bytes).hexdigest(),
            "heartbeat": self.heartbeat,
            "duplicate": duplicate,
            "timestamp": time.time(),
            "safety_classification": SAFETY_CLASSIFICATION,
            "certified_safety_control": False,
        }
        self._mqtt.publish(telemetry)
        return telemetry

    async def simulate_plc_restart(self) -> int:
        """Simulate a PLC restart that advances epoch and resets sequence to 0."""
        assert self.nodes is not None
        self.epoch += 1
        self.sequence = 0
        await self.nodes.epoch.write_value(
            ua.DataValue(ua.Variant(self.epoch, ua.VariantType.UInt64))
        )
        await self.nodes.sequence.write_value(ua.DataValue(ua.Variant(0, ua.VariantType.UInt64)))
        await self.nodes.trigger.write_value(
            ua.DataValue(ua.Variant(False, ua.VariantType.Boolean))
        )
        await self.nodes.ack.write_value(ua.DataValue(ua.Variant(False, ua.VariantType.Boolean)))
        logger.info("Simulated PLC restart: epoch=%d sequence=0", self.epoch)
        return self.epoch

    async def send_ack(self, *, sequence: int) -> None:
        assert self.nodes is not None
        await self.nodes.ack.write_value(ua.DataValue(ua.Variant(False, ua.VariantType.Boolean)))
        await self.nodes.ack_sequence.write_value(
            ua.DataValue(ua.Variant(int(sequence), ua.VariantType.UInt64))
        )
        await self.nodes.ack.write_value(ua.DataValue(ua.Variant(True, ua.VariantType.Boolean)))

    async def run(self) -> None:
        await self.start()

        async def heartbeat_loop() -> None:
            while not self._stop_event.is_set():
                await self.tick_heartbeat()
                await asyncio.sleep(self.config.heartbeat_interval_seconds)

        async def trigger_loop() -> None:
            cycles = 0
            while not self._stop_event.is_set():
                if self.config.max_cycles is not None and cycles >= self.config.max_cycles:
                    self._stop_event.set()
                    break
                telemetry = await self.emit_trigger()
                cycles += 1
                logger.info(
                    "Emitted trigger epoch=%d seq=%d product=%s frame=%s",
                    telemetry["epoch"],
                    telemetry["sequence"],
                    telemetry["product_id"],
                    telemetry["frame_name"],
                )
                await asyncio.sleep(self.config.trigger_interval_seconds)

        self._tasks = [
            asyncio.create_task(heartbeat_loop(), name="sim-heartbeat"),
            asyncio.create_task(trigger_loop(), name="sim-trigger"),
        ]
        try:
            await self._stop_event.wait()
        finally:
            await self.stop()

    async def stop(self) -> None:
        self._stop_event.set()
        for task in self._tasks:
            task.cancel()
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)
            self._tasks.clear()
        self._mqtt.close()
        try:
            await self.server.stop()
        except Exception:
            pass


def _config_from_env() -> SimulatorConfig:
    replay = os.environ.get("SIM_REPLAY_DIR", "").strip()
    cert = os.environ.get("SIM_CERTIFICATE_PATH", "").strip()
    key = os.environ.get("SIM_PRIVATE_KEY_PATH", "").strip()
    max_cycles = os.environ.get("SIM_MAX_CYCLES", "").strip()
    return SimulatorConfig(
        endpoint=os.environ.get("SIM_OPCUA_ENDPOINT", "opc.tcp://0.0.0.0:4840/crystal/sim"),
        station_id=os.environ.get("SIM_STATION_ID", "sim-line-a"),
        username=os.environ.get("SIM_OPCUA_USERNAME") or None,
        password=os.environ.get("SIM_OPCUA_PASSWORD") or None,
        certificate_path=Path(cert) if cert else None,
        private_key_path=Path(key) if key else None,
        allow_insecure_simulation=os.environ.get("SIM_ALLOW_INSECURE", "true").lower()
        in {"1", "true", "yes"},
        trigger_interval_seconds=float(os.environ.get("SIM_TRIGGER_INTERVAL_SECONDS", "2.0")),
        heartbeat_interval_seconds=float(os.environ.get("SIM_HEARTBEAT_INTERVAL_SECONDS", "0.5")),
        replay_dir=Path(replay) if replay else None,
        mqtt_host=os.environ.get("SIM_MQTT_HOST") or None,
        mqtt_port=int(os.environ.get("SIM_MQTT_PORT", "1883")),
        mqtt_topic_prefix=os.environ.get("SIM_MQTT_TOPIC_PREFIX", "crystal/simulator"),
        max_cycles=int(max_cycles) if max_cycles else None,
    )


def main() -> None:
    logging.basicConfig(
        level=os.environ.get("SIM_LOG_LEVEL", "INFO"),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    sim = FactorySimulatorServer(_config_from_env())

    async def _runner() -> None:
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, lambda: sim._stop_event.set())
            except NotImplementedError:
                pass
        await sim.run()

    asyncio.run(_runner())


if __name__ == "__main__":
    main()
