from pathlib import Path

from crystal_runtime.communication.event_publisher import EventPublisher
from crystal_runtime.contracts import RuntimeEvent, RuntimeHealth


class RecoveringClient:
    def __init__(self) -> None:
        self.fail = True

    def publish_event(self, event: RuntimeEvent):
        if self.fail:
            raise RuntimeError("network interrupted")
        from crystal_runtime.contracts import RuntimeEventResponse

        return RuntimeEventResponse(status="accepted")


def test_event_publisher_buffers_and_replays(tmp_path: Path) -> None:
    client = RecoveringClient()
    publisher = EventPublisher(
        client,
        camera_id="camera-1",
        buffer_dir=tmp_path,
        buffer_limit=10,
    )
    event = RuntimeEvent(
        event_id="event-1",
        frame_number=1,
        acquired_at="2026-12-25T21:00:00Z",
        result={
            "contract_version": "1.0",
            "model_id": "model-1",
            "model_version": "1.0.0",
            "image_width": 640,
            "image_height": 480,
            "detections": [],
        },
        health=RuntimeHealth(status="running"),
    )

    try:
        publisher.publish(event)
    except RuntimeError:
        pass

    assert len(list(tmp_path.glob("*.json"))) == 1
    client.fail = False
    assert publisher.replay_buffered() == 1
    assert not list(tmp_path.glob("*.json"))
