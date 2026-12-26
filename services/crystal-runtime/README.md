# Crystal Runtime

Standalone computer vision inference runtime for Crystal. It owns image
acquisition, OpenCV preprocessing, inference providers, detection postprocessing,
and the sequential pipeline. It does not import FastAPI, access the application
database, or depend on React.

The package has its own `pyproject.toml` and `uv.lock`. Install exactly one ONNX
Runtime profile (`cpu` or `gpu`); the extras are mutually exclusive. It supports
one-shot images and standalone recorded-video, USB, and RTSP continuous acquisition,
plus the factory-local industrial MQTT connector under `crystal_runtime.industrial`.
PyTorch and training remain outside this package; the optional
CUDA execution provider is the runtime's only GPU path. The backend and frontend
own their respective control-plane and browser integrations.

## Quick start

From this directory, install the default CPU profile:

```bash
uv sync --frozen --extra cpu
uv run --extra cpu pytest
uv run --extra cpu crystal-runtime --image /path/to/image.png --provider mock --pretty
```

The optional GPU extra pins `onnxruntime-gpu==1.30.0` with its CUDA/cuDNN extras.
The PyPI GPU build supports CUDA 13.0 or newer and cuDNN 9.x; the lock supplies
CUDA 13.5 and cuDNN 9.29 libraries. A compatible NVIDIA driver and GPU device must
be available at runtime. Install it instead of the CPU extra:

```bash
uv sync --frozen --extra gpu
uv run --extra gpu crystal-runtime --execution-profile gpu \
  --image /path/to/image.png --provider onnx --model /path/to/detector.onnx
```

`CRYSTAL_RUNTIME_EXECUTION_PROFILE` defaults to `cpu`; `--execution-profile gpu`
selects CUDA. GPU execution fails if CUDA is unavailable or not active. CPU fallback
is disabled by default; permit and expose it only with
`--gpu-cpu-fallback-policy allow_cpu`. `CRYSTAL_RUNTIME_GPU_DEVICE_ID`,
`CRYSTAL_RUNTIME_GPU_VRAM_BUDGET_BYTES`,
`CRYSTAL_RUNTIME_GPU_MODEL_VRAM_RESERVATION_BYTES`,
`CRYSTAL_RUNTIME_GPU_MAX_LOADED_MODELS`, and
`CRYSTAL_RUNTIME_GPU_MAX_CONCURRENT_INFERENCES` configure per-process admission.
Each loaded session reserves the configured per-model amount, and ONNX Runtime
enforces that amount as its CUDA allocator limit.

Run a supported ONNX detector on CPU (the default execution profile):

```bash
uv run --extra cpu crystal-runtime \
  --image /path/to/image.png \
  --provider onnx \
  --model /path/to/detector.onnx \
  --output-format yolo_v8 \
  --input-width 640 \
  --input-height 640 \
  --class-names scratch,dent \
  --pretty
```

The input image can also be the first positional argument. `--input-name` and
`--output-name` are optional: a single model input is discovered automatically,
and the first model output is used unless an output name is supplied. Use
`--normalized-boxes` when box coordinates in the model output are in `[0, 1]`.
Use `--resize-strategy stretch` instead of the default `letterbox` when required.
Use `--resize-strategy crop` to center-crop to the model input aspect ratio before
resizing. Crop offsets are recorded so restored detections remain in original
image coordinates.

Structured logs are written to stderr; the result JSON is written to stdout.
The result includes `model_version`, original `image_width` and `image_height`,
`inference_time_ms`, stage latency metrics, and detections. Each detection has
`class_id`, `class_name`, `confidence`, and `bbox`. `label` is retained as a
backwards-compatible alias of `class_name`.

## Continuous and registered runtimes

Register a camera through the control-plane contract (the token is printed once and
is not written to logs or configuration files):

```bash
uv run --extra cpu crystal-runtime --register \
  --api-url http://127.0.0.1:8000/api/v1/crystal \
  --project-id PROJECT_ID --station-id STATION_ID --camera-name "Line 1" \
  --source-type mp4 --source-config '{"path":"/data/line.mp4"}'
```

If registration requires the control plane's existing user authentication, pass that
user bearer with `--api-token`; the returned runtime token replaces it for heartbeat,
recipe, and event calls.

Run continuous inference from a recorded video, USB index, or RTSP URL:

```bash
uv run --extra cpu crystal-runtime --continuous --video /data/line.mp4 \
  --api-url http://127.0.0.1:8000/api/v1/crystal --api-token "$CRYSTAL_RUNTIME_TOKEN" \
  --buffer-size 2 --drop-policy drop_oldest
```

Replace `--video` with `--usb 0` or `--rtsp rtsp://camera/live`. Continuous acquisition
and inference run in separate workers, with a separate triggered-inspection worker.

Tracking is an explicit runtime profile. Install the locked Roboflow ByteTrack adapter
and enable it with `--tracking` (or `CRYSTAL_RUNTIME_TRACKING_ENABLED=true`):

```bash
uv sync --frozen --extra cpu --extra tracking
uv run --extra cpu --extra tracking crystal-runtime --continuous --tracking \
  --video /data/line.mp4
```

Station `config.tracking_zones` may define line zones (`kind: "line"`, `start`,
`end`, `hysteresis_px`) and polygon zones (`kind: "polygon"`, `points`,
`hysteresis_px`, `dwell_seconds`). Polygons emit enter/exit and one dwell event
per visit; line events include crossing direction. All geometry and event points
use original-image pixels, and dwell uses frame acquisition timestamps. Track IDs
are namespaced by camera and tracking session; the session changes on reconnect,
video rewind, or zone/deployment replacement. Tracker state is bounded. No pixel
distance is converted to physical units, and cross-camera identity is not inferred.

### Confined RTSP

The default RTSP source remains fail-closed. Live capture requires an explicit
operator policy with an exact endpoint allowlist, approved private IP/CIDR networks,
and an egress-policy declaration. The runtime resolves hostnames once, pins the
validated numeric address, rejects every redirect, and supervises a bounded FFmpeg
decoder. The container/host firewall or network policy must independently enforce
the same camera-only egress boundary; the Python allowlist is not a substitute for
that OS/container restriction.

```bash
crystal-runtime --continuous --rtsp rtsp://192.168.1.10:8554/live \
  --rtsp-allowed-endpoint rtsp://192.168.1.10:8554/live \
  --rtsp-allowed-ip 192.168.1.10/32 \
  --rtsp-egress-policy CAMERA_NETWORK_ONLY
```

RTSPS, embedded or separate camera credentials, and unauthenticated fallback for
password-protected cameras remain unsupported and fail closed. The opt-in real
connector cohort uses `CRYSTAL_RUNTIME_REAL_RTSP=1` and a disposable local RTSP
simulator; it does not require physical camera hardware.

The continuous buffer supports `block`, `drop_oldest`, and `drop_newest`; dropped
continuous frames increment `frames_dropped`. Triggered frames use a separate bounded
queue and report missed triggers and timeouts instead of being silently dropped.
`--max-frames N` is useful for bounded recorded-video runs and tests. With an API token,
the CLI also starts authenticated heartbeat, active-recipe synchronization, and event
publishing; without one it runs locally without control-plane publishing.

## Bounding boxes and coordinate restoration

All public bounding boxes use **`[x1, y1, x2, y2]` (xyxy) in original image pixel
coordinates**. Letterbox padding, crop offsets, and resize scales are accounted
for during postprocessing, and restored coordinates are clipped to the source
image bounds.
Model outputs may instead use normalized coordinates when `normalized_boxes` is
enabled; normalization is relative to the model input dimensions.

## Supported ONNX model formats

The runtime explicitly supports these object-detection output layouts. Batched
and unbatched two-dimensional forms are accepted where shown.

| Format | Output layout | Decoding | NMS |
| --- | --- | --- | --- |
| `yolo_v8` | `(1, 4 + C, N)` or `(1, N, 4 + C)` | `cx, cy, w, h` plus per-class scores | Yes |
| `yolo_v5` | `(1, 5 + C, N)`, `(1, N, 5 + C)`, or unbatched equivalents | `cx, cy, w, h, objectness` plus per-class scores | Yes |
| `nms_free` | `(1, N, 6)` or `(N, 6)` | `[x1, y1, x2, y2, score, class_id]` | No |

`C` is the number of classes. YOLO box values are interpreted according to
`normalized_boxes`; NMS-free boxes use the same setting. For YOLO outputs,
`output_layout=auto` uses `class_names` to identify the channel dimension. If
both orientations remain possible, set `--output-layout chw` or `--output-layout
hwc`; otherwise the shape is rejected as ambiguous. The ONNX input must be a
single four-dimensional, three-channel float tensor. Unsupported ranks, channel
counts, output shapes, file extensions, and ambiguous configured names are
rejected with `UnsupportedModelFormatError` rather than silently decoded.

## Inspection rules

Pass `--rules` a JSON array to evaluate sequential rules after inference. Both
`rule_type`/`label` and the compatibility aliases `type`/`class_name` are
accepted. Supported types are `object_presence`, `object_absence`,
`object_count`, `confidence_threshold`, and `max_defects`.

```json
[
  {"type": "object_presence", "class_name": "cap", "min_confidence": 0.85},
  {"type": "object_absence", "class_name": "scratch"},
  {"type": "object_count", "class_name": "screw", "expected_count": 4},
  {"type": "max_defects", "class_name": "dent", "max_count": 1}
]
```

`object_count` requires `expected_count`; `max_defects` requires `max_count`.
The optional `decision_on_fail` is `FAIL` (default) or `REVIEW`. The aggregate
`PASS`, `FAIL`, or `REVIEW` decision and individual results appear under
`rule_evaluation` in the JSON output. A zero CLI exit code means inference and
rule evaluation executed successfully; it does not mean the inspection passed.
Execution failures return a nonzero exit code and are never converted to PASS.

## Development

```bash
uv sync --frozen --extra cpu
uv run --extra cpu pytest
uv run ruff check src tests
uv run ruff format --check src tests
```

Tests use synthetic images and recorded MP4 files, simulated sources, fake OpenCV
captures and HTTP transports, deterministic mock outputs, and a fake ONNX session;
they do not require physical cameras, GPU hardware, or a downloaded model. The public
module paths mirror the runtime boundaries: `acquisition`, `preprocessing`, `inference`,
`postprocessing`, `pipeline`, and `communication`. The older `providers` imports remain
available as compatibility exports.

Real NVIDIA validation is an explicit release gate and must run on the target GPU
with the GPU extra and CUDA/cuDNN libraries installed:

```bash
CRYSTAL_RUNTIME_RUN_GPU_TESTS=1 uv run --extra gpu pytest -m gpu
```

That hardware suite compares real CPU/GPU model outputs and checks mixed-model
admission and session restart. CUDA parity, device-specific OOM behavior, and
end-to-end performance have not been validated until that release gate runs on
hardware; mocked sessions do not satisfy it.

## Container

```bash
docker build -t crystal-runtime services/crystal-runtime
docker run --rm -v "$PWD:/data:ro" crystal-runtime \
  --image /data/image.png --provider onnx --model /data/detector.onnx \
  --output-format yolo_v8
```

The image runs as UID/GID `10001`; mounted models, images, and videos must be readable by
that user. See `../../docs/crystal/ARCHITECTURE.md` and
`../../docs/crystal/ROADMAP.md` for the platform boundary and remaining work.
