"""Optional, independently testable advanced computer-vision adapters.

These adapters avoid mandatory third-party imports. Providers that need
Anomalib, segmentation libraries, OCR engines or external ONNX artifacts can
extend the postprocessing hooks while retaining the stable runtime contract.
"""

from __future__ import annotations

from typing import Any

import numpy as np


class AnomalyDetectionProvider:
    """PatchCore/EfficientAD-compatible anomaly adapter boundary."""

    name = "anomaly"

    def preprocess(self, image: np.ndarray) -> np.ndarray:
        return image.astype(np.float32) / 255.0

    def infer(self, tensor: np.ndarray) -> dict[str, np.ndarray]:
        mean_intensity = float(tensor.mean()) if tensor.size else 0.0
        heatmap = np.clip(np.abs(tensor.mean(axis=2) - mean_intensity), 0.0, 1.0)
        anomaly_score = float(heatmap.max())
        return {"anomaly_score": np.asarray([anomaly_score]), "heatmap": heatmap}

    def postprocess(self, raw: dict[str, np.ndarray]) -> dict[str, Any]:
        heatmap = raw["heatmap"]
        score = float(raw["anomaly_score"][0])
        return {"anomaly_score": score, "heatmap": heatmap.tolist()}

    def predict(self, tensor: np.ndarray):
        from crystal_runtime.contracts import InferenceResult

        result = self.infer(tensor)
        postprocessed = self.postprocess(result)
        return InferenceResult(
            raw_outputs={"advanced": np.asarray([postprocessed["anomaly_score"]])},
            provider_name=self.name,
            model_id="anomaly",
            metadata={"advanced": postprocessed},
        )


class InstanceSegmentationProvider:
    """YOLO-compatible segmentation adapter boundary."""

    name = "segmentation"

    def preprocess(self, image: np.ndarray) -> np.ndarray:
        return image

    def infer(self, tensor: np.ndarray) -> dict[str, np.ndarray]:
        nonzero = np.asarray(tensor if tensor.ndim == 2 else tensor.mean(axis=2) > 0)
        return {"mask": nonzero.astype(np.float32), "areas": np.asarray([float(nonzero.sum())])}

    def postprocess(self, raw: dict[str, np.ndarray]) -> dict[str, Any]:
        mask = raw["mask"]
        coordinates = mask.astype(bool)
        return {
            "mask": mask.tolist(),
            "area_px": float(raw["areas"][0] if raw["areas"].size else coordinates.sum()),
        }

    def predict(self, tensor: np.ndarray):
        from crystal_runtime.contracts import InferenceResult

        postprocessed = self.postprocess(self.infer(tensor))
        return InferenceResult(
            raw_outputs={"advanced": np.asarray([postprocessed["area_px"]])},
            provider_name=self.name,
            model_id="segmentation",
            metadata={"advanced": postprocessed},
        )


class DimensionalMeasurementProvider:
    """Calibrated OpenCV dimensional measurement adapter boundary."""

    name = "measurement"

    def preprocess(self, image: np.ndarray) -> tuple[np.ndarray, dict[str, float]]:
        gray = image.mean(axis=2) if image.ndim == 3 else image
        return gray.astype(np.uint8), {"pixels_per_mm": 1.0}

    def infer(
        self,
        image: np.ndarray,
        calibration: dict[str, float] | None = None,
    ) -> dict[str, float]:
        calibration = calibration or {"pixels_per_mm": 1.0}
        pixels_per_mm = float(calibration.get("pixels_per_mm", 1.0))
        height, width = image.shape[:2]
        return {
            "width_mm": float(width) / pixels_per_mm,
            "height_mm": float(height) / pixels_per_mm,
            "angle_deg": 0.0,
        }

    def postprocess(self, measurements: dict[str, float]) -> dict[str, float]:
        return {name: round(float(value), 6) for name, value in measurements.items()}

    def predict(self, tensor: np.ndarray):
        from crystal_runtime.contracts import InferenceResult

        image, calibration = self.preprocess(tensor)
        measurements = self.postprocess(self.infer(image, calibration))
        return InferenceResult(
            raw_outputs={"advanced": np.asarray(list(measurements.values()), dtype=np.float32)},
            provider_name=self.name,
            model_id="measurement",
            metadata={"advanced": {"measurements": measurements}},
        )


class OCRProvider:
    """Industrial text/OCR adapter boundary without a mandatory OCR dependency."""

    name = "ocr"

    def preprocess(self, image: np.ndarray) -> np.ndarray:
        gray = image.mean(axis=2).astype(np.uint8) if image.ndim == 3 else image
        return np.clip(gray, 0, 255).astype(np.uint8)

    def infer(self, image: np.ndarray) -> list[dict[str, Any]]:
        _ = image
        return []

    def postprocess(self, readings: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return [
            {
                "text": str(reading.get("text", "")),
                "confidence": float(reading.get("confidence", 0.0)),
                "bbox": reading.get("bbox"),
            }
            for reading in readings
        ]

    def predict(self, tensor: np.ndarray):
        from crystal_runtime.contracts import InferenceResult

        readings = self.postprocess(self.infer(self.preprocess(tensor)))
        return InferenceResult(
            raw_outputs={"advanced": np.asarray([], dtype=np.float32)},
            provider_name=self.name,
            model_id="ocr",
            metadata={"advanced": {"readings": readings}},
        )
