"""Portable adapter for the established Crystal anomaly trainer; no backend imports."""

from __future__ import annotations

import argparse
import hashlib
import json
import runpy
import sys
from pathlib import Path


def verify_package(root: Path) -> None:
    checksums = json.loads((root / "checksums.json").read_text())
    required = {"manifest.json", "training-config.json", "archive-index.json", "train_anomaly.py"}
    if not isinstance(checksums, dict) or not required.issubset(checksums):
        raise ValueError("Incomplete anomaly package checksums.")
    for name, digest in checksums.items():
        path = root / name
        if path.is_symlink() or not path.resolve().is_relative_to(root.resolve()):
            raise ValueError("Package path escapes its root.")
        if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise ValueError("Package checksum mismatch.")
    options = json.loads((root / "training-config.json").read_text())
    if (
        hashlib.sha256((root / "manifest.json").read_bytes()).hexdigest()
        != options["dataset_checksum"]
    ):
        raise ValueError("Dataset snapshot checksum mismatch.")


def evaluate_test(root: Path, output: Path, size: int) -> dict[str, float]:
    import cv2  # noqa: PLC0415
    import numpy as np  # noqa: PLC0415
    import onnxruntime as ort  # noqa: PLC0415
    from exporters.anomaly import preprocess_bgr  # type: ignore[import-not-found]  # noqa: PLC0415

    manifest = json.loads((root / "manifest.json").read_text())
    index = json.loads((root / "archive-index.json").read_text())
    metadata = json.loads((output / "metadata.json").read_text())
    threshold = metadata["signature"]["calibration"]["threshold_normalized"]
    session = ort.InferenceSession(str(output / "score.onnx"), providers=["CPUExecutionProvider"])
    tp = fp = tn = fn = 0
    for item in manifest["items"]:
        if item["split"] != "test":
            continue
        annotations = item.get("annotations", [])
        if len(annotations) != 1 or type(annotations[0].get("is_anomaly")) is not bool:
            raise ValueError("Test images require explicit anomaly labels.")
        path = root / index[item["storage_key"]]
        if not path.resolve().is_relative_to(root.resolve()) or path.is_symlink():
            raise ValueError("Test image escapes dataset root.")
        content = path.read_bytes()
        if hashlib.sha256(content).hexdigest() != item["checksum"]:
            raise ValueError("Test image checksum mismatch.")
        image = cv2.imdecode(np.frombuffer(content, dtype=np.uint8), cv2.IMREAD_COLOR)
        if image is None:
            raise ValueError("Test image could not be decoded.")
        tensor = preprocess_bgr(image, width=size, height=size)
        raw_score = session.run(["score"], {"image": tensor.numpy()})[0]
        score = float(np.asarray(raw_score).item())
        if not np.isfinite(score) or not 0 <= score <= 1:
            raise ValueError("Exported model returned an invalid anomaly score.")
        predicted, actual = score >= threshold, annotations[0]["is_anomaly"]
        tp += int(predicted and actual)
        fp += int(predicted and not actual)
        tn += int(not predicted and not actual)
        fn += int(not predicted and actual)
    if not tp + fp + tn + fn:
        raise ValueError("Held-out test images are required.")
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    return {
        "precision": precision,
        "recall": recall,
        "f1": 2 * precision * recall / (precision + recall) if precision + recall else 0.0,
        "accuracy": (tp + tn) / (tp + fp + tn + fn),
    }


def train(root: Path, output: Path, options: dict) -> None:
    import onnx  # noqa: PLC0415
    import onnxruntime as ort  # noqa: PLC0415
    import torch  # noqa: PLC0415
    from exporters.anomaly import ConvAutoencoder, export_score, train_normal_autoencoder  # type: ignore[import-not-found]  # noqa: PLC0415
    from exporters.calibration import fit_normal_calibration  # type: ignore[import-not-found]  # noqa: PLC0415

    loader = runpy.run_path(str(root / "scripts/train_external_anomaly.py"))["load_normal_images"]
    manifest = json.loads((root / "manifest.json").read_text())
    index = json.loads((root / "archive-index.json").read_text())
    config = options["config"]
    size = config["image_size"]
    tools = runpy.run_path(str(Path(__file__).with_name("checkpoint_io.py")))
    tools["validate_partitions"](manifest)
    source = tools["source_checkpoint"](config, root)
    initial_state = None
    if source is not None:
        if config["base_model"] != "crystal_conv_autoencoder":
            raise ValueError(
                "EfficientAD state reuse is unverified; PatchCore requires rebuilding memory."
            )
        initial_state = tools["load_state"](ConvAutoencoder(), source)

    validation = loader(root, manifest, index, "validation", size)
    torch.set_num_threads(1)
    output.mkdir(parents=True, exist_ok=True)
    if config["base_model"] in {"efficientad", "patchcore"}:
        from exporters.anomalib_adapter import train_and_export  # type: ignore[import-not-found]  # noqa: PLC0415

        calibration, report, parity = train_and_export(
            root, output, manifest, index, options, validation
        )
        _write_reports(output, size, calibration, report, parity)
        return
    training = loader(root, manifest, index, "train", size)
    model = train_normal_autoencoder(
        torch.cat(training).to(config.get("device", "cpu")),
        steps=config["epochs"],
        seed=config["seed"],
        initial_state=initial_state,
        validation_images=torch.cat(validation),
    )
    model.cpu()
    checkpoint = output / "source.pt"
    torch.save(model.state_dict(), checkpoint)
    with torch.inference_mode():
        raw = [float(model(image).item()) for image in validation]
    calibration, report = fit_normal_calibration(
        raw,
        labels=[False] * len(raw),
        split="validation",
        dataset_version_id=options["dataset_version_id"],
        dataset_checksum=options["dataset_checksum"],
        checkpoint_checksum=hashlib.sha256(checkpoint.read_bytes()).hexdigest(),
        width=size,
        height=size,
        dependency_versions={
            "torch": torch.__version__,
            "onnx": onnx.__version__,
            "onnxruntime": ort.__version__,
        },
    )
    parity = export_score(model, calibration, validation, output / "score.onnx")
    _write_reports(output, size, calibration, report, parity)


def _write_reports(output: Path, size: int, calibration: dict, report: dict, parity: dict) -> None:
    metadata = {
        "task": "anomaly",
        "input_width": size,
        "input_height": size,
        "signature": {
            "input_name": "image",
            "output_name": "score",
            "input_shape": [1, 3, size, size],
            "output_shape": [1, 1],
            "calibration": calibration,
        },
    }
    for name, value in (
        ("metadata.json", metadata),
        ("calibration-report.json", report),
        ("export-report.json", parity),
    ):
        (output / name).write_text(json.dumps(value, sort_keys=True, allow_nan=False))


def run(root: Path, output: Path) -> dict:
    verify_package(root)
    options = json.loads((root / "training-config.json").read_text())
    config = options["config"]
    # Only the verified, application-supplied trainer modules are added to the isolated process.
    sys.path.insert(0, str(root))
    train(root, output, options)
    evaluation = evaluate_test(root, output, config["image_size"])
    (output / "evaluation.json").write_text(json.dumps(evaluation, allow_nan=False))
    metadata = json.loads((output / "metadata.json").read_text())
    return {
        "onnx_path": str(output / "score.onnx"),
        "metrics": {"test": evaluation},
        "metadata": metadata,
        "dependencies": metadata["signature"]["calibration"]["dependency_versions"],
        "seed": config["seed"],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, default=Path(__file__).parent)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--result", type=Path)
    parser.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()
    root = args.package.resolve()
    verify_package(root)
    if args.verify_only:
        return
    if args.output is None:
        parser.error("--output is required")
    result = run(root, args.output.resolve())
    if args.result:
        args.result.write_text(json.dumps(result, allow_nan=False))


if __name__ == "__main__":
    main()
