"""Command-line interface for one-shot and continuous Crystal runtime inference."""

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from crystal_runtime.acquisition.image import LocalImageSource
from crystal_runtime.acquisition.rtsp import RTSPCameraSource
from crystal_runtime.acquisition.usb import USBCameraSource
from crystal_runtime.acquisition.video import VideoSource
from crystal_runtime.artifact_resolver import LocalArtifactResolver, RemoteArtifactResolver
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
    RuntimeRegistrationRequest,
    SourceType,
)
from crystal_runtime.exceptions import CrystalRuntimeError
from crystal_runtime.inference import MockInferenceProvider, OnnxObjectDetectionProvider
from crystal_runtime.logging import configure_logging
from crystal_runtime.pipeline.continuous import ContinuousPipeline
from crystal_runtime.pipeline.executor import SequentialPipeline
from crystal_runtime.pipeline.stages import StageExecutor
from crystal_runtime.rules.base import InspectionRuleConfig
from crystal_runtime.rules.evaluator import RuleEvaluator
from crystal_runtime.stage_manifest import StageExecutionManifest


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
    parser.add_argument("--video", type=Path, default=None, help="Recorded MP4/video path.")
    parser.add_argument("--usb", type=int, default=None, help="USB camera device index.")
    parser.add_argument("--rtsp", default=None, help="RTSP/RTSPS camera URL.")
    parser.add_argument("--loop-video", action="store_true", help="Loop a finite video.")
    parser.add_argument(
        "--max-frames", type=int, default=None, help="Stop after N acquired frames."
    )
    parser.add_argument("--api-url", default=None, help="Control-plane API base URL.")
    parser.add_argument("--api-token", "--token", dest="api_token", default=None)
    parser.add_argument("--api-timeout", type=float, default=None)
    parser.add_argument("--camera-id", default=None)
    parser.add_argument("--project-id", default=None)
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
    parser.add_argument("--event-buffer-limit", type=int, default=None)
    parser.add_argument("--pretty", action="store_true", help="Pretty-print JSON output.")
    return parser


def _create_provider(config: RuntimeConfig) -> Any:
    if config.provider == "mock":
        provider = MockInferenceProvider(config.model_metadata)
        provider.load(str(config.model_path) if config.model_path is not None else "")
        return provider
    if config.provider == "onnx":
        if config.model_path is None:
            raise CrystalRuntimeError("--model is required when --provider onnx is selected.")
        provider = OnnxObjectDetectionProvider(
            metadata=config.model_metadata,
            config=config,
        )
        provider.load(config.model_path)
        return provider
    raise CrystalRuntimeError(f"Unsupported provider: {config.provider}")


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


def _build_metadata(args: argparse.Namespace) -> ModelMetadata:
    class_names = (
        [name.strip() for name in args.class_names.split(",") if name.strip()]
        if args.class_names
        else []
    )
    values: dict[str, Any] = {
        "model_id": args.model_id,
        "model_version": args.model_version,
        "input_name": args.input_name,
        "output_name": args.output_name,
        "output_format": SupportedOutputFormat(args.output_format),
        "output_layout": OutputLayout(args.output_layout),
        "class_names": class_names,
        "normalized_boxes": args.normalized_boxes,
        "resize_strategy": ResizeStrategy(args.resize_strategy),
    }
    if args.input_width is not None:
        values["input_width"] = args.input_width
    if args.input_height is not None:
        values["input_height"] = args.input_height
    if args.mean is not None:
        values["mean"] = tuple(args.mean)
    if args.std is not None:
        values["std"] = tuple(args.std)
    return ModelMetadata(**values)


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
        return RTSPCameraSource(args.rtsp, **reconnect)
    return None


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
        project_id=args.project_id,
        station_id=args.station_id,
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
        model_path=args.model,
        confidence_threshold=args.confidence,
        iou_threshold=args.iou,
        max_detections=args.max_detections,
        log_level=args.log_level,
        log_json=not args.no_json_logs,
        model_metadata=metadata,
        api_base_url=api_url,
        api_token=api_token,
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
        preview_enabled=args.preview_enabled or base.preview_enabled,
        preview_max_bytes=base.preview_max_bytes,
        event_buffer_dir=(
            base.event_buffer_dir if args.event_buffer_dir is None else args.event_buffer_dir
        ),
        event_buffer_limit=(
            base.event_buffer_limit if args.event_buffer_limit is None else args.event_buffer_limit
        ),
    )
    configure_logging(level=config.log_level, json_logs=config.log_json)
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
            api_client.camera_id = args.camera_id
            publisher = EventPublisher(
                api_client,
                camera_id=args.camera_id,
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
        stage_executor = StageExecutor(resolver, allow_test_artifacts=args.allow_test_artifacts)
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
        )
        pipeline.start()
        try:
            pipeline.wait()
        except KeyboardInterrupt:
            pass
        return 0
    finally:
        if pipeline is not None:
            pipeline.close()
        elif provider is not None:
            provider.close()
        if stage_executor is not None and pipeline is None:
            stage_executor.close()


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.register:
            return _registration_main(args)
        source = None
        if args.video is not None or args.usb is not None or args.rtsp is not None:
            source = _source_from_args(args, RuntimeConfig())
        if args.continuous or source is not None:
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
        config = RuntimeConfig(
            provider=args.provider,
            model_path=args.model,
            confidence_threshold=args.confidence,
            iou_threshold=args.iou,
            max_detections=args.max_detections,
            log_level=args.log_level,
            log_json=not args.no_json_logs,
            model_metadata=metadata,
        )
        configure_logging(level=config.log_level, json_logs=config.log_json)
        stage_manifest = _parse_stage_manifest(args.stage_manifest)
        if stage_manifest is not None:
            resolver = (
                LocalArtifactResolver(args.artifact_dir) if args.artifact_dir is not None else None
            )
            stage_executor = StageExecutor(resolver, allow_test_artifacts=args.allow_test_artifacts)
            result = stage_executor.run_frame(
                LocalImageSource(image_path).acquire(),
                stage_manifest,
                include_rule_candidates=bool(parsed_rules),
            )
        else:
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
