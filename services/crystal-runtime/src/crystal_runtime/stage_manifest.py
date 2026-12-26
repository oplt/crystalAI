"""Bounded, validated runtime stage manifests and lineage contracts."""

import json
import re
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from crystal_runtime.calibration import CalibrationSnapshot
from crystal_runtime.contracts import Detection
from crystal_runtime.providers.measurement import MeasurementRequest, MeasurementResult
from crystal_runtime.providers.ocr import OCRResult

MAX_STAGES = 20
MAX_ARTIFACTS_PER_STAGE = 4
MAX_STAGE_JSON_BYTES = 64 * 1024
_OCR_LANGUAGE = re.compile(r"^[A-Za-z0-9_+-]+$")


def _bounded_json(value: dict[str, Any]) -> dict[str, Any]:
    try:
        size = len(
            json.dumps(value, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode(
                "utf-8"
            )
        )
    except (TypeError, ValueError) as exc:
        raise ValueError("Stage options must be a bounded JSON object.") from exc
    if size > MAX_STAGE_JSON_BYTES:
        raise ValueError("Stage options exceed the serialized size limit.")
    return value


class CalibrationReference(BaseModel):
    """Reference resolved through the authenticated continuous-runtime endpoint."""

    model_config = ConfigDict(extra="forbid")

    calibration_version_id: str = Field(min_length=1, max_length=36)
    calibration_checksum: str = Field(pattern=r"^[0-9a-f]{64}$")
    station_id: str | None = Field(default=None, max_length=36)
    camera_id: str | None = Field(default=None, max_length=36)
    lens_id: str | None = Field(default=None, max_length=128)


class StageArtifact(BaseModel):
    """Immutable model artifact reference and optional one-shot local name."""

    model_config = ConfigDict(extra="forbid")

    key: str = Field(default="model", min_length=1, max_length=64)
    model_version_id: str = Field(min_length=1, max_length=36)
    model_version: str = Field(min_length=1, max_length=128)
    checksum: str = Field(pattern=r"^[0-9a-f]{64}$")
    storage_key: str | None = Field(default=None, max_length=512)
    status: Literal["approved", "test_only"] = "approved"
    test_only: bool = False
    local_name: str | None = Field(default=None, max_length=255)

    @field_validator("local_name")
    @classmethod
    def _safe_local_name(cls, value: str | None) -> str | None:
        if value is not None and (not value or value in {".", ".."} or Path(value).name != value):
            raise ValueError("Artifact local_name must be a plain filename.")
        return value


class OCRStageOptions(BaseModel):
    """Recipe-safe OCR settings; executable selection stays runtime-owned."""

    model_config = ConfigDict(extra="forbid")

    language: str = Field(default="eng", min_length=1, max_length=64, pattern=_OCR_LANGUAGE.pattern)
    timeout_seconds: float = Field(default=10.0, gt=0, le=60, allow_inf_nan=False)
    confidence_threshold: float = Field(default=0.6, ge=0, le=1, allow_inf_nan=False)
    max_image_bytes: int = Field(default=10 * 1024 * 1024, gt=0, le=50 * 1024 * 1024)
    max_output_bytes: int = Field(default=4 * 1024 * 1024, gt=0, le=16 * 1024 * 1024)


class StageManifest(BaseModel):
    """One provider stage with explicit artifacts, calibration, and options."""

    model_config = ConfigDict(extra="forbid")

    provider: Literal["anomaly", "segmentation", "measurement", "ocr"]
    artifacts: list[StageArtifact] = Field(default_factory=list, max_length=MAX_ARTIFACTS_PER_STAGE)
    calibration: CalibrationSnapshot | CalibrationReference | None = None
    signature: dict[str, Any] | None = None
    request: dict[str, Any] = Field(default_factory=dict)
    options: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="before")
    @classmethod
    def _normalize_artifact_shape(cls, value: Any) -> Any:
        if isinstance(value, dict) and "artifacts" not in value and "artifact" in value:
            value = dict(value)
            value["artifacts"] = [value.pop("artifact")]
        if isinstance(value, dict) and isinstance(value.get("artifacts"), list):
            value = dict(value)
            value["artifacts"] = [
                {"key": "model", **artifact} if isinstance(artifact, dict) else artifact
                for artifact in value["artifacts"]
            ]
        return value

    @field_validator("signature", "request", "options")
    @classmethod
    def _bounded_options(cls, value: Any) -> Any:
        if value is not None:
            _bounded_json(value)
        return value

    @model_validator(mode="after")
    def _validate_provider_contract(self) -> "StageManifest":
        if self.provider in {"anomaly", "segmentation"}:
            if len(self.artifacts) != 1 or self.signature is None:
                raise ValueError(f"{self.provider} requires one artifact and a tensor signature.")
            if self.calibration is not None or self.request or self.options:
                raise ValueError(
                    f"{self.provider} does not accept calibration, request, or options."
                )
        elif self.provider == "measurement":
            if self.artifacts or self.calibration is None or not self.request:
                raise ValueError("Measurement requires calibration and a measurement request.")
            if self.signature is not None or self.options:
                raise ValueError("Measurement does not accept a tensor signature or options.")
            try:
                MeasurementRequest.model_validate(
                    {
                        **self.request,
                        "calibration_version_id": "resolved",
                        "calibration_checksum": "0" * 64,
                        "station_id": "resolved",
                        "camera_id": "resolved",
                        "lens_id": "resolved",
                    }
                )
            except ValueError as exc:
                raise ValueError("Measurement request is invalid.") from exc
        else:
            if self.artifacts or self.calibration is not None or self.signature is not None:
                raise ValueError("OCR requires only bounded engine options.")
            if self.request:
                raise ValueError("OCR does not accept a measurement request.")
            OCRStageOptions.model_validate(self.options)
        return self


class StageExecutionManifest(BaseModel):
    """Versioned manifest for one one-shot or continuous execution."""

    model_config = ConfigDict(extra="forbid")

    contract_version: Literal["1.0"] = "1.0"
    recipe_version_id: str = Field(min_length=1, max_length=36)
    recipe_checksum: str | None = Field(default=None, max_length=256)
    attempt_generation: int | None = Field(default=None, ge=0)
    transforms: list[dict[str, Any]] = Field(default_factory=list, max_length=20)
    model_id: str = Field(min_length=1, max_length=128)
    model_version: str = Field(min_length=1, max_length=128)
    model_version_id: str = Field(min_length=1, max_length=36)
    model_checksum: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    stages: list[StageManifest] = Field(min_length=1, max_length=MAX_STAGES)

    @field_validator("transforms")
    @classmethod
    def _bounded_transforms(cls, value: list[dict[str, Any]]) -> list[dict[str, Any]]:
        size = len(
            json.dumps(value, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode(
                "utf-8"
            )
        )
        if size > MAX_STAGE_JSON_BYTES:
            raise ValueError("Stage transforms exceed the serialized size limit.")
        return value

    @model_validator(mode="after")
    def _unique_artifact_keys(self) -> "StageExecutionManifest":
        keys = [artifact.key for stage in self.stages for artifact in stage.artifacts]
        if len(keys) != len(set(keys)):
            raise ValueError("Artifact keys must be unique within a stage manifest.")
        return self


class StageRunResult(BaseModel):
    """Structured output and explicit lineage for one executed stage."""

    model_config = ConfigDict(extra="forbid")

    provider: Literal["anomaly", "segmentation", "measurement", "ocr"]
    detections: list[Detection] = Field(default_factory=list)
    measurements: list[MeasurementResult] = Field(default_factory=list)
    ocr: list[OCRResult] = Field(default_factory=list)
    model_version_id: str | None = None
    model_version: str | None = None
    model_checksum: str | None = None
    calibration_version_id: str | None = None
    calibration_checksum: str | None = None
    inference_time_ms: float = Field(default=0.0, ge=0.0)
    stage_time_ms: float = Field(default=0.0, ge=0.0)
    runtime: dict[str, Any] = Field(default_factory=dict)


class StageExecutionResult(BaseModel):
    """Aggregated detections plus per-stage results for persistence/API mapping."""

    model_config = ConfigDict(extra="forbid")

    stages: list[StageRunResult] = Field(min_length=1)
    detections: list[Detection] = Field(default_factory=list)


def manifest_from_recipe(recipe: Any) -> StageExecutionManifest:
    """Translate the existing active-recipe envelope into a validated manifest."""

    metadata = getattr(recipe, "model_metadata", None) or {}
    model_id = getattr(recipe, "model_id", None) or recipe.model_version_id
    model_version = getattr(recipe, "model_version", None) or model_id
    stages = getattr(recipe, "stages", None)
    if stages is None:
        stages = getattr(recipe, "stages_json", None) or []
    return StageExecutionManifest.model_validate(
        {
            "contract_version": "1.0",
            "recipe_version_id": recipe.recipe_version_id,
            "recipe_checksum": getattr(recipe, "checksum", None),
            "attempt_generation": getattr(recipe, "attempt_generation", None),
            "transforms": getattr(recipe, "transforms", None) or [],
            "model_id": model_id,
            "model_version": model_version,
            "model_version_id": recipe.model_version_id,
            "model_checksum": metadata.get("model_checksum") or metadata.get("checksum"),
            "stages": stages,
        }
    )


__all__ = [
    "CalibrationReference",
    "OCRStageOptions",
    "StageArtifact",
    "StageExecutionManifest",
    "StageExecutionResult",
    "StageManifest",
    "StageRunResult",
    "manifest_from_recipe",
]
