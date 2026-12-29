"""Canonical anomaly-score calibration contract; generated into the runtime."""

import math
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class AnomalyPreprocessing(BaseModel):
    model_config = ConfigDict(extra="forbid")
    color_order: Literal["RGB"] = "RGB"
    resize: Literal["stretch"] = "stretch"
    interpolation: Literal["linear"] = "linear"
    input_range: Literal["0_1"] = "0_1"
    input_width: int = Field(gt=0, le=4096, strict=True)
    input_height: int = Field(gt=0, le=4096, strict=True)
    mean: tuple[float, float, float] = (0.0, 0.0, 0.0)
    std: tuple[float, float, float] = (255.0, 255.0, 255.0)

    @model_validator(mode="after")
    def fixed_normalization(self):
        if self.mean != (0.0, 0.0, 0.0) or self.std != (255.0, 255.0, 255.0):
            raise ValueError("This model family requires RGB pixels divided by 255 exactly once.")
        return self


class AnomalyCalibrationMetadata(BaseModel):
    model_config = ConfigDict(extra="forbid")
    schema_version: Literal[1] = 1
    method: Literal["normal_quantile_minmax"]
    raw_score_direction: Literal["higher_is_anomalous"]
    raw_low: float = Field(strict=True, allow_inf_nan=False)
    raw_high: float = Field(strict=True, allow_inf_nan=False)
    threshold_normalized: float = Field(ge=0, le=1, strict=True, allow_inf_nan=False)
    threshold_selection_method: Literal["normal_only_upper_quantile"]
    target_false_positive_rate: float = Field(gt=0, lt=1, strict=True, allow_inf_nan=False)
    calibration_dataset_version_id: str = Field(min_length=1, max_length=36)
    calibration_dataset_checksum: str = Field(pattern=r"^[0-9a-f]{64}$")
    split: Literal["validation", "calibration"]
    sample_count: int = Field(ge=2, strict=True)
    aggregation: Literal[
        "mean_squared_reconstruction_error", "patch_feature_distance", "student_teacher_discrepancy"
    ]
    preprocessing: AnomalyPreprocessing
    model_family: Literal["crystal_conv_autoencoder", "patchcore", "efficientad"]
    model_version: Literal["1"]
    dependency_versions: dict[str, str]
    source_checkpoint_checksum: str = Field(pattern=r"^[0-9a-f]{64}$")
    calibration_artifact_checksum: str = Field(pattern=r"^[0-9a-f]{64}$")
    normalization_embedded: Literal[True] = True
    score_semantics: Literal["normalized_anomaly_score"] = "normalized_anomaly_score"

    @model_validator(mode="after")
    def validate_range(self):
        if not math.isfinite(self.raw_high - self.raw_low) or self.raw_high <= self.raw_low:
            raise ValueError("Calibration range must be nondegenerate.")
        if (
            self.model_family == "crystal_conv_autoencoder"
            and not 0 <= self.raw_low < self.raw_high <= 1
        ):
            raise ValueError("Autoencoder calibration scores must lie in [0, 1].")
        expected = {
            "crystal_conv_autoencoder": "mean_squared_reconstruction_error",
            "patchcore": "patch_feature_distance",
            "efficientad": "student_teacher_discrepancy",
        }
        if self.aggregation != expected[self.model_family]:
            raise ValueError("Calibration aggregation does not match model family.")
        return self

    def validate_signature(
        self,
        shape: tuple[int, int, int, int],
        mean: tuple[float, float, float],
        std: tuple[float, float, float],
    ) -> None:
        if (shape[2], shape[3]) != (
            self.preprocessing.input_height,
            self.preprocessing.input_width,
        ):
            raise ValueError("Calibration image dimensions conflict with the tensor signature.")
        if tuple(mean) != self.preprocessing.mean or tuple(std) != self.preprocessing.std:
            raise ValueError("Calibration preprocessing conflicts with the tensor signature.")
