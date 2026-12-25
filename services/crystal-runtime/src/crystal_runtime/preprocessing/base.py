"""Image preprocessing interface."""

from typing import Protocol, runtime_checkable

from crystal_runtime.config import ModelMetadata
from crystal_runtime.contracts import ImageFrame, PreprocessedTensor


@runtime_checkable
class Preprocessor(Protocol):
    """Convert an acquired image into a model-ready tensor."""

    def preprocess(self, frame: ImageFrame, metadata: ModelMetadata) -> PreprocessedTensor:
        """Validate and preprocess an image frame."""
        ...


ImagePreprocessor = Preprocessor

__all__ = ["ImagePreprocessor", "Preprocessor"]
