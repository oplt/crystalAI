"""Small real CPU fixtures exercise exported packages through ONNX evaluation."""

import hashlib
import importlib.util
import io
import json
import os
import runpy
import subprocess
import sys
import zipfile
from types import SimpleNamespace

import pytest
from backend.modules.crystal.training import anomaly_package, supervised_package, supervised_runner
from PIL import Image

torch = pytest.importorskip("torch")
pytest.importorskip("onnx")
pytest.importorskip("onnxruntime")


def _png(shade, *, mask=False):
    output = io.BytesIO()
    Image.new("L" if mask else "RGB", (32, 32), shade).save(output, format="PNG")
    return output.getvalue()


@pytest.mark.parametrize("segmentation", [False, True])
def test_exported_supervised_package_finetunes_and_evaluates_onnx(tmp_path, segmentation):
    torch.set_num_threads(1)
    task = "semantic_segmentation" if segmentation else "classification"
    model = (
        supervised_runner._segmentation_model()
        if segmentation
        else supervised_runner._classification_model(2)
    )
    for parameter in model.parameters():
        parameter.data.fill_(0.05)
    source = io.BytesIO()
    torch.save(model.state_dict(), source)
    objects = {"source.pt": source.getvalue()}
    items = []
    for split_index, split in enumerate(("train", "validation", "test")):
        for label in range(2):
            key = f"{split}-{label}.png"
            objects[key] = _png(20 + split_index * 10 + label * 100)
            annotation = {"class_id": 1 if segmentation else label}
            if segmentation:
                mask_key = f"{split}-{label}-mask.png"
                objects[mask_key] = _png(label * 255, mask=True)
                annotation["mask"] = {
                    "storage_key": mask_key,
                    "checksum": hashlib.sha256(objects[mask_key]).hexdigest(),
                }
            items.append(
                {
                    "storage_key": key,
                    "checksum": hashlib.sha256(objects[key]).hexdigest(),
                    "split": split,
                    "annotations": [annotation],
                }
            )
    manifest = {
        "task_type": task,
        "classes": [{"id": 0, "name": "background"}, {"id": 1, "name": "defect"}],
        "items": items,
    }
    encoded = json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode()
    dataset = SimpleNamespace(
        id="dataset", checksum=hashlib.sha256(encoded).hexdigest(), manifest_json=manifest
    )
    config = {
        "init_mode": "finetune",
        "source_checkpoint_key": "source.pt",
        "source_checkpoint_checksum": hashlib.sha256(objects["source.pt"]).hexdigest(),
        "base_model": "crystal_binary_segmenter" if segmentation else "crystal_classifier",
        "device": "cpu",
        "epochs": 1,
        "batch_size": 2,
        "image_size": 32,
        "learning_rate": 0.0001,
        "seed": 7,
    }
    package = supervised_package.supervised_package(
        dataset, config, SimpleNamespace(download_bytes_sync=objects.__getitem__)
    )
    root = tmp_path / "package"
    with zipfile.ZipFile(io.BytesIO(package)) as archive:
        archive.extractall(root)
    spec = importlib.util.spec_from_file_location("portable_fixture", root / "train_supervised.py")
    runner = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(runner)
    result = runner.train(root, tmp_path / "output")
    state = torch.load(tmp_path / "output/source.pt", weights_only=True)
    assert float(state["0.weight"].mean()) > 0.04
    assert result["metrics"]["test"]
    assert (tmp_path / "output/model.onnx").is_file()


def test_exported_autoencoder_finetunes_and_recalibrates_the_new_checkpoint(tmp_path):
    exporter = runpy.run_path(str(anomaly_package.training_source_dir() / "exporters/anomaly.py"))
    model = exporter["ConvAutoencoder"]()
    for parameter in model.parameters():
        parameter.data.fill_(0.05)
    source = io.BytesIO()
    torch.save(model.state_dict(), source)
    objects = {"source.pt": source.getvalue()}
    items = []
    for split_index, split in enumerate(("train", "validation", "test")):
        for index in range(3):
            key = f"{split}-{index}.png"
            objects[key] = _png(20 + split_index * 10 + index * 35)
            items.append(
                {
                    "storage_key": key,
                    "checksum": hashlib.sha256(objects[key]).hexdigest(),
                    "split": split,
                    "annotations": [
                        {
                            "class_id": int(split == "test" and index == 2),
                            "is_anomaly": split == "test" and index == 2,
                        }
                    ],
                    "metadata": {"source_split": "test" if split == "test" else "train"},
                }
            )
    manifest = {
        "task_type": "anomaly",
        "classes": [{"id": 0, "name": "good"}, {"id": 1, "name": "defect"}],
        "items": items,
    }
    encoded = json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode()
    checksum = hashlib.sha256(encoded).hexdigest()
    dataset = SimpleNamespace(id="dataset", checksum=checksum, manifest_json=manifest)
    config = {
        "init_mode": "finetune",
        "base_model": "crystal_conv_autoencoder",
        "source_checkpoint_key": "source.pt",
        "source_checkpoint_checksum": hashlib.sha256(source.getvalue()).hexdigest(),
        "device": "cpu",
        "image_size": 32,
        "seed": 7,
        "epochs": 2,
    }
    package = anomaly_package.anomaly_package(
        dataset, config, SimpleNamespace(download_bytes_sync=objects.__getitem__)
    )
    root = tmp_path / "package"
    with zipfile.ZipFile(io.BytesIO(package)) as archive:
        archive.extractall(root)
    output = tmp_path / "output"
    process = subprocess.run(  # noqa: S603
        [sys.executable, str(root / "train_anomaly.py"), "--output", str(output)],
        capture_output=True,
        check=False,
        text=True,
        timeout=60,
        env={**os.environ, "OMP_NUM_THREADS": "1"},
    )
    assert process.returncode == 0, process.stderr
    calibration = json.loads((output / "metadata.json").read_text())["signature"]["calibration"]
    assert (
        calibration["source_checkpoint_checksum"]
        == hashlib.sha256((output / "source.pt").read_bytes()).hexdigest()
    )
    assert calibration["calibration_dataset_checksum"] == checksum
    assert calibration["split"] == "validation"
    assert (output / "score.onnx").is_file()
