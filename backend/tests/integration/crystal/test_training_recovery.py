"""Training claim, stale-attempt, retry and outbox recovery tests."""

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from backend.modules.crystal.model_registry.models import CrystalModel
from backend.modules.crystal.training import repository, service
from backend.modules.crystal.training.models import TrainingStatus
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker

pytestmark = pytest.mark.integration


async def _insert_training_fixture(db, *, job_id="recovery-job"):
    now = datetime.now(UTC)
    await db.execute(
        text(
            """
            INSERT INTO users (
                id, email, password_hash, is_active, is_verified, is_admin,
                mfa_enabled, created_at
            ) VALUES (
                'training-user', 'training@example.invalid', 'unused',
                true, true, false, false, :now
            )
            ON CONFLICT (id) DO NOTHING
            """
        ),
        {"now": now},
    )
    await db.execute(
        text(
            """
            INSERT INTO crystal_datasets (
                id, name, description, license_json, created_by_id,
                created_at, updated_at, workspace_id
            ) VALUES (
                'training-dataset', 'Training dataset', NULL, '{}'::json,
                'training-user', :now, :now, 'crystal'
            )
            ON CONFLICT (id) DO NOTHING
            """
        ),
        {"now": now},
    )
    await db.execute(
        text(
            """
            INSERT INTO crystal_dataset_versions (
                id, dataset_id, version, status, manifest_json, checksum,
                validation_error, train_count, validation_count, test_count,
                created_by_id, published_by_id, created_at, published_at, workspace_id
            ) VALUES (
                'training-dataset-v1', 'training-dataset', 'v1', 'published',
                '{}'::json, :checksum, NULL, 1, 1, 1, 'training-user',
                'training-user', :now, :now, 'crystal'
            )
            ON CONFLICT (id) DO NOTHING
            """
        ),
        {"now": now, "checksum": "c" * 64},
    )
    await db.execute(
        text(
            """
            INSERT INTO crystal_training_jobs (
                id, dataset_version_id, model_id, model_version_id, name,
                provider, status, config_json, progress, current_epoch,
                total_epochs, metrics_json, logs_json, export_storage_key,
                export_checksum, portable_export_json, error_message,
                cancel_requested, idempotency_key, request_fingerprint,
                attempt_count, lease_owner, lease_expires_at, heartbeat_at,
                provider_job_id, seed, timeout_seconds, max_items,
                dataset_checksum, dataset_snapshot_json, evaluation_json,
                dependency_versions_json, created_by_id, created_at,
                started_at, completed_at, workspace_id
            ) VALUES (
                :job_id, 'training-dataset-v1', NULL, NULL, 'Recovery job',
                'local', 'queued', '{}'::json, 0.0, 0, 1, '{}'::json,
                '[]'::json, NULL, NULL, '{}'::json, NULL, false,
                :idempotency, 'fingerprint', 0, NULL, NULL, NULL, NULL,
                42, 1800, 10000, :checksum, '{}'::json, '{}'::json,
                '{}'::json, 'training-user', :now, NULL, NULL, 'crystal'
            )
            ON CONFLICT (id) DO NOTHING
            """
        ),
        {
            "job_id": job_id,
            "idempotency": f"key-{job_id}",
            "checksum": "c" * 64,
            "now": now,
        },
    )
    await db.commit()


@pytest.mark.parametrize("migrated_db", ["head"], indirect=True)
@pytest.mark.asyncio
async def test_concurrent_claims_execute_only_one_attempt(migrated_db):
    config, db = migrated_db
    del config
    await _insert_training_fixture(db)
    first = await repository.claim_job(db, job_id="recovery-job", worker_id="worker-a")
    second = await repository.claim_job(db, job_id="recovery-job", worker_id="worker-b")
    assert first is not None
    assert first.attempt_count == 1
    assert first.lease_owner == "worker-a"
    assert second is None


@pytest.mark.parametrize("migrated_db", ["head"], indirect=True)
@pytest.mark.asyncio
async def test_stale_worker_cannot_heartbeat_or_finalize(migrated_db):
    config, db = migrated_db
    del config
    await _insert_training_fixture(db)
    first = await repository.claim_job(db, job_id="recovery-job", worker_id="worker-a")
    assert first is not None

    stale_claim = await repository.claim_job(db, job_id="recovery-job", worker_id="worker-b")
    assert stale_claim is None

    assert not await repository.heartbeat_job(
        db,
        job_id="recovery-job",
        lease_owner="worker-b",
        attempt_count=99,
    )
    assert not await repository.finalize_success(
        db,
        job_id="recovery-job",
        lease_owner="worker-b",
        attempt_count=99,
        model_id="model",
        model_version_id="version",
        metrics={"test": {}},
        logs=[],
        portable_export={},
        export_storage_key=None,
        export_checksum=None,
        evaluation={},
        dependencies={},
    )

    row = (
        (
            await db.execute(
                text(
                    "SELECT status, lease_owner, attempt_count "
                    "FROM crystal_training_jobs WHERE id = 'recovery-job'"
                )
            )
        )
        .mappings()
        .one()
    )
    assert row["status"] == TrainingStatus.RUNNING.value
    assert row["lease_owner"] == "worker-a"
    assert row["attempt_count"] == 1


@pytest.mark.parametrize("migrated_db", ["head"], indirect=True)
@pytest.mark.asyncio
async def test_expired_attempt_cannot_write_before_recovery_replaces_it(migrated_db):
    config, db = migrated_db
    del config
    await _insert_training_fixture(db, job_id="lease-expired-job")
    claimed = await repository.claim_job(db, job_id="lease-expired-job", worker_id="worker-expired")
    assert claimed is not None

    expired = datetime.now(UTC) - timedelta(minutes=10)
    await db.execute(
        text(
            "UPDATE crystal_training_jobs "
            "SET lease_expires_at = :expired WHERE id = 'lease-expired-job'"
        ),
        {"expired": expired},
    )
    await db.commit()

    assert not await repository.is_attempt_active(
        db,
        job_id="lease-expired-job",
        lease_owner="worker-expired",
        attempt_count=claimed.attempt_count,
    )
    assert not await repository.heartbeat_job(
        db,
        job_id="lease-expired-job",
        lease_owner="worker-expired",
        attempt_count=claimed.attempt_count,
    )
    assert not await repository.finalize_waiting_import(
        db,
        job_id="lease-expired-job",
        lease_owner="worker-expired",
        attempt_count=claimed.attempt_count,
        metrics={},
        logs=[],
        portable_export={},
        export_storage_key=None,
        export_checksum=None,
    )
    assert not await repository.finalize_success(
        db,
        job_id="lease-expired-job",
        lease_owner="worker-expired",
        attempt_count=claimed.attempt_count,
        model_id="model",
        model_version_id="version",
        metrics={},
        logs=[],
        portable_export={},
        export_storage_key=None,
        export_checksum=None,
        evaluation={},
        dependencies={},
    )
    assert (
        await repository.finalize_failure(
            db,
            job_id="lease-expired-job",
            lease_owner="worker-expired",
            attempt_count=claimed.attempt_count,
            error_message="late worker failure",
        )
        == "stale"
    )

    await db.execute(
        text(
            "UPDATE crystal_training_jobs "
            "SET cancel_requested = true WHERE id = 'lease-expired-job'"
        )
    )
    await db.commit()
    assert not await repository.finalize_cancelled(
        db,
        job_id="lease-expired-job",
        lease_owner="worker-expired",
        attempt_count=claimed.attempt_count,
    )

    row = (
        (
            await db.execute(
                text(
                    "SELECT status, lease_owner, attempt_count "
                    "FROM crystal_training_jobs WHERE id = 'lease-expired-job'"
                )
            )
        )
        .mappings()
        .one()
    )
    assert row["status"] == TrainingStatus.RUNNING.value
    assert row["lease_owner"] == "worker-expired"
    assert row["attempt_count"] == claimed.attempt_count
    assert await repository.recover_stale_jobs(db) == 1
    row = (
        (
            await db.execute(
                text(
                    "SELECT status, lease_owner "
                    "FROM crystal_training_jobs WHERE id = 'lease-expired-job'"
                )
            )
        )
        .mappings()
        .one()
    )
    assert row["status"] == TrainingStatus.CANCELLED.value
    assert row["lease_owner"] is None


@pytest.mark.parametrize("migrated_db", ["head"], indirect=True)
@pytest.mark.asyncio
async def test_expired_attempt_requeues_with_fresh_outbox_and_cancel_can_finalize(migrated_db):
    config, db = migrated_db
    del config
    await _insert_training_fixture(db, job_id="expired-job")
    claimed = await repository.claim_job(db, job_id="expired-job", worker_id="worker-expired")
    assert claimed is not None

    expired = datetime.now(UTC) - timedelta(minutes=10)
    await db.execute(
        text(
            "UPDATE crystal_training_jobs SET lease_expires_at = :expired WHERE id = 'expired-job'"
        ),
        {"expired": expired},
    )
    await db.commit()
    assert await repository.recover_stale_jobs(db) == 1

    row = (
        (
            await db.execute(
                text(
                    "SELECT status, lease_owner, attempt_count "
                    "FROM crystal_training_jobs WHERE id = 'expired-job'"
                )
            )
        )
        .mappings()
        .one()
    )
    assert row["status"] == TrainingStatus.QUEUED.value
    assert row["lease_owner"] is None
    assert row["attempt_count"] == 1
    outbox = (
        (
            await db.execute(
                text(
                    "SELECT job_id, status, payload_json "
                    "FROM crystal_training_outbox "
                    "WHERE job_id = 'expired-job'"
                )
            )
        )
        .mappings()
        .one()
    )
    assert outbox["job_id"] == "expired-job"
    assert outbox["status"] == "pending"
    assert outbox["payload_json"]["attempt"] == 2

    await repository.cancel_job(db, job_id="expired-job")

    cancelled_claim = await repository.claim_job(
        db, job_id="expired-job", worker_id="worker-cancelled"
    )
    assert cancelled_claim is None
    row = (
        (
            await db.execute(
                text(
                    "SELECT status, cancel_requested "
                    "FROM crystal_training_jobs WHERE id = 'expired-job'"
                )
            )
        )
        .mappings()
        .one()
    )
    assert row["status"] == TrainingStatus.CANCELLED.value
    assert row["cancel_requested"] is True


@pytest.mark.parametrize("migrated_db", ["head"], indirect=True)
@pytest.mark.asyncio
async def test_max_attempts_fail_and_outbox_claim_is_crash_safe(migrated_db):
    config, db = migrated_db
    del config
    await _insert_training_fixture(db, job_id="max-job")
    claimed = await repository.claim_job(db, job_id="max-job", worker_id="worker-max")
    assert claimed is not None
    await db.execute(
        text(
            "UPDATE crystal_training_jobs "
            "SET status = 'running', lease_owner = 'worker-max', "
            "attempt_count = 5, lease_expires_at = :expired "
            "WHERE id = 'max-job'"
        ),
        {"expired": datetime.now(UTC) - timedelta(minutes=10)},
    )
    await db.commit()
    assert await repository.recover_stale_jobs(db) == 1

    row = (
        (
            await db.execute(
                text("SELECT status, error_message FROM crystal_training_jobs WHERE id = 'max-job'")
            )
        )
        .mappings()
        .one()
    )
    assert row["status"] == TrainingStatus.FAILED.value
    assert "Maximum training attempts" in row["error_message"]

    await db.execute(
        text(
            """
            INSERT INTO crystal_training_outbox (
                event_id, job_id, status, attempts, available_at,
                published_at, last_error, payload_json, created_at, workspace_id
            ) VALUES (
                'outbox-a', 'max-job', 'pending', 0, :now, NULL, NULL,
                '{}'::json, :now, 'crystal'
            ), (
                'outbox-b', 'max-job', 'pending', 0, :now, NULL, NULL,
                '{}'::json, :now, 'crystal'
            )
            ON CONFLICT (event_id) DO NOTHING
            """
        ),
        {"now": datetime.now(UTC)},
    )
    await db.commit()

    claimed = await repository.claim_outbox_rows(db, limit=2)
    assert len(claimed) == 2
    assert all(row.status == "leased" for row in claimed)
    assert await repository.mark_outbox_published(
        db, event_id=claimed[0].event_id, lease_owner=claimed[0].lease_owner
    )
    assert not await repository.mark_outbox_published(
        db, event_id=claimed[0].event_id, lease_owner=claimed[0].lease_owner
    )

    crashed_event = claimed[1].event_id
    await db.execute(
        text(
            "UPDATE crystal_training_outbox SET available_at = :expired WHERE event_id = :event_id"
        ),
        {
            "expired": datetime.now(UTC) - timedelta(minutes=10),
            "event_id": crashed_event,
        },
    )
    await db.commit()
    recovered = await repository.claim_outbox_rows(db, limit=1)
    assert len(recovered) == 1
    assert recovered[0].event_id == crashed_event


@pytest.mark.parametrize("migrated_db", ["head"], indirect=True)
@pytest.mark.asyncio
async def test_claim_snapshot_survives_replacement_and_stale_worker_is_fenced(migrated_db):
    config, db = migrated_db
    del config
    await _insert_training_fixture(db, job_id="replacement-job")
    original = await repository.claim_job(db, job_id="replacement-job", worker_id="worker-a")
    assert original is not None
    original_identity = (original.id, original.lease_owner, original.attempt_count)

    await db.execute(
        text(
            "UPDATE crystal_training_jobs SET lease_expires_at = :expired "
            "WHERE id = 'replacement-job'"
        ),
        {"expired": datetime.now(UTC) - timedelta(minutes=10)},
    )
    await db.commit()
    assert await repository.recover_stale_jobs(db) == 1
    replacement = await repository.claim_job(db, job_id="replacement-job", worker_id="worker-b")
    assert replacement is not None
    assert replacement.attempt_count == 2

    # The first claim is a snapshot, not a live ORM reference that can be
    # overwritten by recovery or by the replacement claim.
    assert (original.lease_owner, original.attempt_count) == original_identity[1:]
    assert not await repository.heartbeat_job(
        db,
        job_id=original_identity[0],
        lease_owner=original_identity[1],
        attempt_count=original_identity[2],
    )
    assert (
        await repository.finalize_failure(
            db,
            job_id=original_identity[0],
            lease_owner=original_identity[1],
            attempt_count=original_identity[2],
            error_message="stale failure",
        )
        == "stale"
    )
    assert not await repository.finalize_success(
        db,
        job_id=original_identity[0],
        lease_owner=original_identity[1],
        attempt_count=original_identity[2],
        model_id="stale-model",
        model_version_id="stale-version",
        metrics={},
        logs=[],
        portable_export={},
        export_storage_key=None,
        export_checksum=None,
        evaluation={},
        dependencies={},
    )
    assert (
        await repository.cancel_job(
            db,
            job_id=original_identity[0],
            lease_owner=original_identity[1],
            attempt_count=original_identity[2],
        )
        is None
    )
    row = (
        (
            await db.execute(
                text(
                    "SELECT status, lease_owner, attempt_count, model_id "
                    "FROM crystal_training_jobs WHERE id = 'replacement-job'"
                )
            )
        )
        .mappings()
        .one()
    )
    assert row["status"] == TrainingStatus.RUNNING.value
    assert row["lease_owner"] == "worker-b"
    assert row["attempt_count"] == 2
    assert row["model_id"] is None


@pytest.mark.parametrize("migrated_db", ["head"], indirect=True)
@pytest.mark.asyncio
async def test_exhausted_queued_job_is_terminated_instead_of_claimed(migrated_db):
    config, db = migrated_db
    del config
    await _insert_training_fixture(db, job_id="exhausted-job")
    await db.execute(
        text(
            "UPDATE crystal_training_jobs SET attempt_count = 5, status = 'queued' "
            "WHERE id = 'exhausted-job'"
        )
    )
    await db.commit()

    assert await repository.claim_job(db, job_id="exhausted-job", worker_id="worker-max") is None
    row = (
        (
            await db.execute(
                text(
                    "SELECT status, error_message FROM crystal_training_jobs "
                    "WHERE id = 'exhausted-job'"
                )
            )
        )
        .mappings()
        .one()
    )
    assert row["status"] == TrainingStatus.FAILED.value
    assert "Maximum training attempts" in row["error_message"]


@pytest.mark.parametrize("migrated_db", ["head"], indirect=True)
@pytest.mark.asyncio
async def test_stale_delivery_cannot_claim_a_newer_attempt(migrated_db):
    config, db = migrated_db
    del config
    await _insert_training_fixture(db, job_id="delivery-job")
    first = await repository.claim_job(db, job_id="delivery-job", worker_id="worker-a")
    assert first is not None
    await db.execute(
        text(
            "UPDATE crystal_training_jobs SET status = 'queued', attempt_count = 1, "
            "lease_owner = NULL, lease_expires_at = NULL, heartbeat_at = NULL "
            "WHERE id = 'delivery-job'"
        )
    )
    await db.commit()

    assert (
        await repository.claim_job(
            db,
            job_id="delivery-job",
            worker_id="worker-stale",
            expected_attempt=1,
        )
        is None
    )
    fresh = await repository.claim_job(
        db,
        job_id="delivery-job",
        worker_id="worker-fresh",
        expected_attempt=2,
    )
    assert fresh is not None
    assert fresh.attempt_count == 2


@pytest.mark.parametrize("migrated_db", ["head"], indirect=True)
@pytest.mark.asyncio
async def test_outbox_lease_fences_stale_ack_and_recovers_crash(migrated_db):
    config, db = migrated_db
    del config
    await _insert_training_fixture(db, job_id="outbox-job")
    now = datetime.now(UTC)
    await db.execute(
        text(
            """
            INSERT INTO crystal_training_outbox (
                event_id, job_id, status, attempts, available_at,
                published_at, last_error, payload_json, created_at, workspace_id
            ) VALUES (
                'outbox-lease', 'outbox-job', 'pending', 0, :now, NULL, NULL,
                '{"job_id": "outbox-job", "attempt": 1}'::json, :now, 'crystal'
            )
            """
        ),
        {"now": now},
    )
    await db.commit()

    factory = async_sessionmaker(bind=db.bind, expire_on_commit=False)
    async with factory() as dispatcher_db:
        claimed = await repository.claim_outbox_rows(
            dispatcher_db,
            limit=1,
            now=now,
            lease_owner="dispatcher-a",
        )
    assert len(claimed) == 1
    event = claimed[0]
    assert event.status == "leased"
    assert event.lease_owner == "dispatcher-a"

    async with factory() as other_dispatcher_db:
        assert (
            await repository.claim_outbox_rows(
                other_dispatcher_db,
                limit=1,
                now=now,
                lease_owner="dispatcher-b",
            )
            == []
        )

    await db.execute(
        text(
            "UPDATE crystal_training_outbox SET available_at = :expired "
            "WHERE event_id = 'outbox-lease'"
        ),
        {"expired": now - timedelta(minutes=1)},
    )
    await db.commit()
    assert not await repository.mark_outbox_published(
        db,
        event_id=event.event_id,
        lease_owner="dispatcher-a",
        now=now + timedelta(minutes=10),
    )
    recovered = await repository.claim_outbox_rows(
        db,
        limit=1,
        now=now + timedelta(minutes=10),
        lease_owner="dispatcher-b",
    )
    assert len(recovered) == 1
    assert recovered[0].event_id == event.event_id
    assert recovered[0].lease_owner == "dispatcher-b"
    assert not await repository.mark_outbox_published(
        db, event_id=event.event_id, lease_owner="dispatcher-a"
    )
    assert await repository.mark_outbox_published(
        db, event_id=event.event_id, lease_owner="dispatcher-b"
    )
    assert not await repository.mark_outbox_published(
        db, event_id=event.event_id, lease_owner="dispatcher-b"
    )


@pytest.mark.parametrize("migrated_db", ["head"], indirect=True)
@pytest.mark.asyncio
async def test_concurrent_dispatchers_claim_disjoint_outbox_rows(migrated_db):
    config, db = migrated_db
    del config
    await _insert_training_fixture(db, job_id="outbox-concurrent-job")
    now = datetime.now(UTC)
    await db.execute(
        text(
            """
            INSERT INTO crystal_training_outbox (
                event_id, job_id, status, attempts, available_at,
                published_at, last_error, payload_json, created_at, workspace_id
            ) VALUES
                ('outbox-concurrent-a', 'outbox-concurrent-job', 'pending', 0, :now,
                 NULL, NULL, '{}'::json, :now, 'crystal'),
                ('outbox-concurrent-b', 'outbox-concurrent-job', 'pending', 0, :now,
                 NULL, NULL, '{}'::json, :now, 'crystal')
            """
        ),
        {"now": now},
    )
    await db.commit()

    factory = async_sessionmaker(bind=db.bind, expire_on_commit=False)
    async with factory() as first_db, factory() as second_db:
        first, second = await asyncio.gather(
            repository.claim_outbox_rows(first_db, limit=1, now=now, lease_owner="dispatcher-a"),
            repository.claim_outbox_rows(second_db, limit=1, now=now, lease_owner="dispatcher-b"),
        )
    claimed = first + second
    assert len(claimed) == 2
    assert len({row.event_id for row in claimed}) == 2
    assert {row.lease_owner for row in claimed} == {"dispatcher-a", "dispatcher-b"}
    assert all(row.status == "leased" for row in claimed)


@pytest.mark.parametrize("migrated_db", ["head"], indirect=True)
@pytest.mark.asyncio
async def test_concurrent_job_claims_have_one_winner(migrated_db):
    config, db = migrated_db
    del config
    await _insert_training_fixture(db, job_id="concurrent-job")
    factory = async_sessionmaker(bind=db.bind, expire_on_commit=False)
    async with factory() as first_db, factory() as second_db:
        first, second = await asyncio.gather(
            repository.claim_job(first_db, job_id="concurrent-job", worker_id="worker-a"),
            repository.claim_job(second_db, job_id="concurrent-job", worker_id="worker-b"),
        )
    claims = [claim for claim in (first, second) if claim is not None]
    assert len(claims) == 1
    assert claims[0].attempt_count == 1
    row = (
        (
            await db.execute(
                text(
                    "SELECT status, lease_owner, attempt_count FROM crystal_training_jobs "
                    "WHERE id = 'concurrent-job'"
                )
            )
        )
        .mappings()
        .one()
    )
    assert row["status"] == TrainingStatus.RUNNING.value
    assert row["lease_owner"] == claims[0].lease_owner
    assert row["attempt_count"] == 1


@pytest.mark.parametrize("migrated_db", ["head"], indirect=True)
@pytest.mark.asyncio
async def test_expired_cancelled_dead_worker_reaches_cancelled(migrated_db):
    config, db = migrated_db
    del config
    await _insert_training_fixture(db, job_id="cancel-dead-job")
    claimed = await repository.claim_job(db, job_id="cancel-dead-job", worker_id="worker-dead")
    assert claimed is not None
    await db.execute(
        text(
            "UPDATE crystal_training_jobs SET cancel_requested = true, "
            "lease_expires_at = :expired WHERE id = 'cancel-dead-job'"
        ),
        {"expired": datetime.now(UTC) - timedelta(minutes=10)},
    )
    await db.commit()

    assert await repository.recover_stale_jobs(db) == 1
    row = (
        (
            await db.execute(
                text(
                    "SELECT status, cancel_requested, lease_owner FROM crystal_training_jobs "
                    "WHERE id = 'cancel-dead-job'"
                )
            )
        )
        .mappings()
        .one()
    )
    assert row["status"] == TrainingStatus.CANCELLED.value
    assert row["cancel_requested"] is True
    assert row["lease_owner"] is None
    assert (
        await db.scalar(
            text("SELECT count(*) FROM crystal_training_outbox WHERE job_id = 'cancel-dead-job'")
        )
        == 0
    )


@pytest.mark.parametrize("migrated_db", ["head"], indirect=True)
@pytest.mark.asyncio
async def test_broker_failure_is_retryable_and_stale_ack_is_harmless(migrated_db):
    config, db = migrated_db
    del config
    await _insert_training_fixture(db, job_id="broker-job")
    now = datetime.now(UTC)
    await db.execute(
        text(
            """
            INSERT INTO crystal_training_outbox (
                event_id, job_id, status, attempts, available_at,
                published_at, last_error, payload_json, created_at, workspace_id
            ) VALUES (
                'outbox-broker', 'broker-job', 'pending', 0, :now, NULL, NULL,
                '{"job_id": "broker-job", "attempt": 1}'::json, :now, 'crystal'
            )
            """
        ),
        {"now": now},
    )
    await db.commit()
    claimed = await repository.claim_outbox_rows(db, limit=1, now=now, lease_owner="dispatcher-a")
    assert len(claimed) == 1
    assert await repository.mark_outbox_failure(
        db, event_id="outbox-broker", lease_owner="dispatcher-a", now=now
    )
    row = (
        (
            await db.execute(
                text(
                    "SELECT status, attempts, lease_owner, available_at "
                    "FROM crystal_training_outbox WHERE event_id = 'outbox-broker'"
                )
            )
        )
        .mappings()
        .one()
    )
    assert row["status"] == "pending"
    assert row["attempts"] == 1
    assert row["lease_owner"] is None
    assert row["available_at"] > now

    retry = await repository.claim_outbox_rows(
        db,
        limit=1,
        now=now + timedelta(seconds=3),
        lease_owner="dispatcher-b",
    )
    assert len(retry) == 1
    assert not await repository.mark_outbox_published(
        db, event_id="outbox-broker", lease_owner="dispatcher-a"
    )
    assert await repository.mark_outbox_published(
        db, event_id="outbox-broker", lease_owner="dispatcher-b"
    )


@pytest.mark.parametrize("migrated_db", ["head"], indirect=True)
@pytest.mark.asyncio
async def test_fenced_finalize_rolls_back_registry_writes(migrated_db, monkeypatch):
    config, db = migrated_db
    del config
    await _insert_training_fixture(db, job_id="atomic-job")
    claimed = await repository.claim_job(db, job_id="atomic-job", worker_id="worker-a")
    assert claimed is not None
    attempt = repository.TrainingAttempt.from_job(claimed)
    result = SimpleNamespace(
        metrics={"test": {"map50": 0.8, "map50_95": 0.7, "precision": 0.9, "recall": 0.85}},
        logs=[],
        portable_export={"dependencies": {}},
        export_storage_key="crystal/training/atomic-job/attempt-1/model.onnx",
        export_checksum="b" * 64,
    )

    async def register_and_replace(*_args):
        db.add(
            CrystalModel(
                id="orphan-model",
                name="orphan-model",
                task_type="object_detection",
                description=None,
                created_by_id="training-user",
            )
        )
        await db.flush()
        factory = async_sessionmaker(bind=db.bind, expire_on_commit=False)
        async with factory() as other_db:
            await other_db.execute(
                text(
                    "UPDATE crystal_training_jobs SET lease_owner = 'worker-b', "
                    "attempt_count = 2, lease_expires_at = :future "
                    "WHERE id = 'atomic-job'"
                ),
                {"future": datetime.now(UTC) + timedelta(minutes=5)},
            )
            await other_db.commit()
        return "model-1", "version-1"

    monkeypatch.setattr(service, "_register_trained_model", register_and_replace)
    await service._complete_local_training(db, claimed, SimpleNamespace(), result, attempt)

    assert await db.scalar(text("SELECT count(*) FROM crystal_models")) == 0
    row = (
        (
            await db.execute(
                text(
                    "SELECT lease_owner, attempt_count, status FROM crystal_training_jobs "
                    "WHERE id = 'atomic-job'"
                )
            )
        )
        .mappings()
        .one()
    )
    assert row["lease_owner"] == "worker-b"
    assert row["attempt_count"] == 2
    assert row["status"] == TrainingStatus.RUNNING.value


@pytest.mark.parametrize("migrated_db", ["head"], indirect=True)
@pytest.mark.asyncio
async def test_published_message_without_claim_is_redelivered_after_timeout(migrated_db):
    config, db = migrated_db
    del config
    await _insert_training_fixture(db, job_id="queued-redispatched-job")
    now = datetime.now(UTC)
    stale = now - timedelta(minutes=10)
    await db.execute(
        text(
            "UPDATE crystal_training_jobs SET created_at = :stale "
            "WHERE id = 'queued-redispatched-job'"
        ),
        {"stale": stale},
    )
    await db.execute(
        text(
            """
            INSERT INTO crystal_training_outbox (
                event_id, job_id, status, attempts, available_at,
                published_at, last_error, payload_json, created_at, workspace_id
            ) VALUES (
                'outbox-published-lost', 'queued-redispatched-job', 'published', 0,
                :stale, :stale, NULL,
                '{"job_id": "queued-redispatched-job", "attempt": 1}'::json,
                :stale, 'crystal'
            )
            """
        ),
        {"stale": stale},
    )
    await db.commit()

    assert await repository.recover_stale_jobs(db, now=now) == 1
    events = list(
        (
            await db.execute(
                text(
                    "SELECT status, payload_json FROM crystal_training_outbox "
                    "WHERE job_id = 'queued-redispatched-job' ORDER BY created_at"
                )
            )
        )
        .mappings()
        .all()
    )
    assert [event["status"] for event in events] == ["published", "pending"]
    assert events[1]["payload_json"]["attempt"] == 1
    claimed = await repository.claim_job(
        db,
        job_id="queued-redispatched-job",
        worker_id="worker-redispatched",
        expected_attempt=1,
    )
    assert claimed is not None
    assert claimed.attempt_count == 1


@pytest.mark.parametrize("migrated_db", ["head"], indirect=True)
@pytest.mark.parametrize(
    ("cancel_requested", "expected_status"),
    [(False, TrainingStatus.FAILED.value), (True, TrainingStatus.CANCELLED.value)],
)
@pytest.mark.asyncio
async def test_recovery_terminates_queued_terminal_jobs_without_delivery(
    migrated_db, cancel_requested, expected_status
):
    config, db = migrated_db
    del config
    job_id = f"queued-terminal-{cancel_requested}"
    await _insert_training_fixture(db, job_id=job_id)
    await db.execute(
        text(
            "UPDATE crystal_training_jobs SET attempt_count = :attempts, "
            "cancel_requested = :cancelled WHERE id = :job_id"
        ),
        {
            "attempts": 0 if cancel_requested else 5,
            "cancelled": cancel_requested,
            "job_id": job_id,
        },
    )
    await db.commit()

    assert await repository.recover_stale_jobs(db) == 1
    row = (
        (
            await db.execute(
                text("SELECT status, error_message FROM crystal_training_jobs WHERE id = :job_id"),
                {"job_id": job_id},
            )
        )
        .mappings()
        .one()
    )
    assert row["status"] == expected_status
    if not cancel_requested:
        assert "Maximum training attempts" in row["error_message"]
