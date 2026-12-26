"""RTSP network camera acquisition through OpenCV."""

from urllib.parse import urlsplit, urlunsplit

from crystal_runtime.acquisition.base import OpenCVSource
from crystal_runtime.exceptions import ImageAcquisitionError


def _safe_url(url: str) -> str:
    """Remove userinfo before a URL is exposed in frame metadata or errors."""
    parsed = urlsplit(url)
    if not parsed.hostname:
        return url
    host = parsed.hostname
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    if parsed.port is not None:
        host = f"{host}:{parsed.port}"
    return urlunsplit((parsed.scheme, host, parsed.path, "", ""))


class RTSPCameraSource(OpenCVSource):
    """Acquire frames from an RTSP/RTSPS URL with lifecycle management."""

    def __init__(self, url: str, **kwargs) -> None:
        self._has_capture_connector = kwargs.get("capture_factory") is not None
        self.url = url
        super().__init__(url, source_label=_safe_url(url), **kwargs)

    def _validate_source(self) -> None:
        parsed = urlsplit(self.url)
        if parsed.scheme not in {"rtsp", "rtsps"} or not parsed.netloc:
            raise ImageAcquisitionError("RTSP source must be an rtsp:// or rtsps:// URL")

    def _create_capture(self):
        if not self._has_capture_connector:
            raise ImageAcquisitionError(
                "RTSP acquisition is unavailable: OpenCV cannot enforce endpoint, DNS and "
                "redirect restrictions. A network-confined connector is required."
            )
        # Injection is for trusted adapters/tests, never untrusted runtime configuration.
        return super()._create_capture()


RTSPSource = RTSPCameraSource
RTSPAcquisition = RTSPCameraSource
RTSPCameraAcquisition = RTSPCameraSource

__all__ = ["RTSPAcquisition", "RTSPCameraAcquisition", "RTSPCameraSource", "RTSPSource"]
