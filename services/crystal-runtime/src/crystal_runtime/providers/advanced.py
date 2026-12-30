"""Real advanced provider implementations with independent contracts."""

from crystal_runtime.providers.anomaly_segmentation import (
    AnomalyDetectionProvider,
    ImageClassificationProvider,
    InstanceSegmentationProvider,
)
from crystal_runtime.providers.measurement import DimensionalMeasurementProvider
from crystal_runtime.providers.ocr import OCRProvider

__all__ = [
    "AnomalyDetectionProvider",
    "DimensionalMeasurementProvider",
    "InstanceSegmentationProvider",
    "ImageClassificationProvider",
    "OCRProvider",
]
