from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import yaml

from backend.core.config import settings
from backend.core.storage import ObjectStorage


@dataclass(frozen=True)
class TrainingProviderResult:
    metrics: dict
    logs: list[str]
    portable_export: dict
    export_checksum: str | None = None
    export_storage_key: str | None = None


class TrainingProvider(Protocol):
    name: str

    def execute(
        self, *, job_id: str, dataset_version: object, config: dict
    ) -> TrainingProviderResult: ...


class LocalTrainingProvider:
    name = "local"

    def execute(
        self,
        *,
        job_id: str,
        dataset_version: object,
        config: dict,
        cancel_check: Callable[[], bool] | None = None,
        timeout_seconds: int = 1800,
        max_items: int = 10000,
    ) -> TrainingProviderResult:
        manifest = getattr(dataset_version, "manifest_json", {})
        items = manifest.get("items", [])
        if len(items) > max_items:
            raise ValueError("Dataset exceeds the training item limit.")

        storage = ObjectStorage()
        with tempfile.TemporaryDirectory(prefix=f"crystal-training-{job_id}-") as tmp:
            root = Path(tmp)
            data_root = root / "data"
            data_yaml = root / "data.yaml"
            result_path = root / "result.json"
            output_dir = root / "output"
            output_dir.mkdir(parents=True)

            for split in ("train", "validation", "test"):
                (data_root / split / "images").mkdir(parents=True)
                (data_root / split / "labels").mkdir(parents=True)

            for index, item in enumerate(items):
                split = item["split"]
                key = item["storage_key"]
                if storage.is_configured:
                    content = storage.download_bytes_sync(key)
                else:
                    target = (Path(settings.STORAGE_LOCAL_ROOT) / key).resolve()
                    if not target.is_file():
                        raise RuntimeError("Dataset snapshot item is unavailable.")
                    content = target.read_bytes()
                if hashlib.sha256(content).hexdigest() != item["checksum"]:
                    raise RuntimeError("Dataset snapshot checksum mismatch.")

                suffix = Path(key).suffix.lower()
                image_path = data_root / split / "images" / f"{index:06d}{suffix}"
                label_path = data_root / split / "labels" / f"{index:06d}.txt"
                image_path.write_bytes(content)

                lines = []
                for annotation in item["annotations"]:
                    lines.append(
                        " ".join(
                            str(value)
                            for value in (
                                annotation["class_id"],
                                annotation["x"],
                                annotation["y"],
                                annotation["width"],
                                annotation["height"],
                            )
                        )
                    )
                label_path.write_text("\n".join(lines))

            classes = manifest.get("classes", [])
            data_yaml.write_text(
                yaml.safe_dump(
                    {
                        "path": str(data_root),
                        "train": "train/images",
                        "val": "validation/images",
                        "test": "test/images",
                        "names": {entry["id"]: entry["name"] for entry in classes},
                    },
                    sort_keys=False,
                )
            )

            script = Path(__file__).with_name("local_trainer.py")
            proc = subprocess.Popen(
                [
                    sys.executable,
                    "-I",
                    str(script),
                    str(data_yaml),
                    str(output_dir),
                    str(result_path),
                    json.dumps(config, sort_keys=True),
                ],
                cwd=str(root),
                env={
                    "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                    "PYTHONUNBUFFERED": "1",
                    "OMP_NUM_THREADS": "1",
                    "MKL_NUM_THREADS": "1",
                },
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )

            deadline = time.monotonic() + timeout_seconds
            while proc.poll() is None:
                if cancel_check is not None and cancel_check():
                    proc.terminate()
                    try:
                        proc.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait(timeout=10)
                    raise RuntimeError("Training cancelled.")
                if time.monotonic() >= deadline:
                    proc.terminate()
                    try:
                        proc.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait(timeout=10)
                    raise TimeoutError("Training exceeded its configured timeout.")
                time.sleep(1)

            stdout, stderr = proc.communicate(timeout=10)
            if proc.returncode != 0:
                if result_path.exists():
                    payload = json.loads(result_path.read_text())
                    if payload.get("error"):
                        raise RuntimeError("Training subprocess failed.")
                raise RuntimeError("Training subprocess failed.")

            payload = json.loads(result_path.read_text())
            onnx_path = Path(payload["onnx_path"])
            onnx_bytes = onnx_path.read_bytes()
            export_checksum = hashlib.sha256(onnx_bytes).hexdigest()
            portable_export = {
                "format": "onnx",
                "dataset_version_checksum": getattr(dataset_version, "checksum", None),
                "seed": payload["seed"],
                "dependencies": payload["dependencies"],
                "evaluation": payload["metrics"],
            }
            storage_key = f"crystal/training/{job_id}/model.onnx"
            if storage.is_configured:
                storage.upload_bytes_sync(
                    object_key=storage_key,
                    body=onnx_bytes,
                    content_type="application/octet-stream",
                )
            else:
                target = Path(settings.STORAGE_LOCAL_ROOT) / storage_key
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(onnx_bytes)

            logs = [line for line in (stdout + "\n" + stderr).splitlines() if line][-100:]
            return TrainingProviderResult(
                metrics=payload["metrics"],
                logs=logs,
                portable_export=portable_export,
                export_checksum=export_checksum,
                export_storage_key=storage_key,
            )


class ExternalTrainingProvider:
    name = "external"

    def execute(
        self, *, job_id: str, dataset_version: object, config: dict
    ) -> TrainingProviderResult:
        manifest = getattr(dataset_version, "manifest_json", {})
        portable_export = {
            "workflow": "manual_external",
            "instructions": "Train in Colab/Kaggle, validate the ONNX artifact, then upload it through the model registry.",
            "dataset_version_checksum": getattr(dataset_version, "checksum", None),
            "seed": config.get("seed", 42),
            "config": config,
            "dataset_manifest": manifest,
        }
        encoded = json.dumps(portable_export, sort_keys=True).encode()
        return TrainingProviderResult(
            metrics={"held_out_evaluation": None, "accuracy_claim": "not_measured"},
            logs=["Waiting for manually imported and measured ONNX artifact."],
            portable_export=portable_export,
            export_checksum=hashlib.sha256(encoded).hexdigest(),
        )


def get_training_provider(name: str) -> TrainingProvider:
    if name == "external":
        return ExternalTrainingProvider()
    if name == "local":
        return LocalTrainingProvider()
    raise ValueError(f"Unsupported training provider: {name}")