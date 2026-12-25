"""Compatibility exports for inference providers."""

from crystal_runtime.inference.base import InferenceProvider
from crystal_runtime.inference.mock import MockInferenceProvider, MockProvider
from crystal_runtime.inference.onnx import (
    ONNXInferenceProvider,
    OnnxInferenceProvider,
    OnnxObjectDetectionProvider,
)
from crystal_runtime.providers.advanced import (
    AnomalyDetectionProvider,
    DimensionalMeasurementProvider,
    InstanceSegmentationProvider,
    OCRProvider,
)

__all__ = [
    "InferenceProvider",
    "MockInferenceProvider",
    "MockProvider",
    "ONNXInferenceProvider",
    "OnnxInferenceProvider",
    "OnnxObjectDetectionProvider",
    "AnomalyDetectionProvider",
    "InstanceSegmentationProvider",
    "DimensionalMeasurementProvider",
    "OCRProvider",
]
