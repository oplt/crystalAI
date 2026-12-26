"""Disposable PostgreSQL upgrade and schema conformance tests."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime

import pytest
from alembic.script import ScriptDirectory
from backend.alembic.support import (
    SUPPORTED_REVISIONS,
    UNSUPPORTED_REVISIONS,
    reject_unsupported_revision,
)
from backend.core.db.base import Base
from sqlalchemy import inspect, text

from alembic import command

pytestmark = pytest.mark.integration


def _script_directory(config) -> ScriptDirectory:
    return ScriptDirectory.from_config(config)


@pytest.mark.parametrize("migrated_db", ["head"], indirect=True)
@pytest.mark.asyncio
async def test_fresh_database_upgrades_to_one_head(migrated_db):
    config, db = migrated_db
    script = _script_directory(config)
    assert script.get_heads() == ["a6c8e1f3b205"]

    def inspect_schema(sync_connection):
        inspector = inspect(sync_connection.get_bind())
        assert "crystal_calibrations" in inspector.get_table_names()
        assert "crystal_recipe_versions" in inspector.get_table_names()
        assert "crystal_training_jobs" in inspector.get_table_names()
        assert "crystal_training_outbox" in inspector.get_table_names()
        assert "crystal_inspection_dispatch_outbox" in inspector.get_table_names()
        assert "crystal_inspection_results" in inspector.get_table_names()

        calibration_columns = {
            column["name"] for column in inspector.get_columns("crystal_calibrations")
        }
        assert {
            "station_id",
            "camera_id",
            "lens_id",
            "version",
            "geometry_json",
            "uncertainty_json",
            "status",
            "checksum",
        } <= calibration_columns

        calibration_indexes = {
            index["name"] for index in inspector.get_indexes("crystal_calibrations")
        }
        assert "ix_crystal_calibrations_station_camera" in calibration_indexes
        assert "ix_crystal_calibrations_status" in calibration_indexes
        assert "uq_crystal_calibrations_scope_version" in calibration_indexes

        result_columns = {
            column["name"] for column in inspector.get_columns("crystal_inspection_results")
        }
        assert {
            "recipe_version_id",
            "recipe_checksum",
            "contract_version",
            "attempt_generation",
            "transforms_json",
            "calibrations_json",
            "artifacts_json",
        } <= result_columns

        trigger_columns = {
            column["name"] for column in inspector.get_columns("crystal_industrial_triggers")
        }
        assert "request_fingerprint" in trigger_columns

        training_columns = {
            column["name"] for column in inspector.get_columns("crystal_training_jobs")
        }
        assert {
            "attempt_count",
            "lease_owner",
            "lease_expires_at",
            "heartbeat_at",
            "dataset_checksum",
            "dataset_snapshot_json",
            "evaluation_json",
            "dependency_versions_json",
        } <= training_columns

    await db.run_sync(inspect_schema)

    def inspect_orm(sync_connection):
        inspector = inspect(sync_connection.get_bind())
        for table_name in (
            "crystal_calibrations",
            "crystal_inspection_results",
            "crystal_inspection_dispatch_outbox",
            "crystal_training_jobs",
            "crystal_training_outbox",
        ):
            orm_table = Base.metadata.tables[table_name]
            migrated_columns = {column["name"] for column in inspector.get_columns(table_name)}
            assert {column.name for column in orm_table.columns} <= migrated_columns

    await db.run_sync(inspect_orm)


@pytest.mark.parametrize("migrated_db", ["505f8e3a40c9"], indirect=True)
@pytest.mark.asyncio
async def test_505_upgrade_preserves_calibration_training_and_outbox(migrated_db):
    config, db = migrated_db
    now = datetime.now(UTC)

    await db.execute(
        text(
            """
            INSERT INTO users (
                id, email, password_hash, full_name, is_active, is_verified,
                is_admin, mfa_enabled, mfa_secret, created_at
            ) VALUES (
                :id, :email, :password, NULL, true, true, false, false, NULL, :now
            )
            ON CONFLICT (id) DO NOTHING
            """
        ),
        {
            "id": "upgrade-user",
            "email": "upgrade@example.invalid",
            "password": "not-used",
            "now": now,
        },
    )
    await db.execute(
        text(
            """
            INSERT INTO crystal_stations (
                id, name, description, location, status, config_json,
                created_by_id, created_at, updated_at, workspace_id
            ) VALUES (
                'upgrade-station', 'Upgrade station', NULL, NULL, 'active',
                '{}'::json, 'upgrade-user', :now, :now, 'crystal'
            )
            ON CONFLICT (id) DO NOTHING
            """
        ),
        {"now": now},
    )
    await db.execute(
        text(
            """
            INSERT INTO crystal_calibrations (
                id, station_id, camera_id, lens_id, version, geometry_json,
                uncertainty_json, status, checksum, notes, approval_notes,
                created_by_id, approved_by_id, approved_at, created_at,
                updated_at, workspace_id
            ) VALUES (
                'upgrade-calibration', 'upgrade-station', NULL, 'lens-a',
                'cal-v1', CAST(:geometry AS json),
                CAST(:uncertainty AS json), 'approved',
                :checksum, 'preserve-me', NULL, 'upgrade-user', 'upgrade-user',
                :now, :now, :now, 'crystal'
            )
            ON CONFLICT (id) DO NOTHING
            """
        ),
        {
            "now": now,
            "checksum": "d" * 64,
            "geometry": '{"focal_length_mm":50}',
            "uncertainty": '{"scale_factor":0.01}',
        },
    )
    await db.execute(
        text(
            """
            INSERT INTO crystal_datasets (
                id, name, description, license_json, created_by_id,
                created_at, updated_at, workspace_id
            ) VALUES (
                'upgrade-dataset', 'Upgrade dataset', NULL, '{}'::json,
                'upgrade-user', :now, :now, 'crystal'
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
                'upgrade-dataset-version', 'upgrade-dataset', 'v1', 'published',
                '{}'::json, :checksum, NULL, 1, 1, 1, 'upgrade-user',
                'upgrade-user', :now, :now, 'crystal'
            )
            ON CONFLICT (id) DO NOTHING
            """
        ),
        {"now": now, "checksum": "e" * 64},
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
                'upgrade-job', 'upgrade-dataset-version', NULL, NULL,
                'Preserved job', 'local', 'running', '{}'::json, 50.0,
                1, 2, '{}'::json, '[]'::json, NULL, NULL, '{}'::json, NULL,
                false, 'upgrade-idempotency', 'fingerprint', 2,
                'worker-a', :now, :now, 'provider-job', 42, 1800, 10000,
                :checksum, '{}'::json, '{}'::json, '{}'::json,
                'upgrade-user', :now, :now, NULL, 'crystal'
            )
            ON CONFLICT (id) DO NOTHING
            """
        ),
        {"now": now, "checksum": "f" * 64},
    )
    await db.execute(
        text(
            """
            INSERT INTO crystal_training_outbox (
                event_id, job_id, status, attempts, available_at,
                published_at, last_error, payload_json, created_at, workspace_id
            ) VALUES (
                'upgrade-event', 'upgrade-job', 'pending', 1, :now, NULL,
                NULL, CAST(:payload AS json), :now, 'crystal'
            )
            ON CONFLICT (event_id) DO NOTHING
            """
        ),
        {"now": now, "payload": '{"preserve":true}'},
    )
    await db.commit()

    await asyncio.to_thread(command.upgrade, config, "head")

    calibration = (
        (
            await db.execute(
                text(
                    "SELECT version, notes, checksum, geometry_json "
                    "FROM crystal_calibrations WHERE id = 'upgrade-calibration'"
                )
            )
        )
        .mappings()
        .one()
    )
    assert calibration["version"] == "cal-v1"
    assert calibration["notes"] == "preserve-me"
    assert calibration["checksum"] == "d" * 64

    job = (
        (
            await db.execute(
                text(
                    "SELECT status, attempt_count, lease_owner, request_fingerprint "
                    "FROM crystal_training_jobs WHERE id = 'upgrade-job'"
                )
            )
        )
        .mappings()
        .one()
    )
    assert job["status"] == "running"
    assert job["attempt_count"] == 2
    assert job["lease_owner"] == "worker-a"
    assert job["request_fingerprint"] == "fingerprint"

    outbox = (
        (
            await db.execute(
                text(
                    "SELECT status, attempts, payload_json "
                    "FROM crystal_training_outbox WHERE event_id = 'upgrade-event'"
                )
            )
        )
        .mappings()
        .one()
    )
    assert outbox["status"] == "pending"
    assert outbox["attempts"] == 1
    assert outbox["payload_json"]["preserve"] is True


def test_supported_and_unsupported_revision_inventory():
    assert {
        "505f8e3a40c9",
        "8a1c2d3e4f5a",
        "9b2d4e6f8a0c",
        "e7a91c4d2f60",
        "a6c8e1f3b205",
    } == SUPPORTED_REVISIONS
    assert {
        "0001",
        "9bd472ca8e9e",
        "13dd54000ada",
        "k1f7a8b9c0d1",
        "l2a8b9c0d1e2",
        "7b42c9d1e805",
    } <= UNSUPPORTED_REVISIONS

    for revision in UNSUPPORTED_REVISIONS:
        with pytest.raises(RuntimeError, match=r"Unsupported|Unknown"):
            reject_unsupported_revision(revision)
