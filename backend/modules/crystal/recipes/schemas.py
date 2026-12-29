import json
import math
import re
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    TypeAdapter,
    ValidationError,
    field_validator,
    model_validator,
)

from backend.modules.crystal.inspections.schemas import InspectionRuleSchema
from backend.modules.crystal.model_registry.anomaly_calibration import AnomalyCalibrationMetadata

MAX_TIMEOUT_MS = 300_000
MAX_STAGE_OPTIONS_BYTES = 64 * 1024
RGB_CHANNELS = 3
MAX_RECIPE_STAGES = 20
XYXY_COORDINATE_COUNT = 4


SUPPORTED_PROVIDERS = frozenset({"anomaly", "segmentation", "measurement", "ocr"})
_OCR_LANGUAGE = re.compile(r"^[A-Za-z0-9_+-]+$")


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
    calibration: AnomalyCalibrationMetadata | None = None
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
        if self.calibration is not None:
            self.calibration.validate_signature(self.input_shape, self.mean, self.std)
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
        if (
            value.get("calibration_version_id") is not None
            and value.get("id") is not None
            and value["calibration_version_id"] != value["id"]
        ):
            raise ValueError("Conflicting calibration version IDs.")
        if (
            value.get("calibration_checksum") is not None
            and value.get("checksum") is not None
            and value["calibration_checksum"] != value["checksum"]
        ):
            raise ValueError("Conflicting calibration checksums.")
        if "calibration_version_id" not in value and "id" in value:
            value["calibration_version_id"] = value["id"]
        if "calibration_checksum" not in value and "checksum" in value:
            value["calibration_checksum"] = value["checksum"]
        value.pop("id", None)
        value.pop("checksum", None)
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


class MeasurementROI(BaseModel):
    model_config = ConfigDict(extra="forbid")

    x1: float = Field(allow_inf_nan=False)
    y1: float = Field(allow_inf_nan=False)
    x2: float = Field(allow_inf_nan=False)
    y2: float = Field(allow_inf_nan=False)

    @model_validator(mode="before")
    @classmethod
    def normalize_xyxy(cls, value: Any) -> Any:
        if isinstance(value, (list, tuple)) and len(value) == XYXY_COORDINATE_COUNT:
            return dict(zip(("x1", "y1", "x2", "y2"), value, strict=True))
        return value

    @model_validator(mode="after")
    def validate_bounds(self) -> "MeasurementROI":
        if self.x2 <= self.x1 or self.y2 <= self.y1:
            raise ValueError("Measurement ROI must have positive width and height.")
        return self


class MeasurementStageRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    points: tuple[tuple[float, float], tuple[float, float]]
    roi: MeasurementROI
    unit: Literal["mm", "cm", "m"] = "mm"
    method: Literal["point_distance", "edge_length"] = "edge_length"

    @field_validator("points")
    @classmethod
    def finite_points(
        cls, value: tuple[tuple[float, float], tuple[float, float]]
    ) -> tuple[tuple[float, float], tuple[float, float]]:
        if any(not math.isfinite(point) for pair in value for point in pair):
            raise ValueError("Measurement points must be finite.")
        return value

    @field_validator("roi")
    @classmethod
    def bounded_request(cls, value: MeasurementROI) -> MeasurementROI:
        _bounded_stage_options(value.model_dump(mode="json"))
        return value


class OCRStageOptions(BaseModel):
    model_config = ConfigDict(extra="forbid")

    language: str = Field(default="eng", min_length=1, max_length=64, pattern=_OCR_LANGUAGE.pattern)
    timeout_seconds: float = Field(default=10.0, gt=0, le=60, allow_inf_nan=False)
    confidence_threshold: float = Field(default=0.6, ge=0, le=1, allow_inf_nan=False)
    max_image_bytes: int = Field(default=10 * 1024 * 1024, gt=0, le=50 * 1024 * 1024)
    max_output_bytes: int = Field(default=4 * 1024 * 1024, gt=0, le=16 * 1024 * 1024)

    @model_validator(mode="after")
    def bounded_options(self) -> "OCRStageOptions":
        _bounded_stage_options(self.model_dump(mode="json"))
        return self


class MeasurementStage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider: Literal["measurement"]
    calibration: CalibrationReference
    request: MeasurementStageRequest


class OCRStage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider: Literal["ocr"]
    options: OCRStageOptions = Field(default_factory=OCRStageOptions)


RecipeStage = Annotated[
    AnomalyStage | SegmentationStage | MeasurementStage | OCRStage,
    Field(discriminator="provider"),
]

StageAdapter = TypeAdapter(RecipeStage)


def validate_available_stages(stages: list[Any]) -> list[dict[str, Any]]:
    if len(stages) > MAX_RECIPE_STAGES:
        raise ValueError("A recipe supports at most 20 stages.")
    parsed: list[RecipeStage] = []
    for raw_stage in stages:
        stage = raw_stage.model_dump(mode="json") if isinstance(raw_stage, BaseModel) else raw_stage
        if not isinstance(stage, dict):
            raise ValueError("Stage entries must be objects.")
        try:
            parsed_stage = StageAdapter.validate_python(stage)
        except ValidationError as exc:
            raise ValueError("Recipe stage does not match its provider contract.") from exc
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
            or not math.isfinite(timeout_ms)
            or timeout_ms <= 0
            or timeout_ms > MAX_TIMEOUT_MS
        ):
            raise ValueError("timeout_ms must be greater than zero and at most 300000.")
        return value

    @model_validator(mode="after")
    def finite_checksum_inputs(self) -> "RecipeVersionCreate":
        values = {
            "preprocessing": self.preprocessing,
            "regions_of_interest": self.regions_of_interest,
            "rules": [rule.model_dump(mode="json") for rule in self.rules],
            "timeout_settings": self.timeout_settings,
            "evidence_retention": self.evidence_retention,
        }
        try:
            json.dumps(values, ensure_ascii=False, allow_nan=False)
        except (TypeError, ValueError) as exc:
            raise ValueError("Recipe settings must contain finite JSON values.") from exc
        return self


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
    checksum_version: int = 1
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
