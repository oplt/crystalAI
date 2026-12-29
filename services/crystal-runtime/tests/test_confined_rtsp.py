"""Focused confinement tests for the trusted RTSP capture adapter."""

from __future__ import annotations

import importlib
import socket
import time

import numpy as np
import pytest

from crystal_runtime.exceptions import ImageAcquisitionError


def _module():
    return importlib.import_module("crystal_runtime.acquisition.confined_rtsp")


def _image(value: int = 90) -> np.ndarray:
    return np.full((4, 8, 3), value, dtype=np.uint8)


class FakeCapture:
    def __init__(self, frames=None) -> None:
        self.frames = list(frames or [])
        self.released = False

    def isOpened(self) -> bool:
        return not self.released

    def read(self):
        if not self.frames:
            return False, None
        return True, self.frames.pop(0)

    def release(self) -> None:
        self.released = True


def _policy(module, **overrides):
    values = {
        "allowed_endpoints": ("rtsp://192.168.1.10:8554/live",),
        "allowed_ips": ("192.168.1.10/32",),
        "egress_policy": "test-camera-egress",
    }
    values.update(overrides)
    return module.ConfinedRTSPPolicy(**values)


def test_missing_policy_fails_before_dns_or_decoder() -> None:
    module = _module()
    resolved = []

    def resolver(_host, _port):
        resolved.append(True)
        return ["192.168.1.10"]

    source = module.ConfinedRTSPCameraSource(
        "rtsp://192.168.1.10:8554/live",
        resolver=resolver,
        decoder_factory=lambda _resolved: FakeCapture([_image()]),
    )
    with pytest.raises(ImageAcquisitionError, match="confined|allowlist"):
        source.open()
    assert resolved == []


@pytest.mark.parametrize("address", ["192.0.2.1", "2001:db8::1"])
def test_special_purpose_addresses_are_not_factory_private_addresses(address: str) -> None:
    module = _module()
    host = f"[{address}]" if ":" in address else address
    with pytest.raises((ValueError, ImageAcquisitionError)):
        _policy(
            module,
            allowed_endpoints=(f"rtsp://{host}:8554/live",),
            allowed_ips=(f"{address}/128" if ":" in address else f"{address}/32",),
        )


def test_unapproved_endpoint_never_resolves_or_decodes(monkeypatch) -> None:
    module = _module()
    policy = _policy(module)

    def forbidden(*_args):
        pytest.fail("an unapproved endpoint must not be resolved")

    monkeypatch.setattr(socket, "getaddrinfo", forbidden)
    source = module.ConfinedRTSPCameraSource(
        "rtsp://8.8.8.8:8554/live",
        policy=policy,
        decoder_factory=lambda _resolved: FakeCapture([_image()]),
    )
    with pytest.raises(ImageAcquisitionError, match="allowlist|approved"):
        source.open()


def test_hostname_is_pinned_to_approved_private_address() -> None:
    module = _module()
    policy = _policy(
        module,
        allowed_endpoints=("rtsp://camera.local:8554/live",),
        allowed_ips=("192.168.1.10/32",),
    )
    seen = {}

    def resolver(host, port):
        seen["dns"] = (host, port)
        return ["192.168.1.10"]

    def decoder(resolved):
        seen["resolved"] = resolved
        return FakeCapture([_image()])

    source = module.ConfinedRTSPCameraSource(
        "rtsp://camera.local:8554/live",
        policy=policy,
        camera_id="camera-1",
        resolver=resolver,
        decoder_factory=decoder,
    )
    frame = source.acquire()

    assert seen["dns"] == ("camera.local", 8554)
    assert seen["resolved"].pinned_host == "192.168.1.10"
    assert frame.camera_id == "camera-1"
    assert frame.source == "rtsp://camera.local:8554/live"
    source.close()


def test_reconnect_reuses_the_pinned_dns_answer() -> None:
    module = _module()
    policy = _policy(
        module,
        allowed_endpoints=("rtsp://camera.local:8554/live",),
        allowed_ips=("192.168.1.10/32", "192.168.1.11/32"),
    )
    resolutions = []

    def resolver(_host, _port):
        resolutions.append(True)
        return ["192.168.1.10" if len(resolutions) == 1 else "192.168.1.11"]

    resolved = []

    def decoder(endpoint):
        resolved.append(endpoint.pinned_host)
        return FakeCapture([_image()])

    source = module.ConfinedRTSPCameraSource(
        "rtsp://camera.local:8554/live",
        policy=policy,
        resolver=resolver,
        decoder_factory=decoder,
        max_reconnect_attempts=1,
        initial_backoff_seconds=0,
        max_backoff_seconds=0,
    )
    try:
        source.acquire()
        source.reconnect()
        source.acquire()
        assert len(resolutions) == 1
        assert resolved == ["192.168.1.10", "192.168.1.10"]
    finally:
        source.close()


def test_dns_resolution_is_bounded_by_the_connection_timeout(monkeypatch) -> None:
    module = _module()
    policy = _policy(
        module,
        allowed_endpoints=("rtsp://camera.local:8554/live",),
        connect_timeout_seconds=0.05,
    )

    def hanging_resolver(_host, _port, **_kwargs):
        time.sleep(1.0)
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("192.168.1.10", 8554))]

    monkeypatch.setattr(socket, "getaddrinfo", hanging_resolver)
    started = time.monotonic()
    with pytest.raises(ImageAcquisitionError, match="timed out"):
        policy.resolve("rtsp://camera.local:8554/live")
    assert time.monotonic() - started < 0.5


def test_unsafe_dns_answer_is_rejected_as_a_whole() -> None:
    module = _module()
    policy = _policy(
        module,
        allowed_endpoints=("rtsp://camera.local:8554/live",),
        allowed_ips=("192.168.1.10/32",),
    )
    source = module.ConfinedRTSPCameraSource(
        "rtsp://camera.local:8554/live",
        policy=policy,
        resolver=lambda _host, _port: ["192.168.1.10", "8.8.8.8"],
        decoder_factory=lambda _resolved: FakeCapture([_image()]),
    )
    with pytest.raises(ImageAcquisitionError, match="DNS|address"):
        source.open()


def test_every_redirect_is_rejected_even_on_an_allowlisted_host() -> None:
    module = _module()
    policy = _policy(module)
    with pytest.raises(ImageAcquisitionError, match="redirect"):
        policy.validate_redirect(
            "rtsp://192.168.1.10:8554/other",
            current_url="rtsp://192.168.1.10:8554/live",
        )


def test_decoder_reconnect_is_bounded_and_preserves_camera_metadata() -> None:
    module = _module()
    captures = [FakeCapture(), FakeCapture([_image(120)])]
    source = module.ConfinedRTSPCameraSource(
        "rtsp://192.168.1.10:8554/live",
        policy=_policy(module),
        camera_id="camera-1",
        decoder_factory=lambda _resolved: captures.pop(0),
        max_reconnect_attempts=1,
        initial_backoff_seconds=0,
        max_backoff_seconds=0,
    )
    with pytest.raises(ImageAcquisitionError):
        source.acquire()
    source.reconnect()
    frame = source.acquire()
    assert frame.camera_id == "camera-1"
    assert frame.image[0, 0, 0] == 120
    source.close()


@pytest.mark.parametrize(
    "url",
    [
        "rtsp://user:secret@192.168.1.10:8554/live",
        "rtsps://192.168.1.10:8554/live",
    ],
)
def test_credentials_and_rtsps_are_rejected_before_network_access(url: str) -> None:
    module = _module()
    source = module.ConfinedRTSPCameraSource(
        url,
        policy=_policy(module),
        decoder_factory=lambda _resolved: FakeCapture([_image()]),
    )
    with pytest.raises(ImageAcquisitionError):
        source.open()


def test_ffmpeg_decoder_disables_input_and_reordering_buffers() -> None:
    module = _module()
    command = module._ffmpeg_decoder_command(_policy(module), "rtsp://127.0.0.1:9000/token/live")
    input_index = command.index("-i")

    for option, value in (("-fflags", "nobuffer"), ("-flags", "low_delay"), ("-max_delay", "0")):
        option_index = command.index(option)
        assert command[option_index + 1] == value
        assert option_index < input_index


def test_fragmented_redirect_header_is_rejected() -> None:
    module = _module()
    guard = module._StreamGuard(response=True, authority="camera.local:8554")
    with pytest.raises(ImageAcquisitionError, match="redirect"):
        guard.process(b"RTSP/1.0 302 ")
        guard.process(b"Found\r\nLocation: rtsp://192.168.1.10:8554/other\r\n")
        guard.process(b"\r\n")


def test_cli_selects_confined_source_only_with_complete_policy() -> None:
    from crystal_runtime.acquisition.confined_rtsp import ConfinedRTSPCameraSource
    from crystal_runtime.cli import _source_from_args, build_parser
    from crystal_runtime.config import RuntimeConfig

    url = "rtsp://192.168.1.10:8554/live"
    args = build_parser().parse_args(
        [
            "--continuous",
            "--rtsp",
            url,
            "--rtsp-allowed-endpoint",
            url,
            "--rtsp-allowed-ip",
            "192.168.1.10/32",
            "--rtsp-egress-policy",
            "test-camera-egress",
        ]
    )
    source = _source_from_args(args, RuntimeConfig())
    assert isinstance(source, ConfinedRTSPCameraSource)


def test_egress_policy_declaration_is_required() -> None:
    module = _module()
    with pytest.raises(ValueError, match="egress"):
        module.ConfinedRTSPPolicy(
            allowed_endpoints=("rtsp://192.168.1.10:8554/live",),
            allowed_ips=("192.168.1.10/32",),
            egress_policy="",
        )


@pytest.mark.parametrize("timeout", [float("nan"), float("inf"), 61.0])
def test_decoder_timeouts_must_be_finite_and_bounded(timeout: float) -> None:
    module = _module()
    with pytest.raises(ValueError, match="timeouts"):
        _policy(module, read_timeout_seconds=timeout)


@pytest.mark.parametrize("max_frame_bytes", [0, 64 * 1024 * 1024 + 1])
def test_decoder_frame_limit_is_bounded(max_frame_bytes: int) -> None:
    module = _module()
    with pytest.raises(ValueError, match="frame size"):
        _policy(module, max_frame_bytes=max_frame_bytes)


def test_non_rtsp_response_prefix_cannot_bypass_redirect_guard() -> None:
    module = _module()
    guard = module._StreamGuard(response=True, authority="camera.local:8554")
    with pytest.raises(ImageAcquisitionError):
        guard.process(b"\r\nRTSP/1.0 302 Found\r\nLocation: rtsp://8.8.8.8/live\r\n\r\n")


def test_response_body_with_absolute_rtsp_endpoint_is_rejected() -> None:
    module = _module()
    guard = module._StreamGuard(response=True, authority="camera.local:8554")
    body = b"v=0\r\na=control:rtsp://8.8.8.8/live\r\n"
    header = (
        f"RTSP/1.0 200 OK\r\nContent-Length: {len(body)}\r\nContent-Type: application/sdp\r\n\r\n"
    ).encode()
    guard.process(header)
    with pytest.raises(ImageAcquisitionError, match="endpoint|body"):
        guard.process(body)


@pytest.mark.parametrize("control", [b"//8.8.8.8/live", b"../other"])
def test_unconfined_sdp_control_is_rejected(control: bytes) -> None:
    module = _module()
    guard = module._StreamGuard(
        response=True,
        authority="camera.local:8554",
        original_url="rtsp://camera.local:8554/live",
        local_url="rtsp://127.0.0.1:9000/token/live",
    )
    body = b"v=0\r\na=control:" + control + b"\r\n"
    header = (
        f"RTSP/1.0 200 OK\r\nContent-Length: {len(body)}\r\nContent-Type: application/sdp\r\n\r\n"
    ).encode()
    guard.process(header)
    with pytest.raises(ImageAcquisitionError, match="endpoint|path|confined"):
        guard.process(body)


def test_same_camera_rtp_info_is_rewritten_to_the_confined_proxy() -> None:
    module = _module()
    guard = module._StreamGuard(
        response=True,
        authority="camera.local:8554",
        original_url="rtsp://camera.local:8554/live",
        local_url="rtsp://127.0.0.1:9000/token/live",
    )
    header = (
        b"RTSP/1.0 200 OK\r\n"
        b"RTP-Info: url=rtsp://camera.local:8554/live/trackID=0;seq=7;rtptime=11\r\n\r\n"
    )
    output = guard.process(header)
    assert b"RTP-Info: url=rtsp://127.0.0.1:9000/token/live/trackID=0;seq=7;rtptime=11" in output
    assert b"camera.local" not in output


def test_opennvr_placeholder_content_base_uses_the_pinned_camera_endpoint() -> None:
    guard = _module()._StreamGuard(
        response=True,
        authority="192.168.0.216:8554",
        original_url="rtsp://192.168.0.216:8554/",
        local_url="rtsp://127.0.0.1:9000/token/",
    )
    output = guard.process(b"RTSP/1.0 200 OK\r\nContent-Base: rtsp://:0/\r\n\r\n")
    assert b"Content-Base: rtsp://127.0.0.1:9000/token/\r\n" in output


@pytest.mark.parametrize("value", [b"rtsp://other:0/", b"rtsp://:8554/", b"rtsp://:0/../other"])
def test_opennvr_compatibility_does_not_accept_other_invalid_endpoints(value: bytes) -> None:
    guard = _module()._StreamGuard(
        response=True,
        authority="192.168.0.216:8554",
        original_url="rtsp://192.168.0.216:8554/",
        local_url="rtsp://127.0.0.1:9000/token/",
    )
    with pytest.raises(ImageAcquisitionError, match="endpoint|path"):
        guard.process(b"RTSP/1.0 200 OK\r\nContent-Base: " + value + b"\r\n\r\n")


def test_opennvr_placeholder_rtp_info_preserves_confined_track_path() -> None:
    guard = _module()._StreamGuard(
        response=True,
        authority="192.168.0.216:8554",
        original_url="rtsp://192.168.0.216:8554/",
        local_url="rtsp://127.0.0.1:9000/token/",
    )
    output = guard.process(b"RTSP/1.0 200 OK\r\nRTP-Info: url=rtsp://:0/streamid=0;seq=7\r\n\r\n")
    assert b"RTP-Info: url=rtsp://127.0.0.1:9000/token/streamid=0;seq=7" in output


def test_same_camera_sdp_control_is_rewritten_to_the_confined_proxy() -> None:
    module = _module()
    guard = module._StreamGuard(
        response=True,
        authority="camera.local:8554",
        original_url="rtsp://camera.local:8554/live",
        local_url="rtsp://127.0.0.1:9000/token/live",
    )
    body = b"v=0\r\na=control:rtsp://camera.local:8554/live/trackID=0\r\n"
    header = (
        f"RTSP/1.0 200 OK\r\nContent-Length: {len(body)}\r\nContent-Type: application/sdp\r\n\r\n"
    ).encode()
    output = guard.process(header + body)
    assert b"a=control:rtsp://127.0.0.1:9000/token/live/trackID=0" in output
    rewritten_body = output.split(b"\r\n\r\n", 1)[1]
    assert f"Content-Length: {len(rewritten_body)}\r\n".encode() in output


def test_rtp_info_path_traversal_is_rejected() -> None:
    module = _module()
    guard = module._StreamGuard(
        response=True,
        authority="camera.local:8554",
        original_url="rtsp://camera.local:8554/live",
        local_url="rtsp://127.0.0.1:9000/token/live",
    )
    with pytest.raises(ImageAcquisitionError, match="path|confined"):
        guard.process(
            b"RTSP/1.0 200 OK\r\nRTP-Info: url=rtsp://camera.local:8554/live/../other\r\n\r\n"
        )


def test_request_path_traversal_cannot_escape_the_camera_endpoint() -> None:
    module = _module()
    guard = module._StreamGuard(
        response=False,
        authority="camera.local:8554",
        expected_token="token",
        original_url="rtsp://camera.local:8554/live",
        local_authority="127.0.0.1:9000",
    )
    with pytest.raises(ImageAcquisitionError, match="target|path|confined"):
        guard.process(b"DESCRIBE rtsp://127.0.0.1:9000/token/live/../other RTSP/1.0\r\n\r\n")


@pytest.mark.parametrize(
    "header",
    [
        b"RTP-Info: url=//8.8.8.8/live/trackID=0;seq=7\r\n",
        b"Content-Base: //8.8.8.8/live\r\n",
        b"Content-Location: //8.8.8.8/live\r\n",
    ],
)
def test_network_path_response_endpoint_is_rejected(header: bytes) -> None:
    module = _module()
    guard = module._StreamGuard(
        response=True,
        authority="camera.local:8554",
        original_url="rtsp://camera.local:8554/live",
        local_url="rtsp://127.0.0.1:9000/token/live",
    )
    with pytest.raises(ImageAcquisitionError, match="endpoint|confined"):
        guard.process(b"RTSP/1.0 200 OK\r\n" + header + b"\r\n")


@pytest.mark.parametrize(
    "header",
    [
        b"RTP-Info: url=../other;seq=7\r\n",
        b"Content-Base: ../other\r\n",
        b"Content-Location: /live/../other\r\n",
    ],
)
def test_relative_response_path_traversal_is_rejected(header: bytes) -> None:
    module = _module()
    guard = module._StreamGuard(
        response=True,
        authority="camera.local:8554",
        original_url="rtsp://camera.local:8554/live",
        local_url="rtsp://127.0.0.1:9000/token/live",
    )
    with pytest.raises(ImageAcquisitionError, match="path|confined"):
        guard.process(b"RTSP/1.0 200 OK\r\n" + header + b"\r\n")


def test_foreign_rtp_info_url_is_rejected() -> None:
    module = _module()
    guard = module._StreamGuard(
        response=True,
        authority="camera.local:8554",
        original_url="rtsp://camera.local:8554/live",
        local_url="rtsp://127.0.0.1:9000/token/live",
    )
    with pytest.raises(ImageAcquisitionError, match="endpoint|confined"):
        guard.process(b"RTSP/1.0 200 OK\r\nRTP-Info: url=rtsp://8.8.8.8/live/trackID=0\r\n\r\n")
