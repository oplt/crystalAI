"""Inference provider contract and implementations."""

from crystal_runtime.inference.base import InferenceProvider
from crystal_runtime.inference.mock import MockInferenceProvider, MockProvider
from crystal_runtime.inference.onnx import (
    ONNXInferenceProvider,
    OnnxInferenceProvider,
    OnnxObjectDetectionProvider,
)

__all__ = [
    "INFERENCE_PROVIDER_TYPES",
    "InferenceProvider",
    "MockInferenceProvider",
    "MockProvider",
    "ONNXInferenceProvider",
    "OnnxInferenceProvider",
    "OnnxObjectDetectionProvider",
]

# Kept as a public tuple for dependency-injection setup code.
INFERENCE_PROVIDER_TYPES = (MockInferenceProvider, OnnxObjectDetectionProvider)
