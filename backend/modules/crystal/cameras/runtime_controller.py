"""Start a continuous-inference runtime subprocess for a camera.

The preview stream (``--preview-stream``) only relays video frames. Continuous
mode connects back to the backend API, fetches the active recipe, downloads the
approved model artifact and publishes detection results via heartbeats.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import secrets
import shlex
from datetime import UTC, datetime

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.config import settings
from backend.modules.crystal.cameras.models import CameraStatus, CrystalCamera
from backend.modules.crystal.cameras.service import (
    CameraService,
    _camera_source_config,
    hash_runtime_token,
)

logger = logging.getLogger(__name__)

_DEFAULT_API_URL = "http://127.0.0.1:8000/api/v1/crystal"
_START_TIMEOUT_SECONDS = 10.0


def build_continuous_command(camera: CrystalCamera, token: str, api_url: str) -> list[str]:
    """Build the continuous-inference runtime command for a camera."""
    if camera.status == CameraStatus.INACTIVE.value:
        raise HTTPException(status_code=409, detail="Camera is inactive.")
    kind = camera.source_type
    config = _camera_source_config(kind, camera.source_config_json)
    try:
        command = shlex.split(settings.CRYSTAL_RUNTIME_COMMAND)
    except ValueError as exc:
        raise HTTPException(status_code=503, detail="Camera runtime is misconfigured.") from exc
    if not command:
        raise HTTPException(status_code=503, detail="Camera runtime is not configured.")
    args = [
        *command,
        "--continuous",
        "--api-url",
        api_url,
        "--api-token",
        token,
        "--camera-id",
        camera.id,
        "--station-id",
        camera.station_id,
        # Start with mock provider — the recipe synchronizer replaces it with
        # the real ONNX provider from the active recipe's artifact.
        "--provider",
        "mock",
    ]
    if kind == "mp4":
        args.extend(["--video", str(config["path"]), "--loop-video"])
    elif kind == "usb":
        args.extend(["--usb", str(config.get("device", config.get("device_index", 0)))])
    elif kind == "rtsp":
        args.extend(["--rtsp", config["url"]])
        args.extend(["--rtsp-allowed-endpoint", config["url"]])
        for network in settings.CRYSTAL_RUNTIME_RTSP_ALLOWED_IPS:
            args.extend(["--rtsp-allowed-ip", network])
        args.extend(["--rtsp-egress-policy", settings.CRYSTAL_RUNTIME_RTSP_EGRESS_POLICY])
    else:
        raise HTTPException(status_code=422, detail="Camera source type is unsupported.")
    return args


async def start_continuous_runtime(
    db: AsyncSession, *, user_id: str, camera_id: str, api_url: str | None = None
) -> tuple[CrystalCamera, str]:
    """Generate a runtime token, persist it, and spawn the continuous runtime."""
    service = CameraService(db)
    camera = await service.get_camera(user_id=user_id, camera_id=camera_id)
    if camera.status == CameraStatus.INACTIVE.value:
        raise HTTPException(status_code=409, detail="Camera is inactive.")

    token = secrets.token_urlsafe(32)
    camera.token_hash = hash_runtime_token(token)
    camera.token_created_at = datetime.now(UTC)
    await db.flush()
    await db.commit()
    await db.refresh(camera)

    effective_api_url = api_url or _default_api_url()
    command = build_continuous_command(camera, token, effective_api_url)
    logger.info(
        "Starting continuous runtime for camera %s",
        camera.id,
        extra={"event": "camera_runtime_start", "camera_id": camera.id},
    )
    try:
        process = await asyncio.create_subprocess_exec(
            *command,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
            start_new_session=True,
        )
    except (OSError, ValueError) as exc:
        logger.exception(
            "Failed to start continuous runtime for camera %s",
            camera.id,
            extra={"event": "camera_runtime_start_failed", "camera_id": camera.id},
        )
        raise HTTPException(
            status_code=503, detail=f"Could not start camera runtime: {exc}"
        ) from exc

    # Don't wait for the process — it runs independently. Give it a moment to
    # fail fast on obvious errors (bad args, missing binary).
    stderr_data = b""
    with contextlib.suppress(TimeoutError):
        await asyncio.wait_for(process.wait(), timeout=1.5)
    if process.returncode is not None and process.returncode != 0:
        if process.stderr is not None:
            stderr_data = await process.stderr.read()
        error_text = stderr_data.decode("utf-8", errors="replace").strip()
        # Extract the last meaningful error line.
        lines = [line for line in error_text.splitlines() if line.strip()]
        detail = lines[-1][:300] if lines else f"exit code {process.returncode}"
        logger.error(
            "Continuous runtime for camera %s exited immediately: %s",
            camera.id,
            detail,
            extra={"event": "camera_runtime_start_failed", "camera_id": camera.id},
        )
        raise HTTPException(status_code=503, detail=f"Camera runtime failed: {detail}")

    logger.info(
        "Continuous runtime started for camera %s pid=%s",
        camera.id,
        process.pid,
        extra={
            "event": "camera_runtime_started",
            "camera_id": camera.id,
            "status": "running",
        },
    )
    return camera, token


def _default_api_url() -> str:
    return getattr(settings, "CRYSTAL_RUNTIME_API_URL", _DEFAULT_API_URL)
