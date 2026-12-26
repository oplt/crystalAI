"""Bounded local and authenticated remote artifact resolution."""

import hashlib
import tempfile
from pathlib import Path
from typing import Any

from crystal_runtime.calibration import CalibrationSnapshot
from crystal_runtime.exceptions import ArtifactValidationError, CalibrationError
from crystal_runtime.stage_manifest import CalibrationReference, StageArtifact

MAX_ARTIFACT_BYTES = 100 * 1024 * 1024
MAX_CACHED_ARTIFACTS = 16
MAX_CACHED_CALIBRATIONS = 8
_SNAPSHOT_FIELDS = {
    "calibration_version_id",
    "version",
    "station_id",
    "camera_id",
    "lens_id",
    "geometry",
    "uncertainty",
    "status",
    "checksum",
    "notes",
}


def _check_snapshot_reference(
    snapshot: CalibrationSnapshot, reference: CalibrationReference
) -> CalibrationSnapshot:
    if snapshot.calibration_version_id != reference.calibration_version_id:
        raise CalibrationError("Calibration version identity mismatch.")
    if snapshot.checksum != reference.calibration_checksum:
        raise CalibrationError("Calibration checksum mismatch.")
    if reference.station_id is not None and snapshot.station_id != reference.station_id:
        raise CalibrationError("Calibration station scope mismatch.")
    if reference.camera_id is not None and snapshot.camera_id != reference.camera_id:
        raise CalibrationError("Calibration camera scope mismatch.")
    if reference.lens_id is not None and snapshot.lens_id != reference.lens_id:
        raise CalibrationError("Calibration lens scope mismatch.")
    snapshot.validate()
    return snapshot


def _snapshot_payload(payload: Any, reference: CalibrationReference) -> CalibrationSnapshot:
    if hasattr(payload, "model_dump"):
        payload = payload.model_dump(mode="json")
    if not isinstance(payload, dict):
        raise CalibrationError("Calibration endpoint returned an invalid payload.")
    data = {key: payload[key] for key in _SNAPSHOT_FIELDS if key in payload}
    data["calibration_version_id"] = payload.get(
        "calibration_version_id", payload.get("id", reference.calibration_version_id)
    )
    data["checksum"] = payload.get("checksum", reference.calibration_checksum)
    try:
        snapshot = CalibrationSnapshot.model_validate(data)
    except (TypeError, ValueError) as exc:
        raise CalibrationError("Calibration endpoint returned an invalid snapshot.") from exc
    return _check_snapshot_reference(snapshot, reference)


class LocalArtifactResolver:
    """Resolve server-written one-shot files without accepting arbitrary paths."""

    def __init__(
        self,
        artifact_dir: str | Path,
        *,
        calibrations: dict[str, CalibrationSnapshot | dict[str, Any]] | None = None,
    ) -> None:
        self._root = Path(artifact_dir).resolve()
        self._calibrations: dict[str, CalibrationSnapshot] = {}
        for calibration_id, value in (calibrations or {}).items():
            snapshot = (
                value
                if isinstance(value, CalibrationSnapshot)
                else CalibrationSnapshot.model_validate(value)
            )
            self._calibrations[calibration_id] = snapshot

    def resolve(self, artifact: StageArtifact) -> Path:
        if artifact.local_name is None:
            raise ArtifactValidationError("One-shot artifact has no server-written local name.")
        target = (self._root / artifact.local_name).resolve()
        if self._root not in target.parents or not target.is_file():
            raise ArtifactValidationError("One-shot artifact path is invalid or missing.")
        try:
            if target.stat().st_size > MAX_ARTIFACT_BYTES:
                raise ArtifactValidationError("One-shot artifact exceeds the size limit.")
            content = target.read_bytes()
        except OSError as exc:
            raise ArtifactValidationError(f"Could not read one-shot artifact: {exc}") from exc
        if hashlib.sha256(content).hexdigest() != artifact.checksum:
            raise ArtifactValidationError("One-shot artifact checksum mismatch.")
        return target

    def calibration(self, reference: CalibrationReference) -> CalibrationSnapshot:
        snapshot = self._calibrations.get(reference.calibration_version_id)
        if snapshot is None:
            raise CalibrationError("Calibration snapshot was not supplied.")
        return _check_snapshot_reference(snapshot, reference)

    def close(self) -> None:
        return None


class RemoteArtifactResolver:
    """Fetch approved artifacts/calibration and cache only immutable lineage."""

    def __init__(self, client: Any) -> None:
        self._client = client
        self._temporary = tempfile.TemporaryDirectory(prefix="crystal-remote-artifacts-")
        self._root = Path(self._temporary.name)
        self._artifacts: dict[tuple[str, str], Path] = {}
        self._calibrations: dict[tuple[str, str], CalibrationSnapshot] = {}

    def resolve(self, artifact: StageArtifact) -> Path:
        key = (artifact.model_version_id, artifact.checksum)
        cached = self._artifacts.get(key)
        if cached is not None and cached.is_file():
            return cached
        content = self._client.get_artifact_bytes(artifact.model_version_id)
        if not isinstance(content, bytes) or not content or len(content) > MAX_ARTIFACT_BYTES:
            raise ArtifactValidationError("Remote artifact is empty, invalid, or too large.")
        if hashlib.sha256(content).hexdigest() != artifact.checksum:
            raise ArtifactValidationError("Remote artifact checksum mismatch.")
        target = (
            self._root
            / f"{hashlib.sha256(key[0].encode()).hexdigest()[:16]}-{artifact.checksum}.onnx"
        )
        target.write_bytes(content)
        self._artifacts[key] = target
        if len(self._artifacts) > MAX_CACHED_ARTIFACTS:
            old_key, old_path = next(iter(self._artifacts.items()))
            self._artifacts.pop(old_key, None)
            old_path.unlink(missing_ok=True)
        return target

    def calibration(self, reference: CalibrationReference) -> CalibrationSnapshot:
        key = (reference.calibration_version_id, reference.calibration_checksum)
        cached = self._calibrations.get(key)
        if cached is not None:
            return cached
        payload = self._client.get_calibration(reference.calibration_version_id)
        snapshot = _snapshot_payload(payload, reference)
        self._calibrations[key] = snapshot
        if len(self._calibrations) > MAX_CACHED_CALIBRATIONS:
            self._calibrations.pop(next(iter(self._calibrations)), None)
        return snapshot

    def close(self) -> None:
        self._temporary.cleanup()


__all__ = ["LocalArtifactResolver", "RemoteArtifactResolver"]
