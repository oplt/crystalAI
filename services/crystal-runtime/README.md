# Crystal Runtime

Standalone CPU-based computer vision inference runtime for Crystal. It owns image
acquisition, OpenCV preprocessing, inference providers, detection postprocessing,
and the sequential pipeline. It does not import FastAPI, access the application
database, or depend on React.

The package has its own `pyproject.toml` and `uv.lock`. It supports one-shot images
and standalone recorded-video, USB, and RTSP continuous acquisition. PyTorch, CUDA,
training, and industrial integrations remain outside this package; the backend and
frontend own their respective control-plane and browser integrations.

## Quick start

From this directory:

```bash
uv sync --frozen
uv run pytest
uv run crystal-runtime --image /path/to/image.png --provider mock --pretty
```

Run a supported ONNX detector on CPU:

```bash
uv run crystal-runtime \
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
uv run crystal-runtime --register \
  --api-url http://127.0.0.1:8000/api/v1/crystal \
  --project-id PROJECT_ID --station-id STATION_ID --camera-name "Line 1" \
  --source-type mp4 --source-config '{"path":"/data/line.mp4"}'
```

If registration requires the control plane's existing user authentication, pass that
user bearer with `--api-token`; the returned runtime token replaces it for heartbeat,
recipe, and event calls.

Run continuous inference from a recorded video, USB index, or RTSP URL:

```bash
uv run crystal-runtime --continuous --video /data/line.mp4 \
  --api-url http://127.0.0.1:8000/api/v1/crystal --api-token "$CRYSTAL_RUNTIME_TOKEN" \
  --buffer-size 2 --drop-policy drop_oldest
```

Replace `--video` with `--usb 0` or `--rtsp rtsp://camera/live`. Continuous acquisition
and inference run in separate workers, with a separate triggered-inspection worker.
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
uv sync --frozen
uv run pytest
uv run ruff check src tests
uv run ruff format --check src tests
```

Tests use synthetic images and recorded MP4 files, simulated sources, fake OpenCV
captures and HTTP transports, deterministic mock outputs, and a fake ONNX session;
they do not require physical cameras, GPU hardware, or a downloaded model. The public
module paths mirror the runtime boundaries: `acquisition`, `preprocessing`, `inference`,
`postprocessing`, `pipeline`, and `communication`. The older `providers` imports remain
available as compatibility exports.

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
