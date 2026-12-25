"""Regression tests for explicit YOLO layout disambiguation."""

import numpy as np
import pytest

from crystal_runtime.config import ModelMetadata, SupportedOutputFormat
from crystal_runtime.contracts import InferenceResult, PreprocessMetadata
from crystal_runtime.exceptions import UnsupportedModelFormatError
from crystal_runtime.postprocessing import postprocess_detections


def _raw(channels_first: bool) -> np.ndarray:
    shape = (1, 6, 5) if channels_first else (1, 5, 6)
    raw = np.zeros(shape, dtype=np.float32)
    if channels_first:
        raw[0, :, 0] = [32.0, 32.0, 16.0, 16.0, 0.9, 0.1]
        raw[0, :, 1] = [16.0, 16.0, 8.0, 8.0, 0.8, 0.2]
    else:
        raw[0, 0, :] = [32.0, 32.0, 16.0, 16.0, 0.9, 0.1]
        raw[0, 1, :] = [16.0, 16.0, 8.0, 8.0, 0.8, 0.2]
    return raw


def _preprocess_meta() -> PreprocessMetadata:
    return PreprocessMetadata(
        original_width=64,
        original_height=64,
        input_width=64,
        input_height=64,
        scale_x=1.0,
        scale_y=1.0,
    )


def _run(raw: np.ndarray, metadata: ModelMetadata):
    inference = InferenceResult(
        raw_outputs={"output0": raw}, provider_name="test", model_id="model"
    )
    return postprocess_detections(
        inference_result=inference,
        model_meta=metadata,
        preprocess_meta=_preprocess_meta(),
        confidence_threshold=0.5,
        iou_threshold=0.45,
        max_detections=10,
    )


def _assert_two_boxes(detections) -> None:
    assert [
        (detection.bbox.x1, detection.bbox.y1, detection.bbox.x2, detection.bbox.y2)
        for detection in detections
    ] == [(24.0, 24.0, 40.0, 40.0), (12.0, 12.0, 20.0, 20.0)]


@pytest.mark.parametrize("channels_first", [True, False])
def test_class_metadata_disambiguates_yolo_v8_layout(channels_first: bool) -> None:
    metadata = ModelMetadata(
        output_format=SupportedOutputFormat.YOLO_V8,
        class_names=["defect", "ok"],
    )

    _assert_two_boxes(_run(_raw(channels_first), metadata))


def test_ambiguous_yolo_v8_layout_is_rejected_without_metadata() -> None:
    metadata = ModelMetadata(output_format=SupportedOutputFormat.YOLO_V8)

    with pytest.raises(UnsupportedModelFormatError, match="ambiguous"):
        _run(_raw(channels_first=True), metadata)


def test_explicit_yolo_v8_layout_resolves_ambiguity() -> None:
    metadata = ModelMetadata(
        output_format=SupportedOutputFormat.YOLO_V8,
        output_layout="chw",
    )

    _assert_two_boxes(_run(_raw(channels_first=True), metadata))
