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
import threading
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

from asyncua import Server, ua
from asyncua.server.user_managers import User, UserManager, UserRole
from pydantic import BaseModel, ConfigDict, Field

from factory_simulator.scenarios import (
    load_checked_frame,
    publish_frame,
    replay_event_id,
    run_scenario,
)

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
    frame_output_dir: Path | None = None
    scenario_path: Path | None = None
    result_timeout_seconds: float = Field(default=30.0, gt=0, le=300)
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
    ack_epoch: Any
    ack_product_id: Any
    ack_envelope: Any
    ack_sequence: Any
    safety_mode: Any


class _MqttTelemetryPublisher:
    def __init__(self, host: str | None, port: int, topic_prefix: str, station_id: str) -> None:
        self._host = host
        self._port = port
        self._topic = f"{topic_prefix.rstrip('/')}/{station_id}/telemetry"
        self._client: Any = None
        self._prefix = f"{topic_prefix.rstrip('/')}/{station_id}"
        self._connected = threading.Event()
        self._result_lock = threading.Lock()
        self._result: dict | None = None

    def connect(self) -> None:
        if not self._host:
            return
        try:
            import paho.mqtt.client as mqtt  # noqa: PLC0415

            client = mqtt.Client(
                callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
                client_id=f"crystal-factory-sim-{os.getpid()}",
            )

            def on_connect(client, userdata, flags, reason_code, properties):
                client.subscribe(f"{self._prefix}/result", qos=1)

            def on_message(client, userdata, message):
                if len(message.payload) > 65536:
                    return
                try:
                    payload = json.loads(message.payload)
                except (ValueError, UnicodeDecodeError):
                    return
                if isinstance(payload, dict):
                    with self._result_lock:
                        self._result = payload

            client.on_subscribe = lambda *args: self._connected.set()
            client.on_disconnect = lambda *args: self._connected.clear()
            client.on_connect = on_connect
            client.on_message = on_message
            client.connect(self._host, self._port, keepalive=30)
            client.loop_start()
            if not self._connected.wait(timeout=5):
                client.loop_stop()
                client.disconnect()
                raise TimeoutError("MQTT result subscription was not acknowledged")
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

    def publish_trigger(self, payload: dict) -> None:
        if self._client is None:
            raise RuntimeError("Replay trigger requires a connected MQTT broker")
        self._client.publish(f"{self._prefix}/trigger", json.dumps(payload), qos=1)

    def matching_result(self, sequence_id: str, product_id: str) -> dict | None:
        with self._result_lock:
            result = self._result
            if result and (result.get("sequence_id"), result.get("product_id")) == (
                sequence_id,
                product_id,
            ):
                return dict(result)
        return None

    def acknowledge(self, sequence_id: str, product_id: str) -> None:
        if self._client is None:
            raise RuntimeError("Cannot acknowledge while MQTT is disconnected")
        self._client.publish(
            f"{self._prefix}/ack",
            json.dumps(
                {
                    "schema_version": "1",
                    "sequence_id": sequence_id,
                    "product_id": product_id,
                }
            ),
            qos=1,
        )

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
        self.run_id = str(uuid4())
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
            ack_epoch=await add_var("AckEpoch", 0, ua.VariantType.UInt64),
            ack_product_id=await add_var("AckProductId", "", ua.VariantType.String),
            ack_envelope=await add_var("AckEnvelope", "", ua.VariantType.String),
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
            "ack_epoch": self.nodes.ack_epoch.nodeid.to_string(),
            "ack_product_id": self.nodes.ack_product_id.nodeid.to_string(),
            "ack_envelope": self.nodes.ack_envelope.nodeid.to_string(),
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
        replay_frame: tuple[str, bytes] | None = None,
    ) -> dict[str, Any]:
        assert self.nodes is not None
        if not duplicate:
            self.sequence += 1
        pid = product_id or f"{self.config.station_id}-e{self.epoch}-p{self.sequence:06d}"
        frame_name, frame_bytes = replay_frame or self.next_frame(
            product_id=pid, sequence=self.sequence, epoch=self.epoch
        )
        identity = replay_event_id(
            self.run_id, self.config.station_id, self.epoch, self.sequence, pid
        )
        if self.config.frame_output_dir is not None:
            content_type = {
                ".png": "image/png",
                ".jpg": "image/jpeg",
                ".jpeg": "image/jpeg",
                ".ppm": "image/x-portable-pixmap",
            }[Path(frame_name).suffix.lower()]
            publish_frame(
                self.config.frame_output_dir,
                identity,
                frame_bytes,
                {
                    "product_id": pid,
                    "filename": frame_name,
                    "content_type": content_type,
                },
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
            "run_id": self.run_id,
            "sequence_id": identity,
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
        if self.config.frame_output_dir is not None:
            now = datetime.now(UTC)
            self._mqtt.publish_trigger(
                {
                    "schema_version": "1",
                    "sequence_id": identity,
                    "product_id": pid,
                    "issued_at": now.isoformat(),
                    "expires_at": (
                        now + timedelta(seconds=self.config.result_timeout_seconds)
                    ).isoformat(),
                }
            )
        self._mqtt.publish(telemetry)
        return telemetry

    async def await_result_and_ack(self, telemetry: dict) -> dict:
        deadline = time.monotonic() + self.config.result_timeout_seconds
        while time.monotonic() < deadline:
            result = self._mqtt.matching_result(telemetry["sequence_id"], telemetry["product_id"])
            if result is not None:
                self._mqtt.acknowledge(telemetry["sequence_id"], telemetry["product_id"])
                trace = {
                    **telemetry,
                    "event": "replay_result",
                    "inspection_id": result.get("inspection_id"),
                    "decision": result.get("decision"),
                    "published_result_id": result.get("event_id"),
                    "downstream_ack_published": True,
                }
                self._mqtt.publish(trace)
                logger.info("Replay trace %s", json.dumps(trace, sort_keys=True))
                return trace
            await asyncio.sleep(0.05)
        raise TimeoutError("Matching inspection result was not received; no acknowledgement sent")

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

    async def send_ack(self, *, sequence: int, epoch: int, product_id: str) -> None:
        assert self.nodes is not None
        await self.nodes.ack.write_value(ua.DataValue(ua.Variant(False, ua.VariantType.Boolean)))
        await self.nodes.ack_epoch.write_value(
            ua.DataValue(ua.Variant(epoch, ua.VariantType.UInt64))
        )
        await self.nodes.ack_product_id.write_value(
            ua.DataValue(ua.Variant(product_id, ua.VariantType.String))
        )
        await self.nodes.ack_envelope.write_value(
            ua.DataValue(
                ua.Variant(
                    json.dumps({"epoch": epoch, "sequence": sequence, "product_id": product_id}),
                    ua.VariantType.String,
                )
            )
        )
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
            if self.config.scenario_path is not None:
                scenario = json.loads(self.config.scenario_path.read_text())
                self.config.result_timeout_seconds = scenario["max_result_wait_seconds"]
                current = None

                async def dispatch(event):
                    nonlocal current
                    kind = event["kind"]
                    if kind in {"trigger", "duplicate_trigger"}:
                        frame = None
                        if event.get("frame"):
                            name = event["frame"]
                            checksum = scenario["frames"][name]["sha256"]
                            content = load_checked_frame(
                                self.config.scenario_path.parent, name, checksum, 8 * 1024 * 1024
                            )
                            frame = (Path(name).name, content)
                        current = await self.emit_trigger(
                            product_id=event.get("product_id"),
                            duplicate=kind == "duplicate_trigger",
                            replay_frame=frame,
                        )
                        return current
                    if kind == "plc_restart":
                        return await self.simulate_plc_restart()
                    if kind == "ack_current_result" and current is not None:
                        return await self.await_result_and_ack(current)
                    raise ValueError(f"Unsupported scenario event: {kind}")

                trace = await run_scenario(
                    scenario, dispatch, clock=time.monotonic, sleep=asyncio.sleep
                )
                logger.info("Scenario trace %s", json.dumps(trace, sort_keys=True))
                self._stop_event.set()
                return
            cycles = 0
            while not self._stop_event.is_set():
                if self.config.max_cycles is not None and cycles >= self.config.max_cycles:
                    self._stop_event.set()
                    break
                telemetry = await self.emit_trigger()
                if self.config.frame_output_dir is not None:
                    await self.await_result_and_ack(telemetry)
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
            stop_task = asyncio.create_task(self._stop_event.wait())
            try:
                done, _ = await asyncio.wait(
                    [*self._tasks, stop_task], return_when=asyncio.FIRST_COMPLETED
                )
                for task in done:
                    task.result()
            finally:
                stop_task.cancel()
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
        result_timeout_seconds=float(os.environ.get("SIM_RESULT_TIMEOUT_SECONDS", "30")),
        trigger_interval_seconds=float(os.environ.get("SIM_TRIGGER_INTERVAL_SECONDS", "2.0")),
        heartbeat_interval_seconds=float(os.environ.get("SIM_HEARTBEAT_INTERVAL_SECONDS", "0.5")),
        replay_dir=Path(replay) if replay else None,
        scenario_path=Path(os.environ["SIM_SCENARIO_PATH"])
        if os.environ.get("SIM_SCENARIO_PATH")
        else None,
        frame_output_dir=Path(os.environ["SIM_FRAME_OUTPUT_DIR"])
        if os.environ.get("SIM_FRAME_OUTPUT_DIR")
        else None,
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
