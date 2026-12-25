"""Tests for detection postprocessing, NMS, and unsupported format rejection."""

import numpy as np
import pytest

from crystal_runtime.config import ModelMetadata, SupportedOutputFormat
from crystal_runtime.contracts import InferenceResult, PreprocessMetadata
from crystal_runtime.exceptions import UnsupportedModelFormatError
from crystal_runtime.postprocessing import (
    non_max_suppression,
    postprocess_detections,
    restore_boxes,
)


def _preprocess_meta() -> PreprocessMetadata:
    return PreprocessMetadata(
        original_width=640,
        original_height=480,
        input_width=640,
        input_height=640,
        scale_x=1.0,
        scale_y=1.0,
        pad_x=0.0,
        pad_y=80.0,
    )


def test_nms_suppresses_overlapping_same_class_boxes() -> None:
    boxes = np.array(
        [
            [10.0, 10.0, 50.0, 50.0],
            [12.0, 12.0, 52.0, 52.0],
            [10.0, 10.0, 50.0, 50.0],
        ],
        dtype=np.float32,
    )
    scores = np.array([0.9, 0.8, 0.7], dtype=np.float32)
    class_ids = np.array([0, 0, 1], dtype=np.int64)

    keep = non_max_suppression(boxes, scores, class_ids, iou_threshold=0.45, max_detections=10)
    assert keep == [0, 2]


@pytest.mark.parametrize(
    "fmt",
    [
        SupportedOutputFormat.YOLO_V8,
        SupportedOutputFormat.YOLO_V5,
        SupportedOutputFormat.NMS_FREE,
    ],
)
def test_postprocess_supported_formats(fmt: SupportedOutputFormat) -> None:
    if fmt == SupportedOutputFormat.YOLO_V8:
        raw = np.array([[[320.0], [320.0], [100.0], [100.0], [0.9], [0.1]]], dtype=np.float32)
    elif fmt == SupportedOutputFormat.YOLO_V5:
        raw = np.array([[[320.0, 320.0, 100.0, 100.0, 0.9, 0.9, 0.1]]], dtype=np.float32)
    else:
        raw = np.array([[[270.0, 270.0, 370.0, 370.0, 0.9, 0.0]]], dtype=np.float32)

    meta = ModelMetadata(output_format=fmt, class_names=["defect", "ok"])
    inf = InferenceResult(raw_outputs={"output0": raw}, provider_name="test", model_id="m1")

    detections = postprocess_detections(
        inference_result=inf,
        model_meta=meta,
        preprocess_meta=_preprocess_meta(),
        confidence_threshold=0.5,
        iou_threshold=0.45,
        max_detections=10,
    )

    assert len(detections) == 1
    assert detections[0].label == "defect"
    assert detections[0].bbox.y1 == pytest.approx(190.0)
    assert detections[0].bbox.y2 == pytest.approx(290.0)


def test_restore_boxes_applies_crop_offset() -> None:
    metadata = PreprocessMetadata(
        original_width=100,
        original_height=50,
        input_width=64,
        input_height=64,
        scale_x=1.28,
        scale_y=1.28,
        pad_x=0.0,
        pad_y=0.0,
        crop_x=25.0,
        crop_y=0.0,
    )
    boxes = np.array([[0.0, 0.0, 64.0, 64.0]], dtype=np.float32)

    restored = restore_boxes(boxes, metadata, normalized=False)

    assert restored[0, 0] == pytest.approx(25.0)
    assert restored[0, 2] == pytest.approx(75.0)


def test_postprocess_rejects_unsupported_shape() -> None:
    raw = np.zeros((1, 10, 3), dtype=np.float32)
    meta = ModelMetadata(output_format=SupportedOutputFormat.NMS_FREE)
    inf = InferenceResult(raw_outputs={"output0": raw}, provider_name="test", model_id="m1")

    with pytest.raises(UnsupportedModelFormatError, match="Unsupported nms_free"):
        postprocess_detections(
            inference_result=inf,
            model_meta=meta,
            preprocess_meta=_preprocess_meta(),
            confidence_threshold=0.25,
            iou_threshold=0.45,
            max_detections=10,
        )
