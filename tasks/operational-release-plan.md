# Implementation Plan: Operational Release Gate — V1

Status: approved simulator/fixture baseline; local execution and evidence updated, with the production release gate still blocked by the open V1/D1/V2 items.

## Intent and constraints

Deliver the approved operational release gate using the existing backend Prometheus/OpenTelemetry infrastructure, standalone runtime, disposable PostgreSQL/Redis/storage/process fixtures, and loopback factory simulator. The initial supported profile is `sim-line-a` with CPU/mock and fixture ONNX/OCR profiles. No production deployment, user-data destruction, universal 50 ms target, or replacement observability stack is authorized.

## Dependency graph and order

1. **Observability**: define and test bounded metrics and their collection points. This supplies the signals needed to verify recovery.
2. **Fault recovery**: add safe regression/fault exercises, including ACK-aware retention and durable spool behavior. Metrics are used to verify each exercise.
3. **Release validation**: run required CI, fresh/upgrade migrations, selected real runtime image tests and simulator flows; record actual evidence and blockers.
4. **Commissioning**: write the reproducible runbook and release evidence checklist from observed results, including the complete trigger-to-durable-ACK trace.

Independent metric unit tests and documentation scaffolding may proceed in parallel, but no evidence item may be marked observed before its command has run.

## Implementation tasks and verification checkpoints

| Task | Scope | Verification checkpoint |
| --- | --- | --- |
| O1 | Backend metric definitions and camera/inspection/industrial/outbox collection with focused registry tests | Metrics scrape tests prove bounded labels, backlog/age/bytes and separate inference, end-to-end and durable-ack latency. |
| O2 | Runtime queue/spool/reconnect/provider evidence and focused runtime tests | Runtime tests prove spool backlog/age, capture misses, reconnects and actual provider metadata without high-cardinality labels. |
| F1 | ACK-aware evidence retention regression and any minimal required fix | A retention test proves unacknowledged evidence survives while acknowledged expired evidence follows policy. |
| F2 | Disposable broker/database/storage/ENOSPC/process/camera/ACK/rollback/backup exercises | Each exercise has an observed pass/fail result and cleanup evidence; unsupported real-fault cases remain blockers. |
| V1 | Required CI, fresh/upgrade migrations, selected runtime image and simulator flows | Commands and results are recorded; migration drift or unavailable services are explicit release blockers. |
| D1 | `docs/crystal/commissioning.md` and `docs/crystal/release-evidence-checklist.md` | Runbook commands are reproducible; simulator-specific thresholds, capability matrix, complete trace and blockers are present. |
| V2 | Final focused validation and diff/evidence review | All affected tests/static checks pass or are reported; no unexecuted claim remains. |

## Risks and mitigations

- **CI-gated tests silently skip:** set disposable database URLs for local integration runs and record skips; do not treat skips as passes.
- **Migration drift/missing revisions:** run fresh and upgrade checks, preserve history, and document blockers rather than stamping or resetting databases.
- **Destructive fault injection:** use unique disposable schemas, containers, directories and processes; never target shared or production resources.
- **Metric cardinality:** use fixed provider/protocol/ack-type labels and histograms/gauges; IDs and raw errors stay in structured logs/traces only.
- **Unacknowledged evidence loss:** add a failing retention regression before changing cleanup logic.
- **Unsupported claims:** mark hardware, real outage, backup/restore and simulator coverage as observed only when evidence exists.

## Verification and evidence format

Every checklist row must include the exact command or test ID, environment, observed result, timestamp or trace ID, status (`observed`, `not-run`, `skipped`, `blocked`) and any blocker. The final review must reconcile advertised modules and profiles with that evidence.
