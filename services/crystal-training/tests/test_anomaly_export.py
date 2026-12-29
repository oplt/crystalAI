"""Offline real training/export smoke test; synthetic images prove wiring, not accuracy.

Run with the existing training image's Python; no pytest dependency is required.
"""

import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path

import numpy as np
import onnx
import onnxruntime as ort
import torch
from exporters.anomaly import (
    CalibratedScoreExport,
    export_score,
    preprocess_bgr,
    train_normal_autoencoder,
)
from exporters.calibration import fit_normal_calibration


class AnomalyExportTest(unittest.TestCase):
    def test_real_training_static_export_and_source_score_parity(self):
        torch.set_num_threads(1)
        images = [
            np.full((12, 10, 3), (10 + index * 12, 40, 100), dtype=np.uint8)
            for index in range(7)
        ]
        tensors = [preprocess_bgr(image, width=8, height=8) for image in images]
        model = train_normal_autoencoder(torch.cat(tensors[:3]), steps=5)
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(os.environ.get("ANOMALY_SMOKE_OUTPUT", temporary))
            output.mkdir(parents=True, exist_ok=True)
            checkpoint = output / "source.pt"
            torch.save(model.state_dict(), checkpoint)
            with torch.inference_mode():
                scores = [float(model(tensor).item()) for tensor in tensors[3:]]
            metadata, raw_report = fit_normal_calibration(
                scores,
                labels=[False] * 4,
                split="validation",
                dataset_version_id="smoke-dataset",
                dataset_checksum=hashlib.sha256(
                    b"".join(image.tobytes() for image in images)
                ).hexdigest(),
                checkpoint_checksum=hashlib.sha256(checkpoint.read_bytes()).hexdigest(),
                width=8,
                height=8,
                dependency_versions={
                    "torch": torch.__version__,
                    "onnx": onnx.__version__,
                    "onnxruntime": ort.__version__,
                },
            )
            report = export_score(model, metadata, tensors[3:], output / "score.onnx")
            self.assertLessEqual(report["max_absolute_delta"], 1e-4)
            (output / "calibration.json").write_text(
                json.dumps(metadata, sort_keys=True)
            )
            (output / "calibration-report.json").write_text(
                json.dumps(raw_report, sort_keys=True, separators=(",", ":"))
            )
            (output / "export-report.json").write_text(
                json.dumps(report, sort_keys=True)
            )
            np.save(output / "reference-bgr.npy", images[4])
            np.save(output / "reference-tensor.npy", tensors[4].numpy())
            with torch.inference_mode():
                expected = float(
                    CalibratedScoreExport(
                        model, metadata["raw_low"], metadata["raw_high"]
                    )(tensors[4]).item()
                )
            (output / "expected-score.json").write_text(json.dumps({"score": expected}))
            signature = {
                "input_name": "image",
                "output_name": "score",
                "input_shape": [1, 3, 8, 8],
                "output_shape": [1, 1],
                "calibration": metadata,
            }
            (output / "metadata.json").write_text(
                json.dumps({"task": "anomaly", "signature": signature})
            )

    def test_degenerate_wrapper_is_rejected(self):
        model = train_normal_autoencoder(torch.full((2, 3, 8, 8), 0.1), steps=1)
        with self.assertRaises(ValueError):
            CalibratedScoreExport(model, 0.1, 0.1)


if __name__ == "__main__":
    unittest.main()
