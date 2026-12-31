import math
from datetime import datetime
from enum import StrEnum
from typing import Any, Literal, get_args

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

DetectionBaseModel = Literal[
    "yolo11n.pt",
    "yolo11s.pt",
    "yolo11m.pt",
    "yolo11l.pt",
    "yolo11x.pt",
    "yolo26n.pt",
    "yolo26s.pt",
    "yolo26m.pt",
    "yolo26l.pt",
    "yolo26x.pt",
]
AnomalyBaseModel = Literal["crystal_conv_autoencoder", "efficientad", "patchcore"]
ANOMALY_BASE_MODELS = frozenset(get_args(AnomalyBaseModel))
ClassificationBaseModel = Literal["crystal_classifier"]
SegmentationBaseModel = Literal["crystal_binary_segmenter"]
CLASSIFICATION_BASE_MODELS = frozenset(get_args(ClassificationBaseModel))
SEGMENTATION_BASE_MODELS = frozenset(get_args(SegmentationBaseModel))
SUPERVISED_BASE_MODELS = CLASSIFICATION_BASE_MODELS | SEGMENTATION_BASE_MODELS
TrainingBaseModel = (
    DetectionBaseModel | AnomalyBaseModel | ClassificationBaseModel | SegmentationBaseModel
)
APPROVED_BASE_MODELS = (
    frozenset(get_args(DetectionBaseModel)) | ANOMALY_BASE_MODELS | SUPERVISED_BASE_MODELS
)
APPROVED_DEVICES = frozenset({"cpu", "cuda:0", "cuda:1", "cuda:2", "cuda:3"})


class TrainingQualityGates(BaseModel):
    model_config = ConfigDict(extra="forbid")

    map50: float | None = Field(default=None, ge=0.0, le=1.0)
    map50_95: float | None = Field(default=None, ge=0.0, le=1.0)
    precision: float | None = Field(default=None, ge=0.0, le=1.0)
    recall: float | None = Field(default=None, ge=0.0, le=1.0)
    f1: float | None = Field(default=None, ge=0.0, le=1.0)
    macro_f1: float | None = Field(default=None, ge=0.0, le=1.0)
    iou: float | None = Field(default=None, ge=0.0, le=1.0)
    accuracy: float | None = Field(default=None, ge=0.0, le=1.0)

    @field_validator(
        "map50", "map50_95", "precision", "recall", "f1", "macro_f1", "iou", "accuracy"
    )
    @classmethod
    def finite_gate(cls, value: float | None) -> float | None:
        if value is not None and not math.isfinite(value):
            raise ValueError("Quality gate values must be finite.")
        return value

    @model_validator(mode="after")
    def at_least_one_gate(self) -> "TrainingQualityGates":
        if not any(
            value is not None
            for value in (
                self.map50,
                self.map50_95,
                self.precision,
                self.recall,
                self.f1,
                self.macro_f1,
                self.iou,
                self.accuracy,
            )
        ):
            raise ValueError("Quality gates require at least one metric threshold.")
        return self


class TrainingConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    base_model: TrainingBaseModel | None = None
    device: str | None = None
    quality_gates: TrainingQualityGates | None = None

    @field_validator("device")
    @classmethod
    def approved_device(cls, value: str) -> str:
        if value not in APPROVED_DEVICES:
            raise ValueError("Training device must be cpu or an approved CUDA device.")
        return value


class ValidatedTrainingConfig(BaseModel):
    """The only training options persisted for execution by a worker."""

    model_config = ConfigDict(extra="forbid")

    epochs: int = Field(ge=1, le=1000)
    batch_size: int = Field(ge=1, le=1024)
    image_size: int = Field(ge=32, le=4096)
    learning_rate: float = Field(gt=0.0, le=1.0, allow_inf_nan=False)
    seed: int = Field(ge=0, le=2**31 - 1)
    base_model: TrainingBaseModel
    device: Literal["cpu", "cuda:0", "cuda:1", "cuda:2", "cuda:3"]
    quality_gates: TrainingQualityGates | None = None
    # Initialization mode metadata (Phase 2)
    init_mode: Literal["base", "finetune", "resume"] = "base"
    source_model_version_id: str | None = None
    source_model_id: str | None = None
    source_checkpoint_checksum: str | None = None
    source_checkpoint_key: str | None = None
    source_model_task: str | None = None
    class_mapping: dict[str, int] = Field(default_factory=dict)
    class_policy: Literal["identity", "adapt_detection_head", "adapt_classifier_head"] = "identity"
    source_framework_versions: dict[str, str] = Field(default_factory=dict)
    resume_job_id: str | None = None
    freeze_layers: int | None = None


class TrainingExecutionLimits(BaseModel):
    timeout_seconds: int = Field(ge=60, le=86400)
    max_items: int = Field(ge=1, le=100000)


class HeldOutEvaluation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    map50: float = Field(ge=0.0, le=1.0, strict=True)
    map50_95: float = Field(ge=0.0, le=1.0, strict=True)
    precision: float = Field(ge=0.0, le=1.0, strict=True)
    recall: float = Field(ge=0.0, le=1.0, strict=True)

    @field_validator("map50", "map50_95", "precision", "recall")
    @classmethod
    def finite_metric(cls, value: float) -> float:
        if not math.isfinite(value):
            raise ValueError("Held-out metrics must be finite.")
        return value


class AnomalyEvaluation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    precision: float = Field(ge=0, le=1, strict=True, allow_inf_nan=False)
    recall: float = Field(ge=0, le=1, strict=True, allow_inf_nan=False)
    f1: float = Field(ge=0, le=1, strict=True, allow_inf_nan=False)
    accuracy: float = Field(ge=0, le=1, strict=True, allow_inf_nan=False)


class ClassificationEvaluation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    accuracy: float = Field(ge=0, le=1, strict=True, allow_inf_nan=False)
    macro_f1: float = Field(ge=0, le=1, strict=True, allow_inf_nan=False)
    sample_count: int = Field(gt=0, strict=True)


class SegmentationEvaluation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    precision: float = Field(ge=0, le=1, strict=True, allow_inf_nan=False)
    recall: float = Field(ge=0, le=1, strict=True, allow_inf_nan=False)
    f1: float = Field(ge=0, le=1, strict=True, allow_inf_nan=False)
    iou: float = Field(ge=0, le=1, strict=True, allow_inf_nan=False)


class ExternalTrainingImport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dataset_checksum: str = Field(pattern=r"^[0-9a-f]{64}$")
    evaluation: (
        HeldOutEvaluation | AnomalyEvaluation | ClassificationEvaluation | SegmentationEvaluation
    )
    model_name: str | None = Field(default=None, min_length=1, max_length=128)
    model_id: str | None = Field(default=None, min_length=1, max_length=36)
    version: str | None = Field(default=None, min_length=1, max_length=64)


class TrainingInitMode(StrEnum):
    """How the training job initializes its model weights."""

    BASE = "base"  # Train from an approved base model name (e.g. yolo11n.pt)
    FINETUNE = "finetune"  # Fine-tune from a retained model version checkpoint
    RESUME = "resume"  # Resume an interrupted training run


class TrainingJobCreate(BaseModel):
    dataset_version_id: str = Field(min_length=1, max_length=36)
    model_id: str | None = Field(default=None, min_length=1, max_length=36)
    name: str = Field(min_length=1, max_length=128)
    provider: str = Field(default="local", pattern="^(local|external|kaggle|colab)$")
    init_mode: TrainingInitMode = TrainingInitMode.BASE
    source_model_version_id: str | None = Field(default=None, min_length=1, max_length=36)
    resume_job_id: str | None = Field(default=None, min_length=1, max_length=36)
    freeze_layers: int | None = Field(default=None, ge=0, le=1000)
    epochs: int = Field(default=50, ge=1, le=1000)
    batch_size: int = Field(default=16, ge=1, le=1024)
    image_size: int = Field(default=640, ge=32, le=4096)
    learning_rate: float = Field(default=0.001, gt=0.0, le=1.0)
    seed: int = Field(default=42, ge=0, le=2**31 - 1)
    config: TrainingConfig = Field(default_factory=TrainingConfig)
    base_model: TrainingBaseModel = "yolo11n.pt"
    device: str = "cpu"
    quality_gates: TrainingQualityGates | None = None
    idempotency_key: str | None = Field(default=None, min_length=1, max_length=128)
    timeout_seconds: int = Field(default=1800, ge=60, le=86400)
    max_items: int = Field(default=10000, ge=1, le=100000)

    @field_validator("device")
    @classmethod
    def approved_device(cls, value: str) -> str:
        if value not in APPROVED_DEVICES:
            raise ValueError("Training device must be cpu or an approved CUDA device.")
        return value

    @model_validator(mode="before")
    @classmethod
    def reject_nested_controlled_overrides(cls, value: Any) -> Any:
        if not isinstance(value, dict):
            return value
        config = value.get("config")
        if config is None:
            return value
        if not isinstance(config, dict):
            raise ValueError("Training config must be a JSON object.")
        controlled = {
            "epochs",
            "batch_size",
            "image_size",
            "learning_rate",
            "seed",
            "timeout_seconds",
            "max_items",
        }
        overridden = controlled.intersection(config)
        if overridden:
            raise ValueError(
                "Nested training config cannot override top-level limits: "
                + ", ".join(sorted(overridden))
            )
        return value

    def _validate_init_mode(self) -> None:
        if self.freeze_layers is not None and self.init_mode != TrainingInitMode.FINETUNE:
            raise ValueError("Layer freezing is only supported for fine-tuning.")
        if self.init_mode == TrainingInitMode.FINETUNE:
            if not self.source_model_version_id:
                raise ValueError("Fine-tuning requires source_model_version_id.")
            if self.resume_job_id:
                raise ValueError("Fine-tuning cannot specify resume_job_id.")
        elif self.init_mode == TrainingInitMode.RESUME:
            if not self.resume_job_id:
                raise ValueError("Resume requires resume_job_id.")
            if self.source_model_version_id:
                raise ValueError("Resume cannot specify source_model_version_id.")
        else:
            if self.source_model_version_id:
                raise ValueError("Base training cannot specify source_model_version_id.")
            if self.resume_job_id:
                raise ValueError("Base training cannot specify resume_job_id.")

    @model_validator(mode="after")
    def synchronize_operator_choices(self) -> "TrainingJobCreate":
        nested = self.config
        if nested.base_model is not None and nested.base_model != self.base_model:
            raise ValueError("Nested base_model conflicts with the top-level base_model.")
        if nested.device is not None and nested.device != self.device:
            raise ValueError("Nested device conflicts with the top-level device.")
        if nested.quality_gates is not None and (
            self.quality_gates is not None
            and nested.quality_gates.model_dump(mode="json")
            != self.quality_gates.model_dump(mode="json")
        ):
            raise ValueError("Nested quality_gates conflict with top-level quality_gates.")
        self._validate_init_mode()
        return self


class EligibleCheckpoint(BaseModel):
    model_id: str
    model_name: str
    model_task_type: str
    version_id: str
    version: str
    base_model: TrainingBaseModel
    checkpoint_checksum: str
    checkpoint_format: str
    task_compatible: bool = True


class EligibleCheckpointsResponse(BaseModel):
    items: list[EligibleCheckpoint]


class TrainingJobResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    dataset_version_id: str
    model_id: str | None
    model_version_id: str | None
    name: str
    provider: str
    status: str
    config_json: dict[str, Any]
    progress: float
    current_epoch: int
    total_epochs: int
    metrics_json: dict[str, Any]
    logs_json: list[str]
    export_storage_key: str | None
    export_checksum: str | None
    portable_export_json: dict[str, Any]
    error_message: str | None
    cancel_requested: bool
    created_by_id: str
    created_at: datetime
    started_at: datetime | None
    completed_at: datetime | None
    dataset_checksum: str | None
    dataset_snapshot_json: dict[str, Any] = Field(default_factory=dict)
    evaluation_json: dict[str, Any] = Field(default_factory=dict)
    dependency_versions_json: dict[str, Any] = Field(default_factory=dict)
    seed: int = 42
    timeout_seconds: int = 1800
    max_items: int = 10000


def normalize_training_config(  # noqa: PLR0913, C901 - normalize controlled and trusted metadata
    config: dict[str, Any] | TrainingConfig | None,
    *,
    epochs: int,
    batch_size: int,
    image_size: int,
    learning_rate: float,
    seed: int,
    base_model: str,
    device: str,
    quality_gates: TrainingQualityGates | dict[str, Any] | None,
    allow_validated_controlled: bool = False,
) -> dict[str, Any]:
    raw = (
        config.model_dump(mode="json", exclude_none=True)
        if isinstance(config, TrainingConfig)
        else dict(config or {})
    )
    controlled = {
        "epochs",
        "batch_size",
        "image_size",
        "learning_rate",
        "seed",
        "timeout_seconds",
        "max_items",
    }
    # Init-mode fields are persisted in ValidatedTrainingConfig but are not
    # part of the user-facing TrainingConfig; filter them before validation.
    init_fields = {
        "init_mode",
        "source_model_version_id",
        "source_model_id",
        "source_checkpoint_checksum",
        "source_checkpoint_key",
        "source_model_task",
        "class_mapping",
        "class_policy",
        "source_framework_versions",
        "resume_job_id",
        "freeze_layers",
    }
    if not allow_validated_controlled and init_fields.intersection(raw):
        raise ValueError("Initialization metadata must be resolved by the server.")
    overridden = controlled.intersection(raw)
    if overridden and not allow_validated_controlled:
        raise ValueError(
            "Nested training config cannot override top-level limits: "
            + ", ".join(sorted(overridden))
        )
    if overridden and allow_validated_controlled:
        validated_values = {
            "epochs": epochs,
            "batch_size": batch_size,
            "image_size": image_size,
            "learning_rate": learning_rate,
            "seed": seed,
            "timeout_seconds": None,
            "max_items": None,
        }
        for key in overridden:
            if key in {"timeout_seconds", "max_items"}:
                raise ValueError("Nested training config cannot override top-level limits: " + key)
            if raw[key] != validated_values[key]:
                raise ValueError("Nested training config cannot override top-level limits: " + key)
    nested = TrainingConfig.model_validate(
        {
            key: value
            for key, value in raw.items()
            if key not in controlled and key not in init_fields
        }
    )
    gates = (
        quality_gates
        if isinstance(quality_gates, TrainingQualityGates)
        else TrainingQualityGates.model_validate(quality_gates)
        if quality_gates is not None
        else nested.quality_gates
    )
    resolved_base = nested.base_model or base_model
    resolved_device = nested.device or device
    if resolved_base not in APPROVED_BASE_MODELS:
        raise ValueError("Base model is not operator-approved.")
    if resolved_device not in APPROVED_DEVICES:
        raise ValueError("Training device is not operator-approved.")
    resolved = {
        "epochs": epochs,
        "batch_size": batch_size,
        "image_size": image_size,
        "learning_rate": learning_rate,
        "seed": seed,
        "base_model": resolved_base,
        "device": resolved_device,
        "quality_gates": gates.model_dump(mode="json", exclude_none=True) if gates else None,
    }
    # Preserve init-mode fields from the raw config if present.
    for field in init_fields:
        if field in raw:
            resolved[field] = raw[field]
    return ValidatedTrainingConfig.model_validate(resolved).model_dump(mode="json")
