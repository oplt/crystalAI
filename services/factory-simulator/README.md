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
