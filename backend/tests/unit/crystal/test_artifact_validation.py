"""Exercise the actual validator child, including enforced OS resource limits."""

import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest
from backend.modules.crystal.model_registry import validation
from backend.modules.crystal.model_registry.artifact_validator import _infer_signature
from backend.modules.crystal.model_registry.schemas import parse_model_inference_metadata

ROOT = Path(__file__).resolve().parents[4] / "tests/fixtures/crystal/onnx_v1"
FIXTURES = json.loads((ROOT / "manifest.json").read_text())["fixtures"]


@pytest.mark.parametrize("fixture", FIXTURES, ids=lambda item: item["file"])
def test_real_validator_accepts_supported_reference_signatures(fixture):
    result = validation.validate_onnx_artifact_isolated(
        (ROOT / fixture["file"]).read_bytes(),
        metadata=fixture["metadata"],
    )
    assert result.valid, result.error
    isolation = result.details["isolation"]
    assert isolation["pid"] != os.getpid()
    assert isolation["python_isolated"] == 1
    assert isolation["cpu_seconds"] == 10
    assert isolation["address_space_bytes"] == 2 * 1024**3
    assert isolation["file_bytes"] == 64 * 1024
    assert isolation["core_bytes"] == 0


@pytest.mark.parametrize("data", [b"", b"not an ONNX file", b"\x80\x04malicious pickle"])
def test_corrupt_artifacts_never_validate(data):
    assert not validation.validate_onnx_artifact_isolated(data).valid


def test_signature_must_match_declared_dimensions_and_output():
    artifact = (ROOT / "rgb_probe.onnx").read_bytes()
    for metadata in [
        {"output_format": "nms_free", "input_width": 16},
        {"output_format": "nms_free", "output_name": "missing"},
        {"output_format": "yolo_v8", "class_names": ["a", "b", "c"]},
    ]:
        result = validation.validate_onnx_artifact_isolated(artifact, metadata=metadata)
        assert not result.valid


def altered_child(tmp_path, monkeypatch, old, new):
    source = validation._VALIDATOR_SCRIPT.read_text()
    assert old in source
    script = tmp_path / "validator.py"
    script.write_text(source.replace(old, new))
    monkeypatch.setattr(validation, "_VALIDATOR_SCRIPT", script)


def test_limits_setup_failure_is_fail_closed(tmp_path, monkeypatch):
    altered_child(
        tmp_path,
        monkeypatch,
        "resource.setrlimit(number, (maximum, maximum))",
        "raise OSError('unavailable')",
    )
    result = validation.validate_onnx_artifact_isolated((ROOT / "rgb_probe.onnx").read_bytes())
    assert not result.valid and "resource limits" in result.error


def test_missing_onnx_runtime_is_fail_closed(tmp_path, monkeypatch):
    altered_child(
        tmp_path,
        monkeypatch,
        "    import onnxruntime as ort",
        "    raise ImportError('test missing dependency')\n    import onnxruntime as ort",
    )
    result = validation.validate_onnx_artifact_isolated((ROOT / "rgb_probe.onnx").read_bytes())
    assert not result.valid and "ONNX Runtime is required" in result.error


def test_real_wall_timeout_kills_validator(tmp_path, monkeypatch):
    script = tmp_path / "sleeping_validator.py"
    script.write_text("import time; time.sleep(10)")
    monkeypatch.setattr(validation, "_VALIDATOR_SCRIPT", script)
    result = validation.validate_onnx_artifact_isolated(b"fixture", timeout_seconds=0.1)
    assert not result.valid and "timed out" in result.error


def test_real_address_space_limit_prevents_oversized_allocation(tmp_path, monkeypatch):
    altered_child(
        tmp_path,
        monkeypatch,
        "details = validate(Path(sys.argv[1]), json.loads(sys.argv[2]))",
        "details = bytearray(3 * 1024**3)",
    )
    result = validation.validate_onnx_artifact_isolated(b"fixture")
    assert not result.valid


def test_real_cpu_limit_terminates_busy_child(tmp_path, monkeypatch):
    altered_child(tmp_path, monkeypatch, "(resource.RLIMIT_CPU, 10)", "(resource.RLIMIT_CPU, 1)")
    script = validation._VALIDATOR_SCRIPT
    script.write_text(
        script.read_text().replace(
            "details = validate(Path(sys.argv[1]), json.loads(sys.argv[2]))",
            "exec('while True: pass')",
        )
    )
    result = validation.validate_onnx_artifact_isolated(b"fixture", timeout_seconds=4)
    assert not result.valid and "validator failed" in result.error


def test_child_does_not_inherit_application_credentials(tmp_path, monkeypatch):
    script = tmp_path / "environment_probe.py"
    script.write_text(
        "import json, os; print(json.dumps({'valid': True, 'keys': sorted(os.environ)}))"
    )
    monkeypatch.setattr(validation, "_VALIDATOR_SCRIPT", script)
    monkeypatch.setenv("CRYSTAL_TEST_SECRET", "never-forward-this-value")
    result = validation.validate_onnx_artifact_isolated(b"fixture")
    assert result.valid
    assert "CRYSTAL_TEST_SECRET" not in result.details["keys"]


A1_ROOT = (
    Path(__file__).resolve().parents[4]
    / "services/crystal-runtime/tests/fixtures/anomaly_segmentation_v1"
)
A1_MANIFEST = json.loads((A1_ROOT / "manifest.json").read_text())


@pytest.mark.parametrize("fixture", A1_MANIFEST["fixtures"], ids=lambda item: item["file"])
def test_real_validator_accepts_explicit_advanced_signatures(fixture):
    result = validation.validate_onnx_artifact_isolated(
        (A1_ROOT / fixture["file"]).read_bytes(),
        metadata={"task": fixture["task"], "signature": fixture["signature"]},
    )
    assert result.valid, result.error


def test_advanced_metadata_is_typed_and_task_scoped():
    fixture = A1_MANIFEST["fixtures"][0]
    metadata = parse_model_inference_metadata(
        {"task": fixture["task"], "signature": fixture["signature"]}
    )
    assert metadata["task"] == "anomaly"
    assert metadata["signature"]["output_shape"] == [1, 1]
    with pytest.raises(ValueError):
        parse_model_inference_metadata(
            {"task": "anomaly", "signature": A1_MANIFEST["fixtures"][1]["signature"]}
        )


def test_advanced_validator_rejects_missing_or_mismatched_signature():
    fixture = A1_MANIFEST["fixtures"][0]
    artifact = (A1_ROOT / fixture["file"]).read_bytes()
    for metadata in [
        {"task": "anomaly"},
        {"task": "anomaly", "signature": A1_MANIFEST["fixtures"][1]["signature"]},
        {"task": "segmentation", "signature": fixture["signature"]},
    ]:
        result = validation.validate_onnx_artifact_isolated(artifact, metadata=metadata)
        assert not result.valid


@pytest.mark.parametrize("fixture", A1_MANIFEST["fixtures"], ids=lambda item: item["file"])
def test_upload_can_discover_static_advanced_signature(fixture):
    result = validation.validate_onnx_artifact_isolated(
        (A1_ROOT / fixture["file"]).read_bytes(),
        metadata={"task": fixture["task"]},
        infer_signature=True,
    )
    assert result.valid, result.error
    metadata = parse_model_inference_metadata(result.details["metadata"])
    assert metadata["signature"]["input_name"] == fixture["signature"]["input_name"]
    assert metadata["signature"]["output_shape"] == fixture["signature"]["output_shape"]


def test_classification_discovery_preserves_labels_and_normalization():
    metadata = _infer_signature(
        [SimpleNamespace(name="image", shape=[1, 3, 32, 32])],
        [SimpleNamespace(name="classes", shape=[1, 2])],
        {"task": "classification", "class_names": ["good", "scratch"], "std": [1, 1, 1]},
    )
    signature = parse_model_inference_metadata(metadata)["signature"]
    assert signature["num_classes"] == 2
    assert signature["class_names"] == ["good", "scratch"]
    assert signature["std"] == [1, 1, 1]


@pytest.mark.parametrize("names", [["same", "same"], ["", "defect"]])
def test_classification_rejects_ambiguous_names(names):
    with pytest.raises(ValueError, match="unique non-empty"):
        parse_model_inference_metadata(
            {
                "task": "classification",
                "signature": {
                    "input_name": "image",
                    "output_name": "scores",
                    "input_shape": [1, 3, 32, 32],
                    "output_shape": [1, 2],
                    "num_classes": 2,
                    "class_names": names,
                },
            }
        )
