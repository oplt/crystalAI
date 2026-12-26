"""Compatibility exports for inference providers."""

from crystal_runtime.inference.base import InferenceProvider
from crystal_runtime.inference.mock import MockInferenceProvider, MockProvider
from crystal_runtime.inference.onnx import (
    ONNXInferenceProvider,
    OnnxInferenceProvider,
    OnnxObjectDetectionProvider,
)

__all__ = [
    "InferenceProvider",
    "MockInferenceProvider",
    "MockProvider",
    "ONNXInferenceProvider",
    "OnnxInferenceProvider",
    "OnnxObjectDetectionProvider",
]
