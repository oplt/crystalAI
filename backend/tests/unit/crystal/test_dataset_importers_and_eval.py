"""Tests for reproducible dataset importers, leakage validation, and evaluation reports."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest
from backend.modules.crystal.datasets.importers import (
    import_anomaly_folder_dataset,
    import_detection_mot_dataset,
)
from backend.modules.crystal.datasets.service import build_import_snapshot
from backend.modules.crystal.evaluation import (
    EvaluationArtifactLink,
    PromotionPolicy,
    compute_anomaly_metrics,
    compute_detection_metrics,
    compute_operational_rates,
    compute_segmentation_metrics,
    compute_tracking_metrics,
    evaluate_promotion_policy,
    run_evaluation,
)
from backend.modules.crystal.training.dataset_validation import validate_training_snapshot
from backend.workers.crystal.evaluation import execute_evaluation_job


def _create_anomaly_fixture(root: Path) -> Path:
    (root / "train" / "good").mkdir(parents=True)
    (root / "test" / "good").mkdir(parents=True)
    (root / "test" / "scratch").mkdir(parents=True)
    (root / "ground_truth" / "scratch").mkdir(parents=True)
    (root / "train" / "good" / "000.png").write_bytes(b"train-good-0")
    (root / "train" / "good" / "001.png").write_bytes(b"train-good-1")
    (root / "train" / "good" / "002.png").write_bytes(b"train-good-2")
    (root / "train" / "good" / "003.png").write_bytes(b"train-good-3")
    (root / "train" / "good" / "004.png").write_bytes(b"train-good-4")
    (root / "test" / "good" / "010.png").write_bytes(b"test-good-0")
    (root / "test" / "scratch" / "020.png").write_bytes(b"test-scratch-0")
    (root / "ground_truth" / "scratch" / "020_mask.png").write_bytes(b"mask-bytes-0")
    return root


def _create_mot_fixture(root: Path) -> Path:
    for seq_idx, seq_name in enumerate(("seq-a", "seq-b", "seq-c")):
        seq_dir = root / seq_name
        (seq_dir / "img1").mkdir(parents=True)
        (seq_dir / "gt").mkdir(parents=True)
        (seq_dir / "seqinfo.ini").write_text(
            "[Sequence]\nimWidth=100\nimHeight=100\n", encoding="utf-8"
        )
        (seq_dir / "img1" / "000001.png").write_bytes(f"{seq_name}-f1-{seq_idx}".encode())
        (seq_dir / "img1" / "000002.png").write_bytes(f"{seq_name}-f2-{seq_idx}".encode())
        # frame, track_id, left, top, width, height, conf, class_id(1-based), vis
        (seq_dir / "gt" / "gt.txt").write_text(
            "1,7,10,20,30,40,1,1,1.0\n2,7,12,22,30,40,1,1,0.9\n",
            encoding="utf-8",
        )
    return root


def test_anomaly_round_trip_preserves_masks_provenance_and_license(tmp_path: Path) -> None:
    dataset_dir = _create_anomaly_fixture(tmp_path / "bottle")
    result = import_anomaly_folder_dataset(
        dataset_dir,
        source_name="authorized-local-bottle",
        license_metadata={"spdx": "CC-BY-NC-SA-4.0", "authorized": True},
        seed=7,
        train_ratio_within_source_train=0.6,
    )
    assert result.task_type == "anomaly"
    assert result.annotation_format == "anomaly_mask"
    assert result.conversion_report.manufacturing_accuracy_proof is False
    assert result.license_metadata["spdx"] == "CC-BY-NC-SA-4.0"

    test_items = [item for item in result.items if item.split_provenance == "source_test_holdout"]
    assert len(test_items) == 2
    assert all(item.split == "test" and item.held_out_benchmark for item in test_items)
    scratch = next(item for item in test_items if item.annotations[0]["is_anomaly"])
    assert scratch.annotations[0]["mask"] is not None
    assert scratch.annotations[0]["mask"]["relative_path"] == "ground_truth/scratch/020_mask.png"

    manifest, checksum = build_import_snapshot(result, seed=7)
    assert manifest["task_type"] == "anomaly"
    assert len(checksum) == 64


def test_mvtec_import_reserves_normal_calibration_images(tmp_path: Path) -> None:
    result = import_anomaly_folder_dataset(
        _create_anomaly_fixture(tmp_path / "bottle"),
        source_name="fixture",
        license_metadata={},
    )
    assert result.to_manifest()["counts"]["validation"] >= 2
    assert result.to_manifest()["counts"]["train"] >= 1


def test_mot_round_trip_preserves_coordinates_and_splits_by_sequence(tmp_path: Path) -> None:
    dataset_dir = _create_mot_fixture(tmp_path / "mot")
    result = import_detection_mot_dataset(
        dataset_dir,
        source_name="authorized-local-mot",
        license_metadata={"license": "internal-test"},
        class_names=["defect"],
        seed=42,
        held_out_sequences={"seq-c"},
    )
    assert result.task_type == "mot_tracking"
    assert result.annotation_format == "mot"
    # Frames of each sequence must never be split across partitions.
    splits_by_seq: dict[str, set[str]] = {}
    for item in result.items:
        splits_by_seq.setdefault(item.sequence_key, set()).add(item.split)
    assert all(len(splits) == 1 for splits in splits_by_seq.values())
    assert splits_by_seq["seq-c"] == {"test"}

    # Verify exact box coordinate round-trip for frame 1: left=10,top=20,w=30,h=40 on 100x100.
    seq_c_f1 = next(
        item
        for item in result.items
        if item.sequence_key == "seq-c" and item.metadata["frame_index"] == 1
    )
    ann = seq_c_f1.annotations[0]
    assert ann["track_id"] == 7
    assert ann["bbox_px"] == {"left": 9.0, "top": 19.0, "width": 30.0, "height": 40.0}
    assert ann["x"] == pytest.approx(0.24)
    assert ann["y"] == pytest.approx(0.39)
    assert ann["width"] == pytest.approx(0.30)
    assert ann["height"] == pytest.approx(0.40)


def test_validation_rejects_cross_split_leakage_and_held_out_test_in_train() -> None:
    base_manifest = {
        "task_type": "detection",
        "classes": [{"id": 0, "name": "scratch"}],
        "items": [
            {
                "sequence_key": "run-1",
                "split": "train",
                "checksum": "dup-checksum",
                "annotation_format": "yolo",
                "annotations": [{"class_id": 0, "x": 0.5, "y": 0.5, "width": 0.2, "height": 0.2}],
            },
            {
                "sequence_key": "run-2",
                "split": "validation",
                "checksum": "dup-checksum",
                "annotation_format": "yolo",
                "annotations": [{"class_id": 0, "x": 0.5, "y": 0.5, "width": 0.2, "height": 0.2}],
            },
            {
                "sequence_key": "run-3",
                "split": "test",
                "checksum": "unique-3",
                "annotation_format": "yolo",
                "annotations": [{"class_id": 0, "x": 0.5, "y": 0.5, "width": 0.2, "height": 0.2}],
            },
        ],
    }
    digest = hashlib.sha256(
        json.dumps(base_manifest, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    with pytest.raises(ValueError, match="leakage"):
        validate_training_snapshot(base_manifest, digest)

    # Held-out benchmark test label placed in train must be rejected.
    holdout_manifest = {
        "task_type": "detection",
        "classes": [{"id": 0, "name": "scratch"}],
        "items": [
            {
                "sequence_key": "run-1",
                "split": "train",
                "checksum": "c1",
                "held_out_benchmark": True,
                "annotation_format": "yolo",
                "annotations": [{"class_id": 0, "x": 0.5, "y": 0.5, "width": 0.2, "height": 0.2}],
            },
        ],
    }
    digest2 = hashlib.sha256(
        json.dumps(holdout_manifest, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    with pytest.raises(ValueError, match="Held-out benchmark"):
        validate_training_snapshot(holdout_manifest, digest2)


def test_per_task_evaluation_metrics_and_operational_rates() -> None:
    det = compute_detection_metrics(
        gt_boxes=[{"class_id": 0, "x": 0.5, "y": 0.5, "width": 0.2, "height": 0.2}],
        pred_boxes=[{"class_id": 0, "x": 0.5, "y": 0.5, "width": 0.2, "height": 0.2, "score": 0.9}],
    )
    assert det.ap50 == pytest.approx(1.0)
    assert det.recall == pytest.approx(1.0)

    anom = compute_anomaly_metrics(
        image_labels=[0, 0, 1, 1],
        image_scores=[0.1, 0.2, 0.8, 0.9],
        gt_pixel_mask=[0, 1, 1, 0],
        pred_pixel_mask=[0, 1, 0, 0],
    )
    assert anom.image_auroc == pytest.approx(1.0)
    assert anom.image_f1 == pytest.approx(1.0)
    assert anom.pixel_iou == pytest.approx(0.5)
    assert anom.pixel_dice == pytest.approx(2.0 / 3.0)

    seg = compute_segmentation_metrics(gt_mask=[1, 1, 0, 0], pred_mask=[1, 0, 1, 0])
    assert seg.mean_iou == pytest.approx(1.0 / 3.0)
    assert seg.mean_dice == pytest.approx(0.5)
    assert seg.pixel_accuracy == pytest.approx(0.5)

    trk = compute_tracking_metrics(
        gt_matches=9, false_positives=1, misses=1, id_switches=1, total_gt=10, total_pred=10
    )
    assert trk.mota == pytest.approx(0.7)
    assert trk.id_switches == 1
    assert trk.idf1 == pytest.approx(0.9)
    assert trk.counting_error == 2

    ops = compute_operational_rates(
        ground_truth_pass=[True, True, False, False],
        predicted_pass=[True, False, True, False],
    )
    assert ops.false_accept_rate == pytest.approx(0.5)
    assert ops.false_reject_rate == pytest.approx(0.5)

    ops_empty = compute_operational_rates(ground_truth_pass=[], predicted_pass=[])
    assert ops_empty.false_accept_rate is None
    assert ops_empty.false_reject_rate is None


def test_reproducible_evaluation_and_promotion_policy() -> None:
    link = EvaluationArtifactLink(
        model_version_id="mv-1",
        model_checksum="a" * 64,
        dataset_version_id="dv-1",
        dataset_checksum="b" * 64,
        task_type="detection",
        seed=42,
    )
    inputs = {
        "gt_boxes": [{"class_id": 0, "x": 0.5, "y": 0.5, "width": 0.2, "height": 0.2}],
        "pred_boxes": [
            {"class_id": 0, "x": 0.5, "y": 0.5, "width": 0.2, "height": 0.2, "score": 0.9}
        ],
        "ground_truth_pass": [True, False],
        "predicted_pass": [True, False],
    }
    first = run_evaluation(link=link, inputs=inputs)
    second = run_evaluation(link=link, inputs=inputs)
    assert first.report_checksum == second.report_checksum
    assert first.manufacturing_accuracy_proof is False
    assert first.metadata["dataset_version_id"] == "dv-1"
    assert first.metadata["split"] == "test"
    assert first.metadata["hota_supported"] is False

    policy = PromotionPolicy(
        require_held_out=True,
        expected_model_checksum="a" * 64,
        expected_dataset_checksum="b" * 64,
        min_detection_ap50=0.9,
        min_detection_recall=0.9,
        max_false_accept_rate=0.05,
    )
    assert evaluate_promotion_policy(None, policy).approved is False
    assert evaluate_promotion_policy(first, policy).approved is True

    fixture_report = run_evaluation(link=link, inputs=inputs, evidence_kind="software_test_fixture")
    assert evaluate_promotion_policy(fixture_report, policy).approved is False

    worker_out = execute_evaluation_job(
        link_payload=link.model_dump(mode="json"),
        inputs=inputs,
        policy_payload=policy.model_dump(mode="json"),
    )
    assert worker_out["promotion"]["approved"] is True
    assert worker_out["report"]["report_checksum"] == first.report_checksum
