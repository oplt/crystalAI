"""Train the supported anomaly model from a verified native dataset export."""

import argparse
import hashlib
import json
from pathlib import Path

import cv2
import numpy as np
import onnx
import onnxruntime as ort
import torch
from exporters.anomaly import export_score, preprocess_bgr, train_normal_autoencoder
from exporters.calibration import fit_normal_calibration


def load_normal_images(root: Path, manifest: dict, index: dict, split: str, size: int):
    tensors = []
    for item in manifest["items"]:
        if item["split"] != split:
            continue
        if (
            item.get("held_out_benchmark")
            or item.get("split_provenance") == "source_test_holdout"
            or item.get("metadata", {}).get("source_split") == "test"
        ):
            raise ValueError(
                "Held-out test items cannot be used for training or calibration."
            )
        if (len(tensors) + 1) * size * size > 4 * 1024 * 1024:
            raise ValueError("Anomaly batch exceeds the supported pixel budget.")
        annotations = item.get("annotations", [])
        if (
            item.get("metadata", {}).get("unlabeled")
            or len(annotations) != 1
            or annotations[0].get("is_anomaly") is not False
        ):
            raise ValueError(
                f"{split} must contain explicitly labeled normal images only."
            )
        path = root / index[item["storage_key"]]
        if path.is_symlink() or not path.resolve().is_relative_to(root):
            raise ValueError("Invalid image path in native archive index.")
        with path.open("rb") as stream:
            content = stream.read(16 * 1024 * 1024 + 1)
        if len(content) > 16 * 1024 * 1024:
            raise ValueError("Dataset image exceeds the byte limit.")
        if hashlib.sha256(content).hexdigest() != item["checksum"]:
            raise ValueError("Dataset image checksum mismatch.")
        image = cv2.imdecode(np.frombuffer(content, dtype=np.uint8), cv2.IMREAD_COLOR)
        if image is None:
            raise ValueError("Dataset image could not be decoded.")
        tensors.append(preprocess_bgr(image, width=size, height=size))
    if not tensors:
        raise ValueError(f"Dataset has no eligible {split} samples.")
    return tensors


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--dataset-version-id", required=True)
    parser.add_argument("--dataset-checksum", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--size", type=int, default=64)
    parser.add_argument("--steps", type=int, default=20)
    parser.add_argument("--target-fpr", type=float, default=0.05)
    args = parser.parse_args()
    root = args.dataset.resolve()
    manifest_bytes = (root / "manifest.json").read_bytes()
    if hashlib.sha256(manifest_bytes).hexdigest() != args.dataset_checksum:
        raise ValueError("Dataset snapshot checksum mismatch.")
    manifest = json.loads(manifest_bytes)
    if manifest.get("task_type") != "anomaly" or not 1 <= args.size <= 1024:
        raise ValueError(
            "Expected an anomaly snapshot and an image size between 1 and 1024."
        )
    index = json.loads((root / "archive-index.json").read_text())
    groups: dict[str, str] = {}
    checksums: dict[str, str] = {}
    for item in manifest["items"]:
        split = item["split"]
        group = item.get("sequence_key")
        if not group or split not in {"train", "validation", "test"}:
            raise ValueError(
                "Every sample requires an explicit group and source split."
            )
        if (
            groups.setdefault(group, split) != split
            or checksums.setdefault(item["checksum"], split) != split
        ):
            raise ValueError("Dataset groups or content leak across splits.")
    training = load_normal_images(root, manifest, index, "train", args.size)
    validation = load_normal_images(root, manifest, index, "validation", args.size)
    torch.set_num_threads(1)
    model = train_normal_autoencoder(torch.cat(training), steps=args.steps)
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    checkpoint = output / "source.pt"
    torch.save(model.state_dict(), checkpoint)
    with torch.inference_mode():
        raw = [float(model(image).item()) for image in validation]
    calibration, report = fit_normal_calibration(
        raw,
        labels=[False] * len(raw),
        split="validation",
        dataset_version_id=args.dataset_version_id,
        dataset_checksum=args.dataset_checksum,
        checkpoint_checksum=hashlib.sha256(checkpoint.read_bytes()).hexdigest(),
        width=args.size,
        height=args.size,
        dependency_versions={
            "torch": torch.__version__,
            "onnx": onnx.__version__,
            "onnxruntime": ort.__version__,
        },
        target_fpr=args.target_fpr,
    )
    parity = export_score(model, calibration, validation, output / "score.onnx")
    signature = {
        "input_name": "image",
        "output_name": "score",
        "input_shape": [1, 3, args.size, args.size],
        "output_shape": [1, 1],
        "calibration": calibration,
    }
    for name, value in (
        ("calibration-report.json", report),
        ("export-report.json", parity),
        ("metadata.json", {"task": "anomaly", "signature": signature}),
    ):
        (output / name).write_text(
            json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
        )


if __name__ == "__main__":
    main()
