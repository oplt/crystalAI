"""Real anomaly and segmentation adapters for explicitly signed ONNX tensors."""

import hashlib
import math
import time
from contextlib import nullcontext
from pathlib import Path
from typing import Any, Literal

import cv2
import numpy as np
import onnxruntime as ort
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from crystal_runtime.anomaly_calibration import AnomalyCalibrationMetadata
from crystal_runtime.config import ModelMetadata, ResizeStrategy, RuntimeConfig
from crystal_runtime.contracts import BoundingBox, Detection, ImageFrame
from crystal_runtime.exceptions import (
    ArtifactValidationError,
    InferenceError,
    UnsupportedModelFormatError,
)
from crystal_runtime.inference.gpu_resources import GpuSessionLease
from crystal_runtime.inference.onnx_session import create_onnx_session
from crystal_runtime.preprocessing.opencv import preprocess_image

MAX_ARTIFACT_BYTES = 100 * 1024 * 1024
MAX_MASK_PIXELS = 4 * 1024 * 1024


class ArtifactReference(BaseModel):
    """Approved artifact identity and checksum delivered to a runtime stage."""

    model_config = ConfigDict(extra="forbid")

    model_version_id: str = Field(min_length=1, max_length=36)
    model_version: str = Field(min_length=1, max_length=128)
    checksum: str = Field(pattern=r"^[0-9a-f]{64}$")
    status: Literal["approved", "test_only"] = "approved"
    test_only: bool = False


class _TensorSignature(BaseModel):
    model_config = ConfigDict(extra="forbid")

    input_name: str = Field(min_length=1, max_length=256)
    output_name: str = Field(min_length=1, max_length=256)
    input_shape: tuple[int, int, int, int]
    mean: tuple[float, float, float] = (0.0, 0.0, 0.0)
    std: tuple[float, float, float] = (255.0, 255.0, 255.0)
    preprocessing: Literal["stretch_rgb_normalized"] = "stretch_rgb_normalized"

    @field_validator("mean", "std")
    @classmethod
    def _finite_normalization(
        cls, values: tuple[float, float, float]
    ) -> tuple[float, float, float]:
        if not all(math.isfinite(value) for value in values):
            raise ValueError("Normalization values must be finite.")
        return values

    @field_validator("std")
    @classmethod
    def _positive_std(cls, values: tuple[float, float, float]) -> tuple[float, float, float]:
        if any(value <= 0 for value in values):
            raise ValueError("Normalization standard deviations must be positive.")
        return values

    @model_validator(mode="after")
    def _validate_input(self) -> "_TensorSignature":
        if self.input_shape[0] != 1 or self.input_shape[1] != 3:
            raise ValueError("Advanced tensors require one three-channel NCHW image.")
        if self.input_shape[2] <= 0 or self.input_shape[3] <= 0:
            raise ValueError("Advanced tensor input dimensions must be positive.")
        return self


class AnomalySignature(_TensorSignature):
    """One float32 score tensor with shape [1, 1]."""

    calibration: AnomalyCalibrationMetadata | None = None
    output_shape: tuple[int, int] = (1, 1)

    @model_validator(mode="after")
    def _validate_output(self) -> "AnomalySignature":
        if self.calibration is not None:
            self.calibration.validate_signature(self.input_shape, self.mean, self.std)
        if self.output_shape != (1, 1):
            raise ValueError("Anomaly output must have explicit shape [1, 1].")
        return self


class SegmentationSignature(_TensorSignature):
    """One float32 mask tensor with an explicitly declared spatial layout."""

    output_shape: tuple[int, int, int, int]
    mask_layout: Literal["NCHW", "NHWC"] = "NCHW"
    mask_threshold: float = Field(default=0.5, ge=0, le=1, allow_inf_nan=False)

    @model_validator(mode="after")
    def _validate_output(self) -> "SegmentationSignature":
        if self.mask_layout == "NCHW":
            if self.output_shape[0] != 1 or self.output_shape[1] != 1:
                raise ValueError("NCHW masks require shape [1, 1, H, W].")
            if self.output_shape[2] <= 0 or self.output_shape[3] <= 0:
                raise ValueError("Mask dimensions must be positive.")
        elif self.output_shape[0] != 1 or self.output_shape[3] != 1:
            raise ValueError("NHWC masks require shape [1, H, W, 1].")
        elif self.output_shape[1] <= 0 or self.output_shape[2] <= 0:
            raise ValueError("Mask dimensions must be positive.")
        return self


class ClassificationSignature(_TensorSignature):
    """One class-score tensor with an explicitly declared output shape."""

    output_shape: tuple[int, ...]
    num_classes: int = Field(gt=0)
    class_names: list[str] = Field(default_factory=list)
    output_kind: Literal["logits", "probabilities"] = "logits"

    @model_validator(mode="after")
    def _validate_output(self) -> "ClassificationSignature":
        if len(self.output_shape) == 1:
            valid_shape = self.output_shape[0] == self.num_classes
        else:
            valid_shape = (
                len(self.output_shape) == 2
                and self.output_shape[0] == 1
                and self.output_shape[1] == self.num_classes
            )
        if not valid_shape:
            raise ValueError("Classification output shape must match num_classes.")
        if self.class_names and len(self.class_names) != self.num_classes:
            raise ValueError("Classification class names must match num_classes.")
        return self


class AnomalyResult(BaseModel):
    """Calibrated model score and immutable model lineage."""

    model_config = ConfigDict(extra="forbid")

    score: float = Field(ge=0, le=1, allow_inf_nan=False)
    model_version_id: str
    model_version: str
    model_checksum: str
    inference_time_ms: float = Field(ge=0)
    preprocessing: dict[str, Any]
    runtime: dict[str, Any] = Field(default_factory=dict)

    def to_detection(self, image: np.ndarray) -> Detection:
        height, width = np.asarray(image).shape[:2]
        return Detection(
            class_id=0,
            class_name="anomaly",
            confidence=self.score,
            bbox=BoundingBox(x1=0, y1=0, x2=width, y2=height),
            anomaly_score=self.score,
        )


class SegmentationResult(BaseModel):
    """Thresholded mask, probability heatmap, and model lineage."""

    model_config = ConfigDict(extra="forbid")

    mask: list[list[float]]
    heatmap: list[list[float]]
    area_px: float = Field(ge=0)
    mask_layout: Literal["NCHW", "NHWC"]
    mask_threshold: float = Field(ge=0, le=1)
    model_version_id: str
    model_version: str
    model_checksum: str
    inference_time_ms: float = Field(ge=0)
    preprocessing: dict[str, Any]
    runtime: dict[str, Any] = Field(default_factory=dict)

    def to_detections(self, image: np.ndarray) -> list[Detection]:
        if self.area_px <= 0:
            return []
        height, width = np.asarray(image).shape[:2]
        confidence = max((max(row) for row in self.heatmap if row), default=0.0)
        return [
            Detection(
                class_id=0,
                class_name="segmentation",
                confidence=confidence,
                bbox=BoundingBox(x1=0, y1=0, x2=width, y2=height),
                mask=self.mask,
                heatmap=self.heatmap,
                area_px=self.area_px,
            )
        ]


class ClassificationResult(BaseModel):
    """Top class score and model lineage for an image classification result."""

    model_config = ConfigDict(extra="forbid")

    class_id: int = Field(ge=0)
    class_name: str
    confidence: float = Field(ge=0, le=1)
    model_version_id: str
    model_version: str
    model_checksum: str
    inference_time_ms: float = Field(ge=0)
    runtime: dict[str, Any] = Field(default_factory=dict)

    def to_detections(self, image: np.ndarray) -> list[Detection]:
        height, width = np.asarray(image).shape[:2]
        return [
            Detection(
                class_id=self.class_id,
                class_name=self.class_name,
                confidence=self.confidence,
                bbox=BoundingBox(x1=0, y1=0, x2=width, y2=height),
            )
        ]


class _OnnxTensorProvider:
    """Shared strict artifact, session, preprocessing, and execution boundary."""

    def __init__(
        self,
        *,
        model_path: str | Path,
        artifact: ArtifactReference,
        signature: AnomalySignature | SegmentationSignature | ClassificationSignature,
        allow_test_artifacts: bool = False,
        config: RuntimeConfig | None = None,
    ) -> None:
        self._artifact = artifact
        self._signature = signature
        self._allow_test_artifacts = allow_test_artifacts
        self._config = config or RuntimeConfig()
        self._session = None
        self._session_lease: GpuSessionLease | None = None
        self._runtime_metadata: dict[str, Any] = {}
        self._model_path: Path | None = None
        self.load(model_path)

    def load(self, model_path: str | Path) -> None:
        path = Path(model_path)
        if not path.exists() or not path.is_file():
            raise ArtifactValidationError(f"ONNX artifact not found: {path}")
        if path.suffix.lower() != ".onnx":
            raise ArtifactValidationError("Advanced artifacts must use the .onnx extension.")
        if self._artifact.status != "approved":
            raise ArtifactValidationError("Advanced artifact is not approved.")
        if self._artifact.test_only and not self._allow_test_artifacts:
            raise ArtifactValidationError("Test-only artifacts require explicit opt-in.")
        try:
            size = path.stat().st_size
            if size <= 0 or size > MAX_ARTIFACT_BYTES:
                raise ArtifactValidationError("ONNX artifact size is invalid or too large.")
            content = path.read_bytes()
        except OSError as exc:
            raise ArtifactValidationError(f"Could not read ONNX artifact: {exc}") from exc
        if hashlib.sha256(content).hexdigest() != self._artifact.checksum:
            raise ArtifactValidationError("ONNX artifact checksum does not match its lineage.")

        self.close()
        options = ort.SessionOptions()
        options.intra_op_num_threads = 1
        options.inter_op_num_threads = 1
        try:
            session, runtime_metadata, lease = create_onnx_session(str(path), self._config, options)
        except Exception as exc:
            raise InferenceError(f"Could not load ONNX artifact: {exc}") from exc
        self._session = session
        self._session_lease = lease
        self._runtime_metadata = runtime_metadata
        self._model_path = path
        try:
            self._validate_io()
        except Exception:
            self.close()
            raise

    def _validate_io(self) -> None:
        if self._session is None:
            raise InferenceError("ONNX artifact is not loaded.")
        inputs = self._session.get_inputs()
        outputs = self._session.get_outputs()
        if len(inputs) != 1 or len(outputs) != 1:
            raise UnsupportedModelFormatError(
                "Advanced artifacts require exactly one input and one output."
            )
        model_input, model_output = inputs[0], outputs[0]
        if model_input.name != self._signature.input_name:
            raise UnsupportedModelFormatError("ONNX input name does not match the signature.")
        if model_output.name != self._signature.output_name:
            raise UnsupportedModelFormatError("ONNX output name does not match the signature.")
        if model_input.type != "tensor(float)" or model_output.type != "tensor(float)":
            raise UnsupportedModelFormatError("Advanced tensors must be float32.")
        if list(model_input.shape) != list(self._signature.input_shape):
            raise UnsupportedModelFormatError("ONNX input shape does not match the signature.")
        if list(model_output.shape) != list(self._signature.output_shape):
            raise UnsupportedModelFormatError("ONNX output shape does not match the signature.")

    def _preprocess(self, image: np.ndarray):
        if image is None:
            raise InferenceError("Advanced inference image is missing.")
        array = np.asarray(image)
        if array.size == 0 or array.ndim != 3 or array.shape[2] != 3:
            raise InferenceError("Advanced inference requires a three-channel image.")
        if not np.issubdtype(array.dtype, np.number) or not np.isfinite(array).all():
            raise InferenceError("Advanced inference image must contain finite numeric pixels.")
        height, width = array.shape[:2]
        metadata = ModelMetadata(
            model_id=self._artifact.model_version_id,
            model_version=self._artifact.model_version,
            input_name=self._signature.input_name,
            input_width=self._signature.input_shape[3],
            input_height=self._signature.input_shape[2],
            resize_strategy=ResizeStrategy.STRETCH,
            mean=self._signature.mean,
            std=self._signature.std,
        )
        frame = ImageFrame(
            source="advanced-artifact",
            image=array,
            width=width,
            height=height,
            channels=3,
        )
        return preprocess_image(frame, metadata)

    def _run(self, image: np.ndarray):
        if self._session is None:
            raise InferenceError("ONNX artifact is not loaded.")
        preprocessed = self._preprocess(image)
        started = time.perf_counter()
        admission = self._session_lease.inference() if self._session_lease else nullcontext()
        try:
            with admission:
                outputs = self._session.run(
                    [self._signature.output_name],
                    {self._signature.input_name: preprocessed.tensor},
                )
        except Exception as exc:
            raise InferenceError(
                "Advanced ONNX inference failed on "
                f"{self._runtime_metadata.get('device', 'cpu')}: {exc}"
            ) from exc
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        if len(outputs) != 1:
            raise UnsupportedModelFormatError(
                "Advanced inference returned an invalid output count."
            )
        tensor = outputs[0]
        if not isinstance(tensor, np.ndarray) or tensor.dtype != np.float32:
            raise UnsupportedModelFormatError("Advanced output must be a float32 tensor.")
        if tensor.shape != tuple(self._signature.output_shape):
            raise UnsupportedModelFormatError("Advanced output shape does not match the signature.")
        if not np.isfinite(tensor).all():
            raise UnsupportedModelFormatError("Advanced output contains non-finite values.")
        preprocessing = {
            "resize_strategy": "stretch",
            "color_order": "RGB",
            "input_width": self._signature.input_shape[3],
            "input_height": self._signature.input_shape[2],
            "original_width": preprocessed.metadata.original_width,
            "original_height": preprocessed.metadata.original_height,
            "mean": list(self._signature.mean),
            "std": list(self._signature.std),
        }
        return tensor, preprocessing, elapsed_ms, self._runtime_metadata.copy()

    def close(self) -> None:
        self._session = None
        if self._session_lease is not None:
            self._session_lease.close()
            self._session_lease = None
        self._model_path = None
        self._runtime_metadata = {}


class AnomalyDetectionProvider(_OnnxTensorProvider):
    """Execute one approved float32 anomaly score artifact."""

    name = "anomaly"

    def predict(self, image: np.ndarray) -> AnomalyResult:
        tensor, preprocessing, elapsed_ms, runtime = self._run(image)
        score = float(tensor[0, 0])
        if not math.isfinite(score) or not 0.0 <= score <= 1.0:
            raise UnsupportedModelFormatError("Anomaly score must be in [0, 1].")
        if self._signature.calibration is not None:
            runtime["calibration"] = self._signature.calibration.model_dump(mode="json")
        return AnomalyResult(
            score=score,
            model_version_id=self._artifact.model_version_id,
            model_version=self._artifact.model_version,
            model_checksum=self._artifact.checksum,
            inference_time_ms=elapsed_ms,
            preprocessing=preprocessing,
            runtime=runtime,
        )


class InstanceSegmentationProvider(_OnnxTensorProvider):
    """Execute one approved mask artifact with declared NCHW or NHWC layout."""

    name = "segmentation"

    def predict(self, image: np.ndarray) -> SegmentationResult:
        tensor, preprocessing, elapsed_ms, runtime = self._run(image)
        signature = self._signature
        if not isinstance(signature, SegmentationSignature):
            raise UnsupportedModelFormatError("Segmentation requires a segmentation signature.")
        if signature.mask_layout == "NCHW":
            probabilities = tensor[0, 0]
        else:
            probabilities = tensor[0, :, :, 0]
        original_height = preprocessing["original_height"]
        original_width = preprocessing["original_width"]
        if original_width * original_height > MAX_MASK_PIXELS:
            raise UnsupportedModelFormatError("Segmentation output exceeds the mask size limit.")
        if not np.isfinite(probabilities).all() or np.any(
            (probabilities < 0) | (probabilities > 1)
        ):
            raise UnsupportedModelFormatError("Segmentation probabilities must be in [0, 1].")
        probabilities = cv2.resize(
            probabilities.astype(np.float32),
            (original_width, original_height),
            interpolation=cv2.INTER_LINEAR,
        )
        mask = (probabilities >= signature.mask_threshold).astype(np.float32)
        area = float(np.count_nonzero(mask))
        return SegmentationResult(
            mask=mask.tolist(),
            heatmap=probabilities.tolist(),
            area_px=area,
            mask_layout=signature.mask_layout,
            mask_threshold=signature.mask_threshold,
            model_version_id=self._artifact.model_version_id,
            model_version=self._artifact.model_version,
            model_checksum=self._artifact.checksum,
            inference_time_ms=elapsed_ms,
            preprocessing=preprocessing,
            runtime=runtime,
        )


class ImageClassificationProvider(_OnnxTensorProvider):
    """Execute one approved float32 class-score artifact."""

    name = "classification"

    def predict(self, image: np.ndarray) -> ClassificationResult:
        tensor, _, elapsed_ms, runtime = self._run(image)
        signature = self._signature
        if not isinstance(signature, ClassificationSignature):
            raise UnsupportedModelFormatError("Classification requires a classification signature.")
        scores = np.asarray(tensor, dtype=np.float64).reshape(-1)
        if scores.size != signature.num_classes or not np.isfinite(scores).all():
            raise UnsupportedModelFormatError("Classification scores do not match the signature.")
        if signature.output_kind == "probabilities":
            if np.any((scores < 0) | (scores > 1)) or not math.isclose(
                float(scores.sum()), 1.0, rel_tol=1e-3, abs_tol=1e-3
            ):
                raise UnsupportedModelFormatError(
                    "Classification probabilities must be in [0, 1] and sum to one."
                )
            probabilities = scores
        else:
            shifted = scores - float(np.max(scores))
            probabilities = np.exp(shifted)
            probabilities /= probabilities.sum()
        class_id = int(np.argmax(probabilities))
        class_name = (
            signature.class_names[class_id] if signature.class_names else f"class_{class_id}"
        )
        return ClassificationResult(
            class_id=class_id,
            class_name=class_name,
            confidence=float(probabilities[class_id]),
            model_version_id=self._artifact.model_version_id,
            model_version=self._artifact.model_version,
            model_checksum=self._artifact.checksum,
            inference_time_ms=elapsed_ms,
            runtime=runtime,
        )


def create_primary_task_provider(
    *,
    task: str,
    model_path: str | Path,
    checksum: str,
    model_version_id: str,
    model_version: str,
    signature: dict[str, Any],
    config: RuntimeConfig,
    allow_test_artifacts: bool = False,
) -> Any:
    """Create the strict signed adapter used for non-detection primary tasks."""
    artifact = ArtifactReference(
        model_version_id=model_version_id,
        model_version=model_version,
        checksum=checksum,
        status="approved",
    )
    providers = {
        "anomaly": (AnomalySignature, AnomalyDetectionProvider),
        "segmentation": (SegmentationSignature, InstanceSegmentationProvider),
        "classification": (ClassificationSignature, ImageClassificationProvider),
    }
    try:
        signature_type, provider_type = providers[task]
    except KeyError as exc:
        raise UnsupportedModelFormatError("Unsupported primary model task.") from exc
    parsed_signature = signature_type.model_validate(signature)
    provider = provider_type(
        model_path=model_path,
        artifact=artifact,
        signature=parsed_signature,
        allow_test_artifacts=allow_test_artifacts,
        config=config,
    )
    return PrimaryTaskAdapter(task, provider)


class PrimaryTaskAdapter:
    """Expose advanced task results through the main detection contract."""

    def __init__(self, task: str, provider: Any) -> None:
        self.name = task
        self._provider = provider

    def predict_image(
        self, image: np.ndarray
    ) -> tuple[list[Detection], list[Detection], float, dict[str, Any]]:
        result = self._provider.predict(image)
        if self.name == "anomaly":
            rule_detections = [result.to_detection(image)]
            calibration = result.runtime.get("calibration", {})
            threshold = (
                calibration.get("threshold_normalized") if isinstance(calibration, dict) else None
            )
            detections = (
                rule_detections if threshold is None or result.score >= float(threshold) else []
            )
        elif self.name == "segmentation":
            detections = result.to_detections(image)
            rule_detections = detections or [
                Detection(
                    class_id=0,
                    class_name="segmentation",
                    confidence=0.0,
                    bbox=BoundingBox(x1=0, y1=0, x2=image.shape[1], y2=image.shape[0]),
                    mask=result.mask,
                    heatmap=result.heatmap,
                    area_px=0.0,
                )
            ]
        else:
            detections = result.to_detections(image)
            rule_detections = detections
        return detections, rule_detections, result.inference_time_ms, result.runtime

    def close(self) -> None:
        self._provider.close()


__all__ = [
    "AnomalyDetectionProvider",
    "ClassificationResult",
    "ClassificationSignature",
    "AnomalyResult",
    "AnomalySignature",
    "ArtifactReference",
    "InstanceSegmentationProvider",
    "ImageClassificationProvider",
    "SegmentationResult",
    "SegmentationSignature",
    "create_primary_task_provider",
]
