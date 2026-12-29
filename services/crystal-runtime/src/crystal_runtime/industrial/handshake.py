"""Durable industrial trigger/result/ack handshake state machine.

The handshake ledger is the runtime-local source of truth for which triggers
were submitted, which results were published to the broker, and which results
the downstream application acknowledged. Broker acknowledgements and downstream
acknowledgements are tracked separately, and trigger expiry prevents stale
replays (including retained broker messages) from actuating a later product.
"""

from __future__ import annotations

import json
import os
import threading
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from crystal_runtime.industrial import contracts

LEDGER_FILE_NAME = "handshake.json"
LEDGER_TMP_PREFIX = ".handshake-"
MAX_LEDGER_RECORDS = 5000
RECORD_STATE_RECEIVED = "received"
RECORD_STATE_SUBMITTED = "submitted"
RECORD_STATE_RESULT_PENDING = "result_pending"
RECORD_STATE_PUBLISHED = "published"
RECORD_STATE_ACKNOWLEDGED = "acknowledged"
RECORD_STATE_EXPIRED = "expired"
RECORD_STATE_REJECTED = "rejected"


@dataclass
class TriggerRecord:
    sequence_id: str
    product_id: str | None
    event_key: str
    issued_at: str
    expires_at: str
    state: str = RECORD_STATE_RECEIVED
    submitted: bool = False
    inspection_id: str | None = None
    result_event_id: str | None = None
    broker_message_id: str | None = None
    broker_acked_at: str | None = None
    acknowledged_at: str | None = None
    reason: str | None = None
    retained: bool = False

    def to_json(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_json(cls, payload: dict[str, Any]) -> TriggerRecord:
        defaults = _record_defaults()
        known = {key: payload.get(key, default) for key, default in defaults.items()}
        return cls(**known)


def _record_defaults() -> dict[str, Any]:
    return {
        "sequence_id": "",
        "product_id": None,
        "event_key": "",
        "issued_at": "",
        "expires_at": "",
        "state": RECORD_STATE_RECEIVED,
        "submitted": False,
        "inspection_id": None,
        "result_event_id": None,
        "broker_message_id": None,
        "broker_acked_at": None,
        "acknowledged_at": None,
        "reason": None,
        "retained": False,
    }


class IndustrialHandshake:
    """Track industrial handshake transitions with a durable local ledger."""

    def __init__(self, *, integration_id: str, ledger_dir: Path | None = None) -> None:
        if not integration_id:
            raise ValueError("integration_id is required")
        self.integration_id = integration_id
        self.ledger_path = (Path(ledger_dir) / LEDGER_FILE_NAME) if ledger_dir is not None else None
        self._lock = threading.RLock()
        self._records: dict[str, TriggerRecord] = {}
        self._sequence_watermarks: dict[str, int] = {}
        self._load_ledger()

    # Ledger persistence -------------------------------------------------

    def _load_ledger(self) -> None:
        if self.ledger_path is None or not self.ledger_path.exists():
            return
        try:
            payload = json.loads(self.ledger_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise contracts.IndustrialContractError(
                "Industrial handshake ledger is unreadable or corrupt"
            ) from exc
        if (
            not isinstance(payload, dict)
            or not isinstance(payload.get("records"), list)
            or not isinstance(payload.get("watermarks"), dict)
        ):
            raise contracts.IndustrialContractError(
                "Industrial handshake ledger has invalid structure"
            )
        if payload.get("integration_id", self.integration_id) != self.integration_id:
            raise contracts.IndustrialContractError(
                "Industrial handshake ledger belongs to another integration"
            )
        for raw in payload.get("records", []):
            if not isinstance(raw, dict):
                raise contracts.IndustrialContractError(
                    "Invalid industrial handshake ledger record"
                )
            try:
                record = TriggerRecord.from_json(raw)
            except TypeError:
                continue
            if record.sequence_id:
                record.event_key = record.event_key or contracts.event_key_for(
                    record.product_id, record.sequence_id
                )
                self._records[record.event_key] = record
        for product, watermark in (payload.get("watermarks") or {}).items():
            if isinstance(watermark, int):
                self._sequence_watermarks[str(product)] = watermark

    def _persist(self) -> None:
        if self.ledger_path is None:
            return
        self.ledger_path.parent.mkdir(parents=True, exist_ok=True)
        acknowledged = [record for record in self._records.values() if record.acknowledged_at]
        stale = sorted(acknowledged, key=lambda record: record.acknowledged_at or "")
        overflow = max(0, len(self._records) - MAX_LEDGER_RECORDS)
        for record in stale[:overflow]:
            self._records.pop(record.event_key, None)
        payload = {
            "integration_id": self.integration_id,
            "records": [record.to_json() for record in self._records.values()],
            "watermarks": dict(self._sequence_watermarks),
        }
        temporary = self.ledger_path.parent / f"{LEDGER_TMP_PREFIX}{os.getpid()}.json"
        descriptor = os.open(temporary, os.O_CREAT | os.O_TRUNC | os.O_WRONLY, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            json.dump(payload, stream, separators=(",", ":"))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, self.ledger_path)

    # Trigger observations ----------------------------------------------

    def observe_trigger(
        self,
        message: contracts.IndustrialTriggerMessage,
        *,
        retained: bool = False,
        now: datetime | None = None,
    ) -> contracts.TriggerDisposition:
        moment = now or datetime.now(UTC)
        with self._lock:
            record = self._records.get(message.event_key)
            if record is None and len(self._records) >= MAX_LEDGER_RECORDS:
                removable = next(
                    (key for key, entry in self._records.items() if entry.acknowledged_at), None
                )
                if removable is None:
                    raise contracts.IndustrialContractError(
                        "Industrial handshake ledger is full of unacknowledged records"
                    )
                del self._records[removable]
            if message.is_expired(moment):
                if record is None:
                    record = self._new_record(message, retained=retained)
                    self._records[record.event_key] = record
                    record.state = RECORD_STATE_EXPIRED
                    record.reason = "expired trigger replay"
                    self._persist()
                return contracts.TriggerDisposition.EXPIRED
            if record is not None:
                if retained and not record.submitted:
                    record.retained = True
                    record.state = RECORD_STATE_REJECTED
                    record.reason = "retained trigger messages are not actuated"
                    self._persist()
                    return contracts.TriggerDisposition.RETAINED
                return contracts.TriggerDisposition.DUPLICATE
            if self._is_out_of_order(message):
                record = self._new_record(message, retained=retained)
                record.state = RECORD_STATE_REJECTED
                record.reason = "trigger sequence is out of order for its product"
                self._records[record.event_key] = record
                self._persist()
                return contracts.TriggerDisposition.OUT_OF_ORDER
            if retained:
                record = self._new_record(message, retained=True)
                record.state = RECORD_STATE_REJECTED
                record.reason = "retained trigger messages are not actuated"
                self._records[record.event_key] = record
                self._persist()
                return contracts.TriggerDisposition.RETAINED
            self._advance_watermark(message)
            record = self._new_record(message, retained=retained)
            self._records[record.event_key] = record
            self._persist()
            return contracts.TriggerDisposition.ACCEPTED

    def mark_submitted(
        self, sequence_id: str, inspection_id: str | None, product_id: str | None = None
    ) -> None:
        with self._lock:
            record = self._find_record(sequence_id, product_id)
            if record is None:
                return
            record.submitted = True
            record.inspection_id = inspection_id or record.inspection_id
            if record.state in {RECORD_STATE_RECEIVED, RECORD_STATE_EXPIRED, RECORD_STATE_REJECTED}:
                record.state = RECORD_STATE_SUBMITTED
            self._persist()

    # Result and acknowledgement observations ---------------------------

    def observe_result(self, message: contracts.IndustrialResultMessage) -> bool:
        with self._lock:
            record = self._find_record(message.sequence_id, message.product_id)
            if record is None:
                record = TriggerRecord(
                    sequence_id=message.sequence_id,
                    product_id=message.product_id,
                    event_key=contracts.event_key_for(message.product_id, message.sequence_id),
                    issued_at=message.issued_at.isoformat(),
                    expires_at=(
                        datetime.now(UTC)
                        + timedelta(seconds=contracts.DEFAULT_TRIGGER_EXPIRY_SECONDS)
                    ).isoformat(),
                    submitted=True,
                    inspection_id=message.inspection_id,
                )
                self._records[record.event_key] = record
            record.inspection_id = message.inspection_id or record.inspection_id
            record.result_event_id = message.event_id
            record.product_id = message.product_id or record.product_id
            if record.state in {
                RECORD_STATE_RECEIVED,
                RECORD_STATE_SUBMITTED,
                RECORD_STATE_RESULT_PENDING,
            }:
                record.state = RECORD_STATE_RESULT_PENDING
            self._persist()
            return record.state == RECORD_STATE_RESULT_PENDING

    def record_broker_ack(
        self,
        sequence_id: str,
        broker_message_id: str | None,
        *,
        product_id: str | None = None,
        now: datetime | None = None,
    ) -> bool:
        moment = now or datetime.now(UTC)
        with self._lock:
            record = self._find_record(sequence_id, product_id)
            if record is None:
                return False
            if record.broker_message_id == broker_message_id and record.broker_acked_at:
                return False
            record.broker_message_id = broker_message_id
            record.broker_acked_at = moment.isoformat()
            if record.state in {RECORD_STATE_RESULT_PENDING, RECORD_STATE_SUBMITTED}:
                record.state = RECORD_STATE_PUBLISHED
            self._persist()
            return True

    def observe_ack(
        self,
        message: contracts.IndustrialAckMessage,
        *,
        now: datetime | None = None,
        persist: bool = True,
    ) -> contracts.AckDisposition:
        moment = now or datetime.now(UTC)
        with self._lock:
            record = self._find_record(message.sequence_id, message.product_id, allow_mismatch=True)
            if record is None:
                return contracts.AckDisposition.UNKNOWN_SEQUENCE
            if (
                message.product_id is not None
                and record.product_id is not None
                and message.product_id != record.product_id
            ):
                return contracts.AckDisposition.WRONG_SEQUENCE
            if record.state not in {
                RECORD_STATE_PUBLISHED,
                RECORD_STATE_ACKNOWLEDGED,
            }:
                return contracts.AckDisposition.NOT_PUBLISHED
            if record.state == RECORD_STATE_ACKNOWLEDGED:
                return contracts.AckDisposition.ACKNOWLEDGED
            if not persist:
                return contracts.AckDisposition.ACKNOWLEDGED
            record.acknowledged_at = moment.isoformat()
            record.state = RECORD_STATE_ACKNOWLEDGED
            self._persist()
            return contracts.AckDisposition.ACKNOWLEDGED

    # Introspection -----------------------------------------------------

    def record(self, sequence_id: str, product_id: str | None = None) -> TriggerRecord:
        with self._lock:
            record = self._find_record(sequence_id, product_id)
        if record is None:
            raise KeyError(sequence_id)
        return record

    def submitted_sequences(self) -> list[str]:
        with self._lock:
            return [
                record.sequence_id
                for record in self._records.values()
                if record.state not in {RECORD_STATE_REJECTED, RECORD_STATE_EXPIRED}
            ]

    def pending_results(self) -> list[TriggerRecord]:
        with self._lock:
            return [
                record
                for record in self._records.values()
                if record.state == RECORD_STATE_RESULT_PENDING
            ]

    # Internals ---------------------------------------------------------

    def _new_record(
        self, message: contracts.IndustrialTriggerMessage, *, retained: bool
    ) -> TriggerRecord:
        return TriggerRecord(
            sequence_id=message.sequence_id,
            product_id=message.product_id,
            event_key=message.event_key,
            issued_at=message.issued_at.isoformat(),
            expires_at=message.expires_at.isoformat(),
            retained=retained,
        )

    def _find_record(
        self,
        sequence_id: str,
        product_id: str | None,
        *,
        allow_mismatch: bool = False,
    ) -> TriggerRecord | None:
        if product_id is not None:
            key = contracts.event_key_for(product_id, sequence_id)
            record = self._records.get(key)
            if record is not None or not allow_mismatch:
                return record
        matches = [record for record in self._records.values() if record.sequence_id == sequence_id]
        return matches[0] if len(matches) == 1 else None

    def _is_out_of_order(self, message: contracts.IndustrialTriggerMessage) -> bool:
        sequence = message.sequence_id
        if not sequence.isdigit():
            return False
        watermark = self._sequence_watermarks.get(message.product_id or "*")
        return watermark is not None and int(sequence) <= watermark

    def _advance_watermark(self, message: contracts.IndustrialTriggerMessage) -> None:
        if not message.sequence_id.isdigit():
            return
        key = message.product_id or "*"
        value = int(message.sequence_id)
        current = self._sequence_watermarks.get(key)
        if current is None or value > current:
            self._sequence_watermarks[key] = value


def _event_key(product_id: str | None, sequence_id: str) -> str:
    return contracts.event_key_for(product_id, sequence_id)
