"""Deterministic mock inference provider for automated testing."""

import time

import numpy as np

from crystal_runtime.config import ModelMetadata, SupportedOutputFormat
from crystal_runtime.contracts import InferenceResult, PreprocessedTensor
from crystal_runtime.exceptions import InferenceError


class MockInferenceProvider:
    """Emit repeatable synthetic detections in the configured model format."""

    def __init__(self, metadata: ModelMetadata | None = None) -> None:
        self._metadata = metadata or ModelMetadata()
        self._model_path: str | None = None
        self._closed = False

    @property
    def name(self) -> str:
        return "mock"

    @property
    def metadata(self) -> ModelMetadata:
        return self._metadata

    def load(self, model_path: str | None = None) -> None:
        """Initialize the mock; no model file is required."""
        self._model_path = model_path
        self._closed = False

    def _cxcywh_boxes(self) -> np.ndarray:
        boxes = np.array(
            [[0.4, 0.4, 0.4, 0.4], [0.65, 0.65, 0.3, 0.3]],
            dtype=np.float32,
        )
        if not self._metadata.normalized_boxes:
            boxes *= np.array(
                [
                    self._metadata.input_width,
                    self._metadata.input_height,
                    self._metadata.input_width,
                    self._metadata.input_height,
                ],
                dtype=np.float32,
            )
        return boxes

    def _class_count(self) -> int:
        return len(self._metadata.class_names) if self._metadata.class_names else 2

    def _raw_output(self) -> np.ndarray:
        boxes = self._cxcywh_boxes()
        class_count = self._class_count()

        if self._metadata.output_format == SupportedOutputFormat.NMS_FREE:
            if self._metadata.normalized_boxes:
                raw = np.array(
                    [
                        [0.2, 0.2, 0.6, 0.6, 0.92, 0.0],
                        [0.5, 0.5, 0.8, 0.8, 0.78, min(1, class_count - 1)],
                    ],
                    dtype=np.float32,
                )
            else:
                scale = np.array(
                    [
                        self._metadata.input_width,
                        self._metadata.input_height,
                        self._metadata.input_width,
                        self._metadata.input_height,
                        1.0,
                        1.0,
                    ],
                    dtype=np.float32,
                )
                raw = (
                    np.array(
                        [
                            [0.2, 0.2, 0.6, 0.6, 0.92, 0.0],
                            [0.5, 0.5, 0.8, 0.8, 0.78, min(1, class_count - 1)],
                        ],
                        dtype=np.float32,
                    )
                    * scale
                )
            return raw[None, ...]

        class_scores = np.full((2, class_count), 0.05, dtype=np.float32)
        class_scores[0, 0] = (
            0.92 if self._metadata.output_format == SupportedOutputFormat.YOLO_V8 else 0.95
        )
        class_scores[1, -1] = (
            0.84 if self._metadata.output_format == SupportedOutputFormat.YOLO_V8 else 0.90
        )

        if self._metadata.output_format == SupportedOutputFormat.YOLO_V5:
            objectness = np.array([[0.95], [0.85]], dtype=np.float32)
            return np.concatenate((boxes, objectness, class_scores), axis=1)[None, ...]

        # YOLOv8 CHW: (1, 4 + classes, boxes).
        return np.concatenate((boxes.T, class_scores.T), axis=0)[None, ...]

    def predict(self, image: np.ndarray) -> InferenceResult:
        """Return the same synthetic output for every non-empty input tensor."""
        if self._closed:
            raise InferenceError("Mock inference provider is closed.")
        array = np.asarray(image)
        if array.size == 0:
            raise InferenceError("Mock inference requires a non-empty image tensor.")

        started = time.perf_counter()
        raw = self._raw_output()
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        return InferenceResult(
            raw_outputs={self._metadata.output_name or "output0": raw},
            provider_name=self.name,
            model_id=self._metadata.model_id,
            model_version=self._metadata.model_version,
            inference_time_ms=round(elapsed_ms, 3),
            metadata={"deterministic": True},
        )

    def infer(self, preprocessed: PreprocessedTensor | np.ndarray) -> InferenceResult:
        """Compatibility adapter for the original ``infer`` pipeline API."""
        tensor = (
            preprocessed.tensor if isinstance(preprocessed, PreprocessedTensor) else preprocessed
        )
        return self.predict(tensor)

    def close(self) -> None:
        self._closed = True


MockProvider = MockInferenceProvider

__all__ = ["MockInferenceProvider", "MockProvider"]
