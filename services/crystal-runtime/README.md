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

## Optional persistent inference

Start the local IPC server under the same OS identity as the inspection worker:

```bash
uv run --extra cpu crystal-runtime --persistent-server
```

Set `CRYSTAL_PERSISTENT_RUNTIME_ENABLED=true` in the backend worker to use it.
`CRYSTAL_PERSISTENT_RUNTIME_SOCKET` must match the server socket. The default is
`/tmp/crystal-runtime-<uid>/runtime.sock`; any custom socket directory must be
private and owned by the worker UID. The backend
defaults to `CRYSTAL_PERSISTENT_RUNTIME_DEVICE=cpu`; set it to `cuda:N` only when
the server runs with `CRYSTAL_RUNTIME_EXECUTION_PROFILE=gpu` and the matching
`CRYSTAL_RUNTIME_GPU_DEVICE_ID=N`. A requested CUDA provider fails closed when
unavailable. The socket accepts only the configured local UID. Persistent mode
is off by default, and staged recipes continue through the one-shot CLI.
The artifact cache defaults to the same private per-user directory; custom
`CRYSTAL_RUNTIME_PERSISTENT_CACHE_DIR` locations must also be private and owned.

For a reproducible CPU fixture comparison from the repository root, run:

```bash
services/crystal-runtime/.venv/bin/python services/crystal-runtime/benchmarks/compare_cpu.py \
  --model tests/fixtures/crystal/onnx_v1/yolo_v8_chw.onnx \
  --image tests/fixtures/crystal/onnx_v1/input.png \
  --metadata tests/fixtures/crystal/onnx_v1/manifest.json \
  --cold-count 10 --count 30 --rate 3 --concurrency 2
```

The benchmark checks decisions, detections and provider lineage before reporting
cold and warm p50/p95/p99, queueing and throughput at equal offered load. Use a
representative model, images and target hardware before making deployment claims.

For mixed models and image sizes, pass a workload manifest instead of the legacy
single-artifact flags. Paths are resolved relative to the manifest; `metadata`
may be an inline object or a JSON file, and optional `sha256` values are verified:

```json
{
  "models": [
    {
      "path": "models/a.onnx",
      "metadata": "models/a.json",
      "model_id": "a",
      "model_version": "v1",
      "model_version_id": "a-v1"
    }
  ],
  "images": [{"path": "images/small.png"}, {"path": "images/large.png"}],
  "rules": []
}
```

Repeat image entries to express their intended distribution. Run independent
fixed-rate repetitions and optional model churn with:

```bash
services/crystal-runtime/.venv/bin/python services/crystal-runtime/benchmarks/compare_cpu.py \
  --workload /path/to/workload.json \
  --cold-count 20 --count 100 --repetitions 3 --churn-every 5 \
  --rate 10 --concurrency 2 --timeout 30 --output /tmp/crystal-rollout.json
```

Each entry in `runs` contains latency p50/p95/p99, throughput, client queue
depth, successful/error/timeout counts and rates, per-run RSS/CPU samples,
model-churn identity counts, and parity results. Deadlines include client
queueing and all IPC operations. Parity requires complete model/runtime lineage,
decisions, individual rule outcomes, and detections; matching failures do not
count as parity. Latency percentiles include unsuccessful terminal outcomes;
inference-only percentiles use successful responses only. RSS peak values are
sampled within each repetition rather than inherited from lifetime `rusage`
high-water marks. The latency boundary is client admission to the runtime call's
terminal response. It does **not** include backend object storage, durable queue
wait, or persisted terminal result, and small fixture runs are not deployment
acceptance evidence. The report never enables persistent mode or promotes a
deployment.

The persistent fault/parity cohort covers process death, overload, deadlines,
late/stale attempts, and CLI parity:

```bash
services/crystal-runtime/.venv/bin/python -m pytest -q \
  services/crystal-runtime/tests/test_persistent_server.py \
  services/crystal-runtime/tests/test_persistent_parity.py
```

Run the benchmark regression cohort with:

```bash
services/crystal-runtime/.venv/bin/python -m pytest -q \
  services/crystal-runtime/tests/test_compare_cpu.py \
  services/crystal-runtime/tests/test_compare_cpu_workload.py \
  services/crystal-runtime/tests/test_compare_cpu_review.py
```

Real workload and isolated staging validation remain separate release gates; see
`backend/modules/crystal/inspections/PERSISTENT_RUNTIME_DESIGN.md`.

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
  --station-id STATION_ID --camera-name "Line 1" \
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
To connect a camera already created in the Cameras page, first register against its
existing ID with the same station, name, source type, and source configuration. This
rotates its runtime token instead of creating a second camera:

```bash
uv run --extra cpu crystal-runtime --register \
  --api-url http://127.0.0.1:8000/api/v1/crystal --api-token "$CRYSTAL_USER_TOKEN" \
  --camera-id CAMERA_ID --station-id STATION_ID --camera-name Test \
  --source-type mp4 --source-config '{"path":"/data/line.mp4"}'
```

Use the returned one-time token to run continuous mode with `--camera-id CAMERA_ID`;
for example, add that flag to the MP4 command above and replace `--api-token` with the
returned runtime token. Authenticated continuous mode publishes snapshots automatically.
Authenticated continuous capture requires an active recipe deployment for the camera's
station. Recipe setup errors are reported through camera health before the runtime exits.
MP4 capture stops at end-of-file; use `--loop-video` for a repeating preview.

For live viewing before an inspection recipe is deployed, run the source in preview
stream mode. It writes repeated JPEGs to stdout, each prefixed by a four-byte
big-endian byte length, at no more than five frames per second. It needs no model,
runtime token, or control-plane connection:

```bash
uv run --extra cpu crystal-runtime --preview-stream \
  --rtsp rtsp://192.168.0.216:8554/ \
  --rtsp-allowed-endpoint rtsp://192.168.0.216:8554/ \
  --rtsp-allowed-ip 192.168.0.216/32 \
  --rtsp-egress-policy CAMERA_NETWORK_ONLY
```

In the app, authenticated startup checks saved camera sources and opens previews for
enabled cameras automatically. Dashboard tiles and live inspection pages share those
connections and reconnect when needed. Live tiles consume current frames directly;
saved snapshot writes run separately and do not pause delivery. Changes to saved
source settings are picked up by camera polling; inactive cameras are skipped.
Connections pause when the app tab is hidden
and close on sign-out or when the app closes. Stopping a page preview pauses viewing
while the app's background connection remains active.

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
and an egress-policy declaration. The runtime performs a bounded hostname lookup once,
pins the validated numeric address, rejects every redirect, and supervises a bounded
FFmpeg decoder. The container/host firewall or network policy must independently enforce
the same camera-only egress boundary; the Python allowlist is not a substitute for
that OS/container restriction. Startup `--capabilities` also reports the selected
FFmpeg decoder, ONNX, OCR, and spool/cache state; confined continuous capture exits
before acquisition when that decoder is unavailable.

```bash
crystal-runtime --continuous --rtsp rtsp://192.168.1.10:8554/live \
  --rtsp-allowed-endpoint rtsp://192.168.1.10:8554/live \
  --rtsp-allowed-ip 192.168.1.10/32 \
  --rtsp-egress-policy CAMERA_NETWORK_ONLY
```

The same operator policy can be supplied through `CRYSTAL_RUNTIME_RTSP_ALLOWED_ENDPOINTS`
and `CRYSTAL_RUNTIME_RTSP_ALLOWED_IPS` as JSON arrays, plus
`CRYSTAL_RUNTIME_RTSP_EGRESS_POLICY`. For example:

```bash
export CRYSTAL_RUNTIME_RTSP_ALLOWED_ENDPOINTS='["rtsp://192.168.1.10:8554/live"]'
export CRYSTAL_RUNTIME_RTSP_ALLOWED_IPS='["192.168.1.10/32"]'
export CRYSTAL_RUNTIME_RTSP_EGRESS_POLICY=CAMERA_NETWORK_ONLY
```

When registering through the control plane, the backend must have the same three
settings. It validates the exact endpoint and approved networks but does not perform
DNS resolution or network capture; the runtime must use the matching confined policy.
Without a complete backend policy, registration remains fail-closed with HTTP 501.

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
docker volume create crystal-runtime-spool
docker volume create crystal-runtime-cache
docker run --rm \
  --mount source=crystal-runtime-spool,target=/var/lib/crystal-runtime/spool \
  --mount source=crystal-runtime-cache,target=/var/lib/crystal-runtime/cache \
  -v "$PWD:/data:ro" crystal-runtime \
  --image /data/image.png --provider onnx --model /data/detector.onnx \
  --output-format yolo_v8
```

The image runs as UID/GID `10001`; mounted models, images, and videos must be readable by
that user. The image declares writable spool/cache volumes at the paths configured by
`CRYSTAL_RUNTIME_EVENT_BUFFER_DIR` and `CRYSTAL_RUNTIME_CACHE_DIR`; use named volumes or
prepare bind-mount ownership for UID/GID `10001`. See `../../docs/crystal/ARCHITECTURE.md` and
`../../docs/crystal/ROADMAP.md` for the platform boundary and remaining work.

### OPC UA correlation requirements

`OpcUaHandshakeClient` now requires an `ack_envelope` String node. The PLC commits
one JSON value with `epoch`, `sequence` and `product_id`, then raises the `ack`
Boolean. The three fields must identify the result being acknowledged. Neither
current trigger values nor missing identity fields are accepted as ACK context.
The simulator exposes `AckEnvelope`, plus diagnostic `AckEpoch`, `AckSequence`
and `AckProductId` nodes. Its `send_ack` helper requires all three identity values.
Existing PLC mappings must add the atomic envelope before connecting this client.
Independently read scalar ACK nodes do not provide an atomic commit protocol.

Inference runs as a single bounded async task (`inference_timeout_seconds`, default
30), allowing the event loop to monitor heartbeat and ACK traffic. Decision handlers
must avoid blocking the event loop. Subscription queue overflow faults readiness
and increments `queue_overflows`. An interrupted in-flight product prevents Ready
on reconnect and reports `in_flight_product_interrupted_requires_reconciliation`;
this requires operator reconciliation. This guard applies to the current process;
it is not durable restart recovery. No new production OPC UA CLI entry point is
provided by this change.

MQTT ledger files record their integration identity and reject corrupt JSON or
invalid top-level structure. Keep one writer and a separate ledger directory for
each integration. A full ledger with unacknowledged records rejects new triggers
without discarding outstanding records. Ledger acceptance/commit failures degrade
connector status and withhold broker acknowledgement, allowing redelivery.
Repair corrupt ledgers only with explicit operator reconciliation; deleting them
can lose the record of already submitted inspections.

Tracking also resets the session when the camera/source or detector model identity
changes, or when the acquisition clock jumps by more than
`CRYSTAL_RUNTIME_TRACKING_MAX_GAP_SECONDS` (default 30 seconds). Smaller duplicate
or backward timestamps are rejected before reaching ByteTrack. Tracking updates
and recipe-driven resets share a lock; triggered inference still does not advance
the continuous tracker. Each new session has a new UUID, so reused vendor IDs do
not collide with earlier history. Line crossings apply only to the configured
finite line segment, with the existing hysteresis and directional event policy.
