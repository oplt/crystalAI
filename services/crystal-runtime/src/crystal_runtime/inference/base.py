"""Inference provider protocol."""

from typing import Protocol, runtime_checkable

import numpy as np

from crystal_runtime.contracts import InferenceResult


@runtime_checkable
class InferenceProvider(Protocol):
    """Lifecycle and prediction contract for inference adapters.

    ``predict`` receives the preprocessed NCHW float32 array produced by the
    runtime. Implementations may additionally expose ``infer`` for compatibility
    with callers that pass a :class:`PreprocessedTensor` directly.
    """

    def load(self, model_path: str) -> None:
        """Load a model or initialize the provider."""
        ...

    def predict(self, image: np.ndarray) -> InferenceResult:
        """Run inference on a preprocessed image tensor."""
        ...

    def close(self) -> None:
        """Release model and runtime resources."""
        ...


__all__ = ["InferenceProvider"]
