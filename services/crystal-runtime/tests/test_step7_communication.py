"""Step 7 typed communication contracts and authenticated client tests."""

import base64
import importlib
import json
from datetime import UTC, datetime

import pytest


def _load(module_name: str):
    spec = importlib.util.find_spec(module_name)
    assert spec is not None, f"Step 7 module is missing: {module_name}"
    return importlib.import_module(module_name)


def _contracts():
    contracts = importlib.import_module("crystal_runtime.contracts")
    assert hasattr(contracts, "RuntimeEvent"), "Step 7 event contracts are missing"
    return contracts


def _recipe_payload() -> dict:
    return {
        "camera_id": "cam-1",
        "station_id": "station-1",
        "deployment_id": "deployment-1",
        "recipe_version_id": "recipe-version-1",
        "model_version_id": "model-version-1",
        "recipe_version": "1.0",
        "checksum": "checksum-1",
        "rules": [],
        "preprocessing": {},
        "regions_of_interest": [],
        "timeout_settings": {"timeout_ms": 1000},
        "evidence_retention": {"days": 7},
    }


def _event(contracts):
    return contracts.RuntimeEvent(
        event_id="event-1",
        frame_number=1,
        acquired_at=datetime.now(UTC),
        result=contracts.RuntimeEventResult(
            model_id="model-1",
            model_version="v1",
            image_width=3,
            image_height=2,
            detections=[],
            latency=contracts.LatencyMetrics(),
        ),
        health=contracts.RuntimeHealth(frames_acquired=1, frames_inferred=1),
    )


class FakeResponse:
    def __init__(self, payload: dict, status: int = 200) -> None:
        self.payload = payload
        self.status = status
        self.closed = False

    def read(self) -> bytes:
        return json.dumps(self.payload).encode()

    def close(self) -> None:
        self.closed = True

    def __enter__(self):
        return self

    def __exit__(self, *_args) -> None:
        self.close()


class FakeOpener:
    def __init__(self, *payloads: dict) -> None:
        self.payloads = list(payloads)
        self.requests = []

    def __call__(self, request, timeout):
        self.requests.append((request, timeout))
        payload = self.payloads.pop(0) if self.payloads else {}
        return FakeResponse(payload)


def test_registration_then_authenticated_heartbeat_recipe_and_event() -> None:
    contracts = _contracts()
    api = _load("crystal_runtime.communication.api_client")
    opener = FakeOpener(
        {"camera_id": "cam-1", "token": "one-time-secret"},
        {"status": "ok"},
        _recipe_payload(),
        {"status": "accepted", "inspection_id": "inspection-1"},
    )
    client = api.RuntimeAPIClient(
        "http://control.test/api/v1/crystal", opener=opener, timeout_seconds=3
    )
    registration = client.register(
        contracts.RuntimeRegistrationRequest(
            project_id="project-1",
            station_id="station-1",
            name="Line 1",
            source_type="mp4",
            source_config={"path": "movie.mp4"},
        )
    )

    assert registration.camera_id == "cam-1"
    assert client.token == "one-time-secret"
    register_request = opener.requests[0][0]
    assert register_request.full_url.endswith("/cameras/runtime/register")
    assert register_request.get_header("Authorization") is None
    assert json.loads(register_request.data)["source_type"] == "mp4"

    health = contracts.RuntimeHealth(frames_acquired=4, frames_inferred=3)
    client.heartbeat("running", health)
    recipe = client.get_recipe()
    event_response = client.publish_event(_event(contracts))

    assert recipe.recipe_version_id == "recipe-version-1"
    assert event_response.status == "accepted"
    assert [request.get_header("Authorization") for request, _ in opener.requests[1:]] == [
        "Bearer one-time-secret"
    ] * 3
    assert opener.requests[1][0].full_url.endswith("/cameras/runtime/heartbeat")
    assert opener.requests[2][0].full_url.endswith("/cameras/runtime/recipe")
    assert opener.requests[3][0].full_url.endswith("/cameras/runtime/events")
    event_payload = json.loads(opener.requests[3][0].data)
    assert event_payload["event_id"] == "event-1"
    assert event_payload["result"]["model_id"] == "model-1"
    assert all(timeout == 3 for _, timeout in opener.requests)


def test_registration_can_use_an_existing_bearer_transport() -> None:
    contracts = _contracts()
    api = _load("crystal_runtime.communication.api_client")
    opener = FakeOpener({"camera_id": "cam-1", "token": "runtime-token"})
    client = api.RuntimeAPIClient(
        "http://control.test/api/v1/crystal", token="user-token", opener=opener
    )

    client.register(
        contracts.RuntimeRegistrationRequest(
            project_id="project-1",
            station_id="station-1",
            name="Line 1",
            source_type="mp4",
        )
    )

    assert opener.requests[0][0].get_header("Authorization") == "Bearer user-token"


def test_recipe_synchronizer_notifies_only_when_recipe_changes() -> None:
    contracts = _contracts()
    api = _load("crystal_runtime.communication.api_client")
    recipe = contracts.ActiveRecipe.model_validate(_recipe_payload())

    class Client:
        def __init__(self) -> None:
            self.recipe = recipe

        def get_recipe(self):
            return self.recipe

    client = Client()
    seen = []
    synchronizer = api.RecipeSynchronizer(client, on_recipe=seen.append, interval_seconds=60)

    synchronizer.sync_once()
    synchronizer.sync_once()
    assert len(seen) == 1
    client.recipe = recipe.model_copy(update={"checksum": "checksum-2"})
    synchronizer.sync_once()
    assert len(seen) == 2


def test_recipe_synchronizer_retries_a_failed_callback() -> None:
    contracts = _contracts()
    api = _load("crystal_runtime.communication.api_client")
    recipe = contracts.ActiveRecipe.model_validate(_recipe_payload())

    class Client:
        def get_recipe(self):
            return recipe

    seen = []
    attempts = 0

    def callback(_recipe):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise ValueError("not applied")
        seen.append(_recipe)

    synchronizer = api.RecipeSynchronizer(Client(), on_recipe=callback)
    with pytest.raises(ValueError, match="not applied"):
        synchronizer.sync_once()
    synchronizer.sync_once()

    assert seen == [recipe]


def test_heartbeat_sender_and_event_publisher_preserve_typed_payloads() -> None:
    contracts = _contracts()
    heartbeat = _load("crystal_runtime.communication.heartbeat")
    publisher_module = _load("crystal_runtime.communication.event_publisher")

    class Client:
        def __init__(self) -> None:
            self.heartbeats = []
            self.events = []

        def heartbeat(self, request):
            self.heartbeats.append(request)
            return {"status": "ok"}

        def publish_event(self, event):
            self.events.append(event)
            status = "accepted" if len(self.events) == 1 else "duplicate"
            return contracts.RuntimeEventResponse(status=status, inspection_id="inspection-1")

    client = Client()
    health = contracts.RuntimeHealth(frames_acquired=2)
    sender = heartbeat.HeartbeatSender(client, lambda: health, interval_seconds=60)
    sender.send_once()
    assert client.heartbeats[0].metrics.frames_acquired == 2

    publisher = publisher_module.EventPublisher(client)
    event = _event(contracts)
    assert publisher.publish(event).status == "accepted"
    assert publisher.publish(event).status == "duplicate"
    assert client.events[0].event_id == client.events[1].event_id == "event-1"


def test_event_rejects_invalid_preview_and_recipe_accepts_backend_aliases() -> None:
    contracts = _contracts()
    event = _event(contracts)
    with pytest.raises(ValueError):
        event.model_copy(update={"preview_base64": "not-base64"}).model_validate(
            event.model_dump() | {"preview_base64": "not-base64"}
        )

    payload = _recipe_payload()
    payload["regions"] = payload.pop("regions_of_interest")
    payload["timeout"] = payload.pop("timeout_settings")
    payload["evidence"] = payload.pop("evidence_retention")
    recipe = contracts.ActiveRecipe.model_validate(payload)
    assert recipe.timeout_settings["timeout_ms"] == 1000
    assert recipe.evidence_retention["days"] == 7


def test_event_payload_does_not_serialize_client_scope_fields() -> None:
    contracts = _contracts()
    event = _event(contracts).model_copy(update={"camera_id": "cam-1", "station_id": "station-1"})

    payload = event.model_dump(mode="json")

    assert "camera_id" not in payload
    assert "station_id" not in payload


def test_event_publisher_inherits_registered_camera_identity() -> None:
    contracts = _contracts()
    publisher_module = _load("crystal_runtime.communication.event_publisher")

    class Client:
        camera_id = "cam-1"
        station_id = "station-1"

        def publish_event(self, event):
            self.event = event
            return contracts.RuntimeEventResponse(status="accepted")

    client = Client()
    publisher = publisher_module.EventPublisher(client)
    publisher.publish(_event(contracts))

    assert client.event.camera_id == "cam-1"
    assert client.event.station_id == "station-1"


def test_heartbeat_uses_the_current_health_status_by_default() -> None:
    contracts = _contracts()
    heartbeat = _load("crystal_runtime.communication.heartbeat")

    class Client:
        def heartbeat(self, request):
            self.request = request
            return {"status": "ok"}

    client = Client()
    sender = heartbeat.HeartbeatSender(
        client, lambda: contracts.RuntimeHealth(status="reconnecting")
    )
    sender.send_once()

    assert client.request.status == "reconnecting"


def test_health_contract_enforces_control_plane_bounds() -> None:
    contracts = _contracts()
    with pytest.raises(ValueError):
        contracts.RuntimeHealth(fps=1001)
    with pytest.raises(ValueError):
        contracts.RuntimeHealth(status="x" * 33)
    with pytest.raises(ValueError):
        contracts.RuntimeHealth(last_error="x" * 501)
    with pytest.raises(ValueError):
        contracts.HeartbeatRequest(status="x" * 33, metrics=contracts.RuntimeHealth())


def test_event_result_accepts_backend_dimension_and_latency_aliases() -> None:
    contracts = _contracts()
    result = contracts.RuntimeEventResult.model_validate(
        {
            "model_id": "model-1",
            "model_version": "v1",
            "width": 3,
            "height": 2,
            "inference_latency_ms": 1.5,
            "latency": None,
            "detections": [],
        }
    )

    assert result.image_width == 3
    assert result.image_height == 2
    assert result.inference_time_ms == 1.5
    assert result.latency is None


def test_event_requires_the_backend_jpeg_soi_marker() -> None:
    contracts = _contracts()
    payload = _event(contracts).model_dump(mode="json")
    payload["preview_base64"] = base64.b64encode(b"\xff\xd8\x00\xff\xd9").decode()

    with pytest.raises(ValueError, match="JPEG"):
        contracts.RuntimeEvent.model_validate(payload)
