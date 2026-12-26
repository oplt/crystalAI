"""Training lease/outbox schema and data-preservation checks."""

from datetime import UTC, datetime

from backend.modules.crystal.training.models import CrystalTrainingJob, CrystalTrainingOutbox
from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import Session


def test_training_job_schema_contains_lease_snapshot_and_outbox_fields():
    job_table = CrystalTrainingJob.__table__
    column_names = {column.name for column in job_table.columns}
    assert {
        "attempt_count",
        "lease_owner",
        "lease_expires_at",
        "heartbeat_at",
        "provider_job_id",
        "dataset_checksum",
        "dataset_snapshot_json",
        "evaluation_json",
        "dependency_versions_json",
    } <= column_names

    index_names = {index.name for index in job_table.indexes}
    assert "ix_crystal_training_jobs_dataset_version_id" in index_names
    assert "ix_crystal_training_jobs_status" in index_names


def test_training_outbox_schema_contains_delivery_fields():
    table = CrystalTrainingOutbox.__table__
    column_names = {column.name for column in table.columns}
    assert {
        "event_id",
        "job_id",
        "status",
        "lease_owner",
        "attempts",
        "available_at",
        "published_at",
        "last_error",
        "payload_json",
    } <= column_names

    index_names = {index.name for index in table.indexes}
    assert "ix_crystal_training_outbox_status_available" in index_names
    assert "ix_crystal_training_outbox_job_id" in index_names


def test_training_rows_preserve_lease_and_terminal_state(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'training-schema.db'}")
    CrystalTrainingJob.__table__.create(engine)
    CrystalTrainingOutbox.__table__.create(engine)

    now = datetime.now(UTC)
    with Session(engine) as db:
        job = CrystalTrainingJob(
            id="job-1",
            dataset_version_id="dataset-v1",
            name="Preserved job",
            provider="local",
            status="running",
            attempt_count=2,
            lease_owner="worker-a",
            lease_expires_at=now,
            heartbeat_at=now,
            dataset_checksum="d" * 64,
            dataset_snapshot_json={"items": ["preserved"]},
            evaluation_json={"metric": "preserved"},
            dependency_versions_json={"python": "3.14"},
            created_by_id="user-1",
        )
        db.add(job)
        db.flush()
        db.add(
            CrystalTrainingOutbox(
                event_id="event-1",
                job_id=job.id,
                status="pending",
                attempts=1,
                available_at=now,
                payload_json={"preserve": True},
            )
        )
        db.commit()

        stored_job = db.get(CrystalTrainingJob, "job-1")
        assert stored_job.status == "running"
        assert stored_job.attempt_count == 2
        assert stored_job.lease_owner == "worker-a"
        assert stored_job.dataset_snapshot_json == {"items": ["preserved"]}
        stored_outbox = db.get(CrystalTrainingOutbox, "event-1")
        assert stored_outbox.status == "pending"
        assert stored_outbox.payload_json == {"preserve": True}

    inspector = inspect(engine)
    assert "crystal_training_jobs" in inspector.get_table_names()
    assert "crystal_training_outbox" in inspector.get_table_names()
    engine.dispose()
