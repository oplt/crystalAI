"""Generic sequential computer vision inference pipeline."""

import time
from pathlib import Path
from typing import Any

import structlog

from crystal_runtime.acquisition.base import ImageSource
from crystal_runtime.acquisition.image import LocalImageSource
from crystal_runtime.config import RuntimeConfig
from crystal_runtime.contracts import (
    ImageFrame,
    InferenceResult,
    LatencyMetrics,
    PipelineResult,
    PreprocessedTensor,
)
from crystal_runtime.exceptions import InferenceError
from crystal_runtime.postprocessing.detection import postprocess_detections
from crystal_runtime.preprocessing.opencv import preprocess_image

logger = structlog.get_logger(__name__)


class SequentialPipeline:
    """Execute acquisition, preprocessing, inference, and postprocessing in order."""

    def __init__(self, config: RuntimeConfig, provider: Any) -> None:
        self._config = config
        self._provider = provider

    def _infer(self, preprocessed: PreprocessedTensor) -> InferenceResult:
        predict = getattr(self._provider, "predict", None)
        if callable(predict):
            result = predict(preprocessed.tensor)
        else:
            infer = getattr(self._provider, "infer", None)
            if not callable(infer):
                raise InferenceError(
                    "Inference provider must implement predict(image) or infer(preprocessed)."
                )
            result = infer(preprocessed)

        if isinstance(result, InferenceResult):
            return result
        if isinstance(result, dict):
            return InferenceResult.model_validate(result)
        raise InferenceError(
            f"Inference provider returned {type(result).__name__}, expected InferenceResult."
        )

    def run(
        self,
        source: ImageSource | str | Path,
        *,
        include_rule_candidates: bool = False,
    ) -> PipelineResult:
        if isinstance(source, (str, Path)):
            source = LocalImageSource(source)
        total_started = time.perf_counter()

        stage_started = time.perf_counter()
        frame = source.acquire()
        acquisition_ms = (time.perf_counter() - stage_started) * 1000.0

        task_predict = getattr(self._provider, "predict_image", None)
        if callable(task_predict):
            stage_started = time.perf_counter()
            detections, rule_detections, inference_ms, task_runtime = task_predict(frame.image)
            total_ms = (time.perf_counter() - total_started) * 1000.0
            latency = LatencyMetrics(
                acquisition_ms=round(acquisition_ms, 3),
                inference_ms=round(inference_ms, 3),
                postprocessing_ms=round(
                    max(0.0, (time.perf_counter() - stage_started) * 1000 - inference_ms), 3
                ),
                total_ms=round(total_ms, 3),
            )
            return PipelineResult(
                source=frame.source,
                provider=getattr(self._provider, "name", "advanced"),
                model_id=self._config.model_metadata.model_id,
                model_version=self._config.model_metadata.model_version,
                image_width=frame.width,
                image_height=frame.height,
                inference_time_ms=round(inference_ms, 3),
                runtime=task_runtime,
                detections=detections,
                rule_detections=rule_detections if include_rule_candidates else [],
                latency=latency,
            )

        stage_started = time.perf_counter()
        preprocessed = preprocess_image(frame, self._config.model_metadata)
        preprocessing_ms = (time.perf_counter() - stage_started) * 1000.0

        stage_started = time.perf_counter()
        inference_result = self._infer(preprocessed)
        inference_ms = (time.perf_counter() - stage_started) * 1000.0

        stage_started = time.perf_counter()
        detections = postprocess_detections(
            inference_result=inference_result,
            model_meta=self._config.model_metadata,
            preprocess_meta=preprocessed.metadata,
            confidence_threshold=self._config.confidence_threshold,
            iou_threshold=self._config.iou_threshold,
            max_detections=self._config.max_detections,
        )
        # Rule evaluators apply their own min_confidence filter, so candidates
        # only need a low threshold — 0.0 would process all anchors through NMS
        # and cause significant latency.
        rule_detections = (
            postprocess_detections(
                inference_result=inference_result,
                model_meta=self._config.model_metadata,
                preprocess_meta=preprocessed.metadata,
                confidence_threshold=0.1,
                iou_threshold=self._config.iou_threshold,
                max_detections=None,
            )
            if include_rule_candidates
            else []
        )
        postprocessing_ms = (time.perf_counter() - stage_started) * 1000.0
        total_ms = (time.perf_counter() - total_started) * 1000.0

        latency = LatencyMetrics(
            acquisition_ms=round(acquisition_ms, 3),
            preprocessing_ms=round(preprocessing_ms, 3),
            inference_ms=round(inference_ms, 3),
            postprocessing_ms=round(postprocessing_ms, 3),
            total_ms=round(total_ms, 3),
        )
        provider_name = getattr(self._provider, "name", self._provider.__class__.__name__)
        logger.info(
            "pipeline_completed",
            source=frame.source,
            provider=provider_name,
            model_id=self._config.model_metadata.model_id,
            detection_count=len(detections),
            inference_ms=latency.inference_ms,
            total_ms=latency.total_ms,
        )

        return PipelineResult(
            source=frame.source,
            provider=provider_name,
            model_id=self._config.model_metadata.model_id,
            model_version=self._config.model_metadata.model_version,
            image_width=frame.width,
            image_height=frame.height,
            inference_time_ms=latency.inference_ms,
            runtime=inference_result.metadata.copy(),
            detections=detections,
            rule_detections=rule_detections,
            latency=latency,
        )

    def run_frame(
        self,
        frame: ImageFrame,
        *,
        include_rule_candidates: bool = False,
    ) -> PipelineResult:
        """Run inference for a frame acquired by an independent source loop."""

        class AcquiredFrameSource:
            def acquire(self) -> ImageFrame:
                return frame

        return self.run(AcquiredFrameSource(), include_rule_candidates=include_rule_candidates)

    def execute(
        self,
        source: ImageSource | str | Path,
        *,
        include_rule_candidates: bool = False,
    ) -> PipelineResult:
        """Alias for callers that name the operation ``execute``."""
        return self.run(source, include_rule_candidates=include_rule_candidates)


PipelineExecutor = SequentialPipeline

__all__ = ["PipelineExecutor", "SequentialPipeline"]
