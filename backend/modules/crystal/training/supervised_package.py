"""Package immutable classification and binary-segmentation snapshots."""

from __future__ import annotations

import hashlib
import json
import tempfile
import zipfile
from pathlib import Path

from backend.core.config import settings
from backend.core.storage import ObjectStorage
from backend.modules.crystal.training.anomaly_package import training_source_dir
from backend.modules.crystal.training.checkpoint_io import source_bytes


def supervised_package(dataset_version, config: dict, storage: ObjectStorage) -> bytes:
    manifest = dataset_version.manifest_json
    source = training_source_dir()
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
        "train_supervised.py": Path(__file__).with_name("supervised_runner.py").read_bytes(),
        "pyproject.toml": (source / "pyproject.toml").read_bytes(),
        "uv.lock": (source / "uv.lock").read_bytes(),
        "README.txt": (
            b"CPU-only classification or binary semantic segmentation package.\n"
            b"Install uv, then run: uv sync --frozen --project .\n"
            b"Verify the package: uv run --project . python train_supervised.py --verify-only\n"
            b"Train: uv run --project . python train_supervised.py --output /output "
            b"--result /output/result.json\n"
            b"Import model.onnx, evaluation.json and metadata.json through CrystalAI.\n"
            b"Only train data is used for fitting; test data is held out for evaluation.\n"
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
    index: dict[str, str] = {}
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
            for position, item in enumerate(manifest["items"]):
                records = [(item["storage_key"], item)]
                records.extend(
                    (annotation["mask"]["storage_key"], annotation["mask"])
                    for annotation in item["annotations"]
                    if isinstance(annotation.get("mask"), dict)
                )
                for key, record in records:
                    content = storage.download_bytes_sync(key)
                    total += len(content)
                    if total > min(
                        settings.STORAGE_MAX_OBJECT_BYTES,
                        settings.CRYSTAL_TRAINING_MAX_INPUT_BYTES,
                    ):
                        raise ValueError("Dataset exceeds the training input byte limit.")
                    if hashlib.sha256(content).hexdigest() != record["checksum"]:
                        raise ValueError("Dataset object checksum mismatch.")
                    extension = Path(key).suffix.lower()
                    suffix = "-mask" if key != item["storage_key"] else ""
                    path = f"dataset/{position:06d}{suffix}{extension}"
                    index[key] = path
                    write(path, content)
            write("archive-index.json", json.dumps(index, sort_keys=True).encode())
            archive.writestr("checksums.json", json.dumps(checksums, sort_keys=True).encode())
        if output.tell() > settings.STORAGE_MAX_OBJECT_BYTES:
            raise ValueError("Supervised training package exceeds the object storage limit.")
        output.seek(0)
        return output.read(settings.STORAGE_MAX_OBJECT_BYTES + 1)
