"""Execution of validated advanced runtime stages."""

import time
from pathlib import Path
from typing import Any

from crystal_runtime.calibration import CalibrationSnapshot
from crystal_runtime.config import RuntimeConfig
from crystal_runtime.contracts import (
    BoundingBox,
    Detection,
    ImageFrame,
    LatencyMetrics,
    PipelineResult,
)
from crystal_runtime.exceptions import InferenceError
from crystal_runtime.providers.anomaly_segmentation import (
    AnomalyDetectionProvider,
    AnomalySignature,
    ArtifactReference,
    InstanceSegmentationProvider,
    SegmentationSignature,
)
from crystal_runtime.providers.measurement import (
    DimensionalMeasurementProvider,
    MeasurementRequest,
)
from crystal_runtime.providers.ocr import OCRProvider, OCRSettings
from crystal_runtime.stage_manifest import (
    CalibrationReference,
    StageExecutionManifest,
    StageExecutionResult,
    StageManifest,
    StageRunResult,
    manifest_from_recipe,
)


class StagePipelineResult(PipelineResult):
    """Pipeline result with structured stage output and lineage attached."""

    stage_results: list[dict[str, Any]] = []
    lineage: dict[str, Any] = {}


class StageExecutor:
    """Execute each manifest stage with its real provider and resolved inputs."""

    def __init__(
        self,
        resolver: Any = None,
        *,
        allow_test_artifacts: bool = False,
        config: RuntimeConfig | None = None,
    ) -> None:
        self._resolver = resolver
        self._allow_test_artifacts = allow_test_artifacts
        self._config = config or RuntimeConfig()

    def configure_runtime(self, config: RuntimeConfig) -> None:
        """Use the parent pipeline's execution policy for every advanced stage."""
        self._config = config

    def _calibration(self, stage: StageManifest) -> CalibrationSnapshot:
        value = stage.calibration
        if isinstance(value, CalibrationSnapshot):
            value.validate()
            return value
        if isinstance(value, CalibrationReference):
            if self._resolver is None:
                raise InferenceError("Continuous calibration requires an artifact resolver.")
            return self._resolver.calibration(value)
        raise InferenceError("Measurement stage requires a calibration snapshot or reference.")

    def _artifact_path(self, stage: StageManifest) -> Path:
        if self._resolver is None:
            raise InferenceError("Model stages require an artifact resolver.")
        return self._resolver.resolve(stage.artifacts[0])

    def _execute_onnx_stage(
        self, image, stage: StageManifest, manifest: StageExecutionManifest
    ) -> StageRunResult:
        artifact = stage.artifacts[0]
        path = self._artifact_path(stage)
        reference = ArtifactReference(
            model_version_id=artifact.model_version_id,
            model_version=artifact.model_version,
            checksum=artifact.checksum,
            status=artifact.status,
            test_only=artifact.test_only,
        )
        provider = None
        try:
            if stage.provider == "anomaly":
                signature = AnomalySignature.model_validate(stage.signature)
                provider = AnomalyDetectionProvider(
                    model_path=path,
                    artifact=reference,
                    signature=signature,
                    allow_test_artifacts=self._allow_test_artifacts,
                    config=self._config,
                )
                output = provider.predict(image)
                detections = [output.to_detection(image)]
            else:
                signature = SegmentationSignature.model_validate(stage.signature)
                provider = InstanceSegmentationProvider(
                    model_path=path,
                    artifact=reference,
                    signature=signature,
                    allow_test_artifacts=self._allow_test_artifacts,
                    config=self._config,
                )
                output = provider.predict(image)
                detections = output.to_detections(image)
        finally:
            if provider is not None:
                provider.close()
        return StageRunResult(
            provider=stage.provider,
            detections=detections,
            model_version_id=artifact.model_version_id,
            model_version=artifact.model_version,
            model_checksum=artifact.checksum,
            inference_time_ms=output.inference_time_ms,
            runtime=output.runtime,
        )

    def _execute_measurement_stage(
        self, image, stage: StageManifest, manifest: StageExecutionManifest
    ) -> StageRunResult:
        calibration = self._calibration(stage)
        request = MeasurementRequest.model_validate(
            {
                **stage.request,
                "calibration_version_id": calibration.calibration_version_id,
                "calibration_checksum": calibration.checksum,
                "station_id": calibration.station_id,
                "camera_id": calibration.camera_id,
                "lens_id": calibration.lens_id,
            }
        )
        output = DimensionalMeasurementProvider().measure(
            image, request=request, calibration=calibration
        )
        bbox = BoundingBox.model_validate(output.roi)
        detection = Detection(
            class_id=0,
            class_name="measurement",
            confidence=1.0,
            bbox=bbox,
            measurements={
                output.method: output.value,
                f"{output.method}_uncertainty": output.uncertainty,
                f"{output.method}_coverage_probability": output.coverage_probability,
            },
        )
        return StageRunResult(
            provider=stage.provider,
            detections=[detection],
            measurements=[output],
            model_version_id=manifest.model_version_id,
            model_version=manifest.model_version,
            model_checksum=manifest.model_checksum,
            calibration_version_id=calibration.calibration_version_id,
            calibration_checksum=calibration.checksum,
        )

    def _execute_ocr_stage(
        self, image, stage: StageManifest, manifest: StageExecutionManifest
    ) -> StageRunResult:
        settings = OCRSettings.model_validate(stage.options)
        output = OCRProvider(settings).predict(image)
        return StageRunResult(
            provider=stage.provider,
            detections=[output.to_detection(image)],
            ocr=[output],
            model_version_id=manifest.model_version_id,
            model_version=manifest.model_version,
            model_checksum=manifest.model_checksum,
        )

    def run(self, image, manifest: StageExecutionManifest) -> StageExecutionResult:
        stages: list[StageRunResult] = []
        detections: list[Detection] = []
        for stage in manifest.stages:
            stage_started = time.perf_counter()
            if stage.provider in {"anomaly", "segmentation"}:
                result = self._execute_onnx_stage(image, stage, manifest)
            elif stage.provider == "measurement":
                result = self._execute_measurement_stage(image, stage, manifest)
            else:
                result = self._execute_ocr_stage(image, stage, manifest)
            result.stage_time_ms = round((time.perf_counter() - stage_started) * 1000.0, 3)
            stages.append(result)
            detections.extend(result.detections)
        return StageExecutionResult(stages=stages, detections=detections)

    def run_frame(
        self,
        frame: ImageFrame,
        recipe_or_manifest: Any,
        *,
        include_rule_candidates: bool = False,
    ) -> StagePipelineResult:
        if isinstance(recipe_or_manifest, StageExecutionManifest):
            manifest = recipe_or_manifest
        elif isinstance(recipe_or_manifest, dict):
            manifest = StageExecutionManifest.model_validate(recipe_or_manifest)
        else:
            manifest = manifest_from_recipe(recipe_or_manifest)
        started = time.perf_counter()
        execution = self.run(frame.image, manifest)
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        stage_results = [stage.model_dump(mode="json") for stage in execution.stages]
        return StagePipelineResult(
            source=frame.source,
            provider="stage",
            model_id=manifest.model_id,
            model_version=manifest.model_version,
            image_width=frame.width,
            image_height=frame.height,
            inference_time_ms=elapsed_ms,
            detections=execution.detections,
            rule_detections=execution.detections if include_rule_candidates else [],
            latency=LatencyMetrics(inference_ms=elapsed_ms, total_ms=elapsed_ms),
            stage_results=stage_results,
            lineage={"stages": stage_results},
            runtime={
                "execution_profile": self._config.execution_profile,
                "stage_runtime": [stage.runtime for stage in execution.stages if stage.runtime],
            },
        )

    def close(self) -> None:
        close = getattr(self._resolver, "close", None)
        if callable(close):
            close()


__all__ = ["StageExecutor", "StagePipelineResult"]
