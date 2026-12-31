"""Resource-bounded YOLO training entry point for the separate AI worker."""

from __future__ import annotations

import json
import math
import os
import platform
import random
import runpy
import shutil
import sys
import time
from pathlib import Path
from typing import Any

_EXPORT_METRIC_ABSOLUTE_TOLERANCE = 0.01


def extract_held_out_metrics(test_metrics: Any) -> dict[str, float]:
    """Read the detection DetMetrics returned by YOLO.val(split='test')."""
    box = getattr(test_metrics, "box", None)
    values = {
        "map50": getattr(box, "map50", None),
        "map50_95": getattr(box, "map", None),
        "precision": getattr(box, "mp", None),
        "recall": getattr(box, "mr", None),
    }
    measured = {}
    for key, value in values.items():
        if value is None or isinstance(value, (str, bytes, bool)):
            raise RuntimeError("Held-out Ultralytics metrics are incomplete or nonfinite.")
        try:
            measured[key] = float(value)
        except (TypeError, ValueError, OverflowError) as exc:
            raise RuntimeError("Held-out Ultralytics metrics are incomplete or nonfinite.") from exc
        if not math.isfinite(measured[key]) or not 0.0 <= measured[key] <= 1.0:
            raise RuntimeError("Held-out Ultralytics metrics are incomplete or nonfinite.")
    return measured


def _validate_requested_device(device: str, torch_module: Any) -> None:
    if device == "cpu":
        return
    if not device.startswith("cuda:"):
        raise RuntimeError(f"Unsupported training device requested: {device}")
    try:
        device_index = int(device.split(":", 1)[1])
    except ValueError as exc:
        raise RuntimeError(f"Invalid CUDA device identifier: {device}") from exc
    if not torch_module.cuda.is_available():
        raise RuntimeError(
            f"Requested CUDA device '{device}' is unavailable: no GPU detected on this host."
        )
    device_count = int(torch_module.cuda.device_count())
    if device_index < 0 or device_index >= device_count:
        raise RuntimeError(
            f"Requested CUDA device '{device}' is unavailable (detected {device_count} GPU(s))."
        )


def _resolve_base_model_path(base_model: str) -> Path:
    if not base_model or Path(base_model).name != base_model or ".." in base_model:
        raise RuntimeError(f"Unapproved base model name: {base_model!r}")
    weights_dir = (os.environ.get("CRYSTAL_TRAINING_WEIGHTS_DIR") or "").strip()
    if weights_dir:
        candidate = (Path(weights_dir).resolve() / base_model).resolve()
        if Path(weights_dir).resolve() not in candidate.parents:
            raise RuntimeError("Base model path escapes CRYSTAL_TRAINING_WEIGHTS_DIR.")
    else:
        candidate = Path(base_model).resolve()
    if not candidate.is_file() or candidate.stat().st_size <= 0:
        raise RuntimeError(
            f"Preinstalled base weight '{base_model}' is unavailable; "
            "implicit internet downloads are disabled."
        )
    return candidate


def _verify_path_within(path: Path, directory: Path, *, label: str) -> Path:
    root = directory.resolve()
    resolved = path.resolve()
    if root not in resolved.parents:
        raise RuntimeError(f"{label} escapes the job output directory.")
    if not resolved.is_file() or resolved.stat().st_size <= 0:
        raise RuntimeError(f"{label} is missing or empty.")
    return resolved


def _train_and_export(
    data_yaml: Path, output_dir: Path, config: dict, yolo: Any
) -> tuple[Path, Any, Any, Any | None]:
    seed = int(config["seed"])
    random.seed(seed)
    os.environ["YOLO_OFFLINE"] = "true"
    os.environ["ULTRALYTICS_OFFLINE"] = "true"
    os.environ["ULTRALYTICS_AUTOUPDATE"] = "false"
    epochs = int(config["epochs"])
    batch_size = int(config["batch_size"])
    image_size = int(config["image_size"])
    device = str(config.get("device", "cpu"))
    # Use the verified fine-tune checkpoint when provided, otherwise the base model.
    checkpoint_tools = runpy.run_path(str(Path(__file__).with_name("checkpoint_io.py")))
    source_checkpoint = checkpoint_tools["source_checkpoint"](config, Path(__file__).parent)
    if source_checkpoint is not None:
        base_model_path = source_checkpoint
    else:
        base_model_path = _resolve_base_model_path(str(config.get("base_model", "yolo11n.pt")))
    project = output_dir / "runs"
    project.mkdir(parents=True, exist_ok=True)
    model = yolo(str(base_model_path))

    # Capture optimizer/epoch state before Ultralytics strips last.pt in final_eval.
    def _sync_last_checkpoint(trainer: Any) -> None:
        last_pt = _verify_path_within(Path(trainer.last), output_dir, label="Last checkpoint")
        temporary = output_dir / "last.pt.tmp"
        shutil.copyfile(last_pt, temporary)
        temporary.replace(output_dir / "last.pt")

    model.add_callback("on_model_save", _sync_last_checkpoint)
    model.train(
        data=str(data_yaml),
        epochs=epochs,
        batch=batch_size,
        imgsz=image_size,
        lr0=float(config["learning_rate"]),
        freeze=config.get("freeze_layers") or 0,
        seed=seed,
        project=str(project),
        name="train",
        exist_ok=True,
        plots=False,
        workers=1,
        device=device,
    )
    best = next((project / "train").glob("weights/best.pt"), None)
    if best is None:
        raise RuntimeError("Training did not produce a best checkpoint.")
    best = _verify_path_within(best, output_dir, label="Best checkpoint")

    shutil.copyfile(best, output_dir / "source.pt")
    best_model = yolo(str(best))
    pytorch_metrics = best_model.val(
        data=str(data_yaml),
        split="test",
        imgsz=image_size,
        batch=batch_size,
        plots=False,
        workers=1,
        device=device,
    )
    source_metrics = None
    if source_checkpoint is not None:
        source_model = yolo(str(source_checkpoint), task="detect")
        source_metrics = source_model.val(
            data=str(data_yaml),
            split="test",
            imgsz=image_size,
            batch=batch_size,
            plots=False,
            workers=1,
            device=device,
        )
    exported_path = Path(best_model.export(format="onnx", imgsz=image_size, simplify=True))
    exported_path = _verify_path_within(exported_path, output_dir, label="ONNX export")
    onnx_model = yolo(str(exported_path), task="detect")
    onnx_metrics = onnx_model.val(
        data=str(data_yaml),
        split="test",
        imgsz=image_size,
        batch=batch_size,
        plots=False,
        workers=1,
        device="cpu",
    )
    if not _held_out_metrics(pytorch_metrics, onnx_metrics, source_metrics)["export_parity"][
        "within_tolerance"
    ]:
        raise ValueError("Exported ONNX held-out metrics exceed the checkpoint parity tolerance.")
    return exported_path, pytorch_metrics, onnx_metrics, source_metrics


def _held_out_metrics(
    pytorch_metrics: Any, onnx_metrics: Any, source_metrics: Any | None = None
) -> dict[str, Any]:
    pytorch_measured = extract_held_out_metrics(pytorch_metrics)
    onnx_measured = extract_held_out_metrics(onnx_metrics)
    parent_comparison = None
    if source_metrics is not None:
        parent_measured = extract_held_out_metrics(source_metrics)
        parent_comparison = {
            "source_checkpoint_test": parent_measured,
            "absolute_deltas": {
                key: abs(onnx_measured[key] - parent_measured[key]) for key in onnx_measured
            },
        }
    # Gate promotion on the exported ONNX artifact, while retaining checkpoint metrics.
    result = {
        "test": onnx_measured,
        "onnx_test": onnx_measured,
        "pytorch_test": pytorch_measured,
        "export_parity": {
            "metric_absolute_tolerance": _EXPORT_METRIC_ABSOLUTE_TOLERANCE,
            "absolute_deltas": {
                key: abs(onnx_measured[key] - pytorch_measured[key]) for key in onnx_measured
            },
            "within_tolerance": all(
                abs(onnx_measured[key] - pytorch_measured[key]) <= _EXPORT_METRIC_ABSOLUTE_TOLERANCE
                for key in onnx_measured
            ),
        },
        "measured_at": time.time(),
    }
    if parent_comparison is not None:
        result["parent_comparison"] = parent_comparison
    return result


def _dependency_versions(torch_module: Any, ultralytics_module: Any) -> dict[str, str]:
    versions = {
        "python": platform.python_version(),
        "ultralytics": str(getattr(ultralytics_module, "__version__", "unknown")),
        "torch": str(getattr(torch_module, "__version__", "unknown")),
    }
    for name in ("onnx", "onnxruntime"):
        mod = __import__(name)
        versions[name] = str(getattr(mod, "__version__", "unknown"))
    return versions


def main() -> int:
    data_yaml = Path(sys.argv[1])
    output_dir = Path(sys.argv[2])
    result_path = Path(sys.argv[3])
    config = json.loads(sys.argv[4])
    try:
        import torch  # type: ignore[import-not-found]  # noqa: PLC0415
        import ultralytics  # type: ignore[import-not-found]  # noqa: PLC0415
        from ultralytics import YOLO  # type: ignore[import-not-found]  # noqa: PLC0415
    except Exception as exc:
        result_path.write_text(json.dumps({"error": "Training framework unavailable."}))
        sys.stderr.write(f"Training framework unavailable: {type(exc).__name__}\n")
        return 2
    try:
        device = str(config.get("device", "cpu"))
        _validate_requested_device(device, torch)
    except Exception as exc:
        message = str(exc)
        result_path.write_text(json.dumps({"error": message}))
        sys.stderr.write(f"{message}\n")
        return 3
    try:
        seed = int(config["seed"])
        torch.manual_seed(seed)
        if hasattr(torch, "set_num_threads"):
            torch.set_num_threads(max(1, int(os.environ.get("TORCH_NUM_THREADS", "1"))))
        exported_path, pytorch_metrics, onnx_metrics, source_metrics = _train_and_export(
            data_yaml, output_dir, config, YOLO
        )
        payload = {
            "onnx_path": str(exported_path),
            "metrics": _held_out_metrics(pytorch_metrics, onnx_metrics, source_metrics),
            "dependencies": _dependency_versions(torch, ultralytics),
            "seed": seed,
        }
        result_path.write_text(json.dumps(payload, sort_keys=True))
        return 0
    except Exception as exc:
        result_path.write_text(json.dumps({"error": "Training subprocess failed."}))
        sys.stderr.write(f"Training subprocess failed: {type(exc).__name__}: {exc}\n")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
