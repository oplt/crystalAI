"""Package the existing normal-only anomaly trainer with an immutable snapshot."""

from __future__ import annotations

import hashlib
import json
import tempfile
import zipfile
from pathlib import Path
from typing import TYPE_CHECKING

from backend.core.config import settings
from backend.core.storage import ObjectStorage
from backend.modules.crystal.training.checkpoint_io import source_bytes

if TYPE_CHECKING:
    from backend.modules.crystal.datasets.models import CrystalDatasetVersion


def training_source_dir() -> Path:
    configured = settings.CRYSTAL_TRAINING_SOURCE_DIR.strip()
    return (
        Path(configured)
        if configured
        else Path(__file__).resolve().parents[4] / "services/crystal-training"
    )


def anomaly_package(
    dataset_version: CrystalDatasetVersion, config: dict, storage: ObjectStorage
) -> bytes:
    source = training_source_dir()
    manifest = dataset_version.manifest_json
    files = {
        "checkpoint_io.py": Path(__file__).with_name("checkpoint_io.py").read_bytes(),
        "manifest.json": json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode(),
        "training-config.json": json.dumps(
            {
                "config": config,
                "dataset_version_id": dataset_version.id,
                "dataset_checksum": dataset_version.checksum,
            },
            sort_keys=True,
        ).encode(),
        "train_anomaly.py": Path(__file__).with_name("anomaly_runner.py").read_bytes(),
        "scripts/train_external_anomaly.py": (
            source / "scripts/train_external_anomaly.py"
        ).read_bytes(),
        "pyproject.toml": (source / "pyproject.toml").read_bytes(),
        "uv.lock": (source / "uv.lock").read_bytes(),
        "exporters/__init__.py": (source / "exporters/__init__.py").read_bytes(),
        "exporters/anomaly.py": (source / "exporters/anomaly.py").read_bytes(),
        "exporters/anomalib_adapter.py": (source / "exporters/anomalib_adapter.py").read_bytes(),
        "exporters/calibration.py": (source / "exporters/calibration.py").read_bytes(),
        "README.txt": (
            b"Install uv, then run: uv sync --frozen --project .\n"
            b"Verify: uv run --project . python train_anomaly.py --verify-only\n"
            b"Train: uv run --project . python train_anomaly.py --output /output\n"
            b"Import score.onnx, evaluation.json and metadata.json into this training job.\n"
            b"Only normal training/validation images are used for fitting/calibration.\n"
            b"Test data is used exclusively for final evaluation.\n"
        ),
    }
    checkpoint = source_bytes(
        config,
        storage.download_bytes_sync,
        min(settings.STORAGE_MAX_OBJECT_BYTES, settings.CRYSTAL_TRAINING_MAX_INPUT_BYTES),
    )
    if checkpoint is not None:
        files["weights/source_checkpoint.pt"] = checkpoint
    total = sum(map(len, files.values()))
    index = {}
    with tempfile.SpooledTemporaryFile(max_size=8 * 1024 * 1024, mode="w+b") as output:
        checksums = {}
        with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:

            def write(name: str, content: bytes) -> None:
                info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
                info.compress_type = zipfile.ZIP_DEFLATED
                info.external_attr = 0o600 << 16
                checksums[name] = hashlib.sha256(content).hexdigest()
                archive.writestr(info, content)

            for name, content in files.items():
                write(name, content)
            for i, item in enumerate(manifest["items"]):
                records = [(f"images/{i}", item)] + [
                    (f"masks/{i}-{j}", annotation["mask"])
                    for j, annotation in enumerate(item["annotations"])
                    if isinstance(annotation.get("mask"), dict)
                ]
                for prefix, record in records:
                    content = storage.download_bytes_sync(record["storage_key"])
                    total += len(content)
                    if total > min(
                        settings.STORAGE_MAX_OBJECT_BYTES, settings.CRYSTAL_TRAINING_MAX_INPUT_BYTES
                    ):
                        raise ValueError("Anomaly dataset exceeds the training input byte limit.")
                    if hashlib.sha256(content).hexdigest() != record["checksum"]:
                        raise ValueError("Dataset object checksum mismatch.")
                    name = f"{prefix}{Path(record['storage_key']).suffix.lower()}"
                    index[record["storage_key"]] = name
                    write(name, content)
            write("archive-index.json", json.dumps(index, sort_keys=True).encode())
            archive.writestr("checksums.json", json.dumps(checksums, sort_keys=True).encode())
        if output.tell() > settings.STORAGE_MAX_OBJECT_BYTES:
            raise ValueError("Anomaly training package exceeds the object storage limit.")
        output.seek(0)
        return output.read(settings.STORAGE_MAX_OBJECT_BYTES + 1)
