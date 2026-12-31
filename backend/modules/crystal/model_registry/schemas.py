"""Pydantic schemas for Crystal model registry."""

import math
from datetime import datetime
from typing import Any, Literal, get_args

from pydantic import BaseModel, ConfigDict, Field, StrictBool, field_validator, model_validator

from backend.modules.crystal.model_registry.anomaly_calibration import AnomalyCalibrationMetadata

RGB_CHANNELS = 3
CLASSIFICATION_BATCHED_RANK = 2
MAX_CLASS_LABEL_LENGTH = 255

ModelTaskType = Literal["object_detection", "anomaly", "segmentation", "classification"]
SUPPORTED_MODEL_TASK_TYPES = frozenset(get_args(ModelTaskType))


class CrystalModelCreate(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    task_type: ModelTaskType = "object_detection"
    description: str | None = Field(default=None, max_length=2000)
    license: dict[str, Any] = Field(default_factory=dict)


class CrystalModelVersionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    model_id: str
    version: str
    format: str
    storage_key: str
    checksum: str
    # Retained trainable checkpoint (independent of the inference artifact).
    checkpoint_storage_key: str | None = None
    checkpoint_checksum: str | None = None
    checkpoint_size_bytes: int | None = None
    checkpoint_format: str | None = None
    checkpoint_metadata_json: dict[str, Any] = Field(default_factory=dict)
    is_inference_only: bool = False
    metadata_json: dict[str, Any]
    provenance_json: dict[str, Any] = Field(default_factory=dict)
    evaluation_evidence_kind: str | None = None
    evaluation_report_checksum: str | None = None
    evaluation_promotion_approved: bool | None = None
    status: str
    validation_error: str | None
    created_by_id: str
    approved_by_id: str | None
    approved_at: datetime | None
    created_at: datetime
    updated_at: datetime


class CrystalModelResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    task_type: str
    description: str | None
    license_json: dict[str, Any] = Field(default_factory=dict)
    created_by_id: str
    created_at: datetime
    updated_at: datetime


class CrystalModelDetailResponse(CrystalModelResponse):
    versions: list[CrystalModelVersionResponse] = Field(default_factory=list)


class _AdvancedSignatureMetadata(BaseModel):
    """Shared strict tensor signature for advanced ONNX tasks."""

    model_config = ConfigDict(extra="forbid")

    input_name: str = Field(min_length=1, max_length=256)
    output_name: str = Field(min_length=1, max_length=256)
    input_shape: tuple[int, int, int, int]
    mean: tuple[float, float, float] = (0.0, 0.0, 0.0)
    std: tuple[float, float, float] = (255.0, 255.0, 255.0)
    preprocessing: Literal["stretch_rgb_normalized"] = "stretch_rgb_normalized"

    @field_validator("mean", "std")
    @classmethod
    def _finite_normalization(cls, value: tuple[float, float, float]):
        if any(not math.isfinite(item) for item in value):
            raise ValueError("Normalization values must be finite.")
        return value

    @field_validator("std")
    @classmethod
    def _positive_std(cls, value: tuple[float, float, float]):
        if any(item <= 0 for item in value):
            raise ValueError("Normalization standard deviations must be positive.")
        return value

    @model_validator(mode="after")
    def _validate_input_shape(self):
        if self.input_shape[0] != 1 or self.input_shape[1] != RGB_CHANNELS:
            raise ValueError("Advanced tensors require one three-channel NCHW image.")
        if self.input_shape[2] <= 0 or self.input_shape[3] <= 0:
            raise ValueError("Advanced tensor input dimensions must be positive.")
        return self


class AnomalySignatureMetadata(_AdvancedSignatureMetadata):
    calibration: AnomalyCalibrationMetadata | None = None
    output_shape: tuple[int, int] = (1, 1)

    @model_validator(mode="after")
    def _validate_output_shape(self):
        if self.calibration is not None:
            self.calibration.validate_signature(self.input_shape, self.mean, self.std)
        if self.output_shape != (1, 1):
            raise ValueError("Anomaly output must have explicit shape [1, 1].")
        return self


class SegmentationSignatureMetadata(_AdvancedSignatureMetadata):
    output_shape: tuple[int, int, int, int]
    mask_layout: Literal["NCHW", "NHWC"] = "NCHW"
    mask_threshold: float = Field(default=0.5, ge=0.0, le=1.0)

    @model_validator(mode="after")
    def _validate_output_shape(self):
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


class ClassificationSignatureMetadata(_AdvancedSignatureMetadata):
    """Signature for image classification models.

    Output is a 1D or 2D tensor of class scores/logits:
    - Shape [1, num_classes] for batched output
    - Shape [num_classes] for single output
    """

    output_shape: tuple[int, ...] = Field(min_length=1, max_length=2)
    num_classes: int = Field(gt=0)
    class_names: list[str] = Field(default_factory=list)
    output_kind: Literal["logits", "probabilities"] = "logits"

    @model_validator(mode="after")
    def _validate_output_shape(self):
        if len(self.output_shape) == CLASSIFICATION_BATCHED_RANK and self.output_shape[0] != 1:
            raise ValueError("Classification output batch size must be 1.")
        if self.output_shape[-1] != self.num_classes:
            raise ValueError(
                f"Classification output shape [{self.output_shape[-1]}] "
                f"does not match num_classes={self.num_classes}."
            )
        if self.class_names and len(self.class_names) != self.num_classes:
            raise ValueError(
                f"class_names length ({len(self.class_names)}) "
                f"does not match num_classes ({self.num_classes})."
            )
        if any(
            not name.strip() or len(name) > MAX_CLASS_LABEL_LENGTH for name in self.class_names
        ) or len(set(self.class_names)) != len(self.class_names):
            raise ValueError(
                "Classification class names must be unique non-empty labels "
                f"of at most {MAX_CLASS_LABEL_LENGTH} characters."
            )
        return self


class TrainingProvenanceMetadata(BaseModel):
    """Typed lineage for artifacts produced by the training subsystem."""

    model_config = ConfigDict(extra="forbid")

    job_id: str = Field(min_length=1, max_length=36)
    provider: Literal["local", "external", "kaggle", "colab"]
    dataset_version_id: str | None = Field(default=None, min_length=1, max_length=36)
    dataset_version_checksum: str = Field(pattern=r"^[0-9a-f]{64}$")
    source_model_version_id: str | None = Field(default=None, min_length=1, max_length=36)
    parent_checkpoint_checksum: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    init_mode: Literal["base", "finetune", "resume"] = "base"
    seed: int = Field(ge=0, le=2**31 - 1)
    dependency_versions: dict[str, str] = Field(default_factory=dict)
    held_out_evaluation: dict[str, float] = Field(default_factory=dict)

    @field_validator("held_out_evaluation")
    @classmethod
    def finite_evaluation(cls, value: dict[str, float]) -> dict[str, float]:
        if any(not math.isfinite(item) for item in value.values()):
            raise ValueError("Training evaluation values must be finite.")
        return value


class ModelInferenceMetadata(BaseModel):
    """Validated inference options accepted from model metadata."""

    model_config = ConfigDict(extra="forbid")

    provider: Literal["onnx", "mock"] = "onnx"
    task: ModelTaskType = "object_detection"
    signature: (
        AnomalySignatureMetadata
        | SegmentationSignatureMetadata
        | ClassificationSignatureMetadata
        | None
    ) = None
    model_id: str | None = Field(default=None, min_length=1)
    input_name: str | None = Field(default=None, min_length=1)
    output_name: str | None = Field(default=None, min_length=1)
    input_width: int | None = Field(default=None, gt=0)
    input_height: int | None = Field(default=None, gt=0)
    output_format: Literal["yolo_v8", "yolo_v5", "nms_free"] = "yolo_v8"
    output_layout: Literal["auto", "chw", "hwc"] = "auto"
    class_names: list[str] = Field(default_factory=list)
    normalized_boxes: StrictBool = False
    resize_strategy: Literal["letterbox", "stretch", "crop"] = "letterbox"
    mean: tuple[float, float, float] = (0.0, 0.0, 0.0)
    std: tuple[float, float, float] = (255.0, 255.0, 255.0)
    confidence_threshold: float | None = Field(default=None, ge=0.0, le=1.0)
    iou_threshold: float | None = Field(default=None, ge=0.0, le=1.0)
    max_detections: int | None = Field(default=None, gt=0)

    @field_validator("std")
    @classmethod
    def _validate_std(cls, value: tuple[float, float, float]) -> tuple[float, float, float]:
        if any(item <= 0 for item in value):
            raise ValueError("std values must be positive.")
        return value

    @model_validator(mode="after")
    def _validate_task_signature(self) -> "ModelInferenceMetadata":
        if self.task == "object_detection" and self.signature is not None:
            raise ValueError("Object-detection metadata cannot include an advanced signature.")
        if self.task == "anomaly" and not isinstance(self.signature, AnomalySignatureMetadata):
            raise ValueError("Anomaly metadata requires an anomaly signature.")
        if self.task == "segmentation" and not isinstance(
            self.signature, SegmentationSignatureMetadata
        ):
            raise ValueError("Segmentation metadata requires a segmentation signature.")
        if self.task == "classification" and not isinstance(
            self.signature, ClassificationSignatureMetadata
        ):
            raise ValueError("Classification metadata requires a classification signature.")
        return self


def parse_model_inference_metadata(
    value: dict[str, Any], *, allow_mock: bool = False
) -> dict[str, Any]:
    """Validate and normalize inference metadata for persistence or execution."""
    metadata = ModelInferenceMetadata.model_validate(value)
    if metadata.provider == "mock" and not allow_mock:
        raise ValueError("mock inference requires explicit test opt-in.")
    if metadata.task not in {"object_detection"} and metadata.provider != "onnx":
        raise ValueError("Advanced tasks require an ONNX artifact.")
    return metadata.model_dump(mode="json", exclude_unset=True)


def parse_training_provenance(value: dict[str, Any]) -> dict[str, Any]:
    return TrainingProvenanceMetadata.model_validate(value).model_dump(mode="json")
