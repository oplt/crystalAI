"""Regression tests for runtime rule outcomes crossing the backend contract."""

import pytest
from backend.modules.crystal.inspections.runtime import RuntimeContractError
from backend.modules.crystal.inspections.schemas import (
    RuntimeInferenceRequest,
    RuntimeInferenceResponse,
)
from backend.modules.crystal.inspections.service import _validate_rule_evaluation


def _response(rule_type: str, *, decision: str = "PASS", passed: bool = True):
    return RuntimeInferenceResponse.model_validate(
        {
            "contract_version": "1.0",
            "inspection_id": "inspection-1",
            "model_version_id": "version-1",
            "model_version": "v1",
            "detections": [],
            "inference_latency_ms": 1.0,
            "runtime_latency_ms": 1.0,
            "rule_evaluation": {
                "decision": decision,
                "results": [
                    {
                        "rule_type": rule_type,
                        "passed": passed,
                        "decision_on_fail": "REVIEW" if decision == "REVIEW" else "FAIL",
                    }
                ],
            },
        }
    )


@pytest.mark.parametrize(
    "rule_type",
    ["anomaly_threshold", "mask_area_limit", "dimension_tolerance", "text_validation"],
)
def test_runtime_response_accepts_every_runtime_rule_type(rule_type: str) -> None:
    response = _response(rule_type)

    assert response.rule_evaluation.results[0].rule_type == rule_type


def test_runtime_cannot_override_requested_fail_semantics() -> None:
    request = RuntimeInferenceRequest(
        inspection_id="inspection-1",
        model_version_id="version-1",
        model_version="v1",
        image_storage_key="image-key",
        image_checksum="image-checksum",
        image_content_type="image/png",
        model_storage_key="model-key",
        model_checksum="model-checksum",
        rules=[
            {
                "rule_type": "max_defects",
                "max_count": 0,
                "decision_on_fail": "FAIL",
            }
        ],
    )
    response = _response("max_defects", decision="REVIEW", passed=False)

    with pytest.raises(RuntimeContractError, match="decision_on_fail"):
        _validate_rule_evaluation(request, response)
