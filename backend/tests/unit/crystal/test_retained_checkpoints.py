"""Checkpoint persistence, failed inspection, and isolation boundaries."""

import hashlib
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from backend.modules.crystal.model_registry import conversion, repository
from backend.modules.crystal.training import providers
from sqlalchemy.dialects import postgresql


def test_conversion_requires_sandbox(monkeypatch, tmp_path):
    monkeypatch.setattr(conversion.shutil, "which", lambda _: None)
    with pytest.raises(RuntimeError, match="bubblewrap"):
        conversion._sandbox_command(sys.executable, tmp_path, "detect")


def test_conversion_sandbox_has_no_network_or_host_root(monkeypatch, tmp_path):
    monkeypatch.setattr(conversion.shutil, "which", lambda _: "/usr/bin/bwrap")
    command = conversion._sandbox_command(sys.executable, tmp_path, "detect")
    assert "--unshare-all" in command
    assert "--share-net" not in command
    assert "--cap-drop" in command
    assert command[command.index("--bind") + 1] == str(tmp_path)
    assert "/" not in command


def test_inspection_requires_matching_task(tmp_path):
    (tmp_path / "inspection.json").write_text('{"task":"classify"}')
    with pytest.raises(RuntimeError, match="task"):
        conversion._read_inspection(tmp_path, "detect")


def test_inspection_rejects_symbolic_links(tmp_path):
    target = tmp_path / "report.json"
    target.write_text('{"task":"detect"}')
    (tmp_path / "inspection.json").symlink_to(target)
    with pytest.raises(RuntimeError, match="inspection"):
        conversion._read_inspection(tmp_path, "detect")


@pytest.mark.asyncio
async def test_failed_conversion_clears_deleted_checkpoint_references():
    db = SimpleNamespace(execute=AsyncMock(return_value=Mock()))
    await repository.finish_conversion(
        db,
        version=SimpleNamespace(id="version"),
        source_key="source.pt",
        status="conversion_failed",
    )
    statement = db.execute.await_args.args[0]
    values = statement.compile(dialect=postgresql.dialect()).params
    assert values["checkpoint_storage_key"] is None
    assert values["checkpoint_checksum"] is None
    assert values["is_inference_only"] is True
    assert values["checkpoint_metadata_json"]["inspection_status"] == "failed"


def test_training_publishes_separate_checksummed_checkpoint(tmp_path):
    model = tmp_path / "model.onnx"
    model.write_bytes(b"onnx")
    (tmp_path / "source.pt").write_bytes(b"checkpoint")
    storage = Mock()
    result = providers._publish_export(
        storage,
        "job",
        SimpleNamespace(checksum="snapshot"),
        {"onnx_path": str(model), "metrics": {}, "seed": 1, "dependencies": {}},
        "",
        "",
        output_dir=tmp_path,
        max_output_bytes=1024,
        attempt_count=2,
    )
    checkpoint = result.portable_export["checkpoint"]
    assert checkpoint["storage_key"] != result.export_storage_key
    assert checkpoint["checksum"] == hashlib.sha256(b"checkpoint").hexdigest()
    assert checkpoint["size_bytes"] == len(b"checkpoint")
    assert storage.upload_bytes_sync.call_count == 2


def test_failed_checkpoint_upload_compensates_inference_upload(tmp_path):
    model = tmp_path / "model.onnx"
    model.write_bytes(b"onnx")
    (tmp_path / "source.pt").write_bytes(b"checkpoint")
    storage = Mock()
    storage.upload_bytes_sync.side_effect = [None, RuntimeError("storage unavailable")]
    with pytest.raises(RuntimeError, match="storage unavailable"):
        providers._publish_export(
            storage,
            "job",
            SimpleNamespace(checksum="snapshot"),
            {"onnx_path": str(model), "metrics": {}, "seed": 1, "dependencies": {}},
            "",
            "",
            output_dir=tmp_path,
            max_output_bytes=1024,
        )
    assert {call.args[0] for call in storage.delete_object_sync.call_args_list} == {
        "crystal/training/job/model.onnx",
        "crystal/training/job/model-checkpoint.pt",
    }
