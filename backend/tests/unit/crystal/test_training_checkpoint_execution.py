"""Regression tests for checkpoint fitting contracts, without hosted GPU calls."""

import hashlib
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from backend.modules.crystal.training import checkpoint_io, local_trainer, supervised_runner

torch = pytest.importorskip("torch")


def test_classifier_accepts_a_changed_class_count_but_restores_backbone(monkeypatch, tmp_path):
    source = supervised_runner._classification_model(2)
    target = supervised_runner._classification_model(3)
    path = tmp_path / "source.pt"
    torch.save(source.state_dict(), path)
    monkeypatch.setenv("CRYSTAL_SOURCE_CHECKPOINT", str(path))
    supervised_runner._load_source_checkpoint(
        target,
        "classification",
        {
            "init_mode": "finetune",
            "base_model": "crystal_classifier",
            "source_checkpoint_checksum": hashlib.sha256(path.read_bytes()).hexdigest(),
        },
    )
    assert torch.equal(target.state_dict()["0.weight"], source.state_dict()["0.weight"])
    assert target.state_dict()["10.weight"].shape[0] == 3


def test_classifier_rejects_missing_backbone_parameters(monkeypatch, tmp_path):
    model = supervised_runner._classification_model(2)
    path = tmp_path / "source.pt"
    torch.save({"0.weight": model.state_dict()["0.weight"]}, path)
    monkeypatch.setenv("CRYSTAL_SOURCE_CHECKPOINT", str(path))
    with pytest.raises(ValueError, match=r"parameter|keys"):
        supervised_runner._load_source_checkpoint(
            model,
            "classification",
            {
                "init_mode": "finetune",
                "base_model": "crystal_classifier",
                "source_checkpoint_checksum": hashlib.sha256(path.read_bytes()).hexdigest(),
            },
        )


def test_detection_verifies_checkpoint_checksum_before_model_loading(monkeypatch, tmp_path):
    source = tmp_path / "source.pt"
    source.write_bytes(b"tampered")
    monkeypatch.setenv("CRYSTAL_SOURCE_CHECKPOINT", str(source))
    loader = Mock(side_effect=AssertionError("Must not deserialize a tampered checkpoint"))
    config = {
        "init_mode": "finetune",
        "source_checkpoint_checksum": hashlib.sha256(b"original").hexdigest(),
        "base_model": "yolo26n.pt",
        "seed": 1,
        "epochs": 1,
        "batch_size": 1,
        "image_size": 32,
        "learning_rate": 0.001,
        "device": "cpu",
    }
    with pytest.raises(ValueError, match="checksum"):
        local_trainer._train_and_export(tmp_path / "data.yaml", tmp_path, config, loader)
    loader.assert_not_called()


def test_detection_keeps_latest_optimizer_checkpoint_before_framework_stripping(
    monkeypatch, tmp_path
):
    base = tmp_path / "approved.pt"
    base.write_bytes(b"base")
    monkeypatch.setattr(local_trainer, "_resolve_base_model_path", lambda _: base)
    callbacks = {}
    trainer_model, best_model, onnx_model = Mock(), Mock(), Mock()
    trainer_model.add_callback.side_effect = lambda name, fn: callbacks.update({name: fn})

    def train(**_kwargs):
        weights = tmp_path / "runs/train/weights"
        weights.mkdir(parents=True)
        (weights / "best.pt").write_bytes(b"best")
        last = weights / "last.pt"
        last.write_bytes(b"optimizer-and-epoch-state")
        callbacks["on_model_save"](SimpleNamespace(last=last))
        last.write_bytes(b"optimizer-stripped")

    trainer_model.train.side_effect = train
    metrics = SimpleNamespace(box=SimpleNamespace(map50=0.8, map=0.6, mp=0.7, mr=0.7))
    best_model.val.return_value = onnx_model.val.return_value = metrics
    output = tmp_path / "model.onnx"
    output.write_bytes(b"onnx")
    best_model.export.return_value = str(output)
    config = {
        "init_mode": "base",
        "base_model": "yolo26n.pt",
        "seed": 1,
        "epochs": 1,
        "batch_size": 1,
        "image_size": 32,
        "learning_rate": 0.001,
    }
    local_trainer._train_and_export(
        tmp_path / "data.yaml",
        tmp_path,
        config,
        Mock(side_effect=[trainer_model, best_model, onnx_model]),
    )
    assert (tmp_path / "last.pt").read_bytes() == b"optimizer-and-epoch-state"


def test_valid_yolo_checkpoint_still_requires_isolation(monkeypatch, tmp_path):
    path = tmp_path / "source.pt"
    path.write_bytes(b"valid-bytes")
    monkeypatch.delenv("CRYSTAL_CHECKPOINT_SANDBOX", raising=False)
    config = {
        "init_mode": "finetune",
        "base_model": "yolo26n.pt",
        "source_checkpoint_checksum": hashlib.sha256(path.read_bytes()).hexdigest(),
    }
    with pytest.raises(RuntimeError, match="sandbox"):
        checkpoint_io.source_checkpoint(config, tmp_path, path)


def test_checkpoint_sandbox_does_not_inherit_credentials(monkeypatch, tmp_path):
    monkeypatch.setattr(checkpoint_io.shutil, "which", lambda _: "/usr/bin/bwrap")
    command = checkpoint_io.sandbox_command(
        [sys.executable, "runner.py"],
        tmp_path,
        tmp_path / "output",
        {"PATH": "/usr/bin", "KAGGLE_API_TOKEN": "private-value"},
    )
    assert "--unshare-all" in command
    assert "--clearenv" in command
    assert "private-value" not in command
    assert "KAGGLE_API_TOKEN" not in command


def test_detection_parent_comparison_records_source_held_out_metrics():
    def metrics(map50, map50_95, precision, recall):
        return SimpleNamespace(
            box=SimpleNamespace(
                map50=map50,
                map=map50_95,
                mp=precision,
                mr=recall,
            )
        )

    measured = local_trainer._held_out_metrics(
        metrics(0.8, 0.6, 0.7, 0.65),
        metrics(0.79, 0.59, 0.69, 0.64),
        metrics(0.75, 0.55, 0.66, 0.62),
    )
    assert measured["parent_comparison"]["source_checkpoint_test"]["map50"] == 0.75
    assert measured["parent_comparison"]["absolute_deltas"]["map50"] == pytest.approx(0.04)


def test_portable_partition_check_rejects_relabelled_official_test_images():
    manifest = {
        "items": [{"split": "train", "checksum": "image", "metadata": {"source_split": "test"}}]
    }
    with pytest.raises(ValueError, match="Held-out"):
        checkpoint_io.validate_partitions(manifest)


def test_portable_partition_check_rejects_content_leakage():
    manifest = {
        "items": [
            {"split": split, "checksum": "same-image", "sequence_key": split}
            for split in ("train", "test")
        ]
    }
    with pytest.raises(ValueError, match="leak"):
        checkpoint_io.validate_partitions(manifest)
