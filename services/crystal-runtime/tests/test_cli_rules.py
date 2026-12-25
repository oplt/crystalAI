"""CLI contract for combined inference and inspection-rule evaluation."""

import json
from pathlib import Path

import cv2
import numpy as np

from crystal_runtime.cli import main as cli_main


def test_cli_evaluates_rules_with_mock_inference(tmp_path: Path, capsys) -> None:
    image_path = tmp_path / "inspection.png"
    cv2.imwrite(str(image_path), np.zeros((64, 64, 3), dtype=np.uint8))
    rules = [{"type": "object_presence", "class_name": "class_0"}]

    exit_code = cli_main(
        [
            "--image",
            str(image_path),
            "--provider",
            "mock",
            "--rules",
            json.dumps(rules),
        ]
    )

    assert exit_code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["rule_evaluation"]["decision"] == "PASS"
    assert payload["rule_evaluation"]["results"][0]["passed"] is True


def test_cli_rules_see_detections_below_global_threshold(tmp_path: Path, capsys) -> None:
    image_path = tmp_path / "threshold.png"
    cv2.imwrite(str(image_path), np.zeros((64, 64, 3), dtype=np.uint8))
    rules = [
        {
            "type": "object_absence",
            "class_name": "class_1",
            "min_confidence": 0.5,
        }
    ]

    exit_code = cli_main(
        [
            "--image",
            str(image_path),
            "--provider",
            "mock",
            "--confidence",
            "0.9",
            "--rules",
            json.dumps(rules),
        ]
    )

    assert exit_code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["rule_evaluation"]["decision"] == "FAIL"
    assert all(item["class_name"] != "class_1" for item in payload["detections"])


def test_cli_rules_are_not_limited_by_output_detection_cap(tmp_path: Path, capsys) -> None:
    image_path = tmp_path / "cap.png"
    cv2.imwrite(str(image_path), np.zeros((64, 64, 3), dtype=np.uint8))
    rules = [{"type": "object_count", "class_name": "class_1", "expected_count": 1}]

    exit_code = cli_main(
        [
            "--image",
            str(image_path),
            "--provider",
            "mock",
            "--max-detections",
            "1",
            "--rules",
            json.dumps(rules),
        ]
    )

    assert exit_code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["rule_evaluation"]["decision"] == "PASS"
    assert len(payload["detections"]) == 1
