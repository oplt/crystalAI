# CrystalAI Factory Simulator (Simulated Decision Feedback Only)

> **Safety notice:** This simulator emits **simulated decision feedback only**
> (`safety_classification = "simulated_decision_feedback_only"`,
> `certified_safety_control = false`). It is **not** a certified machine safety
> controller and must never be connected to physical machinery, safety PLCs, or
> emergency-stop interlocks.

## Services

`infra/docker-compose.simulation.yml` runs two isolated simulation services bound to
loopback (`127.0.0.1`):

- **mosquitto** (`127.0.0.1:1883`): MQTT broker receiving correlated telemetry JSON.
- **factory-simulator** (`127.0.0.1:4840`): OPC UA server + MQTT publisher emitting
  correlated `epoch`, `sequence`, `product_id`, heartbeat ticks, and deterministic
  replay frames.

## OPC UA Node Map

Namespace URI: `urn:crystalai:factory-simulator` (typically `ns=2`).

| Role | NodeId | VariantType | Direction (relative to runtime) |
| --- | --- | --- | --- |
| `trigger` | `ns=2;s=Crystal.Trigger` | `Boolean` | Subscribe / Read |
| `ready` | `ns=2;s=Crystal.Ready` | `Boolean` | Write |
| `busy` | `ns=2;s=Crystal.Busy` | `Boolean` | Write |
| `result` | `ns=2;s=Crystal.Result` | `String` (JSON envelope) | Write |
| `ack` | `ns=2;s=Crystal.Ack` | `Boolean` | Subscribe / Read |
| `heartbeat` | `ns=2;s=Crystal.Heartbeat` | `UInt64` | Subscribe / Read |
| `sequence` | `ns=2;s=Crystal.Sequence` | `UInt64` | Read |
| `epoch` | `ns=2;s=Crystal.Epoch` | `UInt64` | Read |
| `product_id` | `ns=2;s=Crystal.ProductId` | `String` | Read |
| `result_sequence` | `ns=2;s=Crystal.ResultSequence` | `UInt64` | Write |
| `result_epoch` | `ns=2;s=Crystal.ResultEpoch` | `UInt64` | Write |
| `result_product_id` | `ns=2;s=Crystal.ResultProductId` | `String` | Write |
| `ack_sequence` | `ns=2;s=Crystal.AckSequence` | `UInt64` | Read |
| `SafetyMode` | `ns=2;s=Crystal.SafetyMode` | `String` (read-only) | Read (`simulated_decision_feedback_only`) |

Arbitrary node writes are rejected by `crystal_runtime.industrial.opcua.OpcUaHandshakeClient`.

## MQTT Topic

- `crystal/simulator/<station_id>/telemetry` — JSON payload containing `event`, `station_id`,
  `epoch`, `sequence`, `product_id`, `frame_name`, `frame_sha256`, `heartbeat`, `duplicate`,
  `timestamp`, `safety_classification`, and `certified_safety_control`.

## Start & Observe

```bash
# Start the isolated simulation stack
docker compose -f infra/docker-compose.simulation.yml up --build -d

# Follow simulator trigger & heartbeat logs
docker compose -f infra/docker-compose.simulation.yml logs -f factory-simulator

# Observe correlated MQTT telemetry
docker compose -f infra/docker-compose.simulation.yml exec mosquitto \
  mosquitto_sub -t 'crystal/simulator/+/telemetry' -v

# Run locally without Docker
uv run --directory services/factory-simulator factory-simulator

# Stop and remove simulation containers
docker compose -f infra/docker-compose.simulation.yml down
```

## Security Modes

- Production / non-simulation deployments must set `allow_insecure_simulation=False`
  (the default in `OpcUaSecurityConfig`), configure `Basic256Sha256` + `SignAndEncrypt`,
  provide client certificate + private key + server/trusted certificate, and supply
  username/password credentials.
- Local loopback simulation may opt into `SIM_ALLOW_INSECURE=true` explicitly.

## Identity-bound image replay

Set `SIM_FRAME_OUTPUT_DIR` to a private, writable directory to enable the replay
transport. Before publishing a trigger, the simulator writes immutable frame bytes
and a SHA-256 manifest there. Runtime must mount this same directory **read-only**
and start with `--industrial --simulation-replay-root /replay`. This is an explicit
simulation mode; messages never choose filesystem paths. Each new simulator process
gets a new run UUID, while duplicates within a run retain the same event UUID.
Keep this directory private to the simulator/runtime service accounts. Do not edit
files during a run. Archive ingestion is not supported by this transport.

The simulation Compose stack uses its `replay-frames` named volume. Mount that volume
at `/replay:ro` in the runtime container, using UID 10001, and retain the runtime's
existing authenticated API configuration and runtime token. Configure the station's
existing industrial integration with these exact topics:

- Trigger: `crystal/simulator/sim-line-a/trigger`
- Result: `crystal/simulator/sim-line-a/result`
- Application acknowledgement: `crystal/simulator/sim-line-a/ack`
- Heartbeat: `crystal/simulator/sim-line-a/heartbeat`

Use the correct station ID in every topic. The isolated broker endpoint is
`mqtt://mosquitto:1883` for containers on the simulation network; explicitly enable
its existing insecure simulation policy and host allowlist. Telemetry remains on
its separate `/telemetry` topic. Backend configuration alone does not establish
connection health. Runtime ownership, station binding and authentication still
come from the existing runtime registration and integration configuration.

Local alternative, using the existing environments and no Compose volume:

```bash
mkdir -m 700 /tmp/crystal-replay
SIM_FRAME_OUTPUT_DIR=/tmp/crystal-replay SIM_MQTT_HOST=127.0.0.1 \
  uv run --directory services/factory-simulator factory-simulator
# In another terminal, with an authenticated registered runtime and integration:
services/crystal-runtime/.venv/bin/crystal-runtime --industrial \
  --simulation-replay-root /tmp/crystal-replay
```

PNG/JPEG files reach the existing HTTP inspection upload without re-encoding.
Synthetic PPM fixtures are decoded and encoded as lossless PNG for compatibility
with that upload contract. Their telemetry checksum identifies the original PPM.
Frames missing from storage, checksum mismatches and invalid correlation fail;
there is no camera fallback.

Set `SIM_SCENARIO_PATH=/app/scenarios/inspection_replay_v1.json` in Compose to run
the included versioned fixture. For local execution use an absolute path to the
same file under `services/factory-simulator/scenarios`. Supported scheduled events
are `trigger`, `duplicate_trigger`, `ack_current_result` and `plc_restart`. Fixture
checksums are declared in `frames`; `expected_outcomes` is an operator/test oracle,
never an inference input. The scenario runner uses logical offsets and supports an
injected clock/scheduler for tests. Live message expiry starts from current time.

In ordinary replay mode every trigger waits up to `SIM_RESULT_TIMEOUT_SECONDS`
(default 30) for its matching result before sending the application acknowledgement
and moving on. Heartbeat continues while waiting. A timeout ends the run with an
error and sends no acknowledgement. `replay_result` log entries contain run,
station, epoch, sequence, product, frame checksum, inspection ID, decision, result
event ID and acknowledgement publication state. Publication is not proof that the
runtime/backend accepted the acknowledgement.

Validation commands from repository root:

```bash
PYTHONPATH=services/crystal-runtime/src:services/factory-simulator/src \
  services/crystal-runtime/.venv/bin/python -m pytest \
  services/factory-simulator/tests/test_scenarios.py \
  services/crystal-runtime/tests/test_replay_acquisition.py -q
# With a disposable broker listening on localhost:18885:
PYTHONPATH=services/crystal-runtime/src:services/factory-simulator/src \
  REPLAY_TEST_MQTT_PORT=18885 services/crystal-runtime/.venv/bin/python -m pytest \
  services/factory-simulator/tests/integration/test_replay_broker.py -q
```

The broker test verifies actual OPC UA server startup, MQTT trigger delivery and
runtime frame acquisition; it does not perform backend inference. A complete
inspection/result/ack demonstration requires a registered runtime, authenticated
backend, published recipe and approved model artifact. Synthetic fixtures establish
transport behavior, not detection accuracy. Disconnect/reconnect, runtime restart,
queue saturation, stale heartbeat and delayed/wrong acknowledgement scenario
orchestration are not implemented by this scenario runner yet.
