"""One-shot versus persistent runtime parity tests.

Verifies the persistent IPC server produces the same decision, detections and
lineage as the one-shot pipeline path used by the CLI, within a numerical
tolerance. Both paths share preprocessing, inference and rule evaluation; this
test locks that equivalence in place.
"""

import asyncio
import base64
import hashlib
import json
import os
import struct

import cv2
import numpy as np
import pytest

from crystal_runtime.config import ModelMetadata, RuntimeConfig
from crystal_runtime.contracts import ImageFrame
from crystal_runtime.inference import MockInferenceProvider
from crystal_runtime.postprocessing.detection import postprocess_detections
from crystal_runtime.preprocessing.opencv import preprocess_image
from crystal_runtime.rules.base import InspectionRuleConfig
from crystal_runtime.rules.evaluator import RuleEvaluator
from crystal_runtime.server import PersistentRuntimeServer

METADATA = ModelMetadata(
    model_id="model-1",
    model_version="v1",
    input_width=64,
    input_height=64,
    class_names=["cap", "scratch"],
)

RULES = [
    {"type": "object_presence", "class_name": "cap", "min_confidence": 0.8},
    {"type": "object_absence", "class_name": "scratch"},
]


def _write_png(path) -> str:
    image = np.full((32, 32, 3), 128, dtype=np.uint8)
    cv2.imwrite(str(path), image)
    return str(path)


def _image_array(path) -> np.ndarray:
    return cv2.imread(path)


def _one_shot(image_path, rules):
    provider = MockInferenceProvider(metadata=METADATA)
    provider.load("")
    try:
        image_array = _image_array(image_path)
        frame = ImageFrame(
            source="one-shot",
            image=image_array,
            width=image_array.shape[1],
            height=image_array.shape[0],
            channels=3,
        )
        preprocessed = preprocess_image(frame, METADATA)
        inference_result = provider.predict(preprocessed.tensor)
        detections = postprocess_detections(
            inference_result=inference_result,
            model_meta=METADATA,
            preprocess_meta=preprocessed.metadata,
            confidence_threshold=0.25,
            iou_threshold=0.45,
            max_detections=100,
        )
        rule_candidates = postprocess_detections(
            inference_result=inference_result,
            model_meta=METADATA,
            preprocess_meta=preprocessed.metadata,
            confidence_threshold=0.0,
            iou_threshold=0.45,
            max_detections=None,
        )
        decision = RuleEvaluator(
            [InspectionRuleConfig.model_validate(rule) for rule in rules]
        ).evaluate(rule_candidates if rules else detections)
    finally:
        provider.close()
    return detections, decision


def _server_request(image_bytes, rules, attempt_generation=1):
    return {
        "request_id": "req-parity",
        "inspection_id": "insp-parity",
        "model_version_id": "version-1",
        "model_version": "v1",
        "model_checksum": hashlib.sha256(b"fixture-model").hexdigest(),
        "image_checksum": hashlib.sha256(image_bytes).hexdigest(),
        "image_bytes": base64.b64encode(image_bytes).decode("ascii"),
        "provider": "mock",
        "device": "cpu",
        "options": {
            "input_width": 64,
            "input_height": 64,
            "class_names": ["cap", "scratch"],
            "confidence_threshold": 0.25,
            "iou_threshold": 0.45,
            "max_detections": 100,
        },
        "rules": rules,
        "attempt_generation": attempt_generation,
    }


async def _send(socket_path, request):
    reader, writer = await asyncio.open_unix_connection(socket_path)
    try:
        payload = json.dumps(request).encode("utf-8")
        writer.write(struct.pack("!I", len(payload)) + payload)
        await writer.drain()
        header = await reader.readexactly(4)
        (length,) = struct.unpack("!I", header)
        body = await reader.readexactly(length)
        return json.loads(body)
    finally:
        writer.close()


def _detections_equal(a, b, tol=1e-4):
    if len(a) != len(b):
        return False
    for left, right in zip(a, b):
        if left["class_id"] != right["class_id"] or left["class_name"] != right["class_name"]:
            return False
        if abs(left["confidence"] - right["confidence"]) > tol:
            return False
        if any(abs(x - y) > tol for x, y in zip(left["bbox"], right["bbox"])):
            return False
    return True


def _serialize_detection(detection) -> dict:
    return {
        "class_id": detection.class_id,
        "class_name": detection.class_name,
        "confidence": detection.confidence,
        "bbox": [detection.bbox.x1, detection.bbox.y1, detection.bbox.x2, detection.bbox.y3] if False else [
            detection.bbox.x1, detection.bbox.y1, detection.bbox.x2, detection.bbox.y2
        ],
    }


def test_persistent_server_matches_one_shot_pipeline(tmp_path):
    image_path = _write_png(tmp_path / "image.png")
    image_array = _image_array(image_path)
    image_bytes = cv2.imencode(".png", image_array)[1].tobytes()

    one_shot_detections, one_shot_decision = _one_shot(image_path, RULES)

    server = PersistentRuntimeServer(
        socket_path=str(tmp_path / "runtime.sock"),
        cache_dir=str(tmp_path / "cache"),
        allowed_uid=os.getuid(),
    )
    try:
        asyncio.run(server.start())
        response = asyncio.run(
            _send(str(tmp_path / "runtime.sock"), _server_request(image_bytes, RULES))
        )
    finally:
        asyncio.run(server.stop())

    assert response["accepted"] is True
    assert response["error_code"] is None
    server_detections = [
        {
            "class_id": d["class_id"],
            "class_name": d["class_name"],
            "confidence": d["confidence"],
            "bbox": d["bbox"],
        }
        for d in response["detections"]
    ]
    one_shot_serialized = [_serialize_detection(d) for d in one_shot_detections]
    assert _detections_equal(server_detections, one_shot_serialized), (
        server_detections,
        one_shot_serialized,
    )
    assert response["rule_evaluation"]["decision"] == one_shot_decision.decision.value
    assert response["lineage"]["checksum"] == hashlib.sha256(b"fixture-model").hexdigest()
    assert response["lineage"]["provider"] == "mock"


def test_persistent_server_is_deterministic_across_calls(tmp_path):
    image_path = _write_png(tmp_path / "image2.png")
    image_bytes = cv2.imencode(".png", cv2.imread(image_path))[1].tobytes()
    base = _server_request(image_bytes, [])
    server = PersistentRuntimeServer(
        socket_path=str(tmp_path / "runtime2.sock"),
        cache_dir=str(tmp_path / "cache2"),
        allowed_uid=os.getuid(),
    )
    try:
        asyncio.run(server.start())
        socket_path = str(tmp_path / "runtime2.sock")
        first = asyncio.run(
            _send(socket_path, dict(base, request_id="r1", attempt_generation=1))
        )
        second = asyncio.run(
            _send(socket_path, dict(base, request_id="r2", attempt_generation=2))
        )
    finally:
        asyncio.run(server.stop())

    assert first["accepted"] and second["accepted"]
    assert first["rule_evaluation"] == second["rule_evaluation"]
    assert first["lineage"] == second["lineage"]
    assert first["detections"] == second["detections"]
