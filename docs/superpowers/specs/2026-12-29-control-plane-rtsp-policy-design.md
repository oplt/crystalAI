Status: accepted  
Date: 2026-12-29

## Intent and why

The control plane previously returned HTTP 501 for every otherwise-valid RTSP
camera registration. The approved confined-RTSP design requires an operator-authored
policy, but did not yet deliver that policy to the backend. This follow-up enables
registration only when the backend and runtime have matching explicit policies.

## Decision

- Add `CRYSTAL_RUNTIME_RTSP_ALLOWED_ENDPOINTS`,
  `CRYSTAL_RUNTIME_RTSP_ALLOWED_IPS`, and `CRYSTAL_RUNTIME_RTSP_EGRESS_POLICY`
  to the backend settings. The first two use JSON arrays, matching the runtime's
  environment format.
- Validate the requested source against the exact scheme, hostname, port, and path
  allowlist. Numeric addresses must be private and within any approved networks;
  hostname sources require approved networks and are resolved only by the runtime.
- Reject credentials, separate credential fields, RTSPS, query strings, fragments,
  public addresses, and unapproved endpoints before registration.
- Keep registration fail-closed with HTTP 501 when the operator policy is missing or
  invalid. Return HTTP 422 for an invalid or unapproved source.
- Do not perform DNS resolution or network I/O in FastAPI. The runtime remains
  responsible for DNS pinning, redirect rejection, bounded FFmpeg decoding, and the
  OS/container egress boundary.

Blanket-enabling RTSP and accepting a client-supplied network policy were rejected:
either approach would bypass the confined-capture safeguard.

## Operator configuration

```bash
export CRYSTAL_RUNTIME_RTSP_ALLOWED_ENDPOINTS='["rtsp://192.168.1.10:8554/live"]'
export CRYSTAL_RUNTIME_RTSP_ALLOWED_IPS='["192.168.1.10/32"]'
export CRYSTAL_RUNTIME_RTSP_EGRESS_POLICY=CAMERA_NETWORK_ONLY
```

Use the same values in the backend and runtime environments. The runtime can also
receive the policy through its existing `--rtsp-allowed-endpoint`,
`--rtsp-allowed-ip`, and `--rtsp-egress-policy` CLI options. Actual camera-only
egress enforcement remains a deployment prerequisite; the Python policy declaration
does not replace firewall or container policy.

## Validation

Cover exact-endpoint acceptance, path/network rejection, hostname policy, missing
policy, unrestricted networks, credentials, RTSPS, query strings, and settings
parsing. Keep the runtime's existing confined-RTSP tests as the network-boundary
validation cohort. Real camera and OS egress validation remain separate release
gates.
