"""Opt-in real RTSP connector tests using a disposable local simulator."""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
import threading
import time
from uuid import uuid4

import pytest

from crystal_runtime.acquisition.confined_rtsp import (
    ConfinedRTSPCameraSource,
    ConfinedRTSPPolicy,
)
from crystal_runtime.exceptions import ImageAcquisitionError

REAL_RTSP = os.environ.get("CRYSTAL_RUNTIME_REAL_RTSP") == "1"
pytestmark = pytest.mark.skipif(not REAL_RTSP, reason="set CRYSTAL_RUNTIME_REAL_RTSP=1")


def _policy(url: str, *, read_timeout: float = 15.0) -> ConfinedRTSPPolicy:
    return ConfinedRTSPPolicy(
        allowed_endpoints=(url,),
        allowed_ips=("127.0.0.1/32",),
        egress_policy="disposable-loopback-test",
        connect_timeout_seconds=3.0,
        read_timeout_seconds=read_timeout,
    )


def _describe_succeeds(port: int) -> bool:
    request = (
        f"DESCRIBE rtsp://127.0.0.1:{port}/live RTSP/1.0\r\n"
        "CSeq: 1\r\nAccept: application/sdp\r\n\r\n"
    ).encode()
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.5) as connection:
            connection.settimeout(0.5)
            connection.sendall(request)
            response = b""
            while b"\r\n\r\n" not in response:
                chunk = connection.recv(4096)
                if not chunk:
                    break
                response += chunk
    except OSError:
        return False
    return response.startswith(b"RTSP/1.0 200")


@pytest.fixture
def real_rtsp_url():
    if shutil.which("docker") is None or shutil.which("ffmpeg") is None:
        pytest.skip("real RTSP cohort requires docker and ffmpeg")
    image = os.environ.get("CRYSTAL_RUNTIME_RTSP_IMAGE", "bluenviron/mediamtx:latest")
    inspected = subprocess.run(
        ["docker", "image", "inspect", image],
        capture_output=True,
        timeout=10,
    )
    if inspected.returncode != 0:
        pytest.skip(f"RTSP simulator image is not cached: {image}")
    name = f"crystal-rtsp-test-{uuid4().hex}"
    started = subprocess.run(
        [
            "docker",
            "run",
            "-d",
            "--rm",
            "--name",
            name,
            "-p",
            "127.0.0.1::8554",
            image,
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )
    if started.returncode != 0:
        pytest.fail(f"Could not start RTSP simulator: {started.stderr}")
    publisher = None
    try:
        port_text = subprocess.check_output(
            ["docker", "port", name, "8554"], text=True, timeout=10
        ).strip()
        port = int(port_text.rsplit(":", 1)[1])
        publisher = subprocess.Popen(
            [
                "ffmpeg",
                "-hide_banner",
                "-loglevel",
                "warning",
                "-re",
                "-f",
                "lavfi",
                "-i",
                "testsrc=size=64x48:rate=10",
                "-c:v",
                "libx264",
                "-preset",
                "ultrafast",
                "-tune",
                "zerolatency",
                "-g",
                "10",
                "-keyint_min",
                "10",
                "-sc_threshold",
                "0",
                "-f",
                "rtsp",
                "-rtsp_transport",
                "tcp",
                f"rtsp://127.0.0.1:{port}/live",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            if publisher.poll() is not None:
                pytest.fail("FFmpeg RTSP publisher exited before the test")
            if _describe_succeeds(port):
                break
            time.sleep(0.1)
        else:
            pytest.fail("RTSP simulator did not publish the /live stream")
        yield f"rtsp://127.0.0.1:{port}/live"
    finally:
        if publisher is not None:
            publisher.terminate()
            try:
                publisher.wait(timeout=3)
            except subprocess.TimeoutExpired:
                publisher.kill()
                publisher.wait(timeout=3)
        subprocess.run(["docker", "rm", "-f", name], capture_output=True, timeout=15)


def test_real_confined_rtsp_acquire_and_reconnect(real_rtsp_url: str) -> None:
    source = ConfinedRTSPCameraSource(
        real_rtsp_url,
        policy=_policy(real_rtsp_url),
        camera_id="sim-camera",
        max_reconnect_attempts=2,
        initial_backoff_seconds=0,
        max_backoff_seconds=0,
    )
    try:
        first = source.acquire()
        source.reconnect()
        second = source.acquire()
        assert first.image.shape == (48, 64, 3)
        assert second.image.shape == (48, 64, 3)
        assert second.camera_id == "sim-camera"
        assert second.frame_number == 2
    finally:
        source.close()


def test_real_connector_timeout_is_bounded() -> None:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    url = f"rtsp://127.0.0.1:{port}/live"
    source = ConfinedRTSPCameraSource(
        url,
        policy=_policy(url, read_timeout=1.0),
        camera_id="timeout-camera",
    )
    started = time.monotonic()
    try:
        with pytest.raises(ImageAcquisitionError):
            source.acquire()
        assert time.monotonic() - started < 8
        assert source.capture is not None
        assert source.capture._closed
    finally:
        source.close()


def test_real_redirect_is_rejected_without_contacting_target() -> None:
    redirect_listener = socket.socket()
    redirect_listener.bind(("127.0.0.1", 0))
    redirect_listener.listen(5)
    redirect_listener.settimeout(0.2)
    target_listener = socket.socket()
    target_listener.bind(("127.0.0.1", 0))
    target_listener.listen(5)
    target_listener.settimeout(0.2)
    redirect_port = redirect_listener.getsockname()[1]
    target_port = target_listener.getsockname()[1]
    target_connections = []
    stopped = threading.Event()

    def accept_target() -> None:
        while not stopped.is_set():
            try:
                connection, _address = target_listener.accept()
            except TimeoutError:
                continue
            except OSError:
                return
            target_connections.append(True)
            connection.close()

    def serve_redirect() -> None:
        while not stopped.is_set():
            try:
                connection, _address = redirect_listener.accept()
            except TimeoutError:
                continue
            except OSError:
                return
            with connection:
                connection.settimeout(2)
                data = b""
                while b"\r\n\r\n" not in data:
                    chunk = connection.recv(4096)
                    if not chunk:
                        break
                    data += chunk
                cseq = b"1"
                for line in data.split(b"\r\n"):
                    if line.lower().startswith(b"cseq:"):
                        cseq = line.split(b":", 1)[1].strip()
                response = (
                    b"RTSP/1.0 302 Found\r\nCSeq: "
                    + cseq
                    + f"\r\nLocation: rtsp://127.0.0.1:{target_port}/live\r\n".encode()
                    + b"Content-Length: 0\r\n\r\n"
                )
                connection.sendall(response)

    threads = [
        threading.Thread(target=accept_target, daemon=True),
        threading.Thread(target=serve_redirect, daemon=True),
    ]
    for thread in threads:
        thread.start()
    url = f"rtsp://127.0.0.1:{redirect_port}/live"
    source = ConfinedRTSPCameraSource(
        url,
        policy=_policy(url, read_timeout=3.0),
        camera_id="redirect-camera",
    )
    try:
        with pytest.raises(ImageAcquisitionError, match="redirect"):
            source.acquire()
        time.sleep(0.2)
        assert target_connections == []
    finally:
        source.close()
        stopped.set()
        redirect_listener.close()
        target_listener.close()
        for thread in threads:
            thread.join(timeout=1)
