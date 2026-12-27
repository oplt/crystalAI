# Tasks: Operational Release Gate — V1

Status: local implementation and evidence updated for the approved simulator/fixture scope. O1, O2, F1 and F2 are complete within that scope; V1, D1 and V2 remain open for required CI, station measurements, migration resolution and final release validation.

- [x] **O1 — Backend operational metrics**
  - Acceptance: low-cardinality queue age, capture misses, inference/end-to-end latency, durable-ack latency, outbox backlog/bytes/age, actual provider, reconnects and delivery failures are emitted through existing Prometheus infrastructure; inference and end-to-end durations remain distinct.
  - Verify: focused registry/scrape and service tests pass; labels contain no IDs, raw URLs or error text.
  - Files: `backend/core/observability/prometheus_metrics.py`, affected camera/inspection/industrial service modules, focused observability tests.

- [x] **O2 — Runtime operational evidence**
  - Acceptance: runtime queue/spool age and backlog, capture misses, reconnects and actual provider metadata are available to backend/release evidence without adding a competing metrics framework.
  - Verify: focused runtime tests and heartbeat/spool checks pass.
  - Files: runtime health/contracts, event publisher or pipeline instrumentation, focused runtime tests.

- [x] **F1 — ACK-safe retention**
  - Acceptance: retention cannot delete evidence associated with an unacknowledged delivery; acknowledged expired evidence follows the documented policy.
  - Verify: a new regression test fails before the fix and passes after it, plus existing retention tests.
  - Files: inspection retention service/repository, focused retention tests.

- [x] **F2 — Disposable fault recovery**
  - Acceptance: broker/database/storage outages, ENOSPC spool, process termination, stale workers, camera loss, wrong ACK, deployment rollback and backup restoration are exercised safely or explicitly blocked; cleanup is verified.
  - Verify: focused fault tests/harness produce observed results and no shared resource is changed.
  - Files: focused backend/runtime/simulator tests or a disposable fault harness and its tests.

- [ ] **V1 — Required release validation**
  - Status: Open — local-only work was authorized and GitHub Actions was not run; the deployment migration remains blocked by user decision, and repository-wide static gates remain open.
  - Acceptance: required CI, fresh/upgrade migrations, selected real runtime image tests and simulator end-to-end flows have actual results; migration and CI gaps are documented as blockers.
  - Verify: commands in `tasks/operational-release-plan.md` are run in disposable environments and results are recorded.
  - Files: CI/test configuration only when required, migration/runtime/simulator tests, evidence notes.

- [ ] **D1 — Commissioning and evidence documentation**
  - Status: Open — runbooks and fixture evidence are present; station-owner thresholds and a physical cross-transport trace remain blocked.
  - Acceptance: `docs/crystal/commissioning.md` and `docs/crystal/release-evidence-checklist.md` contain reproducible install/run steps, named simulator profiles, station-specific thresholds, fault runbooks, capability evidence, one complete trace and release blockers.
  - Verify: documentation links/commands are checked and every evidence row matches an observed result or explicit non-observed status.
  - Files: the two requested documentation files and any required observability dashboard/runbook links.

- [ ] **V2 — Final validation**
  - Status: Open — the 127-test affected cohort and focused static/frontend checks pass locally; full CI, repository-wide type/lint gates and final release review remain open.
  - Acceptance: affected tests, lint/format, API/type checks and diff review are complete; all unrun or failed checks are reported accurately.
  - Verify: final focused validation commands and evidence review pass or have named blockers.
  - Files: no unrelated production changes.
