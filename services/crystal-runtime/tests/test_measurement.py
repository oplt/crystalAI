"""Real calibrated measurement gold-fixture and failure tests."""

import hashlib
import json
from pathlib import Path

import cv2
import numpy as np
import pytest

from crystal_runtime.exceptions import CrystalRuntimeError

FIXTURES = Path(__file__).parent / "fixtures" / "measurement_v1"


def _fixture():
    from crystal_runtime.calibration import CalibrationSnapshot
    from crystal_runtime.providers.measurement import MeasurementRequest

    reference = json.loads((FIXTURES / "reference.json").read_text())
    image_path = FIXTURES / reference["image"]
    image_bytes = image_path.read_bytes()
    assert hashlib.sha256(image_bytes).hexdigest() == reference["image_sha256"]
    image = cv2.imread(str(image_path), cv2.IMREAD_COLOR)
    assert image is not None
    calibration = CalibrationSnapshot.model_validate(
        json.loads((FIXTURES / "calibration.json").read_text())
    )
    request = MeasurementRequest.model_validate(reference["request"])
    return image, calibration, request, reference


def test_gold_image_produces_calibrated_value_uncertainty_and_lineage() -> None:
    from crystal_runtime.providers.measurement import DimensionalMeasurementProvider

    image, calibration, request, reference = _fixture()
    result = DimensionalMeasurementProvider().measure(
        image, request=request, calibration=calibration
    )
    expected = reference["expected"]
    assert result.value == pytest.approx(expected["value"], abs=1e-9)
    assert result.unit == expected["unit"]
    assert result.uncertainty == pytest.approx(expected["uncertainty"], abs=1e-9)
    assert result.coverage_probability == expected["coverage_probability"]
    assert result.calibration_version_id == reference["calibration_version_id"]
    assert result.calibration_checksum == reference["calibration_checksum"]
    assert result.points_px == [[10.0, 20.0], [20.0, 20.0]]


def test_measurement_supports_explicit_unit_conversion() -> None:
    from crystal_runtime.providers.measurement import DimensionalMeasurementProvider

    image, calibration, request, _ = _fixture()
    request = request.model_copy(update={"unit": "cm"})
    result = DimensionalMeasurementProvider().measure(
        image, request=request, calibration=calibration
    )
    assert result.value == pytest.approx(1.0)
    assert result.unit == "cm"
    assert result.uncertainty == pytest.approx(0.0510200566481849)


@pytest.mark.parametrize("scope", ["camera_id", "lens_id"])
def test_measurement_requires_camera_and_lens_scope(scope: str) -> None:
    from crystal_runtime.providers.measurement import MeasurementRequest

    _, _, request, _ = _fixture()
    invalid = request.model_dump()
    invalid.pop(scope)
    with pytest.raises(ValueError):
        MeasurementRequest.model_validate(invalid)


@pytest.mark.parametrize(
    "mutation",
    [
        "unapproved",
        "scope_mismatch",
        "checksum_mismatch",
        "out_of_bounds",
        "coincident_points",
        "image_mismatch",
    ],
)
def test_invalid_measurement_inputs_fail_closed(mutation: str) -> None:
    from crystal_runtime.providers.measurement import DimensionalMeasurementProvider

    image, calibration, request, _ = _fixture()
    if mutation == "unapproved":
        calibration = calibration.model_copy(update={"status": "uploaded"})
    elif mutation == "scope_mismatch":
        request = request.model_copy(update={"station_id": "another-station"})
    elif mutation == "checksum_mismatch":
        calibration = calibration.model_copy(
            update={"geometry": {**calibration.geometry.model_dump(), "focal_length_mm": 6.0}}
        )
    elif mutation == "out_of_bounds":
        request = request.model_copy(update={"points": [[10.0, 20.0], [100.0, 20.0]]})
    elif mutation == "coincident_points":
        request = request.model_copy(update={"points": [[10.0, 20.0], [10.0, 20.0]]})
    elif mutation == "image_mismatch":
        image = np.zeros((10, 10, 3), dtype=np.uint8)

    with pytest.raises(CrystalRuntimeError):
        DimensionalMeasurementProvider().measure(image, request=request, calibration=calibration)


def test_measurement_checksum_covers_version_and_geometry() -> None:
    from crystal_runtime.calibration import calibration_checksum

    _, calibration, _, _ = _fixture()
    content = calibration.content()
    assert calibration_checksum(content) == calibration.checksum
    changed = {**content, "version": "calibration-v2"}
    assert calibration_checksum(changed) != calibration.checksum
    changed = {**content, "geometry": {**content["geometry"], "focal_length_mm": 6.0}}
    assert calibration_checksum(changed) != calibration.checksum


def test_advanced_export_uses_real_measurement_adapter() -> None:
    from crystal_runtime.providers.advanced import DimensionalMeasurementProvider as exported
    from crystal_runtime.providers.measurement import DimensionalMeasurementProvider as real

    assert exported is real


def test_measurement_runtime_failure_publishes_error_not_pass() -> None:
    from unittest.mock import Mock

    from crystal_runtime.config import RuntimeConfig
    from crystal_runtime.contracts import ImageFrame
    from crystal_runtime.pipeline.continuous import ContinuousPipeline
    from crystal_runtime.providers.measurement import DimensionalMeasurementProvider

    image, _, _, _ = _fixture()
    publisher = Mock()
    pipeline = ContinuousPipeline(
        config=RuntimeConfig(),
        provider=DimensionalMeasurementProvider(),
        source=Mock(),
        event_publisher=publisher,
    )
    frame = ImageFrame(
        source="gold",
        image=image,
        width=image.shape[1],
        height=image.shape[0],
        channels=image.shape[2],
    )
    try:
        with pytest.raises(CrystalRuntimeError):
            pipeline.trigger(frame, timeout=0.5)
        evaluation = publisher.publish_result.call_args.kwargs["rule_evaluation"]
        assert evaluation["decision"] == "ERROR"
    finally:
        pipeline.close()
