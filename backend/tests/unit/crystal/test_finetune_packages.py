"""Portable detection exports retain the exact approved initialization bytes."""

import hashlib
import io
import json
import zipfile
from types import SimpleNamespace

import pytest
from backend.modules.crystal.training import providers


def test_external_and_hosted_packages_embed_the_same_checkpoint_once(monkeypatch):
    objects = {"source.pt": b"checkpoint-fixture"}
    downloads = []

    def download(key):
        downloads.append(key)
        return objects[key]

    storage = SimpleNamespace(
        download_bytes_sync=download,
        upload_bytes_sync=lambda **kwargs: objects.update({kwargs["object_key"]: kwargs["body"]}),
    )
    monkeypatch.setattr(providers, "ObjectStorage", lambda: storage)
    dataset = SimpleNamespace(
        checksum="a" * 64,
        manifest_json={
            "task_type": "detection",
            "classes": [{"id": 0, "name": "defect"}],
            "items": [],
        },
    )
    config = {
        "init_mode": "finetune",
        "base_model": "yolo26n.pt",
        "device": "cpu",
        "source_checkpoint_key": "source.pt",
        "source_checkpoint_checksum": hashlib.sha256(objects["source.pt"]).hexdigest(),
        "epochs": 1,
        "batch_size": 1,
        "image_size": 32,
        "seed": 7,
        "learning_rate": 0.001,
    }
    result, content = providers._remote_package("job", dataset, config, 100)
    assert hashlib.sha256(content).hexdigest() == result.export_checksum
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        name = "weights/source_checkpoint.pt"
        assert archive.namelist().count(name) == 1
        assert archive.read(name) == objects["source.pt"]
        assert (
            json.loads(archive.read("checksums.json"))[name] == config["source_checkpoint_checksum"]
        )
        assert "checkpoint_io.py" in archive.namelist()
    assert downloads.count("source.pt") == 1


def test_wrong_checkpoint_checksum_prevents_package_publication(monkeypatch):
    uploads = []
    storage = SimpleNamespace(
        download_bytes_sync=lambda _: b"tampered",
        upload_bytes_sync=lambda **kwargs: uploads.append(kwargs),
    )
    monkeypatch.setattr(providers, "ObjectStorage", lambda: storage)
    dataset = SimpleNamespace(
        checksum="a" * 64,
        manifest_json={
            "classes": [{"id": 0, "name": "defect"}],
            "items": [],
        },
    )
    config = {
        "init_mode": "finetune",
        "base_model": "yolo26n.pt",
        "device": "cpu",
        "source_checkpoint_key": "source.pt",
        "source_checkpoint_checksum": "a" * 64,
        "epochs": 1,
        "batch_size": 1,
        "image_size": 32,
        "seed": 7,
        "learning_rate": 0.001,
    }
    with pytest.raises(ValueError, match="checksum"):
        providers.ExternalTrainingProvider().execute(
            job_id="job", dataset_version=dataset, config=config
        )
    assert uploads == []
