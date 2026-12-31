"""Command-line interface for one-shot and continuous Crystal runtime inference."""

import argparse
import asyncio
import base64
import hashlib
import json
import re
import sys
import tempfile
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import structlog

from crystal_runtime.acquisition.confined_rtsp import (
    ConfinedRTSPCameraSource,
    ConfinedRTSPPolicy,
)
from crystal_runtime.acquisition.image import LocalImageSource
from crystal_runtime.acquisition.rtsp import RTSPCameraSource
from crystal_runtime.acquisition.usb import USBCameraSource
from crystal_runtime.acquisition.video import VideoSource
from crystal_runtime.artifact_resolver import LocalArtifactResolver, RemoteArtifactResolver
from crystal_runtime.capabilities import prepare_runtime_directories, probe_ocr, probe_runtime
from crystal_runtime.communication.api_client import RecipeSynchronizer, RuntimeAPIClient
from crystal_runtime.communication.event_publisher import EventPublisher
from crystal_runtime.communication.heartbeat import HeartbeatSender
from crystal_runtime.config import (
    ModelMetadata,
    OutputLayout,
    ResizeStrategy,
    RuntimeConfig,
    SupportedOutputFormat,
)
from crystal_runtime.contracts import (
    DropPolicy,
    ImageFrame,
    RuntimeEngineCapability,
    RuntimeRegistrationRequest,
    SourceType,
)
from crystal_runtime.exceptions import CrystalRuntimeError, InferenceError, OCRError, VideoEndError
from crystal_runtime.industrial import contracts as industrial_contracts
from crystal_runtime.industrial.mqtt import (
    IndustrialHTTPControlPlane,
    IndustrialMqttConnector,
)
from crystal_runtime.inference import MockInferenceProvider, OnnxObjectDetectionProvider
from crystal_runtime.logging import configure_logging
from crystal_runtime.pipeline.continuous import ContinuousPipeline
from crystal_runtime.pipeline.executor import SequentialPipeline
from crystal_runtime.pipeline.frame_buffer import BoundedFrameBuffer
from crystal_runtime.pipeline.stages import StageExecutor
from crystal_runtime.providers.ocr import OCRSettings
from crystal_runtime.rules.base import InspectionRuleConfig
from crystal_runtime.rules.evaluator import RuleEvaluator
from crystal_runtime.stage_manifest import StageExecutionManifest


def _usb_device(value: str) -> int | str:
    if value.isdecimal():
        device = int(value)
        if device <= 255:
            return device
    elif value.startswith("/dev/") and ".." not in Path(value).parts:
        return value
    raise argparse.ArgumentTypeError("USB device must be an index (0–255) or /dev/ device path")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="crystal-runtime",
        description="Run Crystal inference on an image or a continuous camera source.",
    )
    parser.add_argument("image_path", nargs="?", type=Path, help="Path to input image.")
    parser.add_argument("--image", dest="image_option", type=Path, help="Path to input image.")
    parser.add_argument(
        "--provider",
        choices=["mock", "onnx"],
        default="mock",
        help="Inference provider.",
    )
    parser.add_argument(
        "--execution-profile",
        choices=["cpu", "gpu"],
        default=None,
        help="ONNX execution profile; GPU fails closed unless an explicit fallback policy is set.",
    )
    parser.add_argument(
        "--gpu-cpu-fallback-policy",
        choices=["disabled", "allow_cpu"],
        default=None,
        help="Explicitly permit CPU execution for unsupported CUDA graph nodes.",
    )
    parser.add_argument("--model", type=Path, default=None, help="Path to an ONNX model.")
    parser.add_argument(
        "--output-format",
        choices=[item.value for item in SupportedOutputFormat],
        default=SupportedOutputFormat.YOLO_V8.value,
        help="Expected ONNX output tensor format.",
    )
    parser.add_argument(
        "--output-layout",
        choices=[item.value for item in OutputLayout],
        default=OutputLayout.AUTO.value,
        help="YOLO output layout; auto rejects ambiguous shapes.",
    )
    parser.add_argument("--confidence", type=float, default=0.25, help="Confidence threshold.")
    parser.add_argument("--iou", type=float, default=0.45, help="NMS IoU threshold.")
    parser.add_argument("--max-detections", type=int, default=100)
    parser.add_argument("--input-width", type=int, default=None)
    parser.add_argument("--input-height", type=int, default=None)
    parser.add_argument(
        "--input-name", default=None, help="ONNX input name (auto-discovered by default)."
    )
    parser.add_argument(
        "--output-name", default=None, help="ONNX output name (first output by default)."
    )
    parser.add_argument("--model-id", default="default-detector")
    parser.add_argument("--model-version", default="demo-v1")
    parser.add_argument("--model-version-id", default=None)
    parser.add_argument(
        "--task",
        choices=("object_detection", "anomaly", "segmentation", "classification"),
        default="object_detection",
    )
    parser.add_argument("--signature", default=None, help="Validated advanced task signature JSON.")
    parser.add_argument("--model-checksum", default=None)
    parser.add_argument("--contract-version", choices=["1.0"], default="1.0")
    parser.add_argument("--inspection-id", default=None)
    parser.add_argument("--class-names", default=None, help="Comma-separated class names.")
    parser.add_argument("--normalized-boxes", action="store_true")
    parser.add_argument("--mean", nargs=3, type=float, default=None, help="Per-channel mean.")
    parser.add_argument("--std", nargs=3, type=float, default=None, help="Per-channel std.")
    parser.add_argument(
        "--resize-strategy",
        choices=[item.value for item in ResizeStrategy],
        default=ResizeStrategy.LETTERBOX.value,
    )
    parser.add_argument("--log-level", default="INFO")
    parser.add_argument("--no-json-logs", action="store_true")
    parser.add_argument(
        "--rules",
        default=None,
        help="JSON array of sequential inspection rules to evaluate after inference.",
    )

    parser.add_argument(
        "--stage-manifest",
        default=None,
        help="JSON stage execution manifest for advanced providers.",
    )
    parser.add_argument(
        "--artifact-dir",
        type=Path,
        default=None,
        help="Directory containing server-written one-shot stage artifacts.",
    )
    parser.add_argument(
        "--allow-test-artifacts",
        action="store_true",
        help="Explicitly allow test-only artifacts in a stage manifest.",
    )

    # Step 7 registration and continuous acquisition modes.
    parser.add_argument("--register", "--registration", dest="register", action="store_true")
    parser.add_argument("--continuous", action="store_true")
    parser.add_argument(
        "--preview-stream",
        action="store_true",
        help="Stream bounded JPEG frames as length-prefixed binary data on stdout.",
    )
    parser.add_argument(
        "--tracking",
        action="store_true",
        help="Enable continuous ByteTrack IDs (install the runtime tracking extra).",
    )
    parser.add_argument("--video", type=Path, default=None, help="Recorded MP4/video path.")
    parser.add_argument(
        "--usb", type=_usb_device, default=None, help="USB camera index or /dev/ device path."
    )
    parser.add_argument("--rtsp", default=None, help="RTSP/RTSPS camera URL.")
    parser.add_argument(
        "--rtsp-allowed-endpoint",
        action="append",
        default=None,
        help="Exact allowlisted RTSP endpoint; repeat for multiple cameras.",
    )
    parser.add_argument(
        "--rtsp-allowed-ip",
        action="append",
        default=None,
        help="Approved private IP or CIDR for DNS-pinned camera addresses.",
    )
    parser.add_argument("--rtsp-egress-policy", default=None)
    parser.add_argument("--rtsp-decoder", default=None)
    parser.add_argument("--rtsp-connect-timeout", type=float, default=None)
    parser.add_argument("--rtsp-read-timeout", type=float, default=None)
    parser.add_argument("--rtsp-max-frame-bytes", type=int, default=None)
    parser.add_argument("--loop-video", action="store_true", help="Loop a finite video.")
    parser.add_argument(
        "--max-frames", type=int, default=None, help="Stop after N acquired frames."
    )
    parser.add_argument("--api-url", default=None, help="Control-plane API base URL.")
    parser.add_argument("--api-token", "--token", dest="api_token", default=None)
    parser.add_argument("--api-timeout", type=float, default=None)
    parser.add_argument("--camera-id", default=None)
    parser.add_argument("--station-id", default=None)
    parser.add_argument("--camera-name", "--name", dest="camera_name", default=None)
    parser.add_argument("--source-type", choices=[item.value for item in SourceType], default=None)
    parser.add_argument("--source-config", default=None, help="Bounded registration JSON object.")
    parser.add_argument("--buffer-size", type=int, default=None)
    parser.add_argument("--drop-policy", choices=[item.value for item in DropPolicy], default=None)
    parser.add_argument("--heartbeat-interval", type=float, default=None)
    parser.add_argument("--recipe-poll-interval", type=float, default=None)
    parser.add_argument("--trigger-timeout", type=float, default=None)
    parser.add_argument("--reconnect-attempts", type=int, default=None)
    parser.add_argument("--reconnect-initial-backoff", type=float, default=None)
    parser.add_argument("--reconnect-max-backoff", type=float, default=None)
    parser.add_argument("--preview", dest="preview_enabled", action="store_true")
    parser.add_argument("--event-buffer-dir", type=Path, default=None)
    parser.add_argument("--cache-dir", type=Path, default=None, help="Writable runtime cache.")
    parser.add_argument("--event-buffer-limit", type=int, default=None)
    parser.add_argument(
        "--capabilities",
        action="store_true",
        help="Print engine capability report with unavailable reasons and exit.",
    )

    # Factory-local industrial MQTT connectivity owned by this runtime.
    parser.add_argument(
        "--industrial",
        action="store_true",
        help="Run the factory-local industrial MQTT edge connector.",
    )
    parser.add_argument("--simulation-replay-root", type=Path, default=None)
    parser.add_argument("--industrial-ledger-dir", type=Path, default=None)
    parser.add_argument("--industrial-poll-interval", type=float, default=None)
    parser.add_argument("--industrial-max-payload", type=int, default=None)
    parser.add_argument("--pretty", action="store_true", help="Pretty-print JSON output.")
    parser.add_argument(
        "--persistent-server",
        action="store_true",
        help="Run the persistent local IPC inference server instead of one-shot inference.",
    )
    parser.add_argument(
        "--socket-path",
        default=None,
        help="Unix-domain socket path for the persistent IPC server.",
    )
    return parser


def _startup_capabilities(config: RuntimeConfig) -> Any:
    prepare_runtime_directories(config)
    capabilities = probe_runtime(config)
    logger = structlog.get_logger("crystal_runtime.startup")
    for name, capability in capabilities.engines.items():
        if capability.available:
            logger.info(
                "runtime_capability",
                engine=name,
                available=True,
                version=capability.version,
            )
        else:
            logger.warning(
                "runtime_capability_unavailable",
                engine=name,
                reason=capability.reason,
            )
    for name, capability in capabilities.storage.items():
        if not capability.available:
            logger.warning(
                "runtime_storage_unavailable",
                directory=name,
                path=capability.path,
                reason=capability.reason,
            )
    return capabilities


def _create_provider(config: RuntimeConfig) -> Any:
    if config.provider == "mock":
        provider = MockInferenceProvider(config.model_metadata)
        provider.load(str(config.model_path) if config.model_path is not None else "")
        return provider
    if config.provider == "onnx":
        if config.model_path is None:
            raise CrystalRuntimeError("--model is required when --provider onnx is selected.")
        if config.model_metadata.task != "object_detection":
            from crystal_runtime.providers.anomaly_segmentation import create_primary_task_provider

            checksum = config.model_metadata.model_checksum
            signature = config.model_metadata.signature
            if not checksum or signature is None:
                raise CrystalRuntimeError(
                    "Advanced primary tasks require a validated signature and model checksum."
                )
            return create_primary_task_provider(
                task=config.model_metadata.task,
                model_path=config.model_path,
                checksum=checksum,
                model_version_id=(
                    config.model_metadata.artifact_version_id or config.model_metadata.model_id
                ),
                model_version=config.model_metadata.model_version,
                signature=signature,
                config=config,
            )
        provider = OnnxObjectDetectionProvider(
            metadata=config.model_metadata,
            config=config,
        )
        provider.load(config.model_path)
        return provider
    raise CrystalRuntimeError(f"Unsupported provider: {config.provider}")


def _recipe_provider_factory(config: RuntimeConfig, api_client: Any) -> Any:
    """Build a replacement provider from the exact recipe artifact identity."""

    def factory(recipe: Any, metadata: ModelMetadata) -> Any:
        # Always load the real artifact from the recipe when API credentials
        # are available — regardless of the initial provider type. The initial
        # provider (e.g. mock) is only a placeholder before the recipe loads.
        if api_client is None:
            if config.provider == "mock":
                provider = MockInferenceProvider(metadata)
                provider.load("")
                return provider
            raise CrystalRuntimeError(
                "Recipe model reload requires authenticated artifact delivery"
            )
        content = api_client.get_artifact_bytes(recipe.model_version_id)
        checksum = recipe.model_checksum
        if not checksum or hashlib.sha256(content).hexdigest() != checksum:
            raise CrystalRuntimeError("Reloaded model artifact checksum does not match the recipe")
        with tempfile.TemporaryDirectory(prefix="crystal-recipe-reload-") as directory:
            path = Path(directory) / "model.onnx"
            path.write_bytes(content)
            if metadata.task != "object_detection":
                from crystal_runtime.providers.anomaly_segmentation import (
                    create_primary_task_provider,
                )

                if metadata.signature is None:
                    raise CrystalRuntimeError("Advanced recipe model signature is missing.")
                return create_primary_task_provider(
                    task=metadata.task,
                    model_path=path,
                    checksum=checksum,
                    model_version_id=recipe.model_version_id,
                    model_version=metadata.model_version,
                    signature=metadata.signature,
                    config=config,
                )
            provider = OnnxObjectDetectionProvider(metadata=metadata, config=config)
            provider.load(path)
            return provider

    return factory


def _parse_rules(raw_rules: str | None) -> list[InspectionRuleConfig] | None:
    if raw_rules is None:
        return None
    value = json.loads(raw_rules)
    if not isinstance(value, list):
        raise ValueError("--rules must be a JSON array")
    return [InspectionRuleConfig.model_validate(rule) for rule in value]


def _parse_stage_manifest(raw_manifest: str | None) -> StageExecutionManifest | None:
    if raw_manifest is None:
        return None
    value = json.loads(raw_manifest)
    if not isinstance(value, dict):
        raise ValueError("--stage-manifest must be a JSON object")
    return StageExecutionManifest.model_validate(value)


def _validate_manifest_ocr(manifest: StageExecutionManifest) -> None:
    """Probe each OCR stage with its actual language and resource settings."""
    for stage in manifest.stages:
        if stage.provider != "ocr":
            continue
        settings = OCRSettings.model_validate(stage.options)
        capability = probe_ocr(settings)
        if not capability.available:
            raise OCRError(capability.reason or "OCR engine unavailable.")


def _build_metadata(args: argparse.Namespace) -> ModelMetadata:
    class_names = (
        [name.strip() for name in args.class_names.split(",") if name.strip()]
        if args.class_names
        else []
    )
    values: dict[str, Any] = {
        "model_id": args.model_id,
        "model_version": args.model_version,
        "artifact_version_id": getattr(args, "model_version_id", None),
        "task": getattr(args, "task", "object_detection"),
        "model_checksum": getattr(args, "model_checksum", None),
        "input_name": args.input_name,
        "output_name": args.output_name,
        "output_format": SupportedOutputFormat(args.output_format),
        "output_layout": OutputLayout(args.output_layout),
        "class_names": class_names,
        "normalized_boxes": args.normalized_boxes,
        "resize_strategy": ResizeStrategy(args.resize_strategy),
    }
    raw_signature = getattr(args, "signature", None)
    if raw_signature:
        signature = json.loads(raw_signature)
        if not isinstance(signature, dict):
            raise ValueError("--signature must be a JSON object.")
        values["signature"] = signature
    if args.input_width is not None:
        values["input_width"] = args.input_width
    if args.input_height is not None:
        values["input_height"] = args.input_height
    if args.mean is not None:
        values["mean"] = tuple(args.mean)
    if args.std is not None:
        values["std"] = tuple(args.std)
    return ModelMetadata(**values)


def _rtsp_policy_from_args(
    args: argparse.Namespace, config: RuntimeConfig
) -> ConfinedRTSPPolicy | None:
    endpoints = (
        tuple(args.rtsp_allowed_endpoint)
        if args.rtsp_allowed_endpoint is not None
        else tuple(config.rtsp_allowed_endpoints)
    )
    networks = (
        tuple(args.rtsp_allowed_ip)
        if args.rtsp_allowed_ip is not None
        else tuple(config.rtsp_allowed_ips)
    )
    egress_policy = args.rtsp_egress_policy or config.rtsp_egress_policy
    if not endpoints and not egress_policy:
        return None
    return ConfinedRTSPPolicy(
        allowed_endpoints=endpoints,
        allowed_ips=networks,
        egress_policy=egress_policy or "",
        connect_timeout_seconds=(
            config.rtsp_connect_timeout_seconds
            if args.rtsp_connect_timeout is None
            else args.rtsp_connect_timeout
        ),
        read_timeout_seconds=(
            config.rtsp_read_timeout_seconds
            if args.rtsp_read_timeout is None
            else args.rtsp_read_timeout
        ),
        max_frame_bytes=(
            config.rtsp_max_frame_bytes
            if args.rtsp_max_frame_bytes is None
            else args.rtsp_max_frame_bytes
        ),
        decoder_path=args.rtsp_decoder or config.rtsp_decoder_path,
    )


def _source_from_args(args: argparse.Namespace, config: RuntimeConfig) -> Any:
    selected = [args.video is not None, args.usb is not None, args.rtsp is not None]
    if sum(selected) > 1:
        raise ValueError("specify only one of --video, --usb, or --rtsp")
    reconnect = {
        "max_reconnect_attempts": (
            config.reconnect_max_attempts
            if args.reconnect_attempts is None
            else args.reconnect_attempts
        ),
        "initial_backoff_seconds": (
            config.reconnect_initial_backoff_seconds
            if args.reconnect_initial_backoff is None
            else args.reconnect_initial_backoff
        ),
        "max_backoff_seconds": (
            config.reconnect_max_backoff_seconds
            if args.reconnect_max_backoff is None
            else args.reconnect_max_backoff
        ),
    }
    if args.video is not None:
        return VideoSource(args.video, loop=args.loop_video, **reconnect)
    if args.usb is not None:
        return USBCameraSource(args.usb, **reconnect)
    if args.rtsp is not None:
        policy = _rtsp_policy_from_args(args, config)
        if policy is not None:
            return ConfinedRTSPCameraSource(
                args.rtsp,
                policy=policy,
                camera_id=args.camera_id or config.camera_id,
                **reconnect,
            )
        return RTSPCameraSource(args.rtsp, **reconnect)
    return None


def _preview_stream_main(args: argparse.Namespace, source: Any) -> int:
    """Write 5 fps max length-prefixed JPEG snapshots without inference."""
    if source is None:
        raise ValueError("preview streaming requires --video, --usb, or --rtsp")
    if isinstance(source, ConfinedRTSPCameraSource):
        capabilities = probe_runtime(RuntimeConfig(rtsp_decoder_path=source.policy.decoder_path))
        if not capabilities.engines["ffmpeg"].available:
            raise InferenceError(
                capabilities.engines["ffmpeg"].reason or "RTSP decoder engine unavailable."
            )
    import struct

    from crystal_runtime.communication.event_publisher import EventPublisher

    encoder = EventPublisher(client=None)
    output = sys.stdout.buffer
    interval = 0.2
    frame_count = 0
    deadline = time.monotonic()
    frames = BoundedFrameBuffer(capacity=1, policy=DropPolicy.DROP_OLDEST)
    stop_producer = threading.Event()
    producer_done = threading.Event()
    producer_error: list[Exception] = []

    def acquire_frames() -> None:
        try:
            open_source = getattr(source, "open", None)
            if callable(open_source):
                open_source()
            while not stop_producer.is_set():
                acquire = getattr(source, "acquire_with_reconnect", None)
                try:
                    frame = acquire() if callable(acquire) else source.acquire()
                except (StopIteration, VideoEndError):
                    return
                frames.put(frame, block=False)
        except Exception as exc:
            producer_error.append(exc)
        finally:
            producer_done.set()
            frames.close()

    producer = threading.Thread(
        target=acquire_frames, name="crystal-preview-acquisition", daemon=True
    )
    producer.start()
    try:
        while args.max_frames is None or frame_count < args.max_frames:
            frame = frames.get(timeout=0.1)
            while frame is None and not producer_done.is_set():
                frame = frames.get(timeout=0.1)
            if frame is None:
                if producer_error:
                    raise producer_error[0]
                return 0
            jpeg = encoder.encode_preview_bytes(frame)
            output.write(struct.pack("!I", len(jpeg)))
            output.write(jpeg)
            output.flush()
            frame_count += 1
            deadline += interval
            delay = deadline - time.monotonic()
            if delay > 0 and (args.max_frames is None or frame_count < args.max_frames):
                time.sleep(delay)
            elif delay <= 0:
                deadline = time.monotonic()
    except (BrokenPipeError, KeyboardInterrupt):
        return 0
    except (CrystalRuntimeError, ValueError, OSError) as exc:
        message = re.sub(r"(?<=://)[^/\s@]+@", "***@", str(exc))
        print(f"Error: {message}", file=sys.stderr)
        return 1
    finally:
        stop_producer.set()
        frames.close()
        close_source = getattr(source, "close", None)
        if callable(close_source):
            close_source()
        producer.join(timeout=2)
    return 0


def _registration_main(args: argparse.Namespace) -> int:
    base = RuntimeConfig()
    source_config: Any = json.loads(args.source_config or "{}")
    if not isinstance(source_config, dict):
        raise ValueError("--source-config must be a JSON object")
    source_type = args.source_type
    if args.video is not None:
        source_type = source_type or SourceType.MP4.value
        source_config.setdefault("path", str(args.video))
    elif args.usb is not None:
        source_type = source_type or SourceType.USB.value
        source_config.setdefault("device", args.usb)
    elif args.rtsp is not None:
        source_type = source_type or SourceType.RTSP.value
        source_config.setdefault("url", args.rtsp)
    if source_type is None:
        raise ValueError("--source-type is required for registration")
    if not args.station_id or not args.camera_name:
        raise ValueError("registration requires --station-id and --camera-name")
    request = RuntimeRegistrationRequest(
        station_id=args.station_id,
        camera_id=args.camera_id,
        name=args.camera_name,
        source_type=source_type,
        source_config=source_config,
    )
    api_token = args.api_token or base.api_token
    if not api_token:
        raise ValueError("registration requires --api-token with a user access token")
    client = RuntimeAPIClient(
        args.api_url or base.api_base_url,
        token=api_token,
        timeout_seconds=args.api_timeout or base.api_timeout_seconds,
    )
    response = client.register(request)
    # The token is intentionally printed once; it is not written to logs or config files.
    print(response.model_dump_json())
    return 0


def _continuous_main(args: argparse.Namespace, source: Any) -> int:
    if source is None:
        raise ValueError("continuous mode requires --video, --usb, or --rtsp")
    base = RuntimeConfig()
    parsed_rules = _parse_rules(args.rules)
    metadata = _build_metadata(args)
    api_url = args.api_url or base.api_base_url
    api_token = args.api_token or base.api_token
    if args.api_url is not None and not api_token:
        raise ValueError("--api-token is required when --api-url is used for publishing")
    config = RuntimeConfig(
        provider=args.provider,
        execution_profile=args.execution_profile or base.execution_profile,
        gpu_cpu_fallback_policy=(args.gpu_cpu_fallback_policy or base.gpu_cpu_fallback_policy),
        model_path=args.model,
        tracking_enabled=args.tracking or base.tracking_enabled,
        confidence_threshold=args.confidence,
        iou_threshold=args.iou,
        max_detections=args.max_detections,
        log_level=args.log_level,
        log_json=not args.no_json_logs,
        model_metadata=metadata,
        rtsp_decoder_path=(
            source.policy.decoder_path
            if isinstance(source, ConfinedRTSPCameraSource)
            else base.rtsp_decoder_path
        ),
        api_base_url=api_url,
        api_token=api_token,
        camera_id=args.camera_id or base.camera_id,
        api_timeout_seconds=(
            base.api_timeout_seconds if args.api_timeout is None else args.api_timeout
        ),
        frame_buffer_capacity=(
            base.frame_buffer_capacity if args.buffer_size is None else args.buffer_size
        ),
        frame_drop_policy=(
            base.frame_drop_policy if args.drop_policy is None else args.drop_policy
        ),
        heartbeat_interval_seconds=(
            base.heartbeat_interval_seconds
            if args.heartbeat_interval is None
            else args.heartbeat_interval
        ),
        recipe_poll_interval_seconds=(
            base.recipe_poll_interval_seconds
            if args.recipe_poll_interval is None
            else args.recipe_poll_interval
        ),
        trigger_timeout_seconds=(
            base.trigger_timeout_seconds if args.trigger_timeout is None else args.trigger_timeout
        ),
        # New control-plane inspections require JPEG evidence for every frame.
        preview_enabled=bool(api_token) or args.preview_enabled or base.preview_enabled,
        preview_max_bytes=base.preview_max_bytes,
        event_buffer_dir=(
            base.event_buffer_dir if args.event_buffer_dir is None else args.event_buffer_dir
        ),
        cache_dir=base.cache_dir if args.cache_dir is None else args.cache_dir,
        event_buffer_limit=(
            base.event_buffer_limit if args.event_buffer_limit is None else args.event_buffer_limit
        ),
    )
    configure_logging(level=config.log_level, json_logs=config.log_json)
    capabilities = _startup_capabilities(config)
    if config.provider == "onnx" and not capabilities.engines["onnx"].available:
        raise InferenceError(capabilities.engines["onnx"].reason or "ONNX engine unavailable.")
    if (
        isinstance(source, ConfinedRTSPCameraSource)
        and not capabilities.engines["ffmpeg"].available
    ):
        raise InferenceError(
            capabilities.engines["ffmpeg"].reason or "RTSP decoder engine unavailable."
        )
    provider = None
    pipeline = None
    stage_executor = None
    try:
        provider = _create_provider(config)
        api_client = None
        publisher = None
        heartbeat = None
        recipe_synchronizer = None
        if api_token:
            api_client = RuntimeAPIClient(
                api_url, token=api_token, timeout_seconds=config.api_timeout_seconds
            )
            api_client.camera_id = config.camera_id
            publisher = EventPublisher(
                api_client,
                camera_id=config.camera_id,
                preview_enabled=config.preview_enabled,
                preview_max_bytes=config.preview_max_bytes,
                buffer_dir=config.event_buffer_dir,
                buffer_limit=config.event_buffer_limit,
            )
            heartbeat = HeartbeatSender(
                api_client,
                lambda: pipeline.snapshot_health(),
                interval_seconds=config.heartbeat_interval_seconds,
            )
            recipe_synchronizer = RecipeSynchronizer(
                api_client, interval_seconds=config.recipe_poll_interval_seconds
            )
        resolver = (
            RemoteArtifactResolver(api_client)
            if api_client is not None
            else LocalArtifactResolver(args.artifact_dir)
            if args.artifact_dir is not None
            else None
        )
        stage_executor = StageExecutor(
            resolver,
            allow_test_artifacts=args.allow_test_artifacts,
            config=config,
        )
        pipeline = ContinuousPipeline(
            config=config,
            provider=provider,
            source=source,
            event_publisher=publisher,
            heartbeat=heartbeat,
            recipe_synchronizer=recipe_synchronizer,
            stage_executor=stage_executor,
            rules=parsed_rules or [],
            max_frames=args.max_frames,
            provider_factory=_recipe_provider_factory(config, api_client),
        )
        pipeline.health.engine_capabilities = {
            name: RuntimeEngineCapability(
                name=capability.name,
                available=capability.available,
                version=capability.version,
                reason=capability.reason,
            )
            for name, capability in capabilities.engines.items()
        }
        pipeline.health.engine_capabilities["measurement"] = RuntimeEngineCapability(
            name="measurement",
            available=True,
            version="builtin",
        )
        pipeline.start()
        try:
            pipeline.wait()
        except KeyboardInterrupt:
            pass
        health = pipeline.snapshot_health()
        if health.status in {"error", "reconnecting"}:
            raise CrystalRuntimeError(health.last_error or "Camera capture failed")
        return 0
    finally:
        if pipeline is not None:
            pipeline.close()
        elif provider is not None:
            provider.close()
        if stage_executor is not None and pipeline is None:
            stage_executor.close()


def _capture_frame_for_trigger(
    source: Any,
    trigger: industrial_contracts.IndustrialTriggerMessage,
    *,
    camera_id: str,
    max_payload_bytes: int,
) -> dict[str, Any]:
    import cv2

    requested_at = datetime.now(UTC)
    frame: ImageFrame = source.acquire()
    captured_at = frame.acquired_at
    if captured_at.tzinfo is None or captured_at.utcoffset() is None:
        raise ValueError("camera acquisition timestamp must include a timezone")
    captured_at = captured_at.astimezone(UTC)
    started_at = frame.acquisition_started_at or captured_at
    ended_at = frame.acquisition_ended_at or captured_at
    if started_at.tzinfo is None or ended_at.tzinfo is None:
        raise ValueError("camera acquisition window must include timezones")
    started_at = started_at.astimezone(UTC)
    ended_at = ended_at.astimezone(UTC)
    if (
        started_at < requested_at - timedelta(seconds=1)
        or ended_at > trigger.expires_at
        or not started_at <= captured_at <= ended_at
    ):
        raise ValueError("camera frame falls outside the industrial trigger acquisition window")
    if camera_id and frame.camera_id is not None and frame.camera_id != camera_id:
        raise ValueError("camera frame identity does not match the configured camera")
    actual_camera_id = frame.camera_id or camera_id
    if not actual_camera_id:
        raise ValueError("industrial camera capture requires a configured camera identity")
    encoded_ok, encoded_image = cv2.imencode(".jpg", frame.image, [cv2.IMWRITE_JPEG_QUALITY, 90])
    if not encoded_ok:
        raise ValueError("camera frame could not be encoded as JPEG")
    image_bytes = encoded_image.tobytes()
    payload = {
        "filename": "camera-trigger.jpg",
        "content_type": "image/jpeg",
        "image_base64": base64.b64encode(image_bytes).decode("ascii"),
        "camera_id": actual_camera_id,
        "captured_at": captured_at.isoformat(),
        "acquisition_started_at": started_at.isoformat(),
        "acquisition_ended_at": ended_at.isoformat(),
        "frame_number": frame.frame_number,
        "source_generation": frame.source_generation,
    }
    industrial_contracts.assert_payload_size(
        industrial_contracts.encode_payload_dict({**trigger.to_trigger_payload(), **payload}),
        max_bytes=max_payload_bytes,
    )
    return payload


def _industrial_main(args: argparse.Namespace, source: Any = None) -> int:
    base = RuntimeConfig()
    api_token = args.api_token or base.api_token
    if not api_token:
        raise ValueError("industrial mode requires --api-token with a runtime token")
    config = RuntimeConfig(
        log_level=args.log_level,
        log_json=not args.no_json_logs,
        api_base_url=args.api_url or base.api_base_url,
        api_token=api_token,
        api_timeout_seconds=(
            base.api_timeout_seconds if args.api_timeout is None else args.api_timeout
        ),
        industrial_ledger_dir=(
            base.industrial_ledger_dir
            if args.industrial_ledger_dir is None
            else args.industrial_ledger_dir
        ),
        industrial_poll_interval_seconds=(
            base.industrial_poll_interval_seconds
            if args.industrial_poll_interval is None
            else args.industrial_poll_interval
        ),
        industrial_max_payload_bytes=(
            base.industrial_max_payload_bytes
            if args.industrial_max_payload is None
            else args.industrial_max_payload
        ),
    )
    configure_logging(level=config.log_level, json_logs=config.log_json)
    api_client = RuntimeAPIClient(
        config.api_base_url,
        token=config.api_token,
        timeout_seconds=config.api_timeout_seconds,
    )
    control_plane = IndustrialHTTPControlPlane(api_client)
    raw_config = control_plane.get_industrial_config()
    raw_config.setdefault("max_payload_bytes", config.industrial_max_payload_bytes)
    raw_config.setdefault("ledger_dir", str(config.industrial_ledger_dir))
    raw_config.setdefault("poll_interval_seconds", config.industrial_poll_interval_seconds)
    raw_config.setdefault("heartbeat_interval_seconds", config.heartbeat_interval_seconds)
    raw_config.setdefault("reconnect", {})
    raw_config.setdefault("qos", {})
    connector_config = industrial_contracts.IndustrialConnectorConfig.model_validate(raw_config)
    camera_id = args.camera_id or base.camera_id
    if source is not None and not camera_id:
        raise ValueError(
            "industrial camera capture requires --camera-id or CRYSTAL_RUNTIME_CAMERA_ID"
        )
    capture_trigger = None
    if source is not None:

        def capture_trigger(
            trigger: industrial_contracts.IndustrialTriggerMessage,
        ) -> dict[str, Any]:
            return _capture_frame_for_trigger(
                source,
                trigger,
                camera_id=camera_id or "",
                max_payload_bytes=connector_config.max_payload_bytes,
            )

    if getattr(args, "simulation_replay_root", None) is not None:
        from crystal_runtime.acquisition.replay import ReplayAcquisition

        replay = ReplayAcquisition(args.simulation_replay_root)
        capture_trigger = replay.capture

    connector = IndustrialMqttConnector(
        config=connector_config,
        control_plane=control_plane,
        capture_trigger=capture_trigger,
    )
    connector.start()
    try:
        while True:
            time.sleep(1.0)
    except KeyboardInterrupt:
        pass
    finally:
        connector.stop()
        if source is not None:
            source.close()
    return 0


def _persistent_server_main(args: argparse.Namespace) -> int:
    from crystal_runtime.config import RuntimeConfig
    from crystal_runtime.server import serve

    config = RuntimeConfig()
    socket_path = args.socket_path or config.persistent_socket
    return asyncio.run(
        serve(
            socket_path=socket_path,
            cache_dir=config.persistent_cache_dir,
            max_sessions=config.persistent_max_sessions,
            max_memory_bytes=config.persistent_max_memory_bytes,
            max_queue=config.persistent_max_queue,
            runtime_config=config,
            log_level=args.log_level,
            log_json=not args.no_json_logs,
        )
    )


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.capabilities:
        try:
            config = RuntimeConfig()
            if args.event_buffer_dir is not None:
                config = config.model_copy(update={"event_buffer_dir": args.event_buffer_dir})
            if args.cache_dir is not None:
                config = config.model_copy(update={"cache_dir": args.cache_dir})
            if args.rtsp_decoder is not None:
                config = config.model_copy(update={"rtsp_decoder_path": args.rtsp_decoder})
            capabilities = probe_runtime(config)
        except (CrystalRuntimeError, ValueError, OSError) as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1
        print(
            json.dumps(
                capabilities.model_dump(mode="json"),
                indent=2 if args.pretty else None,
            )
        )
        return 0
    try:
        if args.register:
            return _registration_main(args)
        if args.persistent_server:
            return _persistent_server_main(args)
        if args.industrial:
            source = None
            if args.video is not None or args.usb is not None or args.rtsp is not None:
                source = _source_from_args(args, RuntimeConfig())
            return _industrial_main(args, source)
        source = None
        if args.video is not None or args.usb is not None or args.rtsp is not None:
            source = _source_from_args(args, RuntimeConfig())
        if args.preview_stream:
            return _preview_stream_main(args, source)
        if args.continuous or source is not None or args.tracking:
            return _continuous_main(args, source)
    except (CrystalRuntimeError, ValueError, OSError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    image_path = args.image_option or args.image_path
    if image_path is None:
        parser.error("an input image is required (positional or --image)")
    if args.image_option is not None and args.image_path is not None:
        parser.error("specify the input image either positionally or with --image, not both")

    provider = None
    stage_executor = None
    stage_manifest = None
    try:
        parsed_rules = _parse_rules(args.rules)
        metadata = _build_metadata(args)
        base = RuntimeConfig()
        config = RuntimeConfig(
            provider=args.provider,
            execution_profile=args.execution_profile or base.execution_profile,
            gpu_cpu_fallback_policy=(args.gpu_cpu_fallback_policy or base.gpu_cpu_fallback_policy),
            model_path=args.model,
            confidence_threshold=args.confidence,
            iou_threshold=args.iou,
            max_detections=args.max_detections,
            log_level=args.log_level,
            log_json=not args.no_json_logs,
            model_metadata=metadata,
            event_buffer_dir=(
                base.event_buffer_dir if args.event_buffer_dir is None else args.event_buffer_dir
            ),
            cache_dir=base.cache_dir if args.cache_dir is None else args.cache_dir,
        )
        configure_logging(level=config.log_level, json_logs=config.log_json)
        capabilities = _startup_capabilities(config)
        stage_manifest = _parse_stage_manifest(args.stage_manifest)
        if stage_manifest is not None:
            _validate_manifest_ocr(stage_manifest)
            resolver = (
                LocalArtifactResolver(args.artifact_dir) if args.artifact_dir is not None else None
            )
            stage_executor = StageExecutor(
                resolver,
                allow_test_artifacts=args.allow_test_artifacts,
                config=config,
            )
            result = stage_executor.run_frame(
                LocalImageSource(image_path).acquire(),
                stage_manifest,
                include_rule_candidates=bool(parsed_rules),
            )
        else:
            if config.provider == "onnx" and not capabilities.engines["onnx"].available:
                raise InferenceError(
                    capabilities.engines["onnx"].reason or "ONNX engine unavailable."
                )
            provider = _create_provider(config)
            result = SequentialPipeline(config=config, provider=provider).run(
                LocalImageSource(image_path),
                include_rule_candidates=bool(parsed_rules),
            )
        result.contract_version = args.contract_version
        result.inspection_id = args.inspection_id
        rule_evaluation = (
            RuleEvaluator(parsed_rules).evaluate(
                result.rule_detections if parsed_rules else result.detections
            )
            if parsed_rules is not None
            else None
        )
    except (CrystalRuntimeError, ValueError, OSError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    finally:
        if provider is not None:
            provider.close()
        if stage_executor is not None:
            stage_executor.close()

    indent = 2 if args.pretty else None
    payload = result.model_dump(mode="json")
    if args.model_version_id is not None:
        payload["model_version_id"] = args.model_version_id
    elif stage_manifest is not None:
        payload["model_version_id"] = stage_manifest.model_version_id
    if rule_evaluation is not None:
        payload["rule_evaluation"] = rule_evaluation.model_dump(mode="json")
    print(json.dumps(payload, indent=indent))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
