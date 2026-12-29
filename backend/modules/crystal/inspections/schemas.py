"""Pydantic schemas and versioned contracts for Crystal inspections."""

import json
import math
from collections import Counter
from datetime import datetime
from typing import Any, Literal

from pydantic import (
    AliasChoices,
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)

from backend.modules.crystal.inspections.models import InspectionDecision

MAX_INSPECTION_RULES = 20
MEASUREMENT_POINT_COUNT = 2
IMAGE_COORDINATE_DIMENSIONS = 2
MAX_RULES_JSON_BYTES = 16 * 1024

RuleType = Literal[
    "object_presence",
    "object_absence",
    "object_count",
    "confidence_threshold",
    "max_defects",
    "anomaly_threshold",
    "mask_area_limit",
    "dimension_tolerance",
    "text_validation",
]


def validate_rule_configuration(rules: list[dict[str, Any]]) -> None:
    """Bound rule count and the serialized CLI argument before execution."""
    if len(rules) > MAX_INSPECTION_RULES:
        raise ValueError(f"At most {MAX_INSPECTION_RULES} inspection rules are allowed.")
    serialized_size = len(
        json.dumps(rules, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    )
    if serialized_size > MAX_RULES_JSON_BYTES:
        raise ValueError("Inspection rules exceed the serialized size limit.")


class InspectionRuleSchema(BaseModel):
    """Validated, sequential inspection rule configuration."""

    model_config = ConfigDict(extra="forbid")

    rule_type: RuleType = Field(validation_alias=AliasChoices("rule_type", "type"))
    label: str | None = Field(
        default=None,
        max_length=255,
        validation_alias=AliasChoices("label", "class_name"),
    )
    min_confidence: float = Field(default=0.25, ge=0.0, le=1.0)
    expected_count: int | None = Field(default=None, ge=0)
    max_count: int | None = Field(default=None, ge=0)
    decision_on_fail: Literal["FAIL", "REVIEW"] = "FAIL"
    max_anomaly_score: float | None = Field(default=None, ge=0.0)
    max_mask_area_px: float | None = Field(default=None, ge=0.0)
    measurement_name: str | None = Field(default=None, max_length=128)
    nominal: float | None = None
    tolerance: float | None = Field(default=None, ge=0.0)
    expected_text: str | None = Field(default=None, max_length=1024)
    text_pattern: str | None = Field(default=None, max_length=1024)

    @model_validator(mode="after")
    def _validate_rule_requirements(self) -> "InspectionRuleSchema":
        if self.rule_type == "object_count" and self.expected_count is None:
            raise ValueError("object_count rules require expected_count.")
        if self.rule_type == "max_defects" and self.max_count is None:
            raise ValueError("max_defects rules require max_count.")
        return self


class RuntimeDetection(BaseModel):
    """Detection with ``bbox`` restored to original-image pixel xyxy coordinates.

    ``normalized_boxes`` describes raw model output only; the runtime restores
    every public detection to the original image before this contract is sent.
    """

    model_config = ConfigDict(extra="forbid")

    class_id: int = Field(ge=0)
    class_name: str = ""
    label: str | None = None
    confidence: float = Field(ge=0.0, le=1.0)
    bbox: list[float] = Field(min_length=4, max_length=4)
    track_id: str | None = Field(default=None, min_length=1, max_length=384)
    mask: list[list[float]] | None = None
    anomaly_score: float | None = Field(default=None, ge=0.0)
    heatmap: list[list[float]] | None = None
    area_px: float | None = Field(default=None, ge=0.0)
    measurements: dict[str, float] = Field(default_factory=dict)
    text: str | None = None
    text_confidence: float | None = Field(default=None, ge=0.0, le=1.0)

    @model_validator(mode="after")
    def _sync_class_names(self) -> "RuntimeDetection":
        if not all(math.isfinite(value) and value >= 0 for value in self.bbox):
            raise ValueError("Detection coordinates must be finite original-image pixels.")
        if self.bbox[2] <= self.bbox[0] or self.bbox[3] <= self.bbox[1]:
            raise ValueError("Detection boxes must have positive width and height.")
        if self.label and not self.class_name:
            self.class_name = self.label
        elif self.class_name and not self.label:
            self.label = self.class_name
        elif not self.class_name:
            raise ValueError("A detection requires class_name or label.")
        elif self.class_name != self.label:
            raise ValueError("conflicting class_name and label values")
        return self


class RuleResultContract(BaseModel):
    """Outcome of one evaluation rule."""

    model_config = ConfigDict(extra="forbid")

    rule_type: RuleType
    passed: bool
    decision_on_fail: Literal["FAIL", "REVIEW"] = "FAIL"
    message: str = ""
    details: dict[str, Any] = Field(default_factory=dict)


class RuleEvaluationContract(BaseModel):
    """Aggregate runtime decision and individual rule outcomes."""

    model_config = ConfigDict(extra="forbid")

    decision: InspectionDecision
    results: list[RuleResultContract] = Field(
        default_factory=list,
        validation_alias=AliasChoices("results", "outcomes"),
    )


class RuntimeInferenceRequest(BaseModel):
    """Explicit versioned request sent to the standalone runtime."""

    model_config = ConfigDict(extra="forbid")

    contract_version: Literal["1.0"] = "1.0"
    inspection_id: str
    model_version_id: str
    model_version: str
    image_storage_key: str
    image_checksum: str
    image_content_type: str
    model_storage_key: str
    model_checksum: str
    runtime: dict[str, Any] = Field(default_factory=dict)
    rules: list[dict[str, Any]] = Field(default_factory=list, max_length=MAX_INSPECTION_RULES)
    stage_manifest: dict[str, Any] | None = None


class RuntimeInferenceResponse(BaseModel):
    """Versioned runtime response with a legacy constructor compatibility path."""

    model_config = ConfigDict(extra="forbid")

    contract_version: Literal["1.0"] = "1.0"
    inspection_id: str
    model_id: str | None = None
    model_version_id: str = ""
    model_version: str = ""
    detections: list[RuntimeDetection] = Field(default_factory=list)
    inference_latency_ms: float = Field(default=0.0, ge=0)
    runtime_latency_ms: float = Field(default=0.0, ge=0)
    rule_evaluation: RuleEvaluationContract
    error_message: str | None = None
    stage_results: list[dict[str, Any]] = Field(default_factory=list)
    lineage: dict[str, Any] = Field(default_factory=dict)

    def __init__(self, **data: Any) -> None:
        # Older inspection callers constructed this schema with decision and
        # flat latency/rule fields. Translate those values at the boundary.
        if "rule_evaluation" not in data and "decision" in data:
            data["rule_evaluation"] = {
                "decision": data.pop("decision"),
                "results": data.pop("rule_outcomes", []),
            }
            data["inference_latency_ms"] = data.pop(
                "inference_ms", data.get("inference_latency_ms", 0.0)
            )
            data["runtime_latency_ms"] = data.pop("total_ms", data.get("runtime_latency_ms", 0.0))
            data.setdefault("model_version_id", "")
            data.setdefault("model_version", "")
        super().__init__(**data)

    @model_validator(mode="after")
    def _error_requires_error_decision(self) -> "RuntimeInferenceResponse":
        if self.error_message and self.rule_evaluation.decision != InspectionDecision.ERROR:
            raise ValueError("An execution error requires an ERROR decision.")
        return self

    @property
    def decision(self) -> InspectionDecision:
        return self.rule_evaluation.decision

    @property
    def rule_outcomes(self) -> list[dict[str, Any]]:
        return [item.model_dump(mode="json") for item in self.rule_evaluation.results]

    @property
    def inference_ms(self) -> float:
        return self.inference_latency_ms

    @property
    def total_ms(self) -> float:
        return self.runtime_latency_ms


class StageLineageError(ValueError):
    """Invalid or inconsistent stage evidence before persistence."""


STAGE_PROVIDERS = frozenset({"anomaly", "segmentation", "measurement", "ocr"})
STAGE_TRANSFORM_KINDS = frozenset({"identity", "crop", "roi_crop", "resize", "letterbox", "pad"})


class StageArtifactReferenceContract(BaseModel):
    """Immutable artifact reference retained in a stage record."""

    model_config = ConfigDict(extra="forbid")

    key: str | None = None
    model_version_id: str
    model_version: str | None = None
    checksum: str
    status: str | None = None
    test_only: bool | None = None
    task: str | None = None


class StageCalibrationReferenceContract(BaseModel):
    """Immutable calibration reference retained in a stage record."""

    model_config = ConfigDict(extra="forbid")

    calibration_version_id: str
    calibration_checksum: str
    version: str | None = None
    station_id: str | None = None
    camera_id: str | None = None
    lens_id: str | None = None
    status: str | None = None


class StageTransformContract(BaseModel):
    """Explicit reversible coordinate transform applied before a stage."""

    model_config = ConfigDict(extra="allow")

    kind: str = "identity"
    reversible: bool = True


class MeasurementOutputContract(BaseModel):
    """Measurement output attached to a measurement stage record."""

    model_config = ConfigDict(extra="forbid")

    method: Literal["point_distance", "edge_length"]
    value: float = Field(ge=0, allow_inf_nan=False)
    unit: Literal["mm", "cm", "m"]
    uncertainty: float = Field(ge=0, allow_inf_nan=False)
    coverage_probability: float = Field(gt=0, le=1, allow_inf_nan=False)
    points_px: list[list[float]]
    roi: list[float] = Field(min_length=4, max_length=4)
    calibration_version_id: str
    calibration_version: str
    calibration_checksum: str
    station_id: str
    camera_id: str | None = None
    lens_id: str | None = None

    @model_validator(mode="after")
    def finite_coordinates(self) -> "MeasurementOutputContract":
        if any(not math.isfinite(value) for point in self.points_px for value in point):
            raise ValueError("Measurement points must be finite.")
        if len(self.points_px) != MEASUREMENT_POINT_COUNT or any(
            len(point) != IMAGE_COORDINATE_DIMENSIONS for point in self.points_px
        ):
            raise ValueError("Measurements require exactly two 2D image points.")
        if any(not math.isfinite(value) for value in self.roi):
            raise ValueError("Measurement ROI must be finite.")
        return self


class OCRWordContract(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=1024)
    confidence: float = Field(ge=0, le=1, allow_inf_nan=False)
    bbox: list[float] = Field(min_length=4, max_length=4)
    page_num: int = Field(default=0, ge=0)
    block_num: int = Field(default=0, ge=0)
    par_num: int = Field(default=0, ge=0)
    line_num: int = Field(default=0, ge=0)

    @field_validator("bbox")
    @classmethod
    def finite_bbox(cls, value: list[float]) -> list[float]:
        if any(not math.isfinite(item) for item in value):
            raise ValueError("OCR word coordinates must be finite.")
        return value


class OCROutputContract(BaseModel):
    """OCR output attached to an OCR stage record."""

    model_config = ConfigDict(extra="forbid")

    text: str = Field(max_length=16 * 1024)
    confidence: float = Field(ge=0, le=1, allow_inf_nan=False)
    engine: Literal["tesseract"] = "tesseract"
    engine_version: str
    language: str
    words: list[OCRWordContract] = Field(default_factory=list, max_length=10000)
    accepted: bool
    confidence_threshold: float = Field(ge=0, le=1, allow_inf_nan=False)


class StageResultContract(BaseModel):
    """Typed persisted output and immutable lineage for one executed stage."""

    model_config = ConfigDict(extra="forbid")

    provider: Literal["anomaly", "segmentation", "measurement", "ocr"]
    detections: list[RuntimeDetection] = Field(default_factory=list)
    measurements: list[MeasurementOutputContract] = Field(default_factory=list)
    ocr: list[OCROutputContract] = Field(default_factory=list)
    model_version_id: str | None = None
    model_version: str | None = None
    model_checksum: str | None = None
    calibration_version_id: str | None = None
    calibration_checksum: str | None = None
    artifacts: list[StageArtifactReferenceContract] = Field(default_factory=list)
    calibrations: list[StageCalibrationReferenceContract] = Field(default_factory=list)
    transforms: list[StageTransformContract] = Field(default_factory=list)


class InspectionLineageContract(BaseModel):
    """Typed execution lineage; legacy results have empty lineage."""

    model_config = ConfigDict(extra="allow")

    contract_version: str | None = None
    recipe_version_id: str | None = None
    recipe_checksum: str | None = None
    model_id: str | None = None
    model_version: str | None = None
    model_version_id: str | None = None
    model_checksum: str | None = None
    attempt_generation: int | None = None
    transforms: list[StageTransformContract] = Field(default_factory=list)
    stages: list[StageResultContract] = Field(default_factory=list)


def _stage_manifest_stages(manifest: dict[str, Any] | None) -> list[dict[str, Any]] | None:
    if manifest is None:
        return None
    stages = manifest.get("stages")
    if stages is None:
        return []
    if not isinstance(stages, list):
        raise StageLineageError("Admitted stage manifest stages must be a list.")
    return stages


def _manifest_artifacts(stage: dict[str, Any]) -> list[dict[str, Any]]:
    values = stage.get("artifacts")
    if values is None and stage.get("artifact") is not None:
        values = [stage["artifact"]]
    values = values or []
    if not isinstance(values, list) or any(not isinstance(item, dict) for item in values):
        raise StageLineageError("Admitted artifact references must be objects in a list.")
    return values


def _manifest_calibrations(stage: dict[str, Any]) -> list[dict[str, Any]]:
    values = stage.get("calibrations")
    if values is None and stage.get("calibration") is not None:
        values = [stage["calibration"]]
    values = values or []
    if not isinstance(values, list) or any(not isinstance(item, dict) for item in values):
        raise StageLineageError("Admitted calibration references must be objects in a list.")
    return values


def _artifact_identity(value: Any) -> tuple[Any, Any]:
    if isinstance(value, dict):
        return value.get("model_version_id"), value.get("checksum")
    return value.model_version_id, value.checksum


def _calibration_identity(value: Any) -> tuple[Any, Any]:
    if isinstance(value, dict):
        calibration_id = value.get("calibration_version_id") or value.get("id")
        checksum = value.get("calibration_checksum") or value.get("checksum")
        return calibration_id, checksum
    return value.calibration_version_id, value.calibration_checksum


def _reference_value(value: Any, key: str) -> Any:
    if isinstance(value, dict):
        return value.get(key)
    return getattr(value, key, None)


def _validate_reference_metadata(
    actual: Any,
    expected: dict[str, Any],
    fields: tuple[str, ...],
    label: str,
) -> None:
    for field in fields:
        value = _reference_value(actual, field)
        if value is not None and value != expected.get(field):
            raise StageLineageError(f"Stage {label} metadata does not match the admitted manifest.")


def _pop_reference(
    refs: list[Any], identity: tuple[Any, Any], label: str, *, calibration: bool = False
) -> Any:
    for index, ref in enumerate(refs):
        current = _calibration_identity(ref) if calibration else _artifact_identity(ref)
        if current == identity:
            return refs.pop(index)
    raise StageLineageError(f"Stage {label} lineage does not match the admitted manifest.")


def _normalize_artifact_refs(
    stage: StageResultContract, manifest_stage: dict[str, Any]
) -> list[StageArtifactReferenceContract]:
    refs = list(stage.artifacts)
    if (
        not refs
        and stage.provider in {"anomaly", "segmentation"}
        and stage.model_version_id
        and stage.model_checksum
    ):
        refs = [
            StageArtifactReferenceContract(
                model_version_id=stage.model_version_id,
                model_version=stage.model_version,
                checksum=stage.model_checksum,
            )
        ]
    expected = _manifest_artifacts(manifest_stage)
    expected_ids = Counter(_artifact_identity(item) for item in expected)
    actual_ids = Counter(_artifact_identity(item) for item in refs)
    if expected_ids != actual_ids:
        raise StageLineageError("Stage artifact lineage does not match the admitted manifest.")
    normalized: list[StageArtifactReferenceContract] = []
    remaining = list(refs)
    for item in expected:
        matching = _pop_reference(remaining, _artifact_identity(item), "artifact")
        _validate_reference_metadata(
            matching,
            item,
            ("key", "model_version", "status", "test_only", "task"),
            "artifact",
        )
        normalized.append(
            StageArtifactReferenceContract(
                key=item.get("key") or matching.key,
                model_version_id=matching.model_version_id,
                model_version=item.get("model_version") or matching.model_version,
                checksum=matching.checksum,
                status=item.get("status") or matching.status,
                test_only=item.get("test_only", matching.test_only),
                task=item.get("task") or matching.task,
            )
        )
    return normalized


def _normalize_calibration_refs(
    stage: StageResultContract, manifest_stage: dict[str, Any]
) -> list[StageCalibrationReferenceContract]:
    refs = list(stage.calibrations)
    if not refs and stage.calibration_version_id and stage.calibration_checksum:
        refs = [
            StageCalibrationReferenceContract(
                calibration_version_id=stage.calibration_version_id,
                calibration_checksum=stage.calibration_checksum,
            )
        ]
    expected = _manifest_calibrations(manifest_stage)
    expected_ids: Counter[tuple[Any, Any]] = Counter()
    for item in expected:
        calibration_id, checksum = _calibration_identity(item)
        if calibration_id is None or checksum is None:
            raise StageLineageError("Admitted calibration manifest entry is incomplete.")
        expected_ids[(calibration_id, checksum)] += 1
    actual_ids = Counter(_calibration_identity(item) for item in refs)
    if expected_ids != actual_ids:
        raise StageLineageError("Stage calibration lineage does not match the admitted manifest.")
    normalized: list[StageCalibrationReferenceContract] = []
    remaining = list(refs)
    for item in expected:
        calibration_id, checksum = _calibration_identity(item)
        matching = _pop_reference(
            remaining, (calibration_id, checksum), "calibration", calibration=True
        )
        _validate_reference_metadata(
            matching,
            item,
            ("version", "station_id", "camera_id", "lens_id", "status"),
            "calibration",
        )
        normalized.append(
            StageCalibrationReferenceContract(
                calibration_version_id=calibration_id,
                calibration_checksum=checksum,
                version=item.get("version") or matching.version,
                station_id=item.get("station_id") or matching.station_id,
                camera_id=item.get("camera_id") or matching.camera_id,
                lens_id=item.get("lens_id") or matching.lens_id,
                status=item.get("status") or matching.status,
            )
        )
    return normalized


def _validate_transforms(values: list[StageTransformContract], label: str) -> list[dict[str, Any]]:
    normalized: list[dict[str, Any]] = []
    for transform in values:
        if transform.kind not in STAGE_TRANSFORM_KINDS:
            raise StageLineageError(f"Unknown {label} transform kind '{transform.kind}'.")
        if not transform.reversible:
            raise StageLineageError(f"{label} transforms must be reversible.")
        normalized.append(transform.model_dump(mode="json"))
    return normalized


def _validate_stage_outputs(stage: StageResultContract) -> None:
    if stage.provider in {"anomaly", "segmentation"}:
        _validate_model_stage_outputs(stage)
    elif stage.provider == "measurement":
        _validate_measurement_stage_outputs(stage)
    else:
        _validate_ocr_stage_outputs(stage)


def _validate_measurement_calibration_outputs(
    stage: StageResultContract, calibrations: list[StageCalibrationReferenceContract]
) -> None:
    for measurement in stage.measurements:
        identity = (
            measurement.calibration_version_id,
            measurement.calibration_checksum,
        )
        matching = next(
            (
                calibration
                for calibration in calibrations
                if _calibration_identity(calibration) == identity
            ),
            None,
        )
        if matching is None:
            raise StageLineageError(
                "Measurement output calibration does not match the admitted manifest."
            )
        for output_field, calibration_field in (
            ("calibration_version", "version"),
            ("station_id", "station_id"),
            ("camera_id", "camera_id"),
            ("lens_id", "lens_id"),
        ):
            expected = getattr(matching, calibration_field)
            actual = getattr(measurement, output_field)
            if expected is not None and actual != expected:
                raise StageLineageError(
                    "Measurement output calibration metadata does not match the admitted manifest."
                )


def _validate_model_stage_outputs(stage: StageResultContract) -> None:
    if stage.measurements or stage.ocr:
        raise StageLineageError(f"{stage.provider} returned unsupported stage outputs.")
    if stage.calibrations or stage.calibration_version_id or stage.calibration_checksum:
        raise StageLineageError(f"{stage.provider} does not accept calibration lineage.")


def _validate_measurement_stage_outputs(stage: StageResultContract) -> None:
    if stage.ocr:
        raise StageLineageError("measurement returned unsupported stage outputs.")
    if stage.artifacts:
        raise StageLineageError("measurement returned unsupported artifact lineage.")
    if not stage.measurements:
        raise StageLineageError("measurement requires typed measurement outputs.")
    if len(stage.detections) != len(stage.measurements):
        raise StageLineageError("Measurement detections do not match typed measurements.")
    for detection, measurement in zip(stage.detections, stage.measurements, strict=True):
        expected_values = {
            measurement.method: measurement.value,
            f"{measurement.method}_uncertainty": measurement.uncertainty,
            f"{measurement.method}_coverage_probability": measurement.coverage_probability,
        }
        if (
            detection.class_name != "measurement"
            or detection.bbox != measurement.roi
            or any(
                detection.measurements.get(key) != value for key, value in expected_values.items()
            )
        ):
            raise StageLineageError("Measurement detection disagrees with its typed output.")


def _validate_ocr_stage_outputs(stage: StageResultContract) -> None:
    if stage.measurements:
        raise StageLineageError("ocr returned unsupported stage outputs.")
    if (
        stage.artifacts
        or stage.calibrations
        or stage.calibration_version_id
        or stage.calibration_checksum
    ):
        raise StageLineageError("ocr returned unsupported artifact or calibration lineage.")
    if not stage.ocr:
        raise StageLineageError("ocr requires typed OCR outputs.")
    if len(stage.detections) != len(stage.ocr):
        raise StageLineageError("OCR detections do not match typed OCR outputs.")
    for detection, output in zip(stage.detections, stage.ocr, strict=True):
        expected_text = output.text if output.accepted and output.text else None
        if (
            detection.class_name != "ocr"
            or detection.text != expected_text
            or detection.confidence != output.confidence
            or detection.text_confidence != output.confidence
        ):
            raise StageLineageError("OCR detection disagrees with its typed output.")


def _reference_identities(refs: list[dict[str, Any]]) -> Counter[tuple[Any, Any]]:
    return Counter(
        (
            ref.get("model_version_id") or ref.get("calibration_version_id"),
            ref.get("checksum") or ref.get("calibration_checksum"),
        )
        for ref in refs
    )


def _validate_supplied_stage_payload(supplied: dict[str, Any], expected: dict[str, Any]) -> None:
    contracts = {
        "detections": RuntimeDetection,
        "measurements": MeasurementOutputContract,
        "ocr": OCROutputContract,
    }
    for key, contract in contracts.items():
        if key not in supplied or supplied[key] is None:
            continue
        try:
            normalized = [
                contract.model_validate(item).model_dump(mode="json", exclude_none=True)
                for item in supplied[key]
            ]
        except (TypeError, ValidationError) as exc:
            raise StageLineageError(
                f"Lineage stage {key} do not match their typed contract."
            ) from exc
        if normalized != expected.get(key, []):
            raise StageLineageError(f"Lineage stage {key} does not match stage results.")
    if "transforms" not in supplied or supplied["transforms"] is None:
        return
    try:
        transforms = [
            StageTransformContract.model_validate(item) for item in supplied["transforms"]
        ]
    except (TypeError, ValidationError) as exc:
        raise StageLineageError("Invalid lineage stage transforms.") from exc
    if _validate_transforms(transforms, "lineage stage") != expected.get("transforms", []):
        raise StageLineageError("Lineage stage transforms do not match stage results.")


def _validate_supplied_references(
    supplied: Any, expected: list[dict[str, Any]], *, calibrations: bool
) -> None:
    label = "calibration" if calibrations else "artifact"
    if not isinstance(supplied, list):
        raise StageLineageError(f"Lineage stage {label}s must be a list.")
    if any(not isinstance(ref, dict) for ref in supplied):
        raise StageLineageError(f"Lineage stage {label}s entries must be objects.")
    if _reference_identities(supplied) != _reference_identities(expected):
        raise StageLineageError(f"Lineage stage {label}s do not match stage results.")

    identity_for = _calibration_identity if calibrations else _artifact_identity
    metadata_fields = (
        ("version", "station_id", "camera_id", "lens_id", "status")
        if calibrations
        else ("key", "model_version", "status", "test_only", "task")
    )
    remaining = list(supplied)
    for expected_ref in expected:
        supplied_ref = _pop_reference(
            remaining,
            identity_for(expected_ref),
            label,
            calibration=calibrations,
        )
        _validate_reference_metadata(supplied_ref, expected_ref, metadata_fields, label)


def _validate_supplied_stage(supplied: Any, expected: dict[str, Any]) -> None:
    if not isinstance(supplied, dict):
        raise StageLineageError("Lineage stage entries must be objects.")
    unsupported = set(supplied) - {
        "provider",
        "detections",
        "measurements",
        "ocr",
        "model_version_id",
        "model_version",
        "model_checksum",
        "calibration_version_id",
        "calibration_checksum",
        "artifacts",
        "calibrations",
        "transforms",
    }
    if unsupported:
        raise StageLineageError(
            f"Lineage stage contains unsupported fields: {', '.join(sorted(unsupported))}."
        )
    if supplied.get("provider") != expected["provider"]:
        raise StageLineageError("Lineage stage provider does not match stage results.")
    for key in (
        "model_version_id",
        "model_version",
        "model_checksum",
        "calibration_version_id",
        "calibration_checksum",
    ):
        if supplied.get(key) is not None and supplied[key] != expected.get(key):
            raise StageLineageError(f"Lineage stage {key} does not match stage results.")
    for key in ("artifacts", "calibrations"):
        if key in supplied and supplied[key] is not None:
            _validate_supplied_references(
                supplied[key],
                expected.get(key) or [],
                calibrations=key == "calibrations",
            )
    _validate_supplied_stage_payload(supplied, expected)


def _validate_supplied_stages(supplied: Any, expected: list[dict[str, Any]]) -> None:
    if supplied is None:
        return
    if not isinstance(supplied, list) or len(supplied) != len(expected):
        raise StageLineageError("Lineage stages do not match persisted stage results.")
    for entry, result in zip(supplied, expected, strict=True):
        _validate_supplied_stage(entry, result)


def _manifest_transforms(manifest: dict[str, Any]) -> list[dict[str, Any]]:
    raw_transforms = manifest.get("transforms") or []
    try:
        transforms = [StageTransformContract.model_validate(item) for item in raw_transforms]
    except (TypeError, ValidationError) as exc:
        raise StageLineageError("Invalid manifest transforms.") from exc
    return _validate_transforms(transforms, "manifest")


def _validate_supplied_lineage(
    lineage: dict[str, Any],
    *,
    manifest: dict[str, Any],
    normalized_stages: list[dict[str, Any]],
    attempt_generation: int | None,
) -> None:
    field_map = {
        "contract_version": manifest.get("contract_version"),
        "recipe_version_id": manifest.get("recipe_version_id"),
        "recipe_checksum": manifest.get("recipe_checksum"),
        "model_id": manifest.get("model_id"),
        "model_version": manifest.get("model_version"),
        "model_version_id": manifest.get("model_version_id"),
        "model_checksum": manifest.get("model_checksum"),
    }
    for key, expected in field_map.items():
        supplied = lineage.get(key)
        if supplied is not None and supplied != expected:
            raise StageLineageError(f"Inconsistent lineage {key}.")
    supplied_attempt = lineage.get("attempt_generation")
    if supplied_attempt is not None:
        expected_attempt = (
            attempt_generation
            if attempt_generation is not None
            else manifest.get("attempt_generation")
        )
        if supplied_attempt != expected_attempt:
            raise StageLineageError("Inconsistent lineage attempt_generation.")
    if "transforms" in lineage and lineage["transforms"] is not None:
        try:
            transforms = [
                StageTransformContract.model_validate(item) for item in lineage["transforms"]
            ]
        except (TypeError, ValidationError) as exc:
            raise StageLineageError("Invalid lineage transforms.") from exc
        normalized = _validate_transforms(transforms, "lineage")
        if normalized != _manifest_transforms(manifest):
            raise StageLineageError("Inconsistent lineage transforms.")
    _validate_supplied_stages(lineage.get("stages"), normalized_stages)


def _set_stage_identity(
    stage: StageResultContract,
    artifacts: list[Any],
    calibrations: list[Any],
    manifest: dict[str, Any],
) -> None:
    if stage.provider in {"anomaly", "segmentation"}:
        if not artifacts:
            raise StageLineageError("Model stage requires artifact lineage.")
        artifact = artifacts[0]
        stage.model_version_id = artifact.model_version_id
        stage.model_version = artifact.model_version
        stage.model_checksum = artifact.checksum
    else:
        stage.model_version_id = manifest.get("model_version_id")
        stage.model_version = manifest.get("model_version")
        stage.model_checksum = manifest.get("model_checksum")
    if stage.provider == "measurement":
        if not calibrations:
            raise StageLineageError("Measurement stage requires calibration lineage.")
        stage.calibration_version_id = calibrations[0].calibration_version_id
        stage.calibration_checksum = calibrations[0].calibration_checksum


def _check_stage_model(
    stage: StageResultContract, manifest_stage: dict[str, Any], manifest: dict[str, Any]
) -> None:
    source = (
        _manifest_artifacts(manifest_stage)[0]
        if stage.provider in {"anomaly", "segmentation"}
        else manifest
    )
    if stage.model_version_id and stage.model_version_id != source.get("model_version_id"):
        raise StageLineageError("Stage model lineage does not match the admitted manifest.")
    if stage.model_version and stage.model_version != source.get("model_version"):
        raise StageLineageError("Stage model version does not match the admitted manifest.")
    if stage.model_checksum and stage.model_checksum != source.get(
        "checksum" if source is not manifest else "model_checksum"
    ):
        raise StageLineageError("Stage model checksum does not match the admitted manifest.")


def _check_stage_calibration(stage: StageResultContract, manifest_stage: dict[str, Any]) -> None:
    if stage.provider != "measurement":
        return
    expected = _manifest_calibrations(manifest_stage)
    if not expected:
        raise StageLineageError("Measurement stage requires calibration lineage.")
    calibration_id, checksum = _calibration_identity(expected[0])
    if stage.calibration_version_id and stage.calibration_version_id != calibration_id:
        raise StageLineageError("Stage calibration lineage does not match the admitted manifest.")
    if stage.calibration_checksum and stage.calibration_checksum != checksum:
        raise StageLineageError("Stage calibration checksum does not match the admitted manifest.")


def _normalize_single_stage(
    raw_stage: Any, manifest_stage: Any, manifest: dict[str, Any]
) -> tuple[dict[str, Any], list[Any]]:
    if not isinstance(raw_stage, dict) or not isinstance(manifest_stage, dict):
        raise StageLineageError("Stage entries must be objects.")
    provider = raw_stage.get("provider")
    if provider not in STAGE_PROVIDERS or provider != manifest_stage.get("provider"):
        raise StageLineageError("Stage provider does not match the admitted manifest.")
    try:
        stage = StageResultContract.model_validate(raw_stage)
    except ValidationError as exc:
        raise StageLineageError(f"Invalid stage result contract: {exc}") from exc
    _validate_stage_outputs(stage)
    artifacts = _normalize_artifact_refs(stage, manifest_stage)
    calibrations = _normalize_calibration_refs(stage, manifest_stage)
    if stage.provider == "measurement":
        _validate_measurement_calibration_outputs(stage, calibrations)
    _check_stage_model(stage, manifest_stage, manifest)
    _check_stage_calibration(stage, manifest_stage)
    _set_stage_identity(stage, artifacts, calibrations, manifest)
    transforms = _validate_transforms(stage.transforms, "stage")
    stage.artifacts = artifacts
    stage.calibrations = calibrations
    stage.transforms = [StageTransformContract.model_validate(item) for item in transforms]
    stage_dict = stage.model_dump(mode="json", exclude_none=True)
    for key in ("detections", "measurements", "ocr", "artifacts", "calibrations", "transforms"):
        stage_dict.setdefault(key, [])
    if stage.provider == "measurement":
        stage_dict["artifacts"] = []
    if stage.provider in {"anomaly", "segmentation", "ocr"}:
        stage_dict["calibrations"] = []
        if stage.provider in {"anomaly", "segmentation"}:
            stage_dict.pop("calibration_version_id", None)
            stage_dict.pop("calibration_checksum", None)
    return stage_dict, calibrations


def _validate_stage_presence(
    stage_results: Any,
    lineage: Any,
    manifest_stages: list[Any],
    *,
    allow_empty: bool = False,
) -> bool:
    if not isinstance(stage_results, list):
        raise StageLineageError("Stage results must be a list.")
    if not isinstance(lineage, dict):
        raise StageLineageError("Inspection lineage must be an object.")
    if not stage_results:
        if manifest_stages and not allow_empty:
            raise StageLineageError("Admitted stage manifest requires matching stage results.")
        has_lineage = any(value not in (None, "", [], {}) for value in lineage.values())
        if has_lineage and (not allow_empty or not manifest_stages):
            raise StageLineageError("Non-empty lineage requires admitted stage results.")
        if allow_empty and lineage.get("stages"):
            raise StageLineageError("Lineage stages require matching stage results.")
        return False
    if not manifest_stages:
        raise StageLineageError("Stage results require an admitted stage manifest.")
    if len(stage_results) != len(manifest_stages):
        raise StageLineageError("Stage result count does not match the admitted manifest.")
    return True


def _normalized_lineage(
    manifest: dict[str, Any], stages: list[dict[str, Any]], attempt_generation: int | None
) -> dict[str, Any]:
    generation = attempt_generation
    if generation is None:
        generation = manifest.get("attempt_generation")
    transforms = _manifest_transforms(manifest)
    values = {
        "contract_version": manifest.get("contract_version"),
        "recipe_version_id": manifest.get("recipe_version_id"),
        "recipe_checksum": manifest.get("recipe_checksum"),
        "model_id": manifest.get("model_id"),
        "model_version": manifest.get("model_version"),
        "model_version_id": manifest.get("model_version_id"),
        "model_checksum": manifest.get("model_checksum"),
        "attempt_generation": generation,
        "transforms": transforms,
        "stages": stages,
    }
    return {key: value for key, value in values.items() if value is not None}


def validate_stage_lineage(
    *,
    stage_results: Any,
    lineage: Any,
    manifest: dict[str, Any] | None,
    attempt_generation: int | None = None,
    allow_empty: bool = False,
) -> tuple[list[dict[str, Any]], dict[str, Any], list[dict[str, Any]]]:
    """Validate stage evidence and lineage against the exact admitted manifest."""
    if lineage is None:
        lineage = {}
    if manifest is not None and not isinstance(manifest, dict):
        raise StageLineageError("Admitted stage manifest must be an object.")
    manifest = manifest or {}
    manifest_attempt = manifest.get("attempt_generation")
    if (
        attempt_generation is not None
        and manifest_attempt is not None
        and attempt_generation != manifest_attempt
    ):
        raise StageLineageError("Admitted manifest attempt_generation is stale.")
    manifest_stages = _stage_manifest_stages(manifest) or []
    if not _validate_stage_presence(
        stage_results, lineage, manifest_stages, allow_empty=allow_empty
    ):
        if allow_empty and manifest_stages:
            _validate_supplied_lineage(
                lineage,
                manifest=manifest,
                normalized_stages=[],
                attempt_generation=attempt_generation,
            )
            return [], _normalized_lineage(manifest, [], attempt_generation), []
        return [], {}, []
    normalized_stages: list[dict[str, Any]] = []
    calibrations: list[dict[str, Any]] = []
    for raw_stage, manifest_stage in zip(stage_results, manifest_stages, strict=True):
        stage_dict, stage_calibrations = _normalize_single_stage(
            raw_stage, manifest_stage, manifest
        )
        normalized_stages.append(stage_dict)
        for calibration in stage_calibrations:
            payload = calibration.model_dump(mode="json")
            if payload not in calibrations:
                calibrations.append(payload)
    _validate_supplied_lineage(
        lineage,
        manifest=manifest or {},
        normalized_stages=normalized_stages,
        attempt_generation=attempt_generation,
    )
    return (
        normalized_stages,
        _normalized_lineage(manifest, normalized_stages, attempt_generation),
        calibrations,
    )


class InspectionEvidence(BaseModel):
    """Evidence metadata exposed by inspection endpoints."""

    storage_key: str
    original_filename: str = "image"
    content_type: str = "application/octet-stream"
    checksum: str
    size_bytes: int = 0


class InspectionStatusResponse(BaseModel):
    """Inspection execution state, kept separate from its decision."""

    id: str
    model_version_id: str
    model_version: str | None = None
    station_id: str | None = None
    recipe_version_id: str | None = None
    deployment_id: str | None = None
    product_id: str | None = None
    batch_id: str | None = None
    industrial_sequence_id: str | None = None
    status: str
    decision: InspectionDecision | None = None
    attempt_count: int = 0
    max_attempts: int = 3
    error_code: str | None = None
    error_message: str | None = None
    inference_latency_ms: float | None = None
    end_to_end_latency_ms: float | None = None
    created_at: datetime
    updated_at: datetime | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None
    evidence: InspectionEvidence


class InspectionResultResponse(BaseModel):
    """persisted inference output and rule results."""

    inspection_id: str
    decision: InspectionDecision
    detections: list[RuntimeDetection] = Field(default_factory=list)
    rule_results: list[RuleResultContract] = Field(default_factory=list)
    model_version_id: str | None = None
    model_checksum: str | None = None
    calibration_version_id: str | None = None
    calibration_checksum: str | None = None
    recipe_version_id: str | None = None
    recipe_checksum: str | None = None
    contract_version: str | None = None
    attempt_generation: int | None = None
    transforms: list[StageTransformContract] = Field(default_factory=list)
    calibrations: list[StageCalibrationReferenceContract] = Field(default_factory=list)
    artifacts: list[StageArtifactReferenceContract] = Field(default_factory=list)
    stage_results: list[StageResultContract] = Field(default_factory=list)
    lineage: InspectionLineageContract = Field(default_factory=InspectionLineageContract)
    inference_latency_ms: float | None = None
    end_to_end_latency_ms: float | None = None


class InspectionHistoryResponse(BaseModel):
    """Paginated inspection history with a stable keyset cursor."""

    items: list[InspectionStatusResponse]
    total: int
    next_cursor: str | None = None


class CrystalInspectionResponse(BaseModel):
    """Legacy flat inspection representation retained for old callers."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    model_version_id: str
    idempotency_key: str | None
    image_storage_key: str
    image_checksum: str
    rules_json: list[dict[str, Any]]
    execution_status: str
    decision: str | None
    detections_json: list[dict[str, Any]]
    rule_outcomes_json: list[dict[str, Any]]
    inference_ms: float | None
    total_ms: float | None
    error_message: str | None
    created_by_id: str
    created_at: datetime
    completed_at: datetime | None


def _value(entity: Any, *names: str, default: Any = None) -> Any:
    for name in names:
        value = getattr(entity, name, None)
        if value is not None:
            return value
    return default


def inspection_status_response(entity: Any) -> InspectionStatusResponse:
    """Build the public status representation from old or new entities."""
    return InspectionStatusResponse(
        id=entity.id,
        model_version_id=entity.model_version_id,
        model_version=_value(entity, "model_version"),
        station_id=_value(entity, "station_id"),
        recipe_version_id=_value(entity, "recipe_version_id"),
        deployment_id=_value(entity, "deployment_id"),
        product_id=_value(entity, "product_id"),
        batch_id=_value(entity, "batch_id"),
        industrial_sequence_id=_value(entity, "industrial_sequence_id"),
        status=_value(entity, "status", "execution_status", default="QUEUED"),
        decision=_value(entity, "decision"),
        attempt_count=_value(entity, "attempt_count", default=0) or 0,
        max_attempts=_value(entity, "max_attempts", default=3) or 3,
        error_code=_value(entity, "error_code"),
        error_message=_value(entity, "error_message"),
        inference_latency_ms=_value(entity, "inference_latency_ms", "inference_ms"),
        end_to_end_latency_ms=_value(entity, "end_to_end_latency_ms", "total_ms"),
        created_at=entity.created_at,
        updated_at=_value(entity, "updated_at", "created_at"),
        started_at=_value(entity, "started_at"),
        completed_at=_value(entity, "completed_at"),
        evidence=InspectionEvidence(
            storage_key=entity.image_storage_key,
            original_filename=_value(entity, "original_filename", default="image") or "image",
            content_type=_value(
                entity,
                "image_content_type",
                default="application/octet-stream",
            )
            or "application/octet-stream",
            checksum=entity.image_checksum,
            size_bytes=_value(entity, "image_size_bytes", default=0) or 0,
        ),
    )


def _compatible_lineage(lineage: Any, stage_results: Any) -> dict[str, Any]:
    """Fill provider-less legacy lineage entries from their persisted stage."""
    if not isinstance(lineage, dict) or not isinstance(stage_results, list):
        return lineage if isinstance(lineage, dict) else {}
    stages = lineage.get("stages")
    if not isinstance(stages, list):
        return lineage
    merged: list[Any] = []
    for index, stage in enumerate(stages):
        current = stage_results[index] if index < len(stage_results) else None
        if isinstance(stage, dict) and "provider" not in stage and isinstance(current, dict):
            merged.append({**current, **stage})
        else:
            merged.append(stage)
    return {**lineage, "stages": merged}


def inspection_result_response(
    result: Any, *, inspection_id: str | None = None
) -> InspectionResultResponse:
    """Build the public result representation from a result entity."""
    stage_results_value = _value(result, "stage_results_json", default=[]) or []
    lineage_value = _compatible_lineage(
        _value(result, "lineage_json", default={}) or {}, stage_results_value
    )
    transforms = _value(result, "transforms_json", default=[]) or []
    if not transforms:
        transforms = lineage_value.get("transforms") or []
    calibrations = _value(result, "calibrations_json", default=[]) or []
    if not calibrations:
        for stage in stage_results_value:
            if isinstance(stage, dict):
                calibrations.extend(stage.get("calibrations") or [])
    artifacts = _value(result, "artifacts_json", default=[]) or []
    if not artifacts:
        for stage in stage_results_value:
            if isinstance(stage, dict):
                artifacts.extend(stage.get("artifacts") or [])
    return InspectionResultResponse(
        inspection_id=_value(result, "inspection_id", default=inspection_id),
        decision=_value(result, "decision"),
        detections=_value(result, "detections_json", default=[]),
        rule_results=_value(result, "rule_results_json", "rule_outcomes_json", default=[]),
        model_version_id=_value(result, "model_version_id"),
        model_checksum=_value(result, "model_checksum"),
        calibration_version_id=_value(result, "calibration_version_id"),
        calibration_checksum=_value(result, "calibration_checksum"),
        recipe_version_id=_value(result, "recipe_version_id")
        or lineage_value.get("recipe_version_id"),
        recipe_checksum=_value(result, "recipe_checksum") or lineage_value.get("recipe_checksum"),
        contract_version=_value(result, "contract_version")
        or lineage_value.get("contract_version"),
        attempt_generation=_value(result, "attempt_generation")
        if _value(result, "attempt_generation") is not None
        else lineage_value.get("attempt_generation"),
        transforms=transforms,
        calibrations=calibrations,
        artifacts=artifacts,
        stage_results=stage_results_value,
        lineage=InspectionLineageContract.model_validate(lineage_value),
        inference_latency_ms=_value(result, "inference_latency_ms", "inference_ms"),
        end_to_end_latency_ms=_value(result, "end_to_end_latency_ms", "total_ms"),
    )
