from types import SimpleNamespace

import numpy as np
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


def test_classification_primary_output_maps_to_one_full_frame_detection() -> None:
    from crystal_runtime.providers.anomaly_segmentation import PrimaryTaskAdapter

    result = SimpleNamespace(
        class_id=2,
        class_name="dent",
        confidence=0.91,
        inference_time_ms=1.5,
        runtime={"device": "cpu"},
        to_detections=lambda image: [
            Detection(
                class_id=2,
                class_name="dent",
                confidence=0.91,
                bbox=BoundingBox(x1=0, y1=0, x2=image.shape[1], y2=image.shape[0]),
            )
        ],
    )

    class Provider:
        def predict(self, image):
            return result

    detections, rule_detections, inference_ms, runtime = PrimaryTaskAdapter(
        "classification", Provider()
    ).predict_image(np.zeros((20, 40, 3), dtype=np.uint8))
    assert len(detections) == 1
    assert detections[0].class_name == "dent"
    assert detections[0].bbox == BoundingBox(x1=0, y1=0, x2=40, y2=20)
    assert rule_detections == detections
    assert inference_ms == 1.5
    assert runtime == {"device": "cpu"}


@pytest.mark.parametrize("task", ["anomaly", "segmentation"])
def test_primary_task_preserves_rule_evidence_for_normal_or_empty_results(task: str) -> None:
    from crystal_runtime.providers.anomaly_segmentation import PrimaryTaskAdapter

    normal_detection = Detection(
        class_id=0,
        class_name="anomaly",
        confidence=0.2,
        bbox=BoundingBox(x1=0, y1=0, x2=40, y2=20),
        anomaly_score=0.2,
    )
    result = SimpleNamespace(
        inference_time_ms=1.5,
        runtime={"calibration": {"threshold_normalized": 0.5}},
        score=0.2,
        mask=[],
        heatmap=[],
        to_detection=lambda _image: normal_detection,
        to_detections=lambda _image: [],
    )

    class Provider:
        def predict(self, _image):
            return result

    detections, rule_detections, _, _ = PrimaryTaskAdapter(task, Provider()).predict_image(
        np.zeros((20, 40, 3), dtype=np.uint8)
    )
    assert detections == []
    assert len(rule_detections) == 1
    assert rule_detections[0].area_px == (0.0 if task == "segmentation" else None)


def test_classification_provider_converts_signed_scores_to_named_top_class() -> None:
    from crystal_runtime.providers.anomaly_segmentation import (
        ArtifactReference,
        ClassificationSignature,
        ImageClassificationProvider,
    )

    provider = ImageClassificationProvider.__new__(ImageClassificationProvider)
    provider._signature = ClassificationSignature(
        input_name="image",
        output_name="scores",
        input_shape=(1, 3, 8, 8),
        output_shape=(1, 3),
        num_classes=3,
        class_names=["good", "scratch", "dent"],
    )
    provider._artifact = ArtifactReference(
        model_version_id="version-1",
        model_version="v1",
        checksum="a" * 64,
    )
    provider._run = lambda _image: (
        np.array([[0.1, 0.2, 0.9]], dtype=np.float32),
        {},
        2.0,
        {"device": "cpu"},
    )

    result = provider.predict(np.zeros((8, 8, 3), dtype=np.uint8))
    assert result.class_id == 2
    assert result.class_name == "dent"
    assert result.confidence == pytest.approx(0.5139, abs=1e-3)
    assert result.model_version_id == "version-1"


def test_classification_probability_outputs_preserve_declared_confidence() -> None:
    from crystal_runtime.providers.anomaly_segmentation import (
        ArtifactReference,
        ClassificationSignature,
        ImageClassificationProvider,
    )

    provider = ImageClassificationProvider.__new__(ImageClassificationProvider)
    provider._signature = ClassificationSignature(
        input_name="image",
        output_name="probabilities",
        input_shape=(1, 3, 8, 8),
        output_shape=(1, 3),
        num_classes=3,
        class_names=["good", "scratch", "dent"],
        output_kind="probabilities",
    )
    provider._artifact = ArtifactReference(
        model_version_id="version-1",
        model_version="v1",
        checksum="a" * 64,
    )
    provider._run = lambda _image: (
        np.array([[0.8, 0.1, 0.1]], dtype=np.float32),
        {},
        2.0,
        {},
    )

    result = provider.predict(np.zeros((8, 8, 3), dtype=np.uint8))
    assert result.class_name == "good"
    assert result.confidence == pytest.approx(0.8)
