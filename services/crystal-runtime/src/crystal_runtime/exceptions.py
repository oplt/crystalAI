"""Explicit domain exceptions for Crystal runtime."""


class CrystalRuntimeError(Exception):
    """Base exception for all Crystal runtime errors."""


class ImageAcquisitionError(CrystalRuntimeError):
    """Raised when an image cannot be acquired from a source."""


class ImageValidationError(CrystalRuntimeError):
    """Raised when an acquired image fails validation."""


class VideoEndError(ImageAcquisitionError):
    """Raised when a finite recorded video reaches its end."""


class TriggerTimeoutError(CrystalRuntimeError):
    """Raised when a triggered inspection cannot be accepted or completed in time."""


class UnsupportedModelFormatError(CrystalRuntimeError):
    """Raised when an ONNX model's inputs or outputs are unsupported."""


class InferenceError(CrystalRuntimeError):
    """Raised when model loading or inference execution fails."""


class ProviderUnavailableError(InferenceError):
    """Raised when the requested execution provider or device cannot initialize."""


class CalibrationError(CrystalRuntimeError):
    """Raised when calibration is missing, mismatched, or invalid."""


class MeasurementError(CrystalRuntimeError):
    """Raised when a calibrated measurement cannot be computed safely."""


class OCRError(CrystalRuntimeError):
    """Raised when OCR execution or structured output validation fails."""


class ArtifactValidationError(CrystalRuntimeError):
    """Raised when an ONNX artifact or its lineage fails validation."""
