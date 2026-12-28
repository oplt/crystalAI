"""HTTP contract tests for inspection creation, status, result, and history."""

import base64
import json
from datetime import UTC, datetime
from types import SimpleNamespace

from backend.core.db.dependencies import get_db
from backend.modules.crystal.dependencies import get_crystal_principal
from backend.modules.crystal.inspections import router as inspection_router
from backend.modules.identity.public import Principal
from fastapi import FastAPI
from fastapi.testclient import TestClient

PNG_1X1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)


def _inspection() -> SimpleNamespace:
    now = datetime.now(UTC)
    return SimpleNamespace(
        id="inspection-1",
        project_id="project-1",
        model_version_id="version-1",
        model_version="v1",
        status="QUEUED",
        decision=None,
        attempt_count=0,
        max_attempts=3,
        error_code=None,
        error_message=None,
        inference_latency_ms=None,
        end_to_end_latency_ms=None,
        created_at=now,
        updated_at=now,
        started_at=None,
        completed_at=None,
        image_storage_key="image-key",
        original_filename="evidence.png",
        image_content_type="image/png",
        image_checksum="checksum",
        image_size_bytes=len(PNG_1X1),
    )


class _Service:
    def __init__(self) -> None:
        self.inspection = _inspection()
        self.result = None
        self.created = None
        self.history_values = None
        self.evidence_values = None

    async def create_inspection(self, **values):
        self.created = values
        return self.inspection

    async def get_inspection(self, **_values):
        return self.inspection

    async def get_result(self, **_values):
        return self.inspection, self.result

    async def list_history(self, **values):
        self.history_values = values
        return [self.inspection], 1, None

    async def get_evidence(self, **values):
        self.evidence_values = values
        return self.inspection, PNG_1X1

    async def stream_evidence(self, **values):
        self.evidence_values = values

        async def _iter():
            yield PNG_1X1

        return self.inspection, len(PNG_1X1), _iter()


def _client(monkeypatch, service: _Service) -> TestClient:
    monkeypatch.setattr(inspection_router, "InspectionService", lambda _db: service)
    app = FastAPI()
    app.include_router(inspection_router.router, prefix="/api/v1/crystal")
    app.dependency_overrides[get_db] = lambda: None
    app.dependency_overrides[get_crystal_principal] = lambda: Principal(
        id="user-1",
        email="user@example.test",
        full_name="User",
        is_active=True,
        is_verified=True,
        is_admin=False,
    )
    return TestClient(app)


def test_create_inspection_accepts_multipart_image(monkeypatch) -> None:
    service = _Service()
    with _client(monkeypatch, service) as client:
        response = client.post(
            "/api/v1/crystal/inspections",
            data={
                "project_id": "project-1",
                "model_version_id": "version-1",
                "rules": json.dumps([{"type": "object_presence", "class_name": "cap"}]),
            },
            files={"file": ("evidence.png", PNG_1X1, "image/png")},
        )

    assert response.status_code == 202
    assert response.json()["status"] == "QUEUED"
    assert service.created["content"] == PNG_1X1
    assert service.created["rules"][0]["class_name"] == "cap"


def test_inspection_status_and_history_have_separate_states(monkeypatch) -> None:
    service = _Service()
    service.inspection.status = "COMPLETED"
    service.inspection.decision = "REVIEW"
    with _client(monkeypatch, service) as client:
        status_response = client.get("/api/v1/crystal/inspections/inspection-1")
        history_response = client.get(
            "/api/v1/crystal/inspections/history", params={"project_id": "project-1"}
        )

    assert status_response.status_code == 200
    assert status_response.json()["status"] == "COMPLETED"
    assert status_response.json()["decision"] == "REVIEW"
    assert status_response.json()["evidence"]["storage_key"] == "image-key"
    assert history_response.status_code == 200
    assert history_response.json()["total"] == 1
    assert history_response.json()["items"][0]["decision"] == "REVIEW"


def test_history_forwards_execution_and_decision_filters(monkeypatch) -> None:
    service = _Service()
    with _client(monkeypatch, service) as client:
        response = client.get(
            "/api/v1/crystal/inspections/history",
            params={"project_id": "project-1", "status": "COMPLETED", "decision": "REVIEW"},
        )

    assert response.status_code == 200
    assert "project_id" not in service.history_values
    assert service.history_values["status"] == "COMPLETED"
    assert service.history_values["decision"] == "REVIEW"
    assert service.history_values["cursor"] is None


def test_history_forwards_stable_cursor(monkeypatch) -> None:
    service = _Service()
    with _client(monkeypatch, service) as client:
        response = client.get(
            "/api/v1/crystal/inspections/history",
            params={"limit": 10, "cursor": "a3Vyc29y"},
        )

    assert response.status_code == 200
    assert service.history_values["cursor"] == "a3Vyc29y"
    assert response.json()["next_cursor"] is None


def test_inspection_evidence_returns_stored_image(monkeypatch) -> None:
    service = _Service()
    with _client(monkeypatch, service) as client:
        response = client.get("/api/v1/crystal/inspections/inspection-1/evidence")

    assert response.status_code == 200
    assert response.content == PNG_1X1
    assert response.headers["content-type"].startswith("image/png")
    assert response.headers["content-length"] == str(len(PNG_1X1))
    assert response.headers["cache-control"] == "private, max-age=3600"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert service.evidence_values["inspection_id"] == "inspection-1"


def test_inspection_evidence_infers_legacy_content_type(monkeypatch) -> None:
    service = _Service()
    service.inspection.image_content_type = "application/octet-stream"
    service.inspection.image_storage_key = "legacy-evidence.png"
    with _client(monkeypatch, service) as client:
        response = client.get("/api/v1/crystal/inspections/inspection-1/evidence")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("image/png")


def test_inspection_result_returns_detections_and_rule_results(monkeypatch) -> None:
    service = _Service()
    service.inspection.status = "COMPLETED"
    service.inspection.decision = "PASS"
    service.result = SimpleNamespace(
        decision="PASS",
        model_version_id="model-v2",
        model_checksum="model-sha",
        calibration_version_id="calibration-v3",
        calibration_checksum="calibration-sha",
        detections_json=[
            {"class_id": 0, "class_name": "cap", "confidence": 0.95, "bbox": [1, 2, 3, 4]}
        ],
        rule_results_json=[{"rule_type": "object_presence", "passed": True, "message": "ok"}],
        stage_results_json=[
            {
                "provider": "measurement",
                "model_version_id": "model-v2",
                "model_version": "v2",
                "model_checksum": "model-sha",
                "calibration_version_id": "calibration-v3",
                "calibration_checksum": "calibration-sha",
                "detections": [
                    {
                        "class_id": 0,
                        "class_name": "measurement",
                        "confidence": 1.0,
                        "bbox": [1.0, 2.0, 3.0, 4.0],
                        "measurements": {
                            "edge_length": 1.0,
                            "edge_length_uncertainty": 0.1,
                            "edge_length_coverage_probability": 0.95,
                        },
                    }
                ],
                "measurements": [
                    {
                        "method": "edge_length",
                        "value": 1.0,
                        "unit": "mm",
                        "uncertainty": 0.1,
                        "coverage_probability": 0.95,
                        "points_px": [[1.0, 2.0], [3.0, 4.0]],
                        "roi": [1.0, 2.0, 3.0, 4.0],
                        "calibration_version_id": "calibration-v3",
                        "calibration_version": "3",
                        "calibration_checksum": "calibration-sha",
                        "station_id": "station-1",
                    }
                ],
            }
        ],
        lineage_json={"stages": [{"model_checksum": "model-sha"}]},
        inference_latency_ms=12.5,
        end_to_end_latency_ms=30.0,
    )
    with _client(monkeypatch, service) as client:
        response = client.get("/api/v1/crystal/inspections/inspection-1/result")

    assert response.status_code == 200
    payload = response.json()
    assert payload["decision"] == "PASS"
    assert payload["model_version_id"] == "model-v2"
    assert payload["model_checksum"] == "model-sha"
    assert payload["calibration_version_id"] == "calibration-v3"
    assert payload["calibration_checksum"] == "calibration-sha"
    assert payload["detections"][0]["class_name"] == "cap"
    assert payload["rule_results"][0]["passed"] is True
    assert payload["stage_results"][0]["model_version_id"] == "model-v2"
    assert payload["stage_results"][0]["calibration_version_id"] == "calibration-v3"
    assert payload["lineage"]["stages"][0]["model_checksum"] == "model-sha"
    assert payload["inference_latency_ms"] == 12.5


def test_create_inspection_rejects_oversized_upload_before_service(monkeypatch) -> None:
    service = _Service()
    monkeypatch.setattr(
        "backend.modules.crystal.inspections.service.settings.STORAGE_MAX_OBJECT_BYTES",
        8,
    )
    with _client(monkeypatch, service) as client:
        response = client.post(
            "/api/v1/crystal/inspections",
            data={
                "project_id": "project-1",
                "model_version_id": "version-1",
                "rules": "[]",
            },
            files={"file": ("evidence.png", PNG_1X1, "image/png")},
        )

    assert response.status_code == 413
    assert service.created is None


def test_create_inspection_rejects_too_many_rules_before_service(monkeypatch) -> None:
    service = _Service()
    rules = [{"type": "object_presence", "class_name": "cap"} for _ in range(21)]
    with _client(monkeypatch, service) as client:
        response = client.post(
            "/api/v1/crystal/inspections",
            data={
                "project_id": "project-1",
                "model_version_id": "version-1",
                "rules": json.dumps(rules),
            },
            files={"file": ("evidence.png", PNG_1X1, "image/png")},
        )

    assert response.status_code == 400
    assert service.created is None
