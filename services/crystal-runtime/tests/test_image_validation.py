"""Regression tests for OpenCV input validation and channel handling."""

import numpy as np
import pytest

from crystal_runtime.config import ModelMetadata, ResizeStrategy
from crystal_runtime.contracts import ImageFrame
from crystal_runtime.exceptions import ImageValidationError
from crystal_runtime.preprocessing import preprocess_image, validate_image


def test_validate_image_rejects_metadata_that_disagrees_with_array() -> None:
    frame = ImageFrame(
        source="memory",
        image=np.zeros((20, 30, 3), dtype=np.uint8),
        width=31,
        height=20,
        channels=3,
    )

    with pytest.raises(ImageValidationError, match="dimensions"):
        validate_image(frame)


def test_preprocess_accepts_single_channel_image_and_normalizes() -> None:
    frame = ImageFrame(
        source="memory",
        image=np.full((4, 4, 1), 255, dtype=np.uint8),
        width=4,
        height=4,
        channels=1,
    )
    metadata = ModelMetadata(
        input_width=4,
        input_height=4,
        resize_strategy=ResizeStrategy.STRETCH,
        mean=(0.0, 0.0, 0.0),
        std=(255.0, 255.0, 255.0),
    )

    result = preprocess_image(frame, metadata)

    assert result.tensor.shape == (1, 3, 4, 4)
    assert np.all(result.tensor == pytest.approx(1.0))
