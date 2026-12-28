"""Tests for manifest-driven, repeatable CPU rollout workloads."""

import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

from test_compare_cpu import compare_cpu


def test_load_workload_reads_multiple_models_images_and_checksums(tmp_path: Path) -> None:
    model_a = tmp_path / "a.onnx"
    model_b = tmp_path / "b.onnx"
    image_a = tmp_path / "a.png"
    image_b = tmp_path / "b.png"
    metadata_a = tmp_path / "a.json"
    model_a.write_bytes(b"model-a")
    model_b.write_bytes(b"model-b")
    image_a.write_bytes(b"image-a")
    image_b.write_bytes(b"image-b")
    metadata_a.write_text(json.dumps({"input_width": 64}))
    manifest = tmp_path / "workload.json"
    manifest.write_text(
        json.dumps(
            {
                "models": [
                    {
                        "path": "a.onnx",
                        "metadata": "a.json",
                        "model_id": "model-a",
                        "model_version": "v1",
                        "model_version_id": "version-a",
                    },
                    {
                        "path": "b.onnx",
                        "metadata": {"output_format": "nms_free"},
                        "model_id": "model-b",
                        "model_version": "v2",
                        "model_version_id": "version-b",
                        "sha256": hashlib.sha256(b"model-b").hexdigest(),
                    },
                ],
                "images": ["a.png", {"path": "b.png"}],
                "rules": [{"type": "object_absence", "class_name": "scratch"}],
            }
        )
    )

    workload = compare_cpu._load_workload(SimpleNamespace(workload=manifest, rules=None))

    assert [item["model_id"] for item in workload["models"]] == ["model-a", "model-b"]
    assert workload["models"][0]["metadata"] == {"input_width": 64}
    assert workload["models"][1]["sha256"] == hashlib.sha256(b"model-b").hexdigest()
    assert [item["path"] for item in workload["images"]] == [image_a, image_b]
    assert workload["rules"] == [{"type": "object_absence", "class_name": "scratch"}]


def test_request_specs_keep_cold_warm_and_churn_identities_deterministic() -> None:
    workload = {
        "models": [
            {"model_version_id": "version-a"},
            {"model_version_id": "version-b"},
        ],
        "images": [{"path": Path("a.png")}, {"path": Path("b.png")}],
    }

    cold = compare_cpu._request_specs(workload, 4, phase="cold", repetition=1)
    warm = compare_cpu._request_specs(workload, 6, phase="warm", repetition=1)
    churn_workload = {"models": [workload["models"][0]], "images": workload["images"]}
    churn = compare_cpu._request_specs(churn_workload, 6, phase="warm", repetition=1, churn_every=2)

    assert len({item["model_version_id"] for item in cold}) == 4
    assert warm[0]["model_version_id"] == warm[2]["model_version_id"]
    assert warm[0]["model_version_id"] != warm[1]["model_version_id"]
    assert churn[0]["model_version_id"] == churn[1]["model_version_id"]
    assert churn[2]["model_version_id"] != churn[0]["model_version_id"]
    assert [item["image"]["path"] for item in warm[:2]] == [Path("a.png"), Path("b.png")]
    assert warm == compare_cpu._request_specs(workload, 6, phase="warm", repetition=1)
