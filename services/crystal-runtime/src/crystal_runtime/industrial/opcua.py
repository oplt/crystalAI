"""Authenticated, type-validated OPC UA handshake client and state machine.

This adapter provides simulated / advisory decision feedback over OPC UA
(Ready/Busy/Result/Ack with sequence & epoch correlation). It is NOT a
certified machine safety controller and must never replace a safety PLC or
hardwired emergency-stop interlock.

Arbitrary node writes are intentionally disallowed: only the strictly typed
handshake node roles defined in :class:`OpcUaNodeMappings` may be read or
written by this client.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from asyncua import Client, ua
from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator, model_validator

from crystal_runtime.exceptions import CrystalRuntimeError

SAFETY_CLASSIFICATION = "simulated_decision_feedback_only"

_INT_VARIANT_TYPES: frozenset[ua.VariantType] = frozenset(
    {
        ua.VariantType.Int16,
        ua.VariantType.UInt16,
        ua.VariantType.Int32,
        ua.VariantType.UInt32,
        ua.VariantType.Int64,
        ua.VariantType.UInt64,
    }
)

EXPECTED_NODE_TYPES: dict[str, frozenset[ua.VariantType]] = {
    "trigger": frozenset({ua.VariantType.Boolean}),
    "ready": frozenset({ua.VariantType.Boolean}),
    "busy": frozenset({ua.VariantType.Boolean}),
    "result": frozenset({ua.VariantType.String}),
    "ack": frozenset({ua.VariantType.Boolean}),
    "heartbeat": _INT_VARIANT_TYPES | frozenset({ua.VariantType.Boolean}),
    "sequence": _INT_VARIANT_TYPES,
    "epoch": _INT_VARIANT_TYPES,
    "product_id": frozenset({ua.VariantType.String}),
    "result_sequence": _INT_VARIANT_TYPES,
    "result_product_id": frozenset({ua.VariantType.String}),
    "result_epoch": _INT_VARIANT_TYPES,
    "ack_sequence": _INT_VARIANT_TYPES,
    "ack_epoch": _INT_VARIANT_TYPES,
    "ack_product_id": frozenset({ua.VariantType.String}),
    "ack_envelope": frozenset({ua.VariantType.String}),
}


class OpcUaError(CrystalRuntimeError):
    """Base error for OPC UA handshake failures."""


class OpcUaNodeTypeError(OpcUaError):
    """Raised when a configured OPC UA node does not match its expected VariantType."""


class OpcUaConnectionError(OpcUaError):
    """Raised when an OPC UA session or operation fails or times out."""


class HandshakeState(StrEnum):
    DISCONNECTED = "disconnected"
    READY = "ready"
    BUSY = "busy"
    AWAITING_ACK = "awaiting_ack"
    FAULTED = "faulted"


class TriggerOutcome(StrEnum):
    ACCEPTED = "accepted"
    EPOCH_RESET_ACCEPTED = "epoch_reset_accepted"
    DUPLICATE = "duplicate"
    BUSY_REJECTED = "busy_rejected"
    INVALID_STATE = "invalid_state"
    OUT_OF_ORDER = "out_of_order"
    PRODUCT_MISMATCH = "product_mismatch"


class AckOutcome(StrEnum):
    ACCEPTED = "accepted"
    LATE = "late"
    MISMATCHED = "mismatched"
    UNEXPECTED = "unexpected"


class OpcUaSecurityConfig(BaseModel):
    """Authentication and certificate trust configuration for OPC UA sessions."""

    model_config = ConfigDict(extra="forbid")

    security_policy: str = "Basic256Sha256"
    security_mode: str = "SignAndEncrypt"
    username: str | None = Field(default=None, min_length=1, max_length=128)
    password: SecretStr | None = None
    certificate_path: Path | None = None
    private_key_path: Path | None = None
    server_certificate_path: Path | None = None
    trusted_certificates_dir: Path | None = None
    allow_insecure_simulation: bool = False

    @field_validator("security_policy")
    @classmethod
    def _validate_policy(cls, value: str) -> str:
        allowed = {"None", "Basic256Sha256", "Aes128_Sha256_RsaOaep", "Aes256_Sha256_RsaPss"}
        if value not in allowed:
            raise ValueError(f"Unsupported OPC UA security policy: {value}")
        return value

    @field_validator("security_mode")
    @classmethod
    def _validate_mode(cls, value: str) -> str:
        allowed = {"None", "Sign", "SignAndEncrypt"}
        if value not in allowed:
            raise ValueError(f"Unsupported OPC UA security mode: {value}")
        return value

    @model_validator(mode="after")
    def _validate_security_requirements(self) -> OpcUaSecurityConfig:
        policy_is_none = self.security_policy == "None"
        mode_is_none = self.security_mode == "None"
        if policy_is_none != mode_is_none:
            raise ValueError("OPC UA security policy and mode must both be secure or both be None.")
        insecure_policy = policy_is_none
        if insecure_policy and not self.allow_insecure_simulation:
            raise ValueError(
                "Insecure OPC UA policy/mode ('None') requires allow_insecure_simulation=True."
            )
        if not insecure_policy:
            if self.certificate_path is None or self.private_key_path is None:
                raise ValueError(
                    "Encrypted/signed OPC UA sessions require certificate_path and "
                    "private_key_path."
                )
            if self.server_certificate_path is None and self.trusted_certificates_dir is None:
                raise ValueError(
                    "Encrypted/signed OPC UA sessions require server_certificate_path or "
                    "trusted_certificates_dir."
                )
        if (self.username is None) != (self.password is None):
            raise ValueError("username and password must be provided together.")
        if self.username is None and not self.allow_insecure_simulation:
            raise ValueError("Anonymous OPC UA sessions require allow_insecure_simulation=True.")
        for path in (
            self.certificate_path,
            self.private_key_path,
            self.server_certificate_path,
        ):
            if path is not None and not path.is_file():
                raise ValueError(f"OPC UA certificate/key file does not exist: {path}")
        if self.trusted_certificates_dir is not None and not self.trusted_certificates_dir.is_dir():
            raise ValueError(
                f"OPC UA trusted certificates directory does not exist: "
                f"{self.trusted_certificates_dir}"
            )
        if self.trusted_certificates_dir is not None:
            raise ValueError(
                "trusted_certificates_dir is not implemented by this connector; "
                "provide a pinned server_certificate_path."
            )
        return self


class OpcUaNodeMappings(BaseModel):
    """Explicit allowlist of OPC UA NodeIds permitted for the handshake.

    No arbitrary node writes are allowed outside these named handshake roles.
    """

    model_config = ConfigDict(extra="forbid")

    trigger: str = Field(min_length=1, max_length=256)
    ready: str = Field(min_length=1, max_length=256)
    busy: str = Field(min_length=1, max_length=256)
    result: str = Field(min_length=1, max_length=256)
    ack: str = Field(min_length=1, max_length=256)
    heartbeat: str | None = Field(default=None, min_length=1, max_length=256)
    sequence: str | None = Field(default=None, min_length=1, max_length=256)
    epoch: str | None = Field(default=None, min_length=1, max_length=256)
    product_id: str | None = Field(default=None, min_length=1, max_length=256)
    result_sequence: str | None = Field(default=None, min_length=1, max_length=256)
    result_product_id: str | None = Field(default=None, min_length=1, max_length=256)
    result_epoch: str | None = Field(default=None, min_length=1, max_length=256)
    ack_sequence: str | None = Field(default=None, min_length=1, max_length=256)
    ack_epoch: str | None = Field(default=None, min_length=1, max_length=256)
    ack_product_id: str | None = Field(default=None, min_length=1, max_length=256)
    ack_envelope: str | None = Field(default=None, min_length=1, max_length=256)

    def configured_nodes(self) -> dict[str, str]:
        return {role: node_id for role, node_id in self.model_dump().items() if node_id is not None}


class OpcUaHandshakeConfig(BaseModel):
    """Configuration for the bounded OPC UA handshake client."""

    model_config = ConfigDict(extra="forbid")

    endpoint: str
    node_mappings: OpcUaNodeMappings
    security: OpcUaSecurityConfig = Field(default_factory=OpcUaSecurityConfig)
    operation_timeout_seconds: float = Field(default=5.0, gt=0.05, le=60.0)
    subscription_interval_ms: int = Field(default=100, ge=10, le=5000)
    subscription_stale_seconds: float = Field(default=5.0, gt=0.1, le=300.0)
    heartbeat_timeout_seconds: float = Field(default=5.0, gt=0.1, le=300.0)
    ack_timeout_seconds: float = Field(default=5.0, gt=0.05, le=300.0)
    reconnect_initial_backoff_seconds: float = Field(default=0.1, gt=0.01, le=30.0)
    reconnect_max_backoff_seconds: float = Field(default=2.0, gt=0.05, le=120.0)
    max_reconnect_attempts: int = Field(default=5, ge=0, le=100)
    max_payload_bytes: int = Field(default=16384, ge=128, le=131072)
    inference_timeout_seconds: float = Field(default=30.0, gt=0, le=300)
    application_uri: str = "urn:crystalai:crystal-runtime:opcua-client"

    @field_validator("endpoint")
    @classmethod
    def _validate_endpoint(cls, value: str) -> str:
        parsed = urlparse(value)
        if parsed.scheme != "opc.tcp" or not parsed.hostname:
            raise ValueError("OPC UA endpoint must use opc.tcp://<host>[:port].")
        return value


@dataclass(frozen=True)
class TriggerEvent:
    epoch: int
    sequence: int
    product_id: str
    received_at: float


@dataclass(frozen=True)
class DecisionPayload:
    epoch: int
    sequence: int
    product_id: str
    decision: str
    frame_id: str | None = None
    inspection_id: str | None = None
    confidence: float | None = None
    details: dict[str, Any] = field(default_factory=dict)

    def to_envelope(self) -> dict[str, Any]:
        return {
            "epoch": self.epoch,
            "sequence": self.sequence,
            "product_id": self.product_id,
            "decision": self.decision,
            "frame_id": self.frame_id,
            "inspection_id": self.inspection_id,
            "confidence": self.confidence,
            "details": self.details,
            "safety_classification": SAFETY_CLASSIFICATION,
            "certified_safety_control": False,
        }


@dataclass
class ProductTraceRecord:
    """Correlates a single simulated product through trigger -> frame -> decision -> ACK."""

    epoch: int
    sequence: int
    product_id: str
    trigger_received_at: float
    frame_id: str | None = None
    inspection_id: str | None = None
    decision: str | None = None
    result_sent_at: float | None = None
    ack_received_at: float | None = None
    ack_outcome: str | None = None


@dataclass
class HandshakeMetrics:
    accepted_triggers: int = 0
    duplicate_triggers: int = 0
    busy_rejections: int = 0
    out_of_order_triggers: int = 0
    product_identity_mismatches: int = 0
    epoch_resets: int = 0
    results_published: int = 0
    acks_received: int = 0
    late_acks: int = 0
    mismatched_acks: int = 0
    missed_heartbeats: int = 0
    stale_subscriptions: int = 0
    reconnects: int = 0
    queue_overflows: int = 0


class HandshakeStateMachine:
    """Pure, deterministic Ready/Busy/Result/Ack state machine with correlation."""

    def __init__(
        self,
        *,
        heartbeat_timeout_seconds: float = 5.0,
        subscription_stale_seconds: float = 5.0,
        ack_timeout_seconds: float = 5.0,
        max_trace_history: int = 500,
    ) -> None:
        self.heartbeat_timeout_seconds = heartbeat_timeout_seconds
        self.subscription_stale_seconds = subscription_stale_seconds
        self.ack_timeout_seconds = ack_timeout_seconds
        self.max_trace_history = max(1, max_trace_history)

        self.state: HandshakeState = HandshakeState.DISCONNECTED
        self.last_epoch: int | None = None
        self.last_sequence: int | None = None
        self.last_heartbeat_value: Any = None
        self.last_heartbeat_at: float | None = None
        self.last_subscription_at: float | None = None
        self.active_trigger: TriggerEvent | None = None
        self.result_sent_at: float | None = None
        self.fault_reason: str | None = None
        self.metrics = HandshakeMetrics()
        self._processed_keys: set[tuple[int, int, str]] = set()
        self.traces: list[ProductTraceRecord] = []

    def mark_connected(self, now: float | None = None) -> None:
        ts = time.monotonic() if now is None else now
        self.state = HandshakeState.READY
        self.fault_reason = None
        self.last_heartbeat_at = ts
        self.last_subscription_at = ts
        self.active_trigger = None
        self.result_sent_at = None

    def mark_disconnected(self, reason: str = "disconnected") -> None:
        self.state = HandshakeState.DISCONNECTED
        self.fault_reason = reason
        self.active_trigger = None
        self.result_sent_at = None

    def record_subscription_activity(self, now: float | None = None) -> None:
        self.last_subscription_at = time.monotonic() if now is None else now

    def record_heartbeat(self, value: Any, now: float | None = None) -> None:
        ts = time.monotonic() if now is None else now
        self.last_heartbeat_value = value
        self.last_heartbeat_at = ts
        self.last_subscription_at = ts

    def check_health(self, now: float | None = None) -> str | None:
        """Return a fault reason if heartbeat, subscription, or ACK timed out."""
        ts = time.monotonic() if now is None else now
        if self.state == HandshakeState.DISCONNECTED:
            return self.fault_reason or "disconnected"
        if (
            self.last_heartbeat_at is not None
            and ts - self.last_heartbeat_at > self.heartbeat_timeout_seconds
        ):
            self.metrics.missed_heartbeats += 1
            self.state = HandshakeState.FAULTED
            self.fault_reason = "missed_heartbeat"
            return self.fault_reason
        if (
            self.last_subscription_at is not None
            and ts - self.last_subscription_at > self.subscription_stale_seconds
        ):
            self.metrics.stale_subscriptions += 1
            self.state = HandshakeState.FAULTED
            self.fault_reason = "stale_subscription"
            return self.fault_reason
        if (
            self.state == HandshakeState.AWAITING_ACK
            and self.result_sent_at is not None
            and ts - self.result_sent_at > self.ack_timeout_seconds
        ):
            # Expire in-flight ACK wait so a late ACK cannot stall or corrupt the next product.
            self.state = HandshakeState.READY
            self.active_trigger = None
            self.result_sent_at = None
            return "ack_timeout"
        return None

    def _find_trace(self, epoch: int, sequence: int) -> ProductTraceRecord | None:
        for record in reversed(self.traces):
            if record.epoch == epoch and record.sequence == sequence:
                return record
        return None

    def _append_trace(self, record: ProductTraceRecord) -> None:
        self.traces.append(record)
        if len(self.traces) > self.max_trace_history:
            del self.traces[: len(self.traces) - self.max_trace_history]

    def _is_epoch_reset(self, epoch: int, sequence: int) -> bool:
        if self.last_epoch is None or self.last_sequence is None:
            return False
        return epoch != self.last_epoch

    def handle_trigger(
        self,
        *,
        epoch: int,
        sequence: int,
        product_id: str,
        now: float | None = None,
    ) -> TriggerOutcome:
        ts = time.monotonic() if now is None else now
        self.last_subscription_at = ts
        if self.state in {HandshakeState.DISCONNECTED, HandshakeState.FAULTED}:
            return TriggerOutcome.INVALID_STATE

        epoch_reset = self._is_epoch_reset(epoch, sequence)
        if epoch_reset and self.state in {HandshakeState.BUSY, HandshakeState.AWAITING_ACK}:
            self.state = HandshakeState.FAULTED
            self.fault_reason = "epoch_changed_with_in_flight_product"
            return TriggerOutcome.INVALID_STATE
        if epoch_reset:
            self.metrics.epoch_resets += 1
            self._processed_keys.clear()
            self.active_trigger = None
            self.result_sent_at = None
            self.state = HandshakeState.READY
        else:
            key = (epoch, sequence, product_id)
            if key in self._processed_keys:
                self.metrics.duplicate_triggers += 1
                return TriggerOutcome.DUPLICATE
            if any(
                prior_epoch == epoch and prior_sequence == sequence
                for prior_epoch, prior_sequence, _ in self._processed_keys
            ):
                self.metrics.product_identity_mismatches += 1
                return TriggerOutcome.PRODUCT_MISMATCH
            if (
                self.last_epoch == epoch
                and self.last_sequence is not None
                and sequence < self.last_sequence
            ):
                self.metrics.out_of_order_triggers += 1
                return TriggerOutcome.OUT_OF_ORDER
            if self.state in {HandshakeState.BUSY, HandshakeState.AWAITING_ACK}:
                self.metrics.busy_rejections += 1
                return TriggerOutcome.BUSY_REJECTED

        trigger = TriggerEvent(
            epoch=epoch,
            sequence=sequence,
            product_id=product_id,
            received_at=ts,
        )
        self.active_trigger = trigger
        self.last_epoch = epoch
        self.last_sequence = sequence
        self._processed_keys.add((epoch, sequence, product_id))
        self.state = HandshakeState.BUSY
        self.metrics.accepted_triggers += 1
        self._append_trace(
            ProductTraceRecord(
                epoch=epoch,
                sequence=sequence,
                product_id=product_id,
                trigger_received_at=ts,
            )
        )
        return TriggerOutcome.EPOCH_RESET_ACCEPTED if epoch_reset else TriggerOutcome.ACCEPTED

    def record_result(
        self,
        payload: DecisionPayload,
        *,
        now: float | None = None,
    ) -> dict[str, Any]:
        ts = time.monotonic() if now is None else now
        if self.state != HandshakeState.BUSY or self.active_trigger is None:
            raise OpcUaError(f"Cannot publish result while state is '{self.state}'.")
        if (
            payload.epoch != self.active_trigger.epoch
            or payload.sequence != self.active_trigger.sequence
            or payload.product_id != self.active_trigger.product_id
        ):
            raise OpcUaError("Result correlation does not match the active trigger.")
        self.state = HandshakeState.AWAITING_ACK
        self.result_sent_at = ts
        self.metrics.results_published += 1
        trace = self._find_trace(payload.epoch, payload.sequence)
        if trace is not None:
            trace.frame_id = payload.frame_id
            trace.inspection_id = payload.inspection_id
            trace.decision = payload.decision
            trace.result_sent_at = ts
        return payload.to_envelope()

    def handle_ack(
        self,
        *,
        epoch: int | None,
        sequence: int | None,
        product_id: str | None = None,
        now: float | None = None,
    ) -> AckOutcome:
        ts = time.monotonic() if now is None else now
        self.last_subscription_at = ts
        if self.state != HandshakeState.AWAITING_ACK or self.active_trigger is None:
            trace = (
                self._find_trace(epoch, sequence)
                if epoch is not None and sequence is not None
                else None
            )
            if trace is not None and trace.ack_outcome is None:
                trace.ack_received_at = ts
                trace.ack_outcome = AckOutcome.LATE.value
                self.metrics.late_acks += 1
                return AckOutcome.LATE
            self.metrics.mismatched_acks += 1
            return AckOutcome.UNEXPECTED

        active = self.active_trigger
        if (epoch, sequence, product_id) != (active.epoch, active.sequence, active.product_id):
            self.metrics.mismatched_acks += 1
            return AckOutcome.MISMATCHED

        if self.result_sent_at is not None and ts - self.result_sent_at > self.ack_timeout_seconds:
            trace = self._find_trace(self.active_trigger.epoch, self.active_trigger.sequence)
            if trace is not None:
                trace.ack_received_at = ts
                trace.ack_outcome = AckOutcome.LATE.value
            self.metrics.late_acks += 1
            self.state = HandshakeState.READY
            self.active_trigger = None
            self.result_sent_at = None
            return AckOutcome.LATE

        trace = self._find_trace(self.active_trigger.epoch, self.active_trigger.sequence)
        if trace is not None:
            trace.ack_received_at = ts
            trace.ack_outcome = AckOutcome.ACCEPTED.value
        self.metrics.acks_received += 1
        self.state = HandshakeState.READY
        self.active_trigger = None
        self.result_sent_at = None
        return AckOutcome.ACCEPTED


DecisionHandler = Callable[[TriggerEvent], Awaitable[DecisionPayload]]


class _TriggerSubscriptionHandler:
    """AsyncUA subscription callback forwarding events onto an asyncio queue."""

    def __init__(
        self,
        role_by_node_id: dict[str, str],
        event_queue: asyncio.Queue[tuple[str, Any]],
        state_machine: HandshakeStateMachine,
    ) -> None:
        self._role_by_node_id = role_by_node_id
        self._event_queue = event_queue
        self._state_machine = state_machine

    def datachange_notification(self, node: Any, val: Any, _data: Any) -> None:
        node_id = node.nodeid.to_string()
        role = self._role_by_node_id.get(node_id)
        if role is None:
            return
        self._state_machine.record_subscription_activity()
        if role == "heartbeat":
            self._state_machine.record_heartbeat(val)
            return
        try:
            self._event_queue.put_nowait((role, val))
        except asyncio.QueueFull:
            self._state_machine.metrics.queue_overflows += 1
            self._state_machine.state = HandshakeState.FAULTED
            self._state_machine.fault_reason = "subscription_queue_overflow"


class OpcUaHandshakeClient:
    """Bounded async OPC UA client implementing the Ready/Busy/Result/Ack handshake."""

    def __init__(
        self,
        config: OpcUaHandshakeConfig,
        decision_handler: DecisionHandler,
    ) -> None:
        self.config = config
        self._decision_handler = decision_handler
        self.state_machine = HandshakeStateMachine(
            heartbeat_timeout_seconds=config.heartbeat_timeout_seconds,
            subscription_stale_seconds=config.subscription_stale_seconds,
            ack_timeout_seconds=config.ack_timeout_seconds,
        )
        self._client: Client | None = None
        self._nodes: dict[str, Any] = {}
        self._subscription: Any = None
        self._event_queue: asyncio.Queue[tuple[str, Any]] = asyncio.Queue(maxsize=256)
        self._stop_event = asyncio.Event()
        self._worker_task: asyncio.Task[None] | None = None
        self._connected = False
        self._decision_task: asyncio.Task[None] | None = None
        self._interrupted = False

    @property
    def is_connected(self) -> bool:
        return self._connected

    async def _bounded(self, coro: Awaitable[Any], label: str) -> Any:
        try:
            return await asyncio.wait_for(coro, timeout=self.config.operation_timeout_seconds)
        except TimeoutError as exc:
            raise OpcUaConnectionError(
                f"OPC UA operation '{label}' timed out after "
                f"{self.config.operation_timeout_seconds}s."
            ) from exc

    async def _configure_client(self) -> Client:
        client = Client(
            url=self.config.endpoint,
            timeout=self.config.operation_timeout_seconds,
        )
        client.application_uri = self.config.application_uri
        sec = self.config.security
        if sec.security_policy != "None" and sec.security_mode != "None":
            security_string = f"{sec.security_policy},{sec.security_mode}"
            kwargs: dict[str, Any] = {
                "certificate": str(sec.certificate_path),
                "private_key": str(sec.private_key_path),
            }
            if sec.server_certificate_path is not None:
                kwargs["server_certificate"] = str(sec.server_certificate_path)
            await self._bounded(
                client.set_security_string(
                    f"{security_string},{kwargs['certificate']},{kwargs['private_key']}"
                    + (f",{kwargs['server_certificate']}" if "server_certificate" in kwargs else "")
                ),
                "set_security",
            )
        if sec.username is not None and sec.password is not None:
            client.set_user(sec.username)
            client.set_password(sec.password.get_secret_value())
        return client

    async def _validate_nodes(self, client: Client) -> dict[str, Any]:
        nodes: dict[str, Any] = {}
        for role, node_id in self.config.node_mappings.configured_nodes().items():
            node = client.get_node(node_id)
            try:
                data_value = await self._bounded(node.read_data_value(), f"validate:{role}")
            except OpcUaConnectionError:
                raise
            except Exception as exc:
                raise OpcUaNodeTypeError(
                    f"OPC UA node '{role}' ({node_id}) could not be read for validation: "
                    f"{type(exc).__name__}"
                ) from exc
            variant = data_value.Value
            if variant is None:
                raise OpcUaNodeTypeError(f"OPC UA node '{role}' ({node_id}) returned a null value.")
            actual_type = variant.VariantType
            expected_types = EXPECTED_NODE_TYPES[role]
            if actual_type not in expected_types:
                expected_names = ", ".join(sorted(t.name for t in expected_types))
                raise OpcUaNodeTypeError(
                    f"OPC UA node '{role}' ({node_id}) has type {actual_type.name}; "
                    f"expected one of: {expected_names}."
                )
            nodes[role] = node
        return nodes

    async def _write_handshake_flag(self, role: str, value: bool) -> None:
        if role not in {"ready", "busy"}:
            raise OpcUaError(f"Disallowed handshake flag write role: '{role}'.")
        node = self._nodes[role]
        await self._bounded(
            node.write_value(ua.DataValue(ua.Variant(value, ua.VariantType.Boolean))),
            f"write:{role}",
        )

    async def _write_result_envelope(self, envelope: dict[str, Any]) -> None:
        encoded = json.dumps(envelope, sort_keys=True, separators=(",", ":"))
        if len(encoded.encode("utf-8")) > self.config.max_payload_bytes:
            raise OpcUaError("Serialized OPC UA decision payload exceeds max_payload_bytes.")
        await self._bounded(
            self._nodes["result"].write_value(
                ua.DataValue(ua.Variant(encoded, ua.VariantType.String))
            ),
            "write:result",
        )
        if "result_sequence" in self._nodes:
            vtype = (
                await self._bounded(
                    self._nodes["result_sequence"].read_data_value(),
                    "read:result_sequence_type",
                )
            ).Value.VariantType
            await self._bounded(
                self._nodes["result_sequence"].write_value(
                    ua.DataValue(ua.Variant(int(envelope["sequence"]), vtype))
                ),
                "write:result_sequence",
            )
        if "result_epoch" in self._nodes:
            vtype = (
                await self._bounded(
                    self._nodes["result_epoch"].read_data_value(),
                    "read:result_epoch_type",
                )
            ).Value.VariantType
            await self._bounded(
                self._nodes["result_epoch"].write_value(
                    ua.DataValue(ua.Variant(int(envelope["epoch"]), vtype))
                ),
                "write:result_epoch",
            )
        if "result_product_id" in self._nodes:
            await self._bounded(
                self._nodes["result_product_id"].write_value(
                    ua.DataValue(ua.Variant(str(envelope["product_id"]), ua.VariantType.String))
                ),
                "write:result_product_id",
            )

    async def _read_trigger_context(self) -> tuple[int, int, str]:
        epoch = 0
        sequence = 0
        product_id = "unknown"
        if "epoch" in self._nodes:
            epoch = int(await self._bounded(self._nodes["epoch"].read_value(), "read:epoch"))
        if "sequence" in self._nodes:
            sequence = int(
                await self._bounded(self._nodes["sequence"].read_value(), "read:sequence")
            )
        if "product_id" in self._nodes:
            product_id = str(
                await self._bounded(self._nodes["product_id"].read_value(), "read:product_id")
            )
        return epoch, sequence, product_id

    async def _read_ack_context(self) -> tuple[int | None, int | None, str | None]:
        # One node is the PLC commit boundary; independent scalar reads are not atomic.
        if "ack_envelope" not in self._nodes:
            return None, None, None
        raw = await self._bounded(self._nodes["ack_envelope"].read_value(), "read:ack_envelope")
        if not isinstance(raw, str) or len(raw.encode()) > self.config.max_payload_bytes:
            return None, None, None
        try:
            envelope = json.loads(raw)
            epoch, sequence, product = (
                envelope[key] for key in ("epoch", "sequence", "product_id")
            )
        except (ValueError, KeyError, TypeError):
            return None, None, None
        if (
            type(epoch) is not int
            or type(sequence) is not int
            or epoch < 0
            or sequence < 0
            or not isinstance(product, str)
            or not product
        ):
            return None, None, None
        return epoch, sequence, product

    async def connect(self) -> None:
        """Connect, authenticate, validate all node types, and subscribe to triggers."""
        await self._teardown_session()
        client = await self._configure_client()
        try:
            await self._bounded(client.connect(), "connect")
            nodes = await self._validate_nodes(client)
            if "ack_envelope" not in nodes:
                raise OpcUaError("Correlated OPC UA requires an atomic ack_envelope node.")
            role_by_node_id = {
                node_id: role
                for role, node_id in self.config.node_mappings.configured_nodes().items()
            }
            handler = _TriggerSubscriptionHandler(
                role_by_node_id=role_by_node_id,
                event_queue=self._event_queue,
                state_machine=self.state_machine,
            )
            subscription = await self._bounded(
                client.create_subscription(self.config.subscription_interval_ms, handler),
                "create_subscription",
            )
            subscribed_nodes = [
                nodes[role] for role in ("trigger", "ack", "heartbeat") if role in nodes
            ]
            await self._bounded(
                subscription.subscribe_data_change(subscribed_nodes),
                "subscribe_data_change",
            )
            self._client = client
            self._nodes = nodes
            self._subscription = subscription
            self._connected = True
            self.state_machine.mark_connected()
            if self._interrupted:
                self.state_machine.state = HandshakeState.FAULTED
                self.state_machine.fault_reason = (
                    "in_flight_product_interrupted_requires_reconciliation"
                )
            await self._write_handshake_flag("busy", self._interrupted)
            await self._write_handshake_flag("ready", not self._interrupted)
        except Exception:
            await self._safe_disconnect(client)
            self._connected = False
            self.state_machine.mark_disconnected("connect_failed")
            raise

    async def _safe_disconnect(self, client: Client | None) -> None:
        if client is None:
            return
        try:
            await asyncio.wait_for(
                client.disconnect(), timeout=self.config.operation_timeout_seconds
            )
        except Exception:
            return

    async def _teardown_session(self) -> None:
        self._connected = False
        task = self._decision_task
        self._decision_task = None
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        if self.state_machine.active_trigger is not None:
            self._interrupted = True
        while not self._event_queue.empty():
            self._event_queue.get_nowait()
        sub = self._subscription
        self._subscription = None
        if sub is not None:
            try:
                await asyncio.wait_for(sub.delete(), timeout=self.config.operation_timeout_seconds)
            except Exception:
                pass
        client = self._client
        self._client = None
        self._nodes = {}
        await self._safe_disconnect(client)

    async def process_event(self, role: str, value: Any) -> TriggerOutcome | AckOutcome | None:
        if role == "trigger" and bool(value):
            epoch, sequence, product_id = await self._read_trigger_context()
            outcome = self.state_machine.handle_trigger(
                epoch=epoch, sequence=sequence, product_id=product_id
            )
            if outcome in {TriggerOutcome.ACCEPTED, TriggerOutcome.EPOCH_RESET_ACCEPTED}:
                await self._write_handshake_flag("ready", False)
                await self._write_handshake_flag("busy", True)
                trigger = self.state_machine.active_trigger
                assert trigger is not None
                if self._decision_task is not None and not self._decision_task.done():
                    raise OpcUaError("An inspection is already in flight")
                self._decision_task = asyncio.create_task(self._finish_decision(trigger))
            return outcome

        if role == "ack" and bool(value):
            epoch, sequence, product_id = await self._read_ack_context()
            outcome = self.state_machine.handle_ack(
                epoch=epoch, sequence=sequence, product_id=product_id
            )
            if outcome == AckOutcome.ACCEPTED:
                await self._write_handshake_flag("busy", False)
                await self._write_handshake_flag("ready", True)
            return outcome
        return None

    async def _finish_decision(self, trigger: TriggerEvent) -> None:
        try:
            payload = await asyncio.wait_for(
                self._decision_handler(trigger), timeout=self.config.inference_timeout_seconds
            )
            if self.state_machine.active_trigger != trigger:
                raise OpcUaError("Inspection was superseded by a different trigger")
            envelope = self.state_machine.record_result(payload)
            await self._write_result_envelope(envelope)
        except Exception as exc:
            self._interrupted = True
            self.state_machine.state = HandshakeState.FAULTED
            self.state_machine.fault_reason = f"inspection_failed:{type(exc).__name__}"
            await self._write_handshake_flag("ready", False)

    async def _poll_heartbeat(self) -> None:
        if "heartbeat" not in self._nodes:
            return
        value = await self._bounded(self._nodes["heartbeat"].read_value(), "read:heartbeat")
        if value != self.state_machine.last_heartbeat_value:
            self.state_machine.record_heartbeat(value)

    async def _reconnect(self) -> bool:
        if self.state_machine.active_trigger is not None:
            self._interrupted = True
        self.state_machine.mark_disconnected("reconnecting")
        await self._teardown_session()
        backoff = self.config.reconnect_initial_backoff_seconds
        for _attempt in range(self.config.max_reconnect_attempts):
            if self._stop_event.is_set():
                return False
            try:
                await self.connect()
                self.state_machine.metrics.reconnects += 1
                return True
            except Exception:
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2.0, self.config.reconnect_max_backoff_seconds)
        return False

    async def _run_loop(self) -> None:
        poll_interval = max(0.05, min(0.25, self.config.heartbeat_timeout_seconds / 4.0))
        while not self._stop_event.is_set():
            if not self._connected:
                reconnected = await self._reconnect()
                if not reconnected:
                    break
                continue
            try:
                try:
                    role, value = await asyncio.wait_for(
                        self._event_queue.get(), timeout=poll_interval
                    )
                    await self.process_event(role, value)
                except TimeoutError:
                    await self._poll_heartbeat()
                if self._decision_task is not None and self._decision_task.done():
                    self._decision_task.result()
                    self._decision_task = None
                if self.state_machine.state == HandshakeState.FAULTED:
                    await self._write_handshake_flag("ready", False)
                health = self.state_machine.check_health()
                if health in {"missed_heartbeat", "stale_subscription"}:
                    self._connected = False
                elif health == "ack_timeout":
                    await self._write_handshake_flag("busy", False)
                    await self._write_handshake_flag("ready", True)
            except Exception:
                self._connected = False

    async def start(self) -> None:
        """Connect and start the background handshake loop."""
        self._stop_event.clear()
        await self.connect()
        self._worker_task = asyncio.create_task(self._run_loop(), name="crystal-opcua-handshake")

    async def close(self) -> None:
        """Cancel background work, remove subscription, and disconnect cleanly."""
        self._stop_event.set()
        task = self._worker_task
        self._worker_task = None
        if task is not None:
            task.cancel()
            try:
                await asyncio.wait_for(task, timeout=self.config.operation_timeout_seconds)
            except (asyncio.CancelledError, TimeoutError):
                pass
        if self._connected and "ready" in self._nodes and "busy" in self._nodes:
            try:
                await self._write_handshake_flag("ready", False)
                await self._write_handshake_flag("busy", False)
            except Exception:
                pass
        await self._teardown_session()
        self.state_machine.mark_disconnected("shutdown")
