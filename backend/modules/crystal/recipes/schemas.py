import json
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    TypeAdapter,
    field_validator,
    model_validator,
)

from backend.modules.crystal.inspections.schemas import InspectionRuleSchema

MAX_TIMEOUT_MS = 300_000
MAX_STAGE_OPTIONS_BYTES = 64 * 1024
RGB_CHANNELS = 3
MAX_RECIPE_STAGES = 20


SUPPORTED_PROVIDERS = frozenset({"anomaly", "segmentation", "measurement", "ocr"})


def validate_recipe_runtime_policy(
    *,
    regions: list[Any],
    timeout_settings: dict[str, Any],
    evidence_retention: dict[str, Any],
) -> None:
    """Reject settings that cannot be enforced by the current runtime."""
    if regions:
        raise ValueError(
            "Non-empty regions_of_interest is not implemented; publish an empty ROI list."
        )
    if timeout_settings:
        raise ValueError(
            "Per-recipe timeout settings are not implemented; use the global runtime timeout."
        )
    if evidence_retention:
        raise ValueError(
            "Per-recipe evidence retention settings are not implemented; "
            "use the global retention policy."
        )


def _bounded_stage_options(value: dict[str, Any]) -> dict[str, Any]:
    try:
        size = len(
            json.dumps(
                value,
                separators=(",", ":"),
                ensure_ascii=False,
                allow_nan=False,
            ).encode("utf-8")
        )
    except (TypeError, ValueError) as exc:
        raise ValueError("Stage options must be bounded JSON.") from exc
    if size > MAX_STAGE_OPTIONS_BYTES:
        raise ValueError("Stage options exceed the serialized size limit.")
    return value


class StageArtifactReference(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str = Field(default="model", min_length=1, max_length=64)
    model_version_id: str = Field(min_length=1, max_length=36)
    model_version: str | None = Field(default=None, min_length=1, max_length=128)
    checksum: str = Field(pattern=r"^[0-9a-f]{64}$")
    task: Literal["anomaly", "segmentation"] | None = None


class AnomalySignature(BaseModel):
    model_config = ConfigDict(extra="forbid")

    input_name: str = Field(min_length=1, max_length=256)
    output_name: str = Field(min_length=1, max_length=256)
    input_shape: tuple[int, int, int, int]
    output_shape: tuple[int, int] = (1, 1)
    mean: tuple[float, float, float] = (0.0, 0.0, 0.0)
    std: tuple[float, float, float] = (255.0, 255.0, 255.0)
    preprocessing: Literal["stretch_rgb_normalized"] = "stretch_rgb_normalized"
    task: Literal["anomaly"] | None = None

    @model_validator(mode="after")
    def validate_shape(self) -> "AnomalySignature":
        if self.input_shape[0] != 1 or self.input_shape[1] != RGB_CHANNELS:
            raise ValueError("Anomaly tensors require one three-channel NCHW image.")
        if self.output_shape != (1, 1):
            raise ValueError("Anomaly output must have shape [1, 1].")
        if any(value <= 0 for value in self.std):
            raise ValueError("Signature standard deviations must be positive.")
        return self


class SegmentationSignature(BaseModel):
    model_config = ConfigDict(extra="forbid")

    input_name: str = Field(min_length=1, max_length=256)
    output_name: str = Field(min_length=1, max_length=256)
    input_shape: tuple[int, int, int, int]
    output_shape: tuple[int, int, int, int]
    mean: tuple[float, float, float] = (0.0, 0.0, 0.0)
    std: tuple[float, float, float] = (255.0, 255.0, 255.0)
    preprocessing: Literal["stretch_rgb_normalized"] = "stretch_rgb_normalized"
    mask_layout: Literal["NCHW", "NHWC"] = "NCHW"
    mask_threshold: float = Field(default=0.5, ge=0.0, le=1.0)
    task: Literal["segmentation"] | None = None

    @model_validator(mode="after")
    def validate_shape(self) -> "SegmentationSignature":
        if self.input_shape[0] != 1 or self.input_shape[1] != RGB_CHANNELS:
            raise ValueError("Segmentation tensors require one three-channel NCHW image.")
        if self.mask_layout == "NCHW":
            if (
                self.output_shape[:2] != (1, 1)
                or self.output_shape[2] <= 0
                or self.output_shape[3] <= 0
            ):
                raise ValueError("NCHW masks require shape [1, 1, H, W].")
        elif (
            self.output_shape[0] != 1
            or self.output_shape[3] != 1
            or self.output_shape[1] <= 0
            or self.output_shape[2] <= 0
        ):
            raise ValueError("NHWC masks require shape [1, H, W, 1].")
        if any(value <= 0 for value in self.std):
            raise ValueError("Signature standard deviations must be positive.")
        return self


class AnomalyStage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider: Literal["anomaly"]
    artifacts: list[StageArtifactReference] = Field(min_length=1, max_length=4)
    signature: AnomalySignature

    @model_validator(mode="before")
    @classmethod
    def normalize_artifact(cls, value: Any) -> Any:
        if isinstance(value, dict) and "artifacts" not in value and "artifact" in value:
            value = dict(value)
            value["artifacts"] = [value.pop("artifact")]
        return value

    @model_validator(mode="after")
    def validate_task(self) -> "AnomalyStage":
        if len(self.artifacts) != 1:
            raise ValueError("Anomaly requires exactly one artifact.")
        if any(artifact.task not in {None, "anomaly"} for artifact in self.artifacts):
            raise ValueError("Artifact task conflicts with anomaly.")
        if self.signature.task not in {None, "anomaly"}:
            raise ValueError("Signature task conflicts with anomaly.")
        return self


class SegmentationStage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider: Literal["segmentation"]
    artifacts: list[StageArtifactReference] = Field(min_length=1, max_length=4)
    signature: SegmentationSignature

    @model_validator(mode="before")
    @classmethod
    def normalize_artifact(cls, value: Any) -> Any:
        if isinstance(value, dict) and "artifacts" not in value and "artifact" in value:
            value = dict(value)
            value["artifacts"] = [value.pop("artifact")]
        return value

    @model_validator(mode="after")
    def validate_task(self) -> "SegmentationStage":
        if len(self.artifacts) != 1:
            raise ValueError("Segmentation requires exactly one artifact.")
        if any(artifact.task not in {None, "segmentation"} for artifact in self.artifacts):
            raise ValueError("Artifact task conflicts with segmentation.")
        if self.signature.task not in {None, "segmentation"}:
            raise ValueError("Signature task conflicts with segmentation.")
        return self


class CalibrationReference(BaseModel):
    model_config = ConfigDict(extra="forbid")

    calibration_version_id: str = Field(min_length=1, max_length=36)
    calibration_checksum: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    checksum: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    station_id: str | None = Field(default=None, max_length=36)
    camera_id: str | None = Field(default=None, max_length=36)
    lens_id: str | None = Field(default=None, max_length=128)
    id: str | None = Field(default=None, min_length=1, max_length=36)

    @model_validator(mode="before")
    @classmethod
    def normalize_legacy_reference(cls, value: Any) -> Any:
        if not isinstance(value, dict):
            return value
        value = dict(value)
        if "calibration_version_id" not in value and "id" in value:
            value["calibration_version_id"] = value["id"]
        if "calibration_checksum" not in value and "checksum" in value:
            value["calibration_checksum"] = value["checksum"]
        return value

    @model_validator(mode="after")
    def validate_reference(self) -> "CalibrationReference":
        if (
            self.calibration_checksum is not None
            and self.checksum is not None
            and self.calibration_checksum != self.checksum
        ):
            raise ValueError("Conflicting calibration checksums.")
        if self.id is not None and self.id != self.calibration_version_id:
            raise ValueError("Conflicting calibration version IDs.")
        return self


class MeasurementStage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider: Literal["measurement"]
    calibration: CalibrationReference
    request: dict[str, Any] = Field(min_length=1)

    @field_validator("request")
    @classmethod
    def bounded_request(cls, value: dict[str, Any]) -> dict[str, Any]:
        return _bounded_stage_options(value)


class OCRStage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider: Literal["ocr"]
    options: dict[str, Any] = Field(default_factory=dict)

    @field_validator("options")
    @classmethod
    def bounded_options(cls, value: dict[str, Any]) -> dict[str, Any]:
        return _bounded_stage_options(value)


RecipeStage = Annotated[
    AnomalyStage | SegmentationStage | MeasurementStage | OCRStage,
    Field(discriminator="provider"),
]

StageAdapter = TypeAdapter(RecipeStage)


def validate_available_stages(stages: list[Any]) -> list[dict[str, Any]]:
    if len(stages) > MAX_RECIPE_STAGES:
        raise ValueError("A recipe supports at most 20 stages.")
    parsed: list[RecipeStage] = []
    for stage in stages:
        if isinstance(stage, BaseModel):
            parsed.append(stage)
            continue
        if not isinstance(stage, dict):
            raise ValueError("Stage entries must be objects.")
        parsed_stage = StageAdapter.validate_python(stage)
        parsed.append(parsed_stage)
    for stage in parsed:
        if stage.provider not in SUPPORTED_PROVIDERS:
            raise ValueError("Recipe stage provider is not supported by workers.")
    return [stage.model_dump(mode="json", exclude_none=True) for stage in parsed]


# Public conformance names kept explicit for callers and runtime fixtures.
AnomalyStageSchema = AnomalyStage
SegmentationStageSchema = SegmentationStage
MeasurementStageSchema = MeasurementStage
OCRStageSchema = OCRStage
StageArtifactSchema = StageArtifactReference
CalibrationStageReferenceSchema = CalibrationReference


class RecipeCreate(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    description: str | None = Field(default=None, max_length=2000)


class RecipeUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=128)
    description: str | None = Field(default=None, max_length=2000)
    status: str | None = None


class RecipeResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    name: str
    description: str | None
    status: str
    created_by_id: str
    created_at: datetime
    updated_at: datetime


class RecipeVersionCreate(BaseModel):
    version: str = Field(min_length=1, max_length=64)
    model_version_id: str = Field(min_length=1, max_length=36)
    preprocessing: dict[str, Any] = Field(default_factory=dict)
    regions_of_interest: list[dict[str, Any]] = Field(default_factory=list)
    rules: list[InspectionRuleSchema] = Field(default_factory=list)
    timeout_settings: dict[str, Any] = Field(default_factory=dict)
    evidence_retention: dict[str, Any] = Field(default_factory=dict)
    stages: list[RecipeStage] = Field(default_factory=list, max_length=20)

    @field_validator("stages")
    @classmethod
    def available_stages(cls, value: list[RecipeStage]) -> list[RecipeStage]:
        validate_available_stages(value)
        return value

    @field_validator("timeout_settings")
    @classmethod
    def timeout_bounds(cls, value: dict[str, Any]) -> dict[str, Any]:
        timeout_ms = value.get("timeout_ms")
        if timeout_ms is not None and (
            not isinstance(timeout_ms, (int, float))
            or timeout_ms <= 0
            or timeout_ms > MAX_TIMEOUT_MS
        ):
            raise ValueError("timeout_ms must be greater than zero and at most 300000.")
        return value


class RecipeVersionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    recipe_id: str
    version: str
    model_version_id: str
    preprocessing_json: dict[str, Any]
    stages_json: list[dict[str, Any]] = Field(default_factory=list)
    regions_of_interest_json: list[dict[str, Any]]
    rules_json: list[dict[str, Any]]
    timeout_settings_json: dict[str, Any]
    evidence_retention_json: dict[str, Any]
    status: str
    checksum: str
    created_by_id: str
    published_by_id: str | None
    created_at: datetime
    published_at: datetime | None


class DeploymentCreate(BaseModel):
    station_id: str = Field(min_length=1, max_length=36)
    recipe_version_id: str = Field(min_length=1, max_length=36)


class DeploymentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    station_id: str
    recipe_version_id: str
    previous_recipe_version_id: str | None
    status: str
    activated_by_id: str
    activated_at: datetime
    rolled_back_at: datetime | None
