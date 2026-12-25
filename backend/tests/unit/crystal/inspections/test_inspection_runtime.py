"""Backend-side runtime contract and evidence validation tests."""

import base64
import hashlib

import pytest


PNG_1X1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)


def test_versioned_runtime_response_contract() -> None:
    from backend.modules.crystal.inspections.runtime import RuntimeInferenceResponse

    response = RuntimeInferenceResponse.model_validate(
        {
            "contract_version": "1.0",
            "inspection_id": "inspection-1",
            "model_version_id": "version-1",
            "model_version": "v1",
            "detections": [
                {
                    "class_id": 0,
                    "class_name": "cap",
                    "confidence": 0.95,
                    "bbox": [1.0, 2.0, 3.0, 4.0],
                }
            ],
            "inference_latency_ms": 12.5,
            "runtime_latency_ms": 20.0,
            "rule_evaluation": {"decision": "PASS", "results": []},
        }
    )

    assert response.contract_version == "1.0"
    assert response.detections[0].class_name == "cap"
    assert response.rule_evaluation.decision.value == "PASS"


def test_runtime_response_rejects_invalid_detection() -> None:
    from backend.modules.crystal.inspections.runtime import RuntimeInferenceResponse

    with pytest.raises(ValueError):
        RuntimeInferenceResponse.model_validate(
            {
                "contract_version": "1.0",
                "inspection_id": "inspection-1",
                "model_version_id": "version-1",
                "model_version": "v1",
                "detections": [
                    {
                        "class_id": 0,
                        "class_name": "cap",
                        "confidence": 1.5,
                        "bbox": [1.0, 2.0],
                    }
                ],
                "inference_latency_ms": 1.0,
                "runtime_latency_ms": 2.0,
                "rule_evaluation": {"decision": "PASS", "results": []},
            }
        )


def test_image_upload_validation_checks_signature_and_checksum() -> None:
    from backend.modules.crystal.inspections.service import validate_image_upload

    result = validate_image_upload(PNG_1X1, "image/png", "evidence.png")

    assert result.extension == ".png"
    assert result.size_bytes == len(PNG_1X1)
    assert result.checksum == hashlib.sha256(PNG_1X1).hexdigest()


def test_image_upload_validation_rejects_non_image_bytes() -> None:
    from backend.modules.crystal.inspections.service import validate_image_upload

    with pytest.raises(ValueError, match="image"):
        validate_image_upload(b"not an image", "image/png", "evidence.png")


@pytest.mark.parametrize(
    "rule",
    [
        {"type": "object_count", "class_name": "screw"},
        {"type": "max_defects", "class_name": "dent"},
    ],
)
def test_rule_schema_requires_explicit_count_limits(rule: dict) -> None:
    from backend.modules.crystal.inspections.schemas import InspectionRuleSchema

    with pytest.raises(ValueError):
        InspectionRuleSchema.model_validate(rule)


def _runtime_request():
    from backend.modules.crystal.inspections.runtime import RuntimeInferenceRequest

    return RuntimeInferenceRequest(
        inspection_id="inspection-1",
        project_id="project-1",
        model_version_id="version-1",
        model_version="v1",
        image_storage_key="image-key",
        image_checksum="image-checksum",
        image_content_type="image/png",
        model_storage_key="model-key",
        model_checksum="model-checksum",
        runtime={"provider": "mock"},
        rules=[],
    )


def test_subprocess_command_includes_contract_identity() -> None:
    from pathlib import Path

    from backend.modules.crystal.inspections.runtime import SubprocessRuntimeClient

    command = SubprocessRuntimeClient(command=["crystal-runtime"])._command_for(
        _runtime_request(), Path("image.png"), Path("model.onnx")
    )

    assert command[command.index("--contract-version") + 1] == "1.0"
    assert command[command.index("--inspection-id") + 1] == "inspection-1"


def test_subprocess_forwards_normalization_metadata() -> None:
    from pathlib import Path

    from backend.modules.crystal.inspections.runtime import SubprocessRuntimeClient

    request = _runtime_request()
    request.runtime.update({"mean": [1.0, 2.0, 3.0], "std": [4.0, 5.0, 6.0]})
    command = SubprocessRuntimeClient(command=["crystal-runtime"])._command_for(
        request, Path("image.png"), Path("model.onnx")
    )

    mean_index = command.index("--mean")
    std_index = command.index("--std")
    assert command[mean_index + 1 : mean_index + 4] == ["1.0", "2.0", "3.0"]
    assert command[std_index + 1 : std_index + 4] == ["4.0", "5.0", "6.0"]


def test_subprocess_rejects_missing_wire_identity(monkeypatch) -> None:
    import asyncio
    import json
    from types import SimpleNamespace

    from backend.modules.crystal.inspections.runtime import (
        RuntimeContractError,
        SubprocessRuntimeClient,
    )

    payload = {
        "model_id": "version-1",
        "model_version": "v1",
        "detections": [],
        "inference_time_ms": 1.0,
        "latency": {"total_ms": 2.0},
        "rule_evaluation": {"decision": "PASS", "results": []},
    }
    monkeypatch.setattr(
        "backend.modules.crystal.inspections.runtime.subprocess.run",
        lambda *args, **kwargs: SimpleNamespace(
            returncode=0,
            stdout=json.dumps(payload),
            stderr="",
        ),
    )
    client = SubprocessRuntimeClient(command=["crystal-runtime"])

    with pytest.raises(RuntimeContractError, match="contract"):
        asyncio.run(
            client.infer(
                _runtime_request(),
                image_bytes=b"image",
                model_bytes=b"model",
            )
        )
