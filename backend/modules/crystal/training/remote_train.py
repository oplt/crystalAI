#!/usr/bin/env python3
"""Train a CrystalAI exported job package on a Kaggle or Colab GPU.

Input is the ZIP downloaded from a CrystalAI training job, or its extracted
directory. This script never downloads a dataset directly from CrystalAI and
never changes its published train/validation/test assignment.

Examples:
    python crystal_remote_train.py --package external-import.zip --output output
    python crystal_remote_train.py --package /kaggle/input/my-job/package.zip \
        --output /kaggle/working/output --verify-only

The host must supply a CUDA-enabled PyTorch installation and the dependencies
needed by the corresponding CrystalAI package. For detection, the approved
base weight is embedded in a Kaggle/Colab remote package; alternatively pass
--weights to a matching local .pt file. The CrystalAI package's uv.lock pins
CPU-only PyTorch and must not be synced onto a GPU runtime unchanged.

Supports detection, classification, binary semantic segmentation, and anomaly
packages. Fitting uses the selected device; export and evaluation run on CPU.

"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import runpy
import stat
import sys
import tempfile
import zipfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path, PurePosixPath


def _json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _write_json(path: Path, payload: dict) -> None:
    path.write_text(json.dumps(payload, sort_keys=True, allow_nan=False), encoding="utf-8")


def _safe_name(name: str) -> bool:
    parts = PurePosixPath(name).parts
    return bool(parts) and not name.startswith("/") and ".." not in parts and "\\" not in name


def _verify(root: Path) -> None:
    checksums = _json(root / "checksums.json")
    if not isinstance(checksums, dict) or not checksums:
        raise ValueError("Missing CrystalAI package checksum manifest")
    actual = {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()}
    if actual - {"checksums.json"} != set(checksums):
        raise ValueError("Package files do not match checksums.json")
    for name, digest in checksums.items():
        if (
            not _safe_name(name)
            or not isinstance(digest, str)
            or len(digest) != hashlib.sha256().digest_size * 2
        ):
            raise ValueError("Invalid package checksum entry")
        file = root / name
        if (
            file.is_symlink()
            or not file.is_file()
            or not file.resolve().is_relative_to(root.resolve())
        ):
            raise ValueError(f"Invalid package file: {name}")
        if hashlib.sha256(file.read_bytes()).hexdigest() != digest:
            raise ValueError(f"Package checksum mismatch: {name}")


@contextmanager
def _package_root(package: Path, checksum: str | None) -> Iterator[Path]:
    if package.is_dir():
        if checksum:
            raise ValueError(
                "--package-sha256 requires the original ZIP, not an extracted directory"
            )
        _verify(package)
        yield package.resolve()
        return
    if checksum and hashlib.sha256(package.read_bytes()).hexdigest() != checksum:
        raise ValueError("Training package ZIP checksum differs from CrystalAI")
    with tempfile.TemporaryDirectory(prefix="crystal-remote-") as temporary:
        root = Path(temporary)
        with zipfile.ZipFile(package) as archive:
            seen = set()
            for entry in archive.infolist():
                name = entry.filename
                if not _safe_name(name) or name in seen or stat.S_ISLNK(entry.external_attr >> 16):
                    raise ValueError(f"Unsafe or duplicate ZIP entry: {name}")
                seen.add(name)
            archive.extractall(root)
        _verify(root)
        yield root


def _device(requested: str):
    import torch  # noqa: PLC0415 - optional hosted training dependency

    if requested == "cpu":
        return torch.device("cpu")
    if not torch.cuda.is_available():
        raise RuntimeError(
            "CUDA unavailable: select a GPU runtime and install CUDA-enabled PyTorch"
        )
    if requested == "auto":
        requested = "cuda:0"
    device = torch.device(requested)
    if device.type != "cuda" or device.index is None or device.index >= torch.cuda.device_count():
        raise ValueError(f"CUDA device is unavailable: {requested}")
    # A CUDA-enabled build may detect a GPU yet lack kernels for that GPU.
    torch.ones(1, device=device).add_(1).cpu()
    return device


def _load_module(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Cannot load packaged CrystalAI runner: {path.name}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _detection(root: Path, output: Path, device, weights: Path | None) -> dict:
    import torch  # noqa: PLC0415 - optional hosted training dependency
    import ultralytics  # noqa: PLC0415 - optional hosted training dependency
    from ultralytics import YOLO  # noqa: PLC0415 - optional hosted training dependency

    manifest = _json(root / "manifest.json")
    config = dict(manifest["config"])
    expected = str(config["base_model"])
    is_finetune = config.get("init_mode") == "finetune"
    if is_finetune:
        tools = runpy.run_path(str(root / "checkpoint_io.py"))
        weight = tools["source_checkpoint"](config, root, weights)
        os.environ["CRYSTAL_SOURCE_CHECKPOINT"] = str(weight.resolve())
    else:
        weight = weights or root / "weights" / expected
        if weight.name != expected or not weight.is_file():
            raise ValueError(
                f"Provide the approved {expected} checkpoint via --weights "
                "or package it in weights/"
            )
    # CrystalAI exports bounding-box labels. A YOLO *-seg.pt checkpoint is not
    # interchangeable with this object-detection dataset or registry signature.
    if expected.endswith("-seg.pt"):
        raise ValueError("YOLO instance segmentation is not a CrystalAI detection job task")
    config["device"] = str(device)
    if not is_finetune:
        os.environ["CRYSTAL_TRAINING_WEIGHTS_DIR"] = str(weight.resolve().parent)
    os.environ["YOLO_OFFLINE"] = "true"
    os.environ["ULTRALYTICS_OFFLINE"] = "true"
    os.environ["ULTRALYTICS_AUTOUPDATE"] = "false"
    sys.path.insert(0, str(root))
    try:
        core = _load_module(root / "training_core.py", "crystal_job_training_core")
        runner = _load_module(root / "train_external_detection.py", "crystal_job_detection_runner")
        runner.verify_package(root)
        torch.manual_seed(int(config["seed"]))
        data_yaml = runner.write_resolved_data_yaml(root, output)
        artifact, pytorch_result, onnx_result, parent_result = core._train_and_export(
            data_yaml, output, config, YOLO
        )
        measured = core._held_out_metrics(pytorch_result, onnx_result, parent_result)
        evaluation = measured["onnx_test"]
        _write_json(output / "evaluation.json", evaluation)
        _write_json(
            output / "evaluation-report.json",
            {
                "schema_version": 1,
                "task": "object_detection",
                "origin": "external_unverified",
                "dataset_checksum": manifest["dataset_version_checksum"],
                "model_checksum": hashlib.sha256(artifact.read_bytes()).hexdigest(),
                "evaluation": measured,
                "dependencies": core._dependency_versions(torch, ultralytics),
                "runtime_preprocessing_parity": "not_verified",
                "actual_training_device": str(device),
            },
        )
        return {
            "artifact": artifact,
            "evaluation": evaluation,
            "dataset_checksum": manifest["dataset_version_checksum"],
            "task": "detection",
        }
    finally:
        sys.path.remove(str(root))


def _supervised(root: Path, output: Path, device) -> dict:
    """Reuse the packaged trainer for fitting, export, and measured evaluation."""
    runner = _load_module(root / "train_supervised.py", "crystal_job_supervised_runner")
    manifest, options, _index = runner.verify_package(root)
    if options["config"]["device"] != str(device):
        raise ValueError("Requested device differs from the training package")
    result = runner.train(root, output)
    return {
        "artifact": Path(result["onnx_path"]),
        "evaluation": result["metrics"]["test"],
        "dataset_checksum": options["dataset_checksum"],
        "task": manifest["task_type"],
    }


def _kaggle_package() -> Path | None:
    kaggle_input = Path("/kaggle/input")
    if not kaggle_input.is_dir():
        return None
    candidates = sorted(
        path
        for pattern in ("*/package.zip", "*/external-import.zip")
        for path in kaggle_input.glob(pattern)
    )
    if len(candidates) != 1:
        raise ValueError(
            f"Expected exactly one CrystalAI ZIP under /kaggle/input; found {len(candidates)}"
        )
    return candidates[0]


def _packaged_task(root: Path) -> str:
    if (root / "train_external_detection.py").is_file():
        return "detection"
    if (root / "train_supervised.py").is_file():
        task = _json(root / "manifest.json").get("task_type")
        if task not in {"classification", "semantic_segmentation"}:
            raise ValueError(f"Unsupported packaged task: {task}")
        return task
    if (root / "train_anomaly.py").is_file():
        return "anomaly"
    raise ValueError("This package has no supported CrystalAI runner")


def _sandbox_detection(root: Path, output: Path, args) -> bool:
    config = _json(root / "manifest.json")["config"]
    tools = runpy.run_path(str(root / "checkpoint_io.py"))
    command = [
        sys.executable,
        "-I",
        str(Path(__file__).resolve()),
        "--package",
        str(root),
        "--output",
        str(output.resolve()),
        "--device",
        args.device,
    ]
    if args.weights:
        command.extend(["--weights", str(args.weights.resolve())])
    return tools["run_in_sandbox"](config, root, output, command)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--package",
        type=Path,
        help="CrystalAI job ZIP or extracted directory; Kaggle auto-detects one attached ZIP",
    )
    parser.add_argument(
        "--output", type=Path, help="Output directory; defaults to /kaggle/working/output on Kaggle"
    )
    parser.add_argument(
        "--package-sha256",
        default=os.environ.get("CRYSTAL_PACKAGE_SHA256"),
        help="Expected SHA-256 from the job export (recommended)",
    )
    parser.add_argument(
        "--device", default="auto", help="auto (GPU required), cuda:0, cuda:1, or cpu"
    )
    parser.add_argument(
        "--weights", type=Path, help="Approved .pt checkpoint if not embedded in package"
    )
    parser.add_argument(
        "--verify-only", action="store_true", help="Check the package without training"
    )
    args = parser.parse_args(argv)
    package = args.package or (
        Path(os.environ["CRYSTAL_PACKAGE"])
        if os.environ.get("CRYSTAL_PACKAGE")
        else _kaggle_package()
    )
    output_arg = args.output or (
        Path(os.environ["CRYSTAL_OUTPUT"])
        if os.environ.get("CRYSTAL_OUTPUT")
        else Path("/kaggle/working/output")
        if Path("/kaggle/working").is_dir()
        else None
    )
    if package is None or output_arg is None:
        parser.error("--package and --output are required outside a Kaggle kernel")
    if args.device not in {"auto", "cpu"} and not (
        args.device.startswith("cuda:") and args.device[5:].isdigit()
    ):
        parser.error("--device must be auto, cpu or cuda:N")
    with _package_root(package, args.package_sha256) as root:
        task = _packaged_task(root)
        if args.verify_only:
            print(f"Verified CrystalAI {task} package: {package}")  # noqa: T201 - CLI output
            return 0
        if task == "detection" and _sandbox_detection(root, output_arg, args):
            return 0
        device = _device(args.device)
        output = output_arg.resolve()
        if output.is_relative_to(root.resolve()):
            raise ValueError("Output must be outside the temporary training package")
        output.mkdir(parents=True, exist_ok=True)
        if task == "anomaly":
            sys.path.insert(0, str(root))
            runner = _load_module(root / "train_anomaly.py", "crystal_job_anomaly_runner")
            options = _json(root / "training-config.json")
            options["config"]["device"] = str(device)
            runner.verify_package(root)
            runner.train(root, output, options)
            evaluation = runner.evaluate_test(root, output, options["config"]["image_size"])
            _write_json(output / "evaluation.json", evaluation)
            result = {
                "artifact": output / "score.onnx",
                "evaluation": evaluation,
                "dataset_checksum": options["dataset_checksum"],
                "task": task,
            }
        else:
            result = (
                _detection(root, output, device, args.weights)
                if task == "detection"
                else _supervised(root, output, device)
            )
        _write_json(
            output / "import-summary.json",
            {
                "task": result["task"],
                "dataset_checksum": result["dataset_checksum"],
                "model": result["artifact"].name,
                "evaluation": result["evaluation"],
                "device": str(device),
            },
        )
        print(  # noqa: T201 - CLI output
            f"Model: {result['artifact']}\nEvaluation: {output / 'evaluation.json'}"
            f"\nDataset checksum: {result['dataset_checksum']}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
