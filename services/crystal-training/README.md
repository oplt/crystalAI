# External detection training

Create an external job using `POST /api/v1/crystal/training/jobs`. Download its ZIP
through the authenticated `/training/jobs/{id}/package` endpoint and compare its
SHA-256 with the authenticated export response. Extract only that trusted package
into a private directory. The package checksum, dataset snapshot checksum and ONNX
checksum identify different artifacts; do not substitute one for another.

Use the existing locked training image/environment and approved local weights.
No weights or datasets need to be downloaded. In the extracted directory:

```bash
python train_external_detection.py --verify-only
python train_external_detection.py --weights /approved/yolo11n.pt --output /output
```

The script verifies packaged scripts, images and annotations, resolves dataset paths
against the extracted root, trains on train, selects best.pt on validation, exports
ONNX and evaluates both models on untouched test. Reports retain actual dependency
versions, model/checkpoint checksums and separate source/ONNX metrics. Keep outputs
outside the extracted dataset. It uses the same metric extraction/training helper
as the local trainer, copied into the package without backend dependencies.

Upload the printed ONNX artifact and `evaluation.json` to the job import endpoint
with its original `dataset_checksum`. Retain `evaluation-report.json` as operator
provenance. A successful import validates the ONNX contract and registers a model
version. External metrics are recorded as `external_unverified`; they are not an
independent evaluation or production-accuracy claim. The existing model approval
policy still requires separately recorded evaluation evidence when enabled.

Imports lock the job and use one database transaction for model creation, version
upload/validation and job completion. Failures roll back the database and compensate
staged storage artifacts. If the commit response is lost, blobs are retained for
operator reconciliation because the database may have committed. A retry of a completed job with the same model checksum
returns the existing job; a different artifact is rejected. Cancellation is checked
again under the row lock before registry writes. Storage compensation remains
subject to the configured storage provider's deletion availability.

Validation performed during development used a cached CPU training image with
network access disabled, one epoch, six synthetic images and approved yolo11n.pt.
It produced ONNX and actual test metrics (all zero). The exported model also ran
through Crystal runtime's real ONNX preprocessing/decoder. These synthetic images
are a wiring fixture and establish no detection accuracy. Full API import/database
concurrency, independent held-out evaluation and source/runtime parity remain
separate required validation; the portable report marks runtime parity unverified.

## Calibrated anomaly score export

The worker-only `exporters.anomaly` module supports **crystal_conv_autoencoder v1**:
a small convolutional reconstruction model with image-wide mean squared error over
RGB channels/pixels. Other model families and memory-bank models have no adapter
and must not be presented as supported. This exporter produces a single static
float32 `[1,1]` normalized score; it does not produce a segmentation mask artifact.

Use a native anomaly dataset export containing `manifest.json`, `archive-index.json`
and its verified images. In the existing locked training environment, from the
repository root:

```bash
PYTHONPATH=services/crystal-training python \
  services/crystal-training/scripts/train_external_anomaly.py \
  --dataset /private/extracted-native-export \
  --dataset-version-id DATASET_VERSION_ID \
  --dataset-checksum DATASET_SNAPSHOT_SHA256 \
  --output /private/anomaly-export --size 64 --steps 20 --target-fpr 0.05
```

Only explicitly normal `train` samples train the model. Separate explicitly normal
`validation` samples fit min/max and a higher empirical quantile at `1-target_fpr`.
The script rejects test-derived calibration, cross-split duplicate image content,
nonfinite values, degenerate ranges and incompatible preprocessing. It bounds image
bytes and total batch pixels. The target FPR describes quantile selection, not a
guaranteed population false-positive rate; small samples give coarse thresholds.

Outputs are `source.pt`, `score.onnx`, `metadata.json`, `calibration-report.json`
(retained raw scores) and `export-report.json`. The report declares source/ONNX
absolute and relative parity tolerances and stores the final ONNX checksum outside
the graph. Clipping is embedded exactly once in the graph. The output is a normalized
anomaly score, not a probability. Training and runtime use the same stretch/linear,
BGR-to-RGB, float32 division-by-255 preprocessing. Calibration data is distinct from
geometric camera calibration.

Create an anomaly model through the existing authenticated model-registry API and
upload `score.onnx` with `metadata.json`. The strict signature includes calibration
method, range, threshold, dataset identity/checksum, split, sample count, aggregation,
preprocessing, dependency versions, checkpoint checksum and raw-report checksum.
Existing recipe eligibility compares the complete signature against the immutable
model-version metadata, including calibration. Attach separately evaluated evidence
before production approval; user-supplied lineage alone is not independent proof.

Calibration models are canonical in
`backend/modules/crystal/model_registry/anomaly_calibration.py`. Run
`python scripts/generate_anomaly_calibration.py` after editing that contract to
regenerate the runtime module, then regenerate/check OpenAPI as usual. A focused
backend regression rejects drift between the canonical and generated contract.
No ML framework is imported into ordinary API startup.

The offline smoke test trains an actual model on synthetic normal images, exports
and checks ONNX, and compares source/ONNX scores. A separate runtime check matched
both preprocessing tensors exactly and a nontrivial source score (about 0.5935)
within 1e-5. The backend resource-limited artifact validator accepted the same graph.
These checks establish wiring and numerical parity, not benchmark accuracy or a
production-approved model. Database registration, approval and independent held-out
accuracy remain unverified. Anomaly training jobs remain disabled until task-specific
external job import/evaluation contracts are wired; use this explicit exporter and
model-registry workflow meanwhile.
