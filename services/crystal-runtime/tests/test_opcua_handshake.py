"""Acceptance tests for OPC UA handshake state machine, security, and live server."""

from __future__ import annotations

import asyncio
import json
import socket
import sys
from pathlib import Path
from typing import Any

import pytest
from asyncua import ua
from pydantic import ValidationError

from crystal_runtime.industrial import (
    SAFETY_CLASSIFICATION,
    AckOutcome,
    DecisionPayload,
    HandshakeState,
    HandshakeStateMachine,
    OpcUaHandshakeClient,
    OpcUaHandshakeConfig,
    OpcUaNodeMappings,
    OpcUaNodeTypeError,
    OpcUaSecurityConfig,
    TriggerEvent,
    TriggerOutcome,
)

SIM_SRC = Path(__file__).resolve().parents[2] / "factory-simulator" / "src"
if str(SIM_SRC) not in sys.path:
    sys.path.insert(0, str(SIM_SRC))

from factory_simulator.server import FactorySimulatorServer, SimulatorConfig  # noqa: E402


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _make_config(
    endpoint: str,
    mappings: dict[str, str],
    *,
    heartbeat_timeout: float = 2.0,
    subscription_stale: float = 2.0,
    ack_timeout: float = 2.0,
) -> OpcUaHandshakeConfig:
    return OpcUaHandshakeConfig(
        endpoint=endpoint,
        node_mappings=OpcUaNodeMappings(**mappings),
        security=OpcUaSecurityConfig(
            security_policy="None",
            security_mode="None",
            allow_insecure_simulation=True,
        ),
        operation_timeout_seconds=3.0,
        subscription_interval_ms=50,
        heartbeat_timeout_seconds=heartbeat_timeout,
        subscription_stale_seconds=subscription_stale,
        ack_timeout_seconds=ack_timeout,
        reconnect_initial_backoff_seconds=0.05,
        reconnect_max_backoff_seconds=0.2,
        max_reconnect_attempts=10,
    )


def test_security_rejects_insecure_and_anonymous_by_default(tmp_path: Path) -> None:
    with pytest.raises(ValidationError, match="allow_insecure_simulation"):
        OpcUaSecurityConfig(security_policy="None", security_mode="None")
    with pytest.raises(ValidationError, match="both be secure"):
        OpcUaSecurityConfig(security_policy="None", security_mode="SignAndEncrypt")

    with pytest.raises(ValidationError, match="certificate_path"):
        OpcUaSecurityConfig(
            security_policy="Basic256Sha256",
            security_mode="SignAndEncrypt",
            username="op",
            password="secret",
        )

    cert = tmp_path / "client.pem"
    key = tmp_path / "client.key"
    server_cert = tmp_path / "server.pem"
    cert.write_text("dummy")
    key.write_text("dummy")
    server_cert.write_text("dummy")
    with pytest.raises(ValidationError, match="Anonymous"):
        OpcUaSecurityConfig(
            security_policy="Basic256Sha256",
            security_mode="SignAndEncrypt",
            certificate_path=cert,
            private_key_path=key,
            server_certificate_path=server_cert,
        )

    trusted_directory = tmp_path / "trusted"
    trusted_directory.mkdir()
    with pytest.raises(ValidationError, match="not implemented"):
        OpcUaSecurityConfig(
            security_policy="Basic256Sha256",
            security_mode="SignAndEncrypt",
            username="op",
            password="secret",
            certificate_path=cert,
            private_key_path=key,
            trusted_certificates_dir=trusted_directory,
        )


def test_arbitrary_node_mapping_and_write_api_disallowed() -> None:
    with pytest.raises(ValidationError):
        OpcUaNodeMappings(
            trigger="ns=2;s=T",
            ready="ns=2;s=R",
            busy="ns=2;s=B",
            result="ns=2;s=Res",
            ack="ns=2;s=A",
            arbitrary_estop="ns=2;s=EStop",  # type: ignore[call-arg]
        )
    assert not hasattr(OpcUaHandshakeClient, "write_node")


def test_state_machine_duplicate_epoch_reset_and_late_ack() -> None:
    sm = HandshakeStateMachine(
        heartbeat_timeout_seconds=1.0,
        subscription_stale_seconds=1.0,
        ack_timeout_seconds=0.5,
    )
    sm.mark_connected(now=10.0)
    assert sm.state == HandshakeState.READY

    assert sm.handle_trigger(epoch=1, sequence=1, product_id="p-1", now=10.1) == (
        TriggerOutcome.ACCEPTED
    )
    assert sm.state == HandshakeState.BUSY

    # Duplicate trigger for same (epoch, sequence) is ignored.
    assert sm.handle_trigger(epoch=1, sequence=1, product_id="p-1", now=10.2) == (
        TriggerOutcome.DUPLICATE
    )
    assert sm.metrics.duplicate_triggers == 1

    # Different sequence while BUSY is rejected.
    assert sm.handle_trigger(epoch=1, sequence=2, product_id="p-2", now=10.2) == (
        TriggerOutcome.BUSY_REJECTED
    )

    envelope = sm.record_result(
        DecisionPayload(
            epoch=1,
            sequence=1,
            product_id="p-1",
            decision="pass",
            frame_id="frame-1",
            inspection_id="insp-1",
        ),
        now=10.3,
    )
    assert envelope["safety_classification"] == SAFETY_CLASSIFICATION
    assert envelope["certified_safety_control"] is False
    assert sm.state == HandshakeState.AWAITING_ACK

    # Mismatched ACK is rejected without clearing current wait.
    assert sm.handle_ack(epoch=1, sequence=99, product_id="p-1", now=10.4) == AckOutcome.MISMATCHED
    assert sm.state == HandshakeState.AWAITING_ACK

    # Late ACK after ack_timeout expires without corrupting state.
    assert sm.handle_ack(epoch=1, sequence=1, product_id="p-1", now=11.0) == AckOutcome.LATE
    assert sm.metrics.late_acks == 1
    assert sm.state == HandshakeState.READY

    # PLC restart / epoch reset clears correlation and accepts new sequence 1.
    assert sm.handle_trigger(epoch=1, sequence=0, product_id="p-old", now=11.0) == (
        TriggerOutcome.OUT_OF_ORDER
    )
    assert sm.handle_trigger(epoch=1, sequence=1, product_id="different-product", now=11.0) == (
        TriggerOutcome.PRODUCT_MISMATCH
    )
    assert sm.handle_trigger(epoch=2, sequence=1, product_id="p-r1", now=11.1) == (
        TriggerOutcome.EPOCH_RESET_ACCEPTED
    )
    assert sm.metrics.epoch_resets == 1
    sm.record_result(
        DecisionPayload(epoch=2, sequence=1, product_id="p-r1", decision="fail"),
        now=11.2,
    )
    assert sm.handle_ack(epoch=2, sequence=1, product_id="p-r1", now=11.3) == AckOutcome.ACCEPTED
    assert sm.metrics.acks_received == 1
    assert sm.state == HandshakeState.READY

    # Trace history records the full correlation chain.
    assert sm.traces[0].product_id == "p-1"
    assert sm.traces[0].frame_id == "frame-1"
    assert sm.traces[0].decision == "pass"
    assert sm.traces[0].ack_outcome == AckOutcome.LATE.value
    assert sm.traces[1].product_id == "p-r1"
    assert sm.traces[1].ack_outcome == AckOutcome.ACCEPTED.value


def test_state_machine_detects_missed_heartbeat_and_stale_subscription() -> None:
    sm = HandshakeStateMachine(
        heartbeat_timeout_seconds=1.0,
        subscription_stale_seconds=5.0,
        ack_timeout_seconds=2.0,
    )
    sm.mark_connected(now=1.0)
    assert sm.check_health(now=1.5) is None
    assert sm.check_health(now=2.5) == "missed_heartbeat"
    assert sm.state == HandshakeState.FAULTED
    assert sm.metrics.missed_heartbeats == 1

    sm2 = HandshakeStateMachine(
        heartbeat_timeout_seconds=10.0,
        subscription_stale_seconds=1.0,
        ack_timeout_seconds=2.0,
    )
    sm2.mark_connected(now=1.0)
    assert sm2.check_health(now=2.5) == "stale_subscription"
    assert sm2.state == HandshakeState.FAULTED
    assert sm2.metrics.stale_subscriptions == 1


def test_full_trace_trigger_frame_decision_ack_over_live_opcua() -> None:
    async def run() -> None:
        port = _free_port()
        endpoint = f"opc.tcp://127.0.0.1:{port}/crystal/sim"
        sim = FactorySimulatorServer(
            SimulatorConfig(
                endpoint=endpoint,
                station_id="trace-line",
                allow_insecure_simulation=True,
                trigger_interval_seconds=10.0,
                heartbeat_interval_seconds=0.1,
            )
        )
        await sim.start()
        persisted_decisions: list[dict[str, Any]] = []

        async def handle_decision(trigger: TriggerEvent) -> DecisionPayload:
            frame_name, frame_bytes = sim.next_frame(
                product_id=trigger.product_id,
                sequence=trigger.sequence,
                epoch=trigger.epoch,
            )
            assert len(frame_bytes) > 0
            decision = "fail" if trigger.sequence % 5 == 0 else "pass"
            persisted_decisions.append(
                {
                    "epoch": trigger.epoch,
                    "sequence": trigger.sequence,
                    "product_id": trigger.product_id,
                    "frame_name": frame_name,
                    "decision": decision,
                }
            )
            return DecisionPayload(
                epoch=trigger.epoch,
                sequence=trigger.sequence,
                product_id=trigger.product_id,
                decision=decision,
                frame_id=frame_name,
                inspection_id=f"insp-{trigger.epoch}-{trigger.sequence}",
                confidence=0.97,
            )

        client = OpcUaHandshakeClient(
            _make_config(endpoint, sim.node_mappings()),
            decision_handler=handle_decision,
        )
        await client.start()
        try:
            await sim.tick_heartbeat()
            telemetry = await sim.emit_trigger()
            assert telemetry["safety_classification"] == SAFETY_CLASSIFICATION

            deadline = asyncio.get_running_loop().time() + 4.0
            while not persisted_decisions and asyncio.get_running_loop().time() < deadline:
                await asyncio.sleep(0.05)

            assert len(persisted_decisions) == 1
            record = persisted_decisions[0]
            assert record["product_id"] == telemetry["product_id"]
            assert record["sequence"] == telemetry["sequence"]
            assert record["epoch"] == telemetry["epoch"]

            assert sim.nodes is not None
            deadline = asyncio.get_running_loop().time() + 2.0
            raw_result = ""
            while not raw_result and asyncio.get_running_loop().time() < deadline:
                raw_result = await sim.nodes.result.read_value()
                if not raw_result:
                    await asyncio.sleep(0.02)
            envelope = json.loads(raw_result)
            assert envelope["product_id"] == telemetry["product_id"]
            assert envelope["sequence"] == telemetry["sequence"]
            assert envelope["safety_classification"] == SAFETY_CLASSIFICATION
            assert envelope["certified_safety_control"] is False

            await sim.send_ack(
                sequence=telemetry["sequence"],
                epoch=telemetry["epoch"],
                product_id=telemetry["product_id"],
            )
            deadline = asyncio.get_running_loop().time() + 3.0
            while (
                client.state_machine.metrics.acks_received < 1
                and asyncio.get_running_loop().time() < deadline
            ):
                await asyncio.sleep(0.05)

            assert client.state_machine.metrics.acks_received == 1
            trace = client.state_machine.traces[-1]
            assert trace.product_id == telemetry["product_id"]
            assert trace.frame_id == telemetry["frame_name"]
            assert trace.decision == record["decision"]
            assert trace.ack_outcome == AckOutcome.ACCEPTED.value
            assert client.state_machine.state == HandshakeState.READY
        finally:
            await client.close()
            await sim.stop()

        assert client.state_machine.state == HandshakeState.DISCONNECTED
        assert not client.is_connected

    asyncio.run(run())


def test_bad_node_type_rejected_on_connect() -> None:
    async def run() -> None:
        port = _free_port()
        endpoint = f"opc.tcp://127.0.0.1:{port}/crystal/sim"
        sim = FactorySimulatorServer(
            SimulatorConfig(
                endpoint=endpoint,
                station_id="bad-type",
                allow_insecure_simulation=True,
            )
        )
        await sim.start()
        try:
            mappings = sim.node_mappings()
            # Swap `trigger` (expects Boolean) with `product_id` (String).
            mappings["trigger"] = mappings["product_id"]

            async def noop_handler(trigger: TriggerEvent) -> DecisionPayload:
                return DecisionPayload(
                    epoch=trigger.epoch,
                    sequence=trigger.sequence,
                    product_id=trigger.product_id,
                    decision="pass",
                )

            client = OpcUaHandshakeClient(_make_config(endpoint, mappings), noop_handler)
            with pytest.raises(OpcUaNodeTypeError, match="Boolean"):
                await client.connect()
            await client.close()
        finally:
            await sim.stop()

    asyncio.run(run())


def test_network_loss_reconnect_and_clean_shutdown() -> None:
    async def run() -> None:
        port = _free_port()
        endpoint = f"opc.tcp://127.0.0.1:{port}/crystal/sim"
        sim = FactorySimulatorServer(
            SimulatorConfig(
                endpoint=endpoint, station_id="net-line", allow_insecure_simulation=True
            )
        )
        await sim.start()
        mappings = sim.node_mappings()

        async def handle_decision(trigger: TriggerEvent) -> DecisionPayload:
            return DecisionPayload(
                epoch=trigger.epoch,
                sequence=trigger.sequence,
                product_id=trigger.product_id,
                decision="pass",
            )

        client = OpcUaHandshakeClient(
            _make_config(endpoint, mappings, heartbeat_timeout=0.5, subscription_stale=0.5),
            handle_decision,
        )
        await client.start()
        try:
            # Drop the server to simulate network loss.
            await sim.stop()
            await asyncio.sleep(0.3)

            # Bring a fresh server back on the same endpoint.
            sim = FactorySimulatorServer(
                SimulatorConfig(
                    endpoint=endpoint, station_id="net-line", allow_insecure_simulation=True
                )
            )
            await sim.start()

            deadline = asyncio.get_running_loop().time() + 5.0
            while (
                client.state_machine.metrics.reconnects < 1
                and asyncio.get_running_loop().time() < deadline
            ):
                await asyncio.sleep(0.05)

            assert client.state_machine.metrics.reconnects >= 1
            assert client.is_connected
        finally:
            await client.close()
            await sim.stop()

        assert not client.is_connected
        assert client.state_machine.state == HandshakeState.DISCONNECTED

    asyncio.run(run())


def test_sim_node_types_match_client_expectations() -> None:
    async def run() -> None:
        port = _free_port()
        endpoint = f"opc.tcp://127.0.0.1:{port}/crystal/sim"
        sim = FactorySimulatorServer(
            SimulatorConfig(endpoint=endpoint, allow_insecure_simulation=True)
        )
        await sim.start()
        try:
            assert sim.nodes is not None
            dv = await sim.nodes.safety_mode.read_data_value()
            assert dv.Value.VariantType == ua.VariantType.String
            assert dv.Value.Value == SAFETY_CLASSIFICATION
        finally:
            await sim.stop()

    asyncio.run(run())


@pytest.mark.parametrize(
    "epoch,sequence,product",
    [
        (None, None, None),
        (1, 1, None),
        (1, 1, "wrong"),
        (2, 1, "part"),
        (1, 2, "part"),
    ],
)
def test_incomplete_or_wrong_ack_never_clears_active_product(epoch, sequence, product):
    sm = HandshakeStateMachine()
    sm.mark_connected(now=0)
    sm.handle_trigger(epoch=1, sequence=1, product_id="part", now=0)
    sm.record_result(
        DecisionPayload(epoch=1, sequence=1, product_id="part", decision="PASS"), now=1
    )
    assert (
        sm.handle_ack(epoch=epoch, sequence=sequence, product_id=product, now=2)
        == AckOutcome.MISMATCHED
    )
    assert sm.state == HandshakeState.AWAITING_ACK
    # Even beyond the deadline, an unrelated ACK cannot release this product.
    assert (
        sm.handle_ack(epoch=epoch, sequence=sequence, product_id=product, now=100)
        == AckOutcome.MISMATCHED
    )
    assert sm.active_trigger.product_id == "part"


def test_result_for_wrong_product_is_rejected():
    sm = HandshakeStateMachine()
    sm.mark_connected(now=0)
    sm.handle_trigger(epoch=1, sequence=1, product_id="part", now=0)
    with pytest.raises(Exception, match="correlation"):
        sm.record_result(DecisionPayload(epoch=1, sequence=1, product_id="wrong", decision="PASS"))
    assert sm.state == HandshakeState.BUSY


def test_queue_overflow_faults_readiness():
    from types import SimpleNamespace

    from crystal_runtime.industrial.opcua import _TriggerSubscriptionHandler

    sm = HandshakeStateMachine()
    sm.mark_connected()
    queue = asyncio.Queue(maxsize=1)
    queue.put_nowait(("trigger", True))
    handler = _TriggerSubscriptionHandler({"trigger": "trigger"}, queue, sm)
    handler.datachange_notification(
        SimpleNamespace(nodeid=SimpleNamespace(to_string=lambda: "trigger")), True, None
    )
    assert sm.state == HandshakeState.FAULTED
    assert sm.metrics.queue_overflows == 1


def test_atomic_ack_envelope_never_uses_current_trigger_fields():
    from unittest.mock import AsyncMock

    async def run():
        config = _make_config(
            "opc.tcp://127.0.0.1:4840",
            {key: f"ns=2;s={key}" for key in ("trigger", "ready", "busy", "result", "ack")},
        )
        client = OpcUaHandshakeClient(config, AsyncMock())
        client._nodes = {"epoch": AsyncMock(), "sequence": AsyncMock()}
        assert await client._read_ack_context() == (None, None, None)
        client._nodes["ack_envelope"] = AsyncMock()
        client._nodes["ack_envelope"].read_value.return_value = json.dumps(
            {"epoch": 7, "sequence": 3, "product_id": "old-product"}
        )
        assert await client._read_ack_context() == (7, 3, "old-product")
        client._nodes["epoch"].read_value.assert_not_awaited()
        client._nodes["sequence"].read_value.assert_not_awaited()

    asyncio.run(run())


def test_inference_runs_as_one_bounded_task_without_blocking_event_processing():
    from unittest.mock import AsyncMock

    async def run():
        gate = asyncio.Event()

        async def handler(trigger):
            await gate.wait()
            return DecisionPayload(epoch=1, sequence=1, product_id="part", decision="PASS")

        config = _make_config(
            "opc.tcp://127.0.0.1:4840",
            {key: f"ns=2;s={key}" for key in ("trigger", "ready", "busy", "result", "ack")},
        )
        client = OpcUaHandshakeClient(config, handler)
        client.state_machine.mark_connected()
        client._read_trigger_context = AsyncMock(return_value=(1, 1, "part"))
        client._write_handshake_flag = AsyncMock()
        client._write_result_envelope = AsyncMock()
        await client.process_event("trigger", True)
        assert client._decision_task is not None
        assert not client._decision_task.done()
        client.state_machine.record_heartbeat(1)
        assert client.state_machine.check_health() is None
        assert await client.process_event("trigger", True) == TriggerOutcome.DUPLICATE
        gate.set()
        await client._decision_task
        client._write_result_envelope.assert_awaited_once()
        assert client.state_machine.state == HandshakeState.AWAITING_ACK

    asyncio.run(run())
