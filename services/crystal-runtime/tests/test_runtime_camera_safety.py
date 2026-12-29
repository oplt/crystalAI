"""Network boundaries and product-trigger failure behavior."""

import json
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from crystal_runtime.acquisition.rtsp import RTSPCameraSource
from crystal_runtime.communication.api_client import APIError, RuntimeAPIClient
from crystal_runtime.communication.event_publisher import EventPublisher
from crystal_runtime.config import RuntimeConfig
from crystal_runtime.contracts import (
    ImageFrame,
    LatencyMetrics,
    PipelineResult,
    RuntimeEvent,
    RuntimeHealth,
)
from crystal_runtime.exceptions import ImageAcquisitionError, TriggerTimeoutError
from crystal_runtime.pipeline.continuous import ContinuousPipeline
from crystal_runtime.pipeline.frame_buffer import BoundedFrameBuffer


def frame():
    return ImageFrame(
        source="fixture", image=np.zeros((4, 8, 3), dtype=np.uint8), width=8, height=4, channels=3
    )


class Pipeline:
    def __init__(self, delay=0):
        self.delay = delay

    def run_frame(self, _frame, **_kwargs):
        time.sleep(self.delay)
        return PipelineResult(
            source="fixture",
            provider="fixture",
            model_id="test",
            model_version="v1",
            image_width=8,
            image_height=4,
            detections=[],
            inference_time_ms=0,
            latency=LatencyMetrics(),
        )


def event(identity):
    return RuntimeEvent(
        event_id=identity,
        frame_number=1,
        acquired_at="2026-12-26T00:00:00Z",
        result={
            "model_id": "fixture",
            "model_version": "v1",
            "image_width": 8,
            "image_height": 4,
            "detections": [],
        },
        health=RuntimeHealth(status="running"),
    )


@pytest.mark.parametrize(
    "url", ["rtsp://192.168.1.10/live", "rtsp://rebinding.local/live", "rtsp://example.com/live"]
)
def test_unconfined_rtsp_never_opens_or_resolves_any_endpoint(monkeypatch, url):
    def forbidden(*_args, **_kwargs):
        pytest.fail("The default RTSP implementation must not connect or resolve DNS")

    monkeypatch.setattr(cv2, "VideoCapture", forbidden)
    monkeypatch.setattr(socket, "getaddrinfo", forbidden)
    with pytest.raises(ImageAcquisitionError, match="network-confined"):
        RTSPCameraSource(url).open()


@pytest.mark.parametrize("status", [301, 302, 307, 308])
def test_real_control_plane_redirect_never_forwards_a_bearer(status):
    forwarded = []

    class Target(BaseHTTPRequestHandler):
        def do_GET(self):
            forwarded.append(self.headers.get("Authorization"))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"{}")

        do_POST = do_GET

        def log_message(self, *_args):
            pass

    target = ThreadingHTTPServer(("127.0.0.1", 0), Target)

    class Redirect(BaseHTTPRequestHandler):
        def do_POST(self):
            self.send_response(status)
            self.send_header("Location", f"http://127.0.0.1:{target.server_port}/steal")
            self.end_headers()

        def log_message(self, *_args):
            pass

    origin = ThreadingHTTPServer(("127.0.0.1", 0), Redirect)
    workers = [
        threading.Thread(target=server.serve_forever, daemon=True) for server in (origin, target)
    ]
    for worker in workers:
        worker.start()
    try:
        client = RuntimeAPIClient(
            f"http://127.0.0.1:{origin.server_port}", token="test-runtime-token"
        )
        with pytest.raises(APIError) as error:
            client.heartbeat("running", RuntimeHealth())
        assert error.value.status_code == status
        assert forwarded == []
    finally:
        for server in (origin, target):
            server.shutdown()
            server.server_close()
        for worker in workers:
            worker.join(2)


def test_full_durable_buffer_preserves_unacknowledged_events(tmp_path):
    def fail(_event):
        raise APIError("offline", retryable=True)

    publisher = EventPublisher(
        SimpleNamespace(publish_event=fail), buffer_dir=tmp_path, buffer_limit=1
    )
    with pytest.raises(APIError):
        publisher.publish(event("first"))
    with pytest.raises(APIError, match="full"):
        publisher.publish(event("second"))
    paths = list(tmp_path.glob("*.json"))
    assert len(paths) == 1
    assert json.loads(paths[0].read_text())["event_id"] == "first"
    assert paths[0].stat().st_mode & 0o077 == 0


def test_trigger_deadline_never_publishes_a_late_pass():
    published = []
    publisher = SimpleNamespace(
        camera_id="camera",
        publish_result=lambda result, **kwargs: published.append((result, kwargs)),
    )
    pipeline = ContinuousPipeline(
        RuntimeConfig(),
        source=SimpleNamespace(),
        pipeline=Pipeline(0.02),
        event_publisher=publisher,
    )
    try:
        with pytest.raises(TriggerTimeoutError):
            pipeline.trigger(frame(), timeout=0.001)
        pipeline.close()
        assert len(published) == 1
        assert published[0][1]["rule_evaluation"]["decision"] == "ERROR"
        assert pipeline.health.trigger_timeouts == 1
    finally:
        pipeline.close()


def test_pending_trigger_results_are_bounded_and_duplicate_ids_are_idempotent():
    pipeline = ContinuousPipeline(RuntimeConfig(), source=SimpleNamespace(), pipeline=Pipeline())
    pipeline._ever_started = True
    try:
        pipeline.submit_trigger(frame(), trigger_id="product", timeout=0.01)
        assert pipeline.submit_trigger(frame(), trigger_id="product", timeout=0.01) == "product"
        assert len(pipeline._trigger_ids) == 1
        accepted = pipeline._trigger_buffer.get_nowait()
        pipeline._process_with_context(accepted, pipeline._trigger_contexts[id(accepted)])
        pipeline.submit_trigger(frame(), trigger_id="other", timeout=0.01)
        with pytest.raises(TriggerTimeoutError, match="full|capacity"):
            pipeline.submit_trigger(frame(), trigger_id="overflow", timeout=0.01)
        assert len(pipeline._trigger_ids) == 1
    finally:
        pipeline.close()


def test_stop_never_processes_an_orphaned_trigger_as_a_preview():
    entered, release = threading.Event(), threading.Event()
    decisions = []

    class Blocked(Pipeline):
        def run_frame(self, image, **kwargs):
            entered.set()
            release.wait(2)
            return super().run_frame(image, **kwargs)

    publisher = SimpleNamespace(
        camera_id="camera",
        publish_result=lambda _result, **kwargs: decisions.append(kwargs["rule_evaluation"]),
    )
    pipeline = ContinuousPipeline(
        RuntimeConfig(), source=SimpleNamespace(), pipeline=Blocked(), event_publisher=publisher
    )
    pipeline._ever_started = True
    pipeline._inference_workers_remaining = 1
    pipeline.submit_trigger(frame(), trigger_id="first")
    worker = threading.Thread(target=pipeline._trigger_inference_loop)
    pipeline._threads = [worker]
    worker.start()
    try:
        assert entered.wait(1)
        pipeline.submit_trigger(frame(), trigger_id="second")
        pipeline.stop(timeout=0.01)
    finally:
        release.set()
        worker.join(2)
        pipeline.close()
    assert not worker.is_alive()
    assert len(decisions) == 1
    assert decisions[0]["decision"] == "ERROR"


def test_injected_empty_preview_queue_is_used_and_restart_event_ids_are_unique():
    records = []
    for _ in range(2):
        buffer = BoundedFrameBuffer(capacity=1)
        publisher = SimpleNamespace(
            camera_id="camera",
            publish_result=lambda _result, **kwargs: records.append(kwargs["event_id"]),
        )
        pipeline = ContinuousPipeline(
            RuntimeConfig(),
            source=SimpleNamespace(),
            pipeline=Pipeline(),
            frame_buffer=buffer,
            event_publisher=publisher,
        )
        assert pipeline.frame_buffer is buffer
        pipeline.trigger(frame())
        pipeline.close()
    assert len(set(records)) == 2


@pytest.mark.parametrize("timeout", [float("nan"), float("inf")])
def test_trigger_queue_rejects_nonfinite_deadlines(timeout):
    from crystal_runtime.pipeline.frame_buffer import TriggerFrameBuffer

    with pytest.raises(ValueError):
        TriggerFrameBuffer().put(frame(), timeout=timeout)


def test_synchronous_trigger_timeout_returns_before_inference_finishes():
    entered, release, returned = threading.Event(), threading.Event(), threading.Event()

    class Blocked(Pipeline):
        def run_frame(self, image, **kwargs):
            entered.set()
            release.wait(2)
            return super().run_frame(image, **kwargs)

    pipeline = ContinuousPipeline(RuntimeConfig(), source=SimpleNamespace(), pipeline=Blocked())
    errors = []

    def trigger():
        try:
            pipeline.trigger(frame(), timeout=0.01)
        except Exception as error:
            errors.append(error)
        finally:
            returned.set()

    caller = threading.Thread(target=trigger)
    caller.start()
    try:
        assert entered.wait(1)
        assert returned.wait(0.5), "Trigger timeout must not wait for inference completion"
        assert isinstance(errors[0], TriggerTimeoutError)
        with pytest.raises(TriggerTimeoutError, match="busy"):
            pipeline.trigger(frame(), timeout=0.01)
    finally:
        release.set()
        caller.join(2)
        pipeline.close()


def test_timed_out_trigger_releases_registry_after_late_worker_completion():
    pipeline = ContinuousPipeline(RuntimeConfig(), source=SimpleNamespace(), pipeline=Pipeline())
    pipeline._ever_started = True
    image = frame()
    try:
        identity = pipeline.submit_trigger(image, timeout=0.001)
        context = pipeline._trigger_ids[identity]
        with pytest.raises(TriggerTimeoutError):
            pipeline.wait_for_trigger(identity, timeout=0.001)
        accepted = pipeline._trigger_buffer.get_nowait()
        pipeline._process_with_context(accepted, context)
        assert identity not in pipeline._trigger_ids
    finally:
        pipeline.close()


def test_registration_payload_has_no_client_scope():
    from crystal_runtime.contracts import RuntimeRegistrationRequest

    request = RuntimeRegistrationRequest(station_id="station", name="camera", source_type="usb")
    assert set(request.model_dump(mode="json")) == {
        "camera_id",
        "station_id",
        "name",
        "source_type",
        "source_config",
    }
    assert request.camera_id is None
