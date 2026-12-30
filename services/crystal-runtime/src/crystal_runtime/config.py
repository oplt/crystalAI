"""Typed runtime configuration and model metadata."""

import os
import tempfile
from enum import StrEnum
from pathlib import Path
from typing import Any, Literal

from pydantic import AliasChoices, BaseModel, Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from crystal_runtime.contracts import (
    MAX_PREVIEW_BYTES,
    DropPolicy,
    SourceType,
)


class SupportedOutputFormat(StrEnum):
    """Explicitly supported ONNX object detection output tensor formats."""

    YOLO_V8 = "yolo_v8"
    YOLO_V5 = "yolo_v5"
    NMS_FREE = "nms_free"


class OutputLayout(StrEnum):
    """Layout of YOLO output tensors when automatic detection is ambiguous."""

    AUTO = "auto"
    CHW = "chw"
    HWC = "hwc"


class ResizeStrategy(StrEnum):
    """Image resize strategy for model input preparation."""

    LETTERBOX = "letterbox"
    STRETCH = "stretch"
    CROP = "crop"


class ModelMetadata(BaseModel):
    """Explicit model input/output metadata contract."""

    model_id: str = Field(default="default-detector", min_length=1)
    model_version: str = Field(default="demo-v1", min_length=1)
    artifact_version_id: str | None = None
    task: Literal["object_detection", "anomaly", "segmentation", "classification"] = (
        "object_detection"
    )
    signature: dict[str, Any] | None = None
    model_checksum: str | None = None
    input_name: str | None = Field(default=None, min_length=1)
    # ``None`` lets the ONNX adapter discover a single model input name.
    output_name: str | None = Field(default=None)
    input_width: int = Field(default=640, gt=0)
    input_height: int = Field(default=640, gt=0)
    output_format: SupportedOutputFormat = Field(default=SupportedOutputFormat.YOLO_V8)
    output_layout: OutputLayout = Field(
        default=OutputLayout.AUTO,
        description="YOLO output layout; auto uses class metadata and rejects ambiguity.",
    )
    class_names: list[str] = Field(default_factory=list)
    normalized_boxes: bool = Field(
        default=False,
        description="Whether model outputs box coordinates normalized to [0, 1].",
    )
    resize_strategy: ResizeStrategy = Field(default=ResizeStrategy.LETTERBOX)
    mean: tuple[float, float, float] = Field(default=(0.0, 0.0, 0.0))
    std: tuple[float, float, float] = Field(default=(255.0, 255.0, 255.0))

    @field_validator("std")
    @classmethod
    def _validate_std_nonzero(cls, v: tuple[float, float, float]) -> tuple[float, float, float]:
        if any(s <= 0.0 for s in v):
            raise ValueError("All std values must be strictly positive.")
        return v


class RuntimeConfig(BaseSettings):
    """Environment-backed configuration for Crystal runtime."""

    model_config = SettingsConfigDict(
        env_prefix="CRYSTAL_RUNTIME_",
        env_file=".env",
        extra="ignore",
        populate_by_name=True,
    )

    provider: Literal["mock", "onnx"] = Field(
        default="mock", description="Inference provider: 'mock' or 'onnx'."
    )
    execution_profile: Literal["cpu", "gpu"] = Field(
        default="cpu", description="ONNX execution profile; GPU requests never fall back silently."
    )
    gpu_cpu_fallback_policy: Literal["disabled", "allow_cpu"] = Field(
        default="disabled",
        description="Explicitly permit CPU execution when CUDA cannot execute a graph node.",
    )
    gpu_device_id: int = Field(default=0, ge=0)
    gpu_vram_budget_bytes: int = Field(default=8 * 1024**3, gt=0)
    gpu_model_vram_reservation_bytes: int = Field(default=2 * 1024**3, gt=0)
    gpu_max_loaded_models: int = Field(default=2, gt=0)
    gpu_max_concurrent_inferences: int = Field(default=1, gt=0)
    gpu_admission_timeout_seconds: float = Field(default=30.0, gt=0.0)
    model_path: Path | None = Field(default=None, description="Path to ONNX model file.")
    confidence_threshold: float = Field(default=0.25, ge=0.0, le=1.0)
    iou_threshold: float = Field(default=0.45, ge=0.0, le=1.0)
    max_detections: int = Field(default=100, gt=0)
    log_level: str = Field(default="INFO")
    log_json: bool = Field(default=True)
    onnx_intra_op_threads: int = Field(default=1, gt=0)
    onnx_inter_op_threads: int = Field(default=1, gt=0)
    model_metadata: ModelMetadata = Field(default_factory=ModelMetadata)

    # Step 7 standalone acquisition and control-plane settings.
    tracking_enabled: bool = Field(default=False)
    tracking_max_gap_seconds: float = Field(default=30.0, gt=0, le=3600, allow_inf_nan=False)
    tracking_zones: list[dict[str, Any]] = Field(default_factory=list)
    tracking_max_tracks: int = Field(default=4096, gt=0, le=100000)
    tracking_track_ttl_seconds: float = Field(default=60.0, gt=0.0, le=86400.0)
    api_base_url: str = Field(
        default="http://127.0.0.1:8000/api/v1/crystal",
        min_length=1,
        validation_alias=AliasChoices("api_base_url", "api_url"),
    )
    api_token: str | None = Field(
        default=None,
        validation_alias=AliasChoices("api_token", "token"),
    )
    camera_id: str | None = Field(default=None, min_length=1, max_length=128)
    api_timeout_seconds: float = Field(default=10.0, gt=0.0, le=300.0)
    frame_buffer_capacity: int = Field(
        default=2,
        gt=0,
        validation_alias=AliasChoices("frame_buffer_capacity", "frame_buffer_size", "buffer_size"),
    )
    frame_drop_policy: DropPolicy = Field(
        default=DropPolicy.DROP_OLDEST,
        validation_alias=AliasChoices("frame_drop_policy", "drop_policy"),
    )
    heartbeat_interval_seconds: float = Field(default=5.0, gt=0.0)
    recipe_poll_interval_seconds: float = Field(default=30.0, gt=0.0)
    trigger_timeout_seconds: float = Field(default=5.0, gt=0.0)
    reconnect_max_attempts: int = Field(default=3, ge=0)
    reconnect_initial_backoff_seconds: float = Field(default=0.5, ge=0.0)
    reconnect_max_backoff_seconds: float = Field(default=5.0, ge=0.0)
    preview_enabled: bool = Field(default=False)
    preview_max_bytes: int = Field(default=MAX_PREVIEW_BYTES, gt=0, le=MAX_PREVIEW_BYTES)
    event_buffer_dir: Path | None = Field(default=None)
    cache_dir: Path | None = Field(default=None)
    event_buffer_limit: int = Field(default=1000, gt=0, le=10000)
    source_type: SourceType | None = Field(default=None)
    video_path: Path | None = Field(default=None)
    usb_device: int | str = Field(default=0)
    rtsp_url: str | None = Field(default=None)

    # Factory-local industrial MQTT connector settings.
    industrial_enabled: bool = Field(default=False)
    industrial_ledger_dir: Path | None = Field(default=None)
    industrial_poll_interval_seconds: float = Field(default=2.0, gt=0.0, le=600.0)
    industrial_max_payload_bytes: int = Field(default=2 * 1024 * 1024, gt=0, le=64 * 1024 * 1024)
    industrial_allowed_hosts: str = Field(default="")
    rtsp_allowed_endpoints: tuple[str, ...] = Field(default=())
    rtsp_allowed_ips: tuple[str, ...] = Field(default=())
    rtsp_egress_policy: str | None = Field(default=None)
    rtsp_decoder_path: str = Field(default="ffmpeg", min_length=1)
    rtsp_connect_timeout_seconds: float = Field(default=5.0, gt=0.0, le=60.0)
    rtsp_read_timeout_seconds: float = Field(default=5.0, gt=0.0, le=60.0)
    rtsp_max_frame_bytes: int = Field(default=16 * 1024 * 1024, gt=0, le=64 * 1024 * 1024)

    # Persistent local IPC server (off by default; must be explicitly enabled).
    persistent_enabled: bool = Field(
        default=False,
        description="Run the persistent local IPC inference server instead of one-shot mode.",
    )
    persistent_socket: str = Field(
        default=str(
            Path(tempfile.gettempdir()) / f"crystal-runtime-{os.getuid()}" / "runtime.sock"
        ),
        description="Unix-domain socket path for the persistent IPC server.",
    )
    persistent_cache_dir: str = Field(
        default=str(Path(tempfile.gettempdir()) / f"crystal-runtime-{os.getuid()}" / "cache"),
        description="Content-addressed artifact and session cache directory.",
    )
    persistent_max_sessions: int = Field(default=8, gt=0, le=256)
    persistent_max_memory_bytes: int = Field(
        default=2 * 1024 * 1024 * 1024,
        gt=0,
        description="Approximate byte budget for cached model sessions.",
    )
    persistent_max_queue: int = Field(default=64, gt=0, le=10000)

    @model_validator(mode="after")
    def _validate_reconnect_backoff(self) -> "RuntimeConfig":
        if self.reconnect_max_backoff_seconds < self.reconnect_initial_backoff_seconds:
            raise ValueError("maximum reconnect backoff must be at least the initial backoff")
        if self.gpu_cpu_fallback_policy != "disabled" and self.execution_profile != "gpu":
            raise ValueError("GPU CPU fallback policy requires execution_profile='gpu'")
        if self.gpu_model_vram_reservation_bytes > self.gpu_vram_budget_bytes:
            raise ValueError("per-model GPU VRAM reservation cannot exceed the device budget")
        return self

    @property
    def frame_buffer_size(self) -> int:
        return self.frame_buffer_capacity

    @property
    def drop_policy(self) -> DropPolicy:
        return self.frame_drop_policy

    @property
    def api_url(self) -> str:
        return self.api_base_url
