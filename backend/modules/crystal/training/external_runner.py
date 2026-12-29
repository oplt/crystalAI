# ruff: noqa: PLC0415, T201
"""Portable runner copied into external packages; no application imports."""

from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path


def verify_package(root: Path) -> None:
    checksums = json.loads((root / "checksums.json").read_text())
    required = {"manifest.json", "data.yaml", "training_core.py", "train_external_detection.py"}
    if not isinstance(checksums, dict) or not required.issubset(checksums):
        raise ValueError("Package checksum manifest is incomplete")
    for name, checksum in checksums.items():
        path = root / name
        if (
            path.is_symlink()
            or not path.resolve().is_relative_to(root.resolve())
            or any(parent.is_symlink() for parent in path.parents if parent != root)
        ):
            raise ValueError("Package paths must be confined regular files")
        if hashlib.sha256(path.read_bytes()).hexdigest() != checksum:
            raise ValueError(f"Package checksum mismatch: {name}")


def write_resolved_data_yaml(package_dir: Path, output_dir: Path) -> Path:
    import yaml

    spec = yaml.safe_load((package_dir / "data.yaml").read_text())
    spec["path"] = str((package_dir / "dataset").resolve())
    output_dir.mkdir(parents=True, exist_ok=True)
    target = output_dir / "data.resolved.yaml"
    target.write_text(yaml.safe_dump(spec, sort_keys=False))
    return target


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, default=Path(__file__).parent)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--weights", type=Path)
    parser.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()
    root = args.package.resolve()
    verify_package(root)
    if args.verify_only:
        return
    if args.output is None or args.weights is None:
        parser.error("--output and --weights are required for training")
    config = json.loads((root / "manifest.json").read_text())["config"]
    weights = args.weights.resolve()
    if weights.name != config["base_model"] or not weights.is_file():
        raise ValueError("Supply the approved base weight named by manifest.json")
    os.environ["CRYSTAL_TRAINING_WEIGHTS_DIR"] = str(weights.parent)
    import torch  # type: ignore[import-not-found]
    import ultralytics  # type: ignore[import-not-found]
    from training_core import (  # type: ignore[import-not-found]
        _dependency_versions,
        _held_out_metrics,
        _train_and_export,
    )
    from ultralytics import YOLO  # type: ignore[import-not-found]

    torch.manual_seed(config["seed"])
    output = args.output.resolve()
    data = write_resolved_data_yaml(root, output)
    os.chdir(output)
    artifact, source, onnx = _train_and_export(data, output, config, YOLO)
    measured = _held_out_metrics(source, onnx)
    (output / "evaluation.json").write_text(json.dumps(measured["onnx_test"], allow_nan=False))
    report = {
        "schema_version": 1,
        "task": "object_detection",
        "origin": "external_unverified",
        "dataset_checksum": json.loads((root / "manifest.json").read_text())[
            "dataset_version_checksum"
        ],
        "model_checksum": hashlib.sha256(artifact.read_bytes()).hexdigest(),
        "source_checkpoint_checksum": hashlib.sha256(
            (output / "runs/train/weights/best.pt").read_bytes()
        ).hexdigest(),
        "base_weights_checksum": hashlib.sha256(weights.read_bytes()).hexdigest(),
        "evaluation": measured,
        "dependencies": _dependency_versions(torch, ultralytics),
        "resolved_dependencies": {
            item.metadata["Name"]: item.version for item in importlib.metadata.distributions()
        },
        "runtime_preprocessing_parity": "not_verified",
    }
    (output / "evaluation-report.json").write_text(
        json.dumps(report, sort_keys=True, allow_nan=False)
    )
    print(f"Import artifact: {artifact}\nEvaluation: {output / 'evaluation.json'}")


if __name__ == "__main__":
    main()
