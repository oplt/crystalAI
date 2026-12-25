"""USB camera acquisition through OpenCV."""

from crystal_runtime.acquisition.base import OpenCVSource


class USBCameraSource(OpenCVSource):
    """Acquire frames from a USB device index or OpenCV device path."""

    def __init__(self, device: int | str = 0, **kwargs) -> None:
        self.device = device
        super().__init__(device, source_label=f"usb:{device}", **kwargs)


USBSource = USBCameraSource
USBCameraAcquisition = USBCameraSource
USBAcquisition = USBCameraSource

__all__ = ["USBSource", "USBAcquisition", "USBCameraAcquisition", "USBCameraSource"]
