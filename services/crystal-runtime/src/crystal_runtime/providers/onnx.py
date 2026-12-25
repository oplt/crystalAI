"""Compatibility imports for the CPU ONNX provider."""

from crystal_runtime.inference.onnx import (
    ONNXInferenceProvider,
    OnnxInferenceProvider,
    OnnxObjectDetectionProvider,
)

__all__ = [
    "ONNXInferenceProvider",
    "OnnxInferenceProvider",
    "OnnxObjectDetectionProvider",
]
