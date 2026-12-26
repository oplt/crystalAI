"""Focused tests for isolated trainer subprocess draining, reaping, bounds, and ONNX eval."""

from __future__ import annotations

import hashlib
import os
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from backend.modules.crystal.model_registry.schemas import (
    parse_model_inference_metadata,
    parse_training_provenance,
)
from backend.modules.crystal.training import local_trainer, providers


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    stat_path = Path(f"/proc/{pid}/stat")
    if stat_path.is_file():
        parts = stat_path.read_text(encoding="utf-8", errors="ignore").split()
        if len(parts) > 2 and parts[2] == "Z":
            return False
    return True


def _wait_gone(pid: int, timeout: float = 3.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not _pid_alive(pid):
            return True
        time.sleep(0.05)
    return not _pid_alive(pid)


def test_training_seed_is_set_before_starting_python(tmp_path: Path, monkeypatch) -> None:
    captured = {}

    def fake_popen(args, **kwargs):
        captured["args"] = args
        captured["kwargs"] = kwargs
        return SimpleNamespace()

    monkeypatch.setattr(providers.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(providers.settings, "CRYSTAL_TRAINING_WEIGHTS_DIR", "")

    providers._start_training(
        tmp_path,
        tmp_path / "data.yaml",
        tmp_path / "output",
        tmp_path / "result.json",
        {"seed": 123},
        max_memory_bytes=1024,
    )

    assert captured["kwargs"]["env"]["PYTHONHASHSEED"] == "123"


def test_large_log_child_does_not_deadlock(tmp_path: Path) -> None:
    result_path = tmp_path / "result.json"
    output_dir = tmp_path / "output"
    output_dir.mkdir()
    script = (
        "import json, sys; "
        "chunk = 'X' * 4096 + '\\n'; "
        "[sys.stdout.write(chunk) for _ in range(300)]; "
        "[sys.stderr.write(chunk) for _ in range(300)]; "
        "sys.stdout.flush(); sys.stderr.flush(); "
        f"open({str(result_path)!r}, 'w').write(json.dumps({{'ok': True}}))"
    )
    proc = subprocess.Popen(  # noqa: S603 - fixed local python test command
        [sys.executable, "-c", script],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=False,
        start_new_session=True,
    )
    payload, stdout, stderr = providers._wait_training(
        proc,
        result_path,
        cancel_check=None,
        timeout_seconds=15,
        output_dir=output_dir,
        max_output_bytes=1024 * 1024,
        max_log_bytes=16 * 1024,
    )
    assert payload == {"ok": True}
    assert len(stdout.encode("utf-8")) <= 8 * 1024
    assert len(stderr.encode("utf-8")) <= 8 * 1024
    assert proc.returncode == 0


def test_cancellation_reaps_child_and_grandchild(tmp_path: Path) -> None:
    pid_file = tmp_path / "grandchild.pid"
    result_path = tmp_path / "result.json"
    script = (
        "import subprocess, sys, time; "
        f"gc = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']); "
        f"open({str(pid_file)!r}, 'w').write(str(gc.pid)); "
        "time.sleep(60)"
    )
    proc = subprocess.Popen(  # noqa: S603 - fixed local python test command
        [sys.executable, "-c", script],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=False,
        start_new_session=True,
    )
    deadline = time.monotonic() + 5.0
    while not pid_file.is_file() and time.monotonic() < deadline:
        time.sleep(0.05)
    assert pid_file.is_file()
    grandchild_pid = int(pid_file.read_text(encoding="utf-8").strip())

    with pytest.raises(RuntimeError, match="cancelled"):
        providers._wait_training(
            proc,
            result_path,
            cancel_check=lambda: True,
            timeout_seconds=10,
        )

    assert _wait_gone(proc.pid)
    assert _wait_gone(grandchild_pid)


def test_timeout_reaps_child_and_grandchild(tmp_path: Path) -> None:
    pid_file = tmp_path / "grandchild.pid"
    result_path = tmp_path / "result.json"
    script = (
        "import subprocess, sys, time; "
        f"gc = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']); "
        f"open({str(pid_file)!r}, 'w').write(str(gc.pid)); "
        "time.sleep(60)"
    )
    proc = subprocess.Popen(  # noqa: S603 - fixed local python test command
        [sys.executable, "-c", script],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=False,
        start_new_session=True,
    )
    deadline = time.monotonic() + 5.0
    while not pid_file.is_file() and time.monotonic() < deadline:
        time.sleep(0.05)
    assert pid_file.is_file()
    grandchild_pid = int(pid_file.read_text(encoding="utf-8").strip())

    with pytest.raises(TimeoutError, match="timeout"):
        providers._wait_training(
            proc,
            result_path,
            cancel_check=None,
            timeout_seconds=1,
        )

    assert _wait_gone(proc.pid)
    assert _wait_gone(grandchild_pid)


def test_exception_in_cancel_check_still_reaps_child(tmp_path: Path) -> None:
    result_path = tmp_path / "result.json"
    proc = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(60)"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=False,
        start_new_session=True,
    )

    def boom() -> bool:
        raise ValueError("cancel check blew up")

    with pytest.raises(ValueError, match="cancel check blew up"):
        providers._wait_training(
            proc,
            result_path,
            cancel_check=boom,
            timeout_seconds=10,
        )

    assert _wait_gone(proc.pid)


def test_output_byte_limit_stops_child(tmp_path: Path) -> None:
    output_dir = tmp_path / "output"
    output_dir.mkdir()
    result_path = tmp_path / "result.json"
    out_file = output_dir / "blob.bin"
    script = f"open({str(out_file)!r}, 'wb').write(b'A' * 65536); import time; time.sleep(60)"
    proc = subprocess.Popen(  # noqa: S603 - fixed local python test command
        [sys.executable, "-c", script],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=False,
        start_new_session=True,
    )
    with pytest.raises(RuntimeError, match="output byte limit"):
        providers._wait_training(
            proc,
            result_path,
            cancel_check=None,
            timeout_seconds=10,
            output_dir=output_dir,
            max_output_bytes=1024,
        )
    assert _wait_gone(proc.pid)


def test_input_byte_limit_rejects_oversized_snapshot(tmp_path: Path, monkeypatch) -> None:
    image_bytes = b"x" * 2048
    storage_key = "crystal/test/frame.png"
    storage_root = tmp_path / "storage"
    target = storage_root / storage_key
    target.parent.mkdir(parents=True)
    target.write_bytes(image_bytes)
    monkeypatch.setattr(providers.settings, "STORAGE_LOCAL_ROOT", str(storage_root))
    fake_storage = SimpleNamespace(is_configured=False)
    manifest = {
        "classes": [{"id": 0, "name": "defect"}],
        "items": [
            {
                "storage_key": storage_key,
                "checksum": hashlib.sha256(image_bytes).hexdigest(),
                "split": "train",
                "annotations": [{"class_id": 0, "x": 0.5, "y": 0.5, "width": 0.2, "height": 0.2}],
            }
        ],
    }
    with pytest.raises(ValueError, match="input byte limit"):
        providers._write_snapshot(
            tmp_path / "job",
            manifest,
            fake_storage,
            max_input_bytes=1024,
        )


def test_concurrency_slot_limits_cpu_and_gpu_separately() -> None:
    with providers._acquire_device_slot("cpu", max_cpu_concurrency=1, max_gpu_concurrency=1):
        with (
            pytest.raises(RuntimeError, match="CPU concurrency limit"),
            providers._acquire_device_slot("cpu", max_cpu_concurrency=1, max_gpu_concurrency=1),
        ):
            pass
        # GPU slot remains independent of CPU slot.
        with (
            providers._acquire_device_slot("cuda:0", max_cpu_concurrency=1, max_gpu_concurrency=1),
            pytest.raises(RuntimeError, match="GPU concurrency limit"),
            providers._acquire_device_slot("cuda:1", max_cpu_concurrency=1, max_gpu_concurrency=1),
        ):
            pass


def test_export_path_escape_and_symlink_rejected(tmp_path: Path) -> None:
    output_dir = tmp_path / "output"
    output_dir.mkdir()
    outside = tmp_path / "outside.onnx"
    outside.write_bytes(b"fake-onnx")

    with pytest.raises(RuntimeError, match="escapes"):
        providers._resolve_export_path(output_dir, str(outside), max_output_bytes=1024)

    with pytest.raises(RuntimeError, match="escapes"):
        providers._resolve_export_path(output_dir, "../outside.onnx", max_output_bytes=1024)

    escape_link = output_dir / "link.onnx"
    escape_link.symlink_to(outside)
    with pytest.raises(RuntimeError, match="escapes"):
        providers._resolve_export_path(output_dir, str(escape_link), max_output_bytes=1024)

    valid = output_dir / "model.onnx"
    valid.write_bytes(b"valid-onnx")
    resolved = providers._resolve_export_path(output_dir, str(valid), max_output_bytes=1024)
    assert resolved == valid.resolve()


def test_absent_gpu_fails_visibly() -> None:
    fake_torch_no_cuda = SimpleNamespace(
        cuda=SimpleNamespace(is_available=lambda: False, device_count=lambda: 0)
    )
    with pytest.raises(RuntimeError, match=r"cuda:0.*unavailable"):
        local_trainer._validate_requested_device("cuda:0", fake_torch_no_cuda)

    fake_torch_one_gpu = SimpleNamespace(
        cuda=SimpleNamespace(is_available=lambda: True, device_count=lambda: 1)
    )
    local_trainer._validate_requested_device("cuda:0", fake_torch_one_gpu)
    with pytest.raises(RuntimeError, match=r"cuda:2.*unavailable"):
        local_trainer._validate_requested_device("cuda:2", fake_torch_one_gpu)


def test_subprocess_error_detail_is_surfaced(tmp_path: Path) -> None:
    result_path = tmp_path / "result.json"
    err_msg = "Requested CUDA device 'cuda:0' is unavailable: no GPU detected on this host."
    script = (
        "import json, sys; "
        f"open({str(result_path)!r}, 'w').write(json.dumps({{'error': {err_msg!r}}})); "
        "sys.exit(3)"
    )
    proc = subprocess.Popen(  # noqa: S603 - fixed local python test command
        [sys.executable, "-c", script],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=False,
        start_new_session=True,
    )
    with pytest.raises(RuntimeError, match="cuda:0"):
        providers._wait_training(proc, result_path, cancel_check=None, timeout_seconds=10)


def test_missing_preinstalled_base_weight_fails_without_download(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setenv("CRYSTAL_TRAINING_WEIGHTS_DIR", str(tmp_path))
    with pytest.raises(RuntimeError, match="implicit internet downloads are disabled"):
        local_trainer._resolve_base_model_path("yolo11n.pt")


def test_onnx_evaluation_is_primary_test_metric() -> None:
    pytorch_metrics = SimpleNamespace(box=SimpleNamespace(map50=0.90, map=0.80, mp=0.88, mr=0.85))
    onnx_metrics = SimpleNamespace(box=SimpleNamespace(map50=0.86, map=0.76, mp=0.84, mr=0.81))
    held_out = local_trainer._held_out_metrics(pytorch_metrics, onnx_metrics)
    assert held_out["test"]["map50"] == 0.86
    assert held_out["onnx_test"]["map50"] == 0.86
    assert held_out["pytorch_test"]["map50"] == 0.90


def test_metadata_and_provenance_survive_validation() -> None:
    metadata = parse_model_inference_metadata(
        {
            "task": "object_detection",
            "input_width": 640,
            "input_height": 640,
            "class_names": ["dent", "scratch"],
        }
    )
    provenance = parse_training_provenance(
        {
            "job_id": "job-123",
            "provider": "local",
            "dataset_version_checksum": "a" * 64,
            "seed": 42,
            "dependency_versions": {
                "python": "3.12.16",
                "torch": "2.16.0+cpu",
                "ultralytics": "8.4.261",
                "onnx": "1.24.0",
            },
            "held_out_evaluation": {
                "map50": 0.86,
                "map50_95": 0.76,
                "precision": 0.84,
                "recall": 0.81,
            },
        }
    )
    assert metadata["class_names"] == ["dent", "scratch"]
    assert provenance["job_id"] == "job-123"
    assert provenance["dependency_versions"]["onnx"] == "1.24.0"
    assert provenance["held_out_evaluation"]["map50"] == 0.86


def test_trainer_artifacts_exist_and_backend_excludes_torch() -> None:
    repo_root = Path(__file__).resolve().parents[4]
    assert (repo_root / "services/crystal-training/pyproject.toml").is_file()
    assert (repo_root / "services/crystal-training/uv.lock").is_file()
    assert (repo_root / "services/crystal-training/Dockerfile").is_file()
    backend_pyproject = (repo_root / "backend/pyproject.toml").read_text(encoding="utf-8")
    assert '"torch==' not in backend_pyproject
    assert '"ultralytics' not in backend_pyproject
