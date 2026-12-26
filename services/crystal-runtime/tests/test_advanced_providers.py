import pytest
from pydantic import ValidationError

from crystal_runtime.config import RuntimeConfig
from crystal_runtime.contracts import BoundingBox, Detection
from crystal_runtime.providers.advanced import (
    AnomalyDetectionProvider,
    DimensionalMeasurementProvider,
    InstanceSegmentationProvider,
    OCRProvider,
)
from crystal_runtime.rules.advanced import (
    AnomalyThresholdRule,
    DimensionToleranceRule,
    MaskAreaLimitRule,
    TextValidationRule,
)
from crystal_runtime.rules.base import InspectionRuleConfig


@pytest.mark.parametrize(
    "provider_type,name",
    [
        (AnomalyDetectionProvider, "anomaly"),
        (InstanceSegmentationProvider, "segmentation"),
        (DimensionalMeasurementProvider, "measurement"),
        (OCRProvider, "ocr"),
    ],
)
def test_advanced_provider_contract_names(provider_type, name: str) -> None:
    assert provider_type.name == name


@pytest.mark.parametrize("provider", ["anomaly", "segmentation", "measurement", "ocr"])
def test_advanced_provider_cannot_be_selected_without_stage_manifest(provider: str) -> None:
    with pytest.raises(ValidationError):
        RuntimeConfig(provider=provider)


def test_advanced_rules_evaluate_typed_outputs() -> None:
    detection = Detection(
        class_id=0,
        label="defect",
        class_name="defect",
        confidence=1.0,
        bbox=BoundingBox(x1=0, y1=0, x2=10, y2=10),
        anomaly_score=0.2,
        area_px=12.0,
        measurements={"width_mm": 10.1},
        text="SN-123",
        text_confidence=0.99,
    )
    assert (
        AnomalyThresholdRule(
            InspectionRuleConfig(rule_type="anomaly_threshold", max_anomaly_score=0.5)
        )
        .evaluate([detection])
        .passed
    )
    assert (
        MaskAreaLimitRule(InspectionRuleConfig(rule_type="mask_area_limit", max_mask_area_px=20))
        .evaluate([detection])
        .passed
    )
    assert (
        DimensionToleranceRule(
            InspectionRuleConfig(
                rule_type="dimension_tolerance",
                measurement_name="width_mm",
                nominal=10.0,
                tolerance=0.2,
            )
        )
        .evaluate([detection])
        .passed
    )
    assert (
        TextValidationRule(
            InspectionRuleConfig(rule_type="text_validation", expected_text="SN-123")
        )
        .evaluate([detection])
        .passed
    )
