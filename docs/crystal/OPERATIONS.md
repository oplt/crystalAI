# Crystal Production Operations

## Readiness

Use `GET /api/v1/crystal/production-readiness` for an honest readiness inventory.
It reports implemented controls and explicitly marks hardware, GPU, and industrial
failure recovery as unvalidated. A successful response is not production approval.

Use `/health/live`, `/health/ready`, and `/health/workers` for service health.

## Evidence retention

Inspection trace rows are retained for traceability. Evidence objects expire after
the configured project retention policy. `POST
/api/v1/crystal/inspections/evidence/cleanup` requires an editor or owner and
accepts a bounded project, retention-day, and batch limit.

Set `CRYSTAL_EVIDENCE_RETENTION_DAYS` in deployment environments. The default is
30 days. Cleanup records `evidence_deleted_at` and does not silently remove the
inspection or its exact model/recipe provenance.

## Runtime and queue limits

- Keep runtime inference outside FastAPI and Celery workers.
- Use `CRYSTAL_RUNTIME_TIMEOUT_SECONDS` and `CRYSTAL_MAX_CONCURRENT_INSPECTIONS`
  as bounded resource controls.
- Keep camera frame buffers bounded and configure an explicit drop policy.
- Trigger queues must never silently drop a product trigger.
- Runtime recovery requeues only within the configured attempt budget.

## Network and credentials

- Runtime bearer tokens are stored only as SHA-256 hashes.
- Industrial integration credentials use the existing integration credential cipher.
- RTSP credentials must not be embedded in URLs.
- Webcam/RTSP endpoints must remain restricted to approved private sources.
- Webhook destinations use HTTPS and the existing outbound SSRF/allowlist policy.
- OPC UA, MQTT and webhook certificate validation must be verified against the
  target deployment before production use.

## Model, dataset and deployment licensing

Model and dataset records carry bounded license metadata. Review model checksums,
dataset provenance, annotation rights and runtime/provider licenses before
approval. Approval is explicit and immutable recipe/model versions remain
roll-back capable.

## Benchmarks

Run the representative benchmark on the target hardware:

```bash
backend/.venv/bin/python backend/scripts/benchmark_crystal_runtime.py
```

Record p50, p95 and p99 from that exact model, resolution, runtime profile,
camera and hardware combination. Do not interpret mock-provider measurements as
GPU or production throughput.

## Backup and recovery

Back up PostgreSQL and object storage independently. Restore database and object
storage from a consistent recovery point. Replay queued inspections and
industrial deliveries after restoring dependencies. Test model and recipe
rollback, runtime recovery, storage recovery and broker replay before release.
