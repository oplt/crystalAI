"""Malformed model output must fail execution rather than look defect-free."""

import numpy as np
import pytest
from crystal_runtime.config import ModelMetadata
from crystal_runtime.contracts import InferenceResult, PreprocessMetadata
from crystal_runtime.exceptions import UnsupportedModelFormatError
from crystal_runtime.postprocessing import postprocess_detections


def decode(output, *, normalized=False):
    return postprocess_detections(
        InferenceResult(
            provider_name="onnx-cpu",
            model_id="fixture-v1",
            raw_outputs={"output": np.asarray(output, dtype=np.float32)},
        ),
        ModelMetadata(
            output_format="nms_free", class_names=["defect"], normalized_boxes=normalized
        ),
        PreprocessMetadata(
            original_width=8,
            original_height=4,
            input_width=8,
            input_height=8,
            scale_x=1,
            scale_y=1,
            pad_x=0,
            pad_y=2,
        ),
        0.25,
        0.45,
        100,
    )


@pytest.mark.parametrize(
    "row",
    [
        [2, 3, 6, 5, float("nan"), 0],
        [2, 3, float("inf"), 5, 0.9, 0],
        [2, 3, 6, 5, 1.5, 0],
        [2, 3, 6, 5, 0.9, 0.5],
        [6, 3, 2, 5, 0.9, 0],
        [20, 20, 30, 30, 0.9, 0],
    ],
)
def test_invalid_detection_output_is_an_execution_error(row):
    with pytest.raises(UnsupportedModelFormatError):
        decode([[row]])


def test_partially_out_of_bounds_boxes_are_clipped_to_original_image():
    detections = decode([[[-2, 1, 10, 7, 0.9, 0]]])
    assert detections[0].bbox.model_dump() == [0, 0, 8, 4]


def test_empty_detections_are_valid():
    assert decode(np.empty((1, 0, 6))) == []


def test_normalized_boxes_are_restored_to_original_image_coordinates():
    detections = decode([[[0.25, 0.25, 0.75, 0.75, 0.9, 0]]], normalized=True)

    assert detections[0].bbox.model_dump() == [2, 0, 6, 4]
