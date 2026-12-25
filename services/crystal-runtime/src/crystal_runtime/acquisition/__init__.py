"""Image, recorded video, USB, and RTSP acquisition adapters."""

from crystal_runtime.acquisition.base import (
    ImageAcquisition,
    ImageSource,
    ManagedImageSource,
    OpenCVSource,
)
from crystal_runtime.acquisition.image import (
    LocalImageAcquisition,
    LocalImageAdapter,
    LocalImageSource,
)
from crystal_runtime.acquisition.rtsp import (
    RTSPAcquisition,
    RTSPCameraAcquisition,
    RTSPCameraSource,
    RTSPSource,
)
from crystal_runtime.acquisition.usb import (
    USBAcquisition,
    USBCameraAcquisition,
    USBCameraSource,
    USBSource,
)
from crystal_runtime.acquisition.video import (
    LocalVideoSource,
    MP4VideoSource,
    RecordedVideoSource,
    VideoAcquisition,
    VideoEndError,
    VideoSource,
)

__all__ = [
    "ImageAcquisition",
    "ImageSource",
    "LocalImageAcquisition",
    "LocalImageAdapter",
    "LocalImageSource",
    "LocalVideoSource",
    "MP4VideoSource",
    "ManagedImageSource",
    "OpenCVSource",
    "RecordedVideoSource",
    "RTSPAcquisition",
    "RTSPCameraAcquisition",
    "RTSPCameraSource",
    "RTSPSource",
    "USBAcquisition",
    "USBCameraAcquisition",
    "USBCameraSource",
    "USBSource",
    "VideoAcquisition",
    "VideoEndError",
    "VideoSource",
]
