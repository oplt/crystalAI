# Spec: Operational Release Gate and Runbooks — V1

## Objective

Produce a reproducible operational release gate for CrystalAI: commissioning instructions, named supported profiles, low-cardinality operational metrics, observed fault-recovery evidence, and a release checklist that distinguishes verified results from blockers. The approved initial profile is the loopback `sim-line-a` factory simulator with CPU/mock and fixture ONNX/OCR runtime profiles. No universal latency target, including 50 ms, is permitted.

## Approved Capability Map

| Module | Responsibility | Depends on |
| --- | --- | --- |
| `operational-observability` | Queue age, capture misses, inference and end-to-end latency, durable-ack latency, outbox backlog/bytes/age, actual provider, reconnects and delivery failures | — |
| `operational-fault-recovery` | Safe outage, spool, process, stale-worker, camera, ACK, rollback/backup and retention exercises | `operational-observability` |
| `operational-release-validation` | Required CI, fresh/upgrade migrations, selected real runtime image tests and simulator flows | `operational-fault-recovery` |
| `operational-commissioning` | `docs/crystal/commissioning.md`, `docs/crystal/release-evidence-checklist.md`, station thresholds, complete trace and release blockers | `operational-observability`, `operational-release-validation` |

Build order: observability → fault recovery → release validation → commissioning. The map is recorded in `spec/capability-map.md`.

## Commands

Use the repository’s existing locked environments and disposable services; do not install replacement frameworks or start production infrastructure.

- Backend static and contract checks: the commands in `.github/workflows/backend-quality.yml` and `.github/workflows/api-contract.yml`, scoped to affected files where the global validation policy requires it.
- Fresh migration: `cd backend && uv run --no-sync alembic upgrade head && uv run --no-sync alembic check` against a disposable PostgreSQL database.
- Upgrade migration: `backend/tests/integration/crystal/test_schema_upgrade.py` and the supported revision fixtures against disposable PostgreSQL.
- Runtime tests: `cd services/crystal-runtime && uv run --locked pytest <affected-test-files>`.
- Runtime image smoke: the exact build/run steps in `.github/workflows/container-validation.yml`, using locally built tags and no network where the workflow uses `--network none`.
- Simulator: `docker compose -f infra/docker-compose.simulation.yml up --build -d`, followed by the documented loopback OPC UA/MQTT flow and `down` cleanup.
- Fault cohorts: focused backend/runtime tests plus a disposable fault harness; never target a production database, broker, storage bucket, camera or deployment.
- Documentation: Markdown/link checks available in the repository and a final review that every claimed evidence item has a command and observed result.

## Project Structure

- `docs/crystal/commissioning.md`: install/run steps, supported simulator and runtime profiles, station-specific thresholds, fault runbooks, rollback/restore procedure and escalation blockers.
- `docs/crystal/release-evidence-checklist.md`: evidence matrix with command, environment, observed result, timestamp/trace ID, status and blocker for every acceptance item.
- `backend/core/observability/`: existing Prometheus/OpenTelemetry definitions and collection points; extend rather than replace them.
- `backend/modules/crystal/`: camera, inspection, industrial delivery and outbox instrumentation and regression tests.
- `services/crystal-runtime/`: runtime health/spool/reconnect evidence and focused tests; no raw network decoding in FastAPI.
- `services/factory-simulator/` and `infra/docker-compose.simulation.yml`: isolated end-to-end simulator flow and fault injection.
- `.github/workflows/`: required CI commands and any narrowly required release-gate wiring; no weakening of existing gates.

## Code Style

Use existing Prometheus histograms, counters and gauges with bounded labels. Use seconds for latency/age histograms and bytes for backlog sizes. Never label metrics with station/user/camera IDs, raw URLs, request IDs, exception messages or payloads. Keep inference duration separate from end-to-end and durable-ack durations. Record evidence as `observed`, `not-run`, `skipped`, or `blocked`; never convert an unexecuted check into a pass.

```python
prometheus_metrics.crystal_result_durable_ack_duration_seconds.labels(
    ack_type="downstream", protocol="mqtt"
).observe(duration_seconds)
```

## Testing Strategy

1. Add focused metric tests that scrape the real Prometheus registry and assert bounded labels and separate latency measurements.
2. Run fresh and upgrade migrations on disposable PostgreSQL, preserving representative rows and documenting any missing-revision or schema drift as a blocker.
3. Exercise broker/database/storage failures, ENOSPC spool behavior, actual process termination, stale-worker fencing, camera loss, mismatched ACKs, deployment rollback and backup restoration only in disposable environments.
4. Verify retention cannot delete evidence attached to an unacknowledged delivery; add a regression test before changing retention behavior.
5. Run selected real runtime image and loopback simulator flows. Capture one complete trace from product trigger through capture, inference, durable publication, broker acknowledgement and downstream acknowledgement.
6. Compare advertised modules and profiles with capability evidence; list unsupported hardware, unrun tests and unresolved release blockers explicitly.

## Boundaries

- Always preserve user data, tenant isolation, durable unacknowledged evidence and existing fail-closed behavior.
- Ask first before schema changes, CI-contract changes, production artifacts, production deployment or any action affecting shared/user data.
- Never reset a database, remove a production volume, kill a shared process, suppress a failed gate or claim an unrun test passed.
- Use disposable PostgreSQL/pgvector, Redis/broker, storage, spool directories, simulator containers and process fixtures with cleanup.

## Success Criteria

- A reviewer can reproduce installation and execution from `docs/crystal/commissioning.md`.
- The runbook names `sim-line-a`, CPU/mock and fixture ONNX/OCR profiles, and does not claim unvalidated hardware support.
- Station-specific thresholds are derived from representative defects and measured throughput for the approved profile; no arbitrary universal 50 ms target exists.
- Required CI, fresh/upgrade migration, selected image and simulator checks have actual results in the evidence checklist.
- Fault recovery is observed where safely testable; every unexecuted or failed exercise is a documented release blocker.
- Metrics cover all requested signals with low cardinality and distinct inference, end-to-end and durable-ack latency.
- Retention preserves unacknowledged evidence, and one complete correlated trace reaches a durably acknowledged outcome.
- Advertised modules match capability evidence; unresolved blockers are visible in the checklist.

## Out of Scope (Deferred)

Production deployment, destructive migration or retention actions, unsupported hardware certification, a universal latency SLO, new inference sidecars, and replacement observability infrastructure.

## Open Questions

- Which additional station hardware/model profiles, if any, will be commissioned after the simulator baseline?
- Which required CI services and real image/simulator dependencies are available in the execution environment?
- Which existing migration or CI drift items must be fixed before the release gate can be marked complete?
