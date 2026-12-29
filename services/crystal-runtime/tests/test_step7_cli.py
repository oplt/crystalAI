"""Step 7 CLI registration coverage while retaining image-mode tests."""

import importlib
import json
from pathlib import Path

import cv2
import numpy as np

import crystal_runtime.cli as cli


def test_registration_mode_returns_one_time_credentials_without_an_image(
    monkeypatch, capsys
) -> None:
    assert hasattr(cli, "RuntimeAPIClient"), "CLI registration client is missing"
    contracts = importlib.import_module("crystal_runtime.contracts")
    assert hasattr(contracts, "RuntimeRegistrationResponse"), "registration contract missing"
    seen = {}

    class FakeClient:
        def __init__(self, base_url, **kwargs) -> None:
            seen["base_url"] = base_url
            seen["kwargs"] = kwargs

        def register(self, request):
            seen["request"] = request
            return contracts.RuntimeRegistrationResponse(camera_id="cam-1", token="one-time-token")

    monkeypatch.setattr(cli, "RuntimeAPIClient", FakeClient)

    exit_code = cli.main(
        [
            "--register",
            "--api-url",
            "http://control.test/api/v1/crystal",
            "--station-id",
            "station-1",
            "--camera-name",
            "Line 1",
            "--api-token",
            "user-access-token",
            "--source-type",
            "mp4",
            "--source-config",
            '{"path":"movie.mp4"}',
        ]
    )

    assert exit_code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload == {"camera_id": "cam-1", "token": "one-time-token"}
    assert seen["request"].source_config == {"path": "movie.mp4"}
    assert seen["kwargs"]["token"] == "user-access-token"


def test_registration_can_attach_existing_camera(monkeypatch, capsys) -> None:
    contracts = importlib.import_module("crystal_runtime.contracts")
    seen = {}

    class FakeClient:
        def __init__(self, *_args, **_kwargs) -> None:
            pass

        def register(self, request):
            seen["request"] = request
            return contracts.RuntimeRegistrationResponse(camera_id="cam-existing", token="token")

    monkeypatch.setattr(cli, "RuntimeAPIClient", FakeClient)
    exit_code = cli.main(
        [
            "--register",
            "--api-url",
            "http://control.test/api/v1/crystal",
            "--station-id",
            "station-1",
            "--camera-id",
            "cam-existing",
            "--camera-name",
            "Line 1",
            "--api-token",
            "user-token",
            "--source-type",
            "mp4",
            "--source-config",
            '{"path":"movie.mp4"}',
        ]
    )

    assert exit_code == 0
    assert json.loads(capsys.readouterr().out)["camera_id"] == "cam-existing"
    assert seen["request"].camera_id == "cam-existing"


def test_registration_requires_a_user_access_token(monkeypatch, capsys) -> None:
    contracts = importlib.import_module("crystal_runtime.contracts")

    class FakeClient:
        def __init__(self, *_args, **_kwargs) -> None:
            pass

        def register(self, _request):
            return contracts.RuntimeRegistrationResponse(camera_id="cam-1", token="runtime-token")

    monkeypatch.setattr(cli, "RuntimeAPIClient", FakeClient)
    exit_code = cli.main(
        [
            "--register",
            "--api-url",
            "http://control.test/api/v1/crystal",
            "--station-id",
            "station-1",
            "--camera-name",
            "Line 1",
            "--source-type",
            "mp4",
        ]
    )

    assert exit_code == 1
    assert "api-token" in capsys.readouterr().err


def test_continuous_mode_runs_a_bounded_recorded_video(tmp_path: Path) -> None:
    assert hasattr(cli, "ContinuousPipeline"), "CLI continuous worker is missing"
    path = tmp_path / "continuous.mp4"
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), 5.0, (64, 48))
    assert writer.isOpened(), "OpenCV MP4 writer is required for this synthetic test"
    writer.write(np.full((48, 64, 3), 120, dtype=np.uint8))
    writer.release()

    exit_code = cli.main(
        [
            "--continuous",
            "--video",
            str(path),
            "--provider",
            "mock",
            "--max-frames",
            "1",
            "--input-width",
            "64",
            "--input-height",
            "64",
            "--no-json-logs",
        ]
    )

    assert exit_code == 0
