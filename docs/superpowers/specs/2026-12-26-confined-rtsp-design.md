# Confined RTSP capture and trigger/recipe reconciliation

Status: approved  
Date: 2026-12-26

## Intent and why

TASK 4.1 adds a trusted camera capture path without allowing runtime configuration to open arbitrary network services. Product triggers must consume a newly captured frame with camera and acquisition-window identity, and a recipe change must never combine an old model with new recipe metadata.

Before this change, the runtime deliberately failed closed: `RTSPCameraSource` raised when no trusted capture connector was injected, and the backend returned `501` for live RTSP configuration. There was no confined RTSP connector, completed-trigger result cache, fresh-frame trigger request API, or desired/applied deployment-generation contract.

## Goals

- Add `acquisition/confined_rtsp.py` and integrate it with the existing acquisition lifecycle, CLI, configuration, and continuous pipeline.
- Require an operator-defined endpoint allowlist, validated/pinned DNS addresses, private-network policy, explicit egress-confinement configuration, and bounded decoder/process lifecycle.
- Support private factory RTSP endpoints without granting access to arbitrary hosts, ports, redirects, or public services.
- Keep raw network decoding in the runtime connector, not in FastAPI.
- Correlate accepted product triggers with fresh frames, camera identity, trigger identity, and a bounded acquisition window.
- Keep preview/continuous and product-trigger buffers separate; report missed and overloaded capture explicitly.
- Return the original result for a duplicate completed trigger.
- Reconcile recipe changes under supervision and report desired versus applied deployment generation.
- Add focused unit tests and an opt-in real/local RTSP simulator cohort.

## Non-goals and anti-goals

- Do not remove the default fail-closed gate or silently enable OpenCV network capture.
- Do not treat a Python URL allowlist as a substitute for OS/container egress enforcement.
- Do not follow RTSP redirects or perform a second DNS resolution for the decoder connection.
- Do not support RTSPS until TLS-aware redirect validation and certificate/SNI pinning are implemented; RTSPS remains an explicit error.
- Do not add an inbound runtime listener or backend trigger-polling API in this task. Product trigger requests are in-process calls from the runtime trigger adapter; the standalone CLI remains outbound-only.
- Do not add camera authentication in this task. RTSP URLs with userinfo and separate credential fields are rejected; only explicitly unauthenticated camera endpoints are supported until a secret-aware RTSP authentication design is approved.
- Do not promise exactly-once trigger recomputation across process restarts. Completed-result deduplication is bounded and process-lifetime; stable event IDs provide backend idempotent publication across retries/restarts.
- Do not mix an old inference provider with new recipe metadata or mark a failed reload as applied.
- Do not change the database schema merely to report generation; use an opaque generation token derived from existing immutable deployment/recipe/model identity.
- Do not commit, push, or run unrelated full suites.

## Approaches considered

1. **Selected: loopback validating proxy plus supervised FFmpeg decoder.** The runtime proxy accepts only a loopback decoder connection, resolves and pins an allowlisted camera address, inspects RTSP responses for redirects, and rejects them. FFmpeg decodes a bounded raw-video stream through a supervised subprocess. This preserves the existing source lifecycle and gives explicit redirect/DNS control. It requires an FFmpeg executable in the runtime image and careful proxy stream handling.
2. **Dedicated capture sidecar.** A separate service/container owns network policy and decoding. This provides stronger isolation but introduces a new deployment/service boundary and is broader than the requested runtime change.
3. **OpenCV with URL checks only.** Rejected: OpenCV can follow redirects and resolve DNS again, so it cannot enforce the required boundary.

## Proposed design

### 1. Confined acquisition

- Add a typed confined-RTSP policy to runtime configuration, authored by the runtime operator through environment/CLI configuration. It must be explicitly supplied; an empty policy, missing egress-confinement declaration, userinfo, separate camera credentials, non-RTSP scheme, public address, or unapproved endpoint fails before any network connection. The backend does not fetch or become the authority for this runtime policy.
- Allowlist entries identify exact camera endpoints (host and port, with path where needed). Hostname entries additionally require an operator-approved resolved IP set/network. Resolve once, reject the whole answer if any address is unsafe, and connect only to the pinned numeric address. Private, loopback, and link-local addresses are allowed only when explicitly approved; public addresses are rejected.
- The loopback proxy validates RTSP response headers and rejects every redirect. It does not forward decoder traffic to any other destination. The decoder uses TCP transport, video only, bounded socket/read timeouts, bounded frame size, and a supervised subprocess with terminate/kill cleanup.
- Reuse `OpenCVSource`/`RTSPCameraSource` lifecycle conventions for open, acquire, reconnect, close, and bounded exponential backoff through an adapter; do not inject an untrusted `cv2.VideoCapture` factory.
- Require an operator-supplied egress-policy identifier/declaration and document the corresponding container/firewall policy as a deployment prerequisite. Missing policy fails closed. The application policy and tests must not claim to replace the actual OS/container restriction.
- Add FFmpeg to the runtime image if the connector uses it. No Compose/Dockerfile change will be made without loading the Docker guidance and reviewing the existing deployment files.

### 2. Fresh product triggers

- Extend frame metadata compatibly with optional camera ID, trigger ID, and acquisition start/end timestamps. Legacy frames remain readable.
- Add a fresh-frame trigger request path to `ContinuousPipeline`, called in-process by the runtime's trigger adapter (for example, an embedded industrial connector). No inbound listener or backend polling channel is added. A request records its UTC acquisition window and monotonic deadline when the adapter accepts it; the acquisition loop assigns only a newly acquired frame from the same camera to that request. It never takes a frame from the preview/continuous buffer.
- Validate camera identity and `request_started_at <= frame.acquired_at <= request_ended_at` (with an explicit small clock-tolerance policy if needed). A stale, wrong-camera, missed, or overloaded frame raises an explicit trigger/acquisition error and increments the relevant health counter; it is never substituted with preview data.
- Retain the existing explicit-frame API for compatibility, but reject frames outside the trigger window or from a configured camera mismatch. The separate `TriggerFrameBuffer` remains bounded and never applies the continuous drop policy.
- Cache completed trigger results by trigger ID for a bounded, process-lifetime retention period. A duplicate completed request returns the original result; a duplicate pending request remains an explicit conflict rather than starting a second inference. Use a stable camera/trigger event ID for backend idempotent publication, but do not claim that a crashed process will recompute or retrieve the original in-memory result.

### 3. Recipe generation and supervised reconciliation

- Add an opaque `deployment_generation` token to the recipe response/contract, computed from the existing deployment ID, activation timestamp, recipe version/checksum, and model version identity. No database migration is required.
- Add desired and applied generation fields to runtime health. The desired value is updated when a new recipe is observed; the applied value changes only after the complete new generation is loaded and validated.
- On a changed generation, stop new triggers and acquisition, fail pending work explicitly, and join workers before replacing provider/metadata/buffers. Resolve and validate the new primary model artifact and recipe manifest before applying anything.
- Restart acquisition/inference only after the new provider and metadata are ready. If reload or validation fails, remain stopped with an error and desired != applied; never run the old model with new metadata. Repeated identical recipes are no-ops.
- The CLI supplies the provider/artifact lifecycle needed for this reconciliation; existing synchronous and test pipeline construction remains supported with explicit failure when live reload is unavailable.

### 4. Control-plane compatibility

- Extend the existing camera recipe and health schemas with the generation fields while preserving legacy consumers with defaults/optional values.
- Keep backend RTSP registration fail-closed (`501`) in this task because the runtime operator policy is not yet delivered through the control plane. Do not blanket-enable RTSP or weaken existing credential/public-address checks. A future control-plane policy-delivery change must require the same exact endpoint/network restrictions at both boundaries.
- Generated API artifacts will be regenerated only if the OpenAPI contract changes, using the repository's existing commands.

### 5. Tests and validation

- New focused connector tests cover missing policy, public/private address policy, DNS pinning/rebinding, redirect rejection, timeout, bounded decoder cleanup, and reconnect.
- Extend runtime camera-safety, acquisition, and continuous tests for fresh-frame correlation, stale-preview rejection, missed/overload errors, duplicate completed triggers, and recipe-generation fencing.
- Add an opt-in real/local RTSP simulator cohort (`CRYSTAL_RUNTIME_REAL_RTSP=1` or equivalent); ordinary unit tests use local fakes and never require hardware.
- Run focused runtime tests, relevant backend camera tests if contracts change, Ruff/format checks, and contract checks. Report any unrun real hardware or OS egress validation explicitly.

## Decisions left for implementation

- Exact proxy wire-format handling for interleaved RTSP/RTP frames and the precise operator policy schema will be settled in focused tests before production code.
- The generation token is opaque; callers must compare equality, not parse it as an integer.
- Live model reload support depends on the existing artifact resolver/provider boundary. If a provider cannot reload safely, reconciliation must fail closed rather than simulate success.
- The design review's four questions are resolved as follows: triggers use the in-process runtime adapter channel; policy is operator-authored in runtime configuration; camera authentication is rejected/out of scope; completed-result deduplication is process-lifetime with stable backend event IDs for publication retries.

## Approval requested

Approve this design, including the selected proxy + FFmpeg approach, the explicit RTSPS and camera-authentication limitations, the in-process trigger channel, the process-lifetime duplicate cache, the opaque generation token without a migration, the backend RTSP `501` gate remaining until policy delivery exists, and the requirement for real external OS/container egress enforcement.
