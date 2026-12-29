"""Industrial handshake dedupe, expiry, broker-ack and downstream-ack states."""

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from crystal_runtime.industrial import contracts
from crystal_runtime.industrial.handshake import IndustrialHandshake

NOW = datetime(2026, 1, 1, tzinfo=UTC)


def _trigger(sequence="seq-7", product="product-a", *, ttl=30, issued=None):
    issued = issued or NOW
    return contracts.IndustrialTriggerMessage(
        sequence_id=sequence,
        product_id=product,
        issued_at=issued,
        expires_at=issued + timedelta(seconds=ttl),
    )


def _result(sequence="seq-7", product="product-a"):
    return contracts.IndustrialResultMessage(
        sequence_id=sequence,
        product_id=product,
        status="completed",
        decision="PASS",
        inspection_id="inspection-1",
        event_id="event-1",
        issued_at=NOW + timedelta(seconds=5),
    )


def _ack(sequence, product="product-a"):
    return contracts.IndustrialAckMessage(sequence_id=sequence, product_id=product)


def test_duplicate_trigger_is_recorded_once() -> None:
    handshake = IndustrialHandshake(integration_id="integration")
    first = handshake.observe_trigger(_trigger(), now=NOW)
    duplicate = handshake.observe_trigger(_trigger(), now=NOW)
    assert first == contracts.TriggerDisposition.ACCEPTED
    assert duplicate == contracts.TriggerDisposition.DUPLICATE
    assert handshake.submitted_sequences() == ["seq-7"]


def test_expired_replay_cannot_actuate_a_later_product() -> None:
    handshake = IndustrialHandshake(integration_id="integration")
    accepted = handshake.observe_trigger(_trigger(ttl=10), now=NOW)
    replayed = handshake.observe_trigger(
        _trigger(product="product-b"), now=NOW + timedelta(minutes=5)
    )
    assert accepted == contracts.TriggerDisposition.ACCEPTED
    assert replayed == contracts.TriggerDisposition.EXPIRED
    assert handshake.submitted_sequences() == ["seq-7"]
    assert handshake.record("seq-7", "product-a").state != "acknowledged"


def test_retained_stale_trigger_is_expired_after_restart(tmp_path: Path) -> None:
    ledger = tmp_path / "industrial-ledger"
    first = IndustrialHandshake(integration_id="integration", ledger_dir=ledger)
    first.observe_trigger(_trigger(ttl=1), now=NOW)
    restarted = IndustrialHandshake(integration_id="integration", ledger_dir=ledger)
    disposition = restarted.observe_trigger(
        _trigger(product="product-b"), now=NOW + timedelta(hours=1), retained=True
    )
    assert disposition == contracts.TriggerDisposition.EXPIRED
    assert restarted.submitted_sequences() == ["seq-7"]


def test_out_of_order_numeric_sequence_is_rejected() -> None:
    handshake = IndustrialHandshake(integration_id="integration")
    assert handshake.observe_trigger(_trigger(sequence="10"), now=NOW) == (
        contracts.TriggerDisposition.ACCEPTED
    )
    assert handshake.observe_trigger(_trigger(sequence="9"), now=NOW) == (
        contracts.TriggerDisposition.OUT_OF_ORDER
    )
    assert handshake.observe_trigger(_trigger(sequence="11"), now=NOW) == (
        contracts.TriggerDisposition.ACCEPTED
    )
    assert handshake.submitted_sequences() == ["10", "11"]


def test_non_numeric_sequences_dedupe_without_ordering() -> None:
    handshake = IndustrialHandshake(integration_id="integration")
    handshake.observe_trigger(_trigger(sequence="alpha"), now=NOW)
    handshake.observe_trigger(_trigger(sequence="zulu"), now=NOW)
    handshake.observe_trigger(_trigger(sequence="alpha"), now=NOW)
    assert set(handshake.submitted_sequences()) == {"alpha", "zulu"}


def test_sequence_identity_is_scoped_to_product() -> None:
    handshake = IndustrialHandshake(integration_id="integration")
    assert handshake.observe_trigger(_trigger(sequence="1", product="product-a"), now=NOW) == (
        contracts.TriggerDisposition.ACCEPTED
    )
    assert handshake.observe_trigger(_trigger(sequence="1", product="product-b"), now=NOW) == (
        contracts.TriggerDisposition.ACCEPTED
    )
    handshake.mark_submitted("1", "inspection-a", "product-a")
    handshake.mark_submitted("1", "inspection-b", "product-b")
    assert handshake.record("1", "product-a").inspection_id == "inspection-a"
    assert handshake.record("1", "product-b").inspection_id == "inspection-b"


def test_broker_ack_is_recorded_separately_from_downstream_ack() -> None:
    handshake = IndustrialHandshake(integration_id="integration")
    handshake.observe_trigger(_trigger(), now=NOW)
    handshake.observe_result(_result())
    record = handshake.record("seq-7")
    assert record.state == "result_pending"
    assert record.broker_acked_at is None
    assert record.acknowledged_at is None

    assert handshake.record_broker_ack("seq-7", "mid-42", now=NOW) is True
    record = handshake.record("seq-7")
    assert record.state == "published"
    assert record.broker_message_id == "mid-42"
    assert record.acknowledged_at is None
    assert handshake.pending_results() == []


def test_wrong_sequence_ack_never_acknowledges() -> None:
    handshake = IndustrialHandshake(integration_id="integration")
    handshake.observe_trigger(_trigger(), now=NOW)
    handshake.observe_result(_result())

    assert handshake.observe_ack(_ack("seq-999"), now=NOW) == (
        contracts.AckDisposition.UNKNOWN_SEQUENCE
    )
    assert handshake.observe_ack(_ack("seq-7", product="product-b"), now=NOW) == (
        contracts.AckDisposition.WRONG_SEQUENCE
    )
    assert handshake.observe_ack(_ack("seq-7"), now=NOW) == (contracts.AckDisposition.NOT_PUBLISHED)
    handshake.record_broker_ack("seq-7", "mid-42", now=NOW)
    assert handshake.observe_ack(_ack("seq-7"), now=NOW) == (contracts.AckDisposition.ACKNOWLEDGED)
    assert datetime.fromisoformat(handshake.record("seq-7").acknowledged_at or "") == NOW
    assert handshake.observe_ack(_ack("seq-7"), now=NOW) == (contracts.AckDisposition.ACKNOWLEDGED)


def test_reconnect_republishes_unacknowledged_results_only(tmp_path: Path) -> None:
    ledger = tmp_path / "industrial-ledger"
    handshake = IndustrialHandshake(integration_id="integration", ledger_dir=ledger)
    handshake.observe_trigger(_trigger(sequence="1"), now=NOW)
    handshake.observe_trigger(_trigger(sequence="2", product="product-b"), now=NOW)
    handshake.observe_result(_result(sequence="1"))
    handshake.observe_result(_result(sequence="2", product="product-b"))
    handshake.record_broker_ack("1", "mid-1", now=NOW)

    restarted = IndustrialHandshake(integration_id="integration", ledger_dir=ledger)
    pending = restarted.pending_results()
    assert [record.sequence_id for record in pending] == ["2"]
    # Durable state survives restarts: replays never recreate inspections.
    assert restarted.observe_trigger(_trigger(sequence="1"), now=NOW) == (
        contracts.TriggerDisposition.DUPLICATE
    )
    assert restarted.submitted_sequences() == ["1", "2"]


def test_ledger_rejects_invalid_payloads_without_state_change(tmp_path: Path) -> None:
    handshake = IndustrialHandshake(
        integration_id="integration", ledger_dir=tmp_path / "industrial-ledger"
    )
    handshake.observe_trigger(_trigger(), now=NOW)
    handshake.observe_result(_result())
    count = len(handshake.submitted_sequences())
    handshake.observe_result(
        contracts.IndustrialResultMessage.model_validate(
            {
                "sequence_id": "seq-7",
                "status": "completed",
                "decision": "PASS",
                "event_id": "event-2",
                "issued_at": NOW,
            }
        )
    )
    assert len(handshake.submitted_sequences()) == count
    assert handshake.record("seq-7").inspection_id == "inspection-1"


def test_corrupt_ledger_fails_closed(tmp_path):
    from crystal_runtime.industrial.contracts import IndustrialContractError

    (tmp_path / "handshake.json").write_text("invalid json")
    with pytest.raises(IndustrialContractError, match="corrupt"):
        IndustrialHandshake(integration_id="integration", ledger_dir=tmp_path)


def test_ledger_saturation_rejects_new_trigger_without_losing_pending(monkeypatch):
    monkeypatch.setattr("crystal_runtime.industrial.handshake.MAX_LEDGER_RECORDS", 1)
    handshake = IndustrialHandshake(integration_id="integration")
    handshake.observe_trigger(_trigger("first"), now=NOW)
    with pytest.raises(contracts.IndustrialContractError, match="full"):
        handshake.observe_trigger(_trigger("second"), now=NOW)
    assert handshake.record("first", "product-a").sequence_id == "first"
