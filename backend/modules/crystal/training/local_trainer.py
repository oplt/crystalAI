"""Resource-bounded YOLO training entry point for the separate AI worker."""

from __future__ import annotations

import json
import os
import platform
import random
import sys
import time
from pathlib import Path


def main() -> int:
    data_yaml = Path(sys.argv[1])
    output_dir = Path(sys.argv[2])
    result_path = Path(sys.argv[3])
    config = json.loads(sys.argv[4])

    try:
        import torch  # noqa: PLC0415
        import ultralytics  # noqa: PLC0415
        from ultralytics import YOLO  # noqa: PLC0415
    except Exception as exc:
        result_path.write_text(json.dumps({"error": "Training framework unavailable."}))
        sys.stderr.write(type(exc).__name__)
        return 2

    try:
        seed = int(config["seed"])
        random.seed(seed)
        os.environ["PYTHONHASHSEED"] = str(seed)
        torch.manual_seed(seed)

        model = YOLO(config.get("base_model", "yolo11n.pt"))
        epochs = int(config["epochs"])
        batch_size = int(config["batch_size"])
        image_size = int(config["image_size"])
        learning_rate = float(config["learning_rate"])

        project = output_dir / "runs"
        project.mkdir(parents=True, exist_ok=True)
        model.train(
            data=str(data_yaml),
            epochs=epochs,
            batch=batch_size,
            imgsz=image_size,
            lr0=learning_rate,
            seed=seed,
            project=str(project),
            name="train",
            exist_ok=True,
            plots=False,
            workers=1,
            device=config.get("device", "cpu"),
        )

        best = next((project / "train").glob("weights/best.pt"), None)
        if best is None:
            raise RuntimeError("Training did not produce a best checkpoint.")

        best_model = YOLO(str(best))
        exported = best_model.export(format="onnx", imgsz=image_size, simplify=True)
        exported_path = Path(exported)
        if not exported_path.exists():
            raise RuntimeError("ONNX export did not produce an artifact.")

        test_metrics = best_model.val(
            data=str(data_yaml),
            split="test",
            imgsz=image_size,
            batch=batch_size,
            plots=False,
            workers=1,
            device=config.get("device", "cpu"),
        )

        def scalar(name: str):
            value = getattr(test_metrics, name, None)
            return float(value) if value is not None else None

        metrics = {
            "test": {
                "map50": scalar("map50"),
                "map50_95": scalar("map"),
                "precision": scalar("mp"),
                "recall": scalar("mr"),
            },
            "measured_at": time.time(),
        }
        dependencies = {
            "python": platform.python_version(),
            "ultralytics": getattr(ultralytics, "__version__", "unknown"),
            "torch": getattr(torch, "__version__", "unknown"),
        }
        result_path.write_text(
            json.dumps(
                {
                    "onnx_path": str(exported_path),
                    "metrics": metrics,
                    "dependencies": dependencies,
                    "seed": seed,
                },
                sort_keys=True,
            )
        )
        return 0
    except Exception:
        result_path.write_text(json.dumps({"error": "Training subprocess failed."}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())