# Retained training checkpoints

Each model version can own a checkpoint independently of its ONNX inference artifact.
Uploaded YOLO checkpoints remain untrusted serialized PyTorch modules. Retention does
not authorize deserialization in the API process or bypass future training isolation.

Successful `.pt` conversion retains the original bytes with a separate checksum,
size, format, inspected task/family, framework versions, and upload provenance.
Pending and failed conversions cannot initialize training. Failed conversions clear
checkpoint references before deleting the staged source. A confirmed successful
commit retains both artifacts even if the original commit response failed.

Local training retains `source.pt`: the best validation checkpoint for detection and
supervised tasks, or the fitted source state for anomaly tasks. Its model version
records the algorithm, task, dependencies, job, and source-version lineage. A raw
state dictionary requires the matching application architecture; it is not an
arbitrary Ultralytics checkpoint. Inference-only external imports cannot recover a
checkpoint that was not supplied by the external trainer.

Retention lasts until the owning model/version is explicitly deleted. There is no
automatic expiry. Deletion deduplicates owned keys and occurs after the database
transaction succeeds. Known publication failures compensate staged uploads; an
ambiguous commit retains bytes for reconciliation. Storage cleanup failures require
operator reconciliation and must not be interpreted as permission to delete active
model artifacts.

Historical ONNX-only versions remain inference-only. Upload the original `.pt` as a
new version to retain a source checkpoint; an ONNX file cannot recreate it.

## Conversion isolation

Conversion requires Linux bubblewrap (`bwrap`) with working namespace permissions.
It fails closed if sandbox creation is unavailable. The sandbox has a separate
network/PID namespace, no capabilities, read-only interpreter/system mounts, and
write access only to the conversion directory. It receives no service credentials.
The worker enforces CPU, address-space, file-size, and descriptor limits; the parent
enforces elapsed-time and directory byte/file budgets. The ONNX output undergoes
the existing separate artifact validation before registration.

Provision bubblewrap and namespace support in the conversion worker environment.
Do not use a privileged container or fall back to unrestricted checkpoint loading
to resolve a deployment restriction. Actual conversion must be verified on a host
where the sandbox is permitted; unit tests do not establish that deployment property.
