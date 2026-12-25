import numpy as np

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


def test_anomaly_provider_preprocess_infer_postprocess() -> None:
    provider = AnomalyDetectionProvider()
    tensor = provider.preprocess(np.full((8, 8, 3), 128, dtype=np.uint8))
    output = provider.postprocess(provider.infer(tensor))

    assert output["anomaly_score"] >= 0.0
    assert len(output["heatmap"]) == 8


def test_segmentation_provider_measures_area() -> None:
    provider = InstanceSegmentationProvider()
    mask = np.ones((4, 6), dtype=np.float32)
    output = provider.postprocess({"mask": mask, "areas": np.asarray([24.0])})

    assert output["area_px"] == 24.0


def test_measurement_provider_calibration_and_postprocess() -> None:
    provider = DimensionalMeasurementProvider()
    gray, calibration = provider.preprocess(np.ones((20, 40, 3), dtype=np.uint8))
    calibration["pixels_per_mm"] = 2.0
    measurements = provider.postprocess(provider.infer(gray, calibration))

    assert measurements["width_mm"] == 20.0
    assert measurements["height_mm"] == 10.0
    assert measurements["angle_deg"] == 0.0


def test_ocr_provider_is_optional_and_bounded() -> None:
    provider = OCRProvider()
    readings = provider.postprocess(
        provider.infer(provider.preprocess(np.zeros((32, 32, 3), dtype=np.uint8)))
    )

    assert readings == []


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
