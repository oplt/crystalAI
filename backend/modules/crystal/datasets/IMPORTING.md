# Native dataset imports

Authenticated owners/editors can POST a bounded multipart ZIP to
`/api/v1/crystal/datasets/{dataset_id}/import` with `source_format` (`mvtec`,
`visa`, `mot`, `coco`, `yolo`, `classification` or `segmentation`), `version`,
`license_metadata` (JSON object) and `file`. Use the dataset page's
native import form or the existing authenticated API transport. No server-directory
parameter is accepted. Native image decoding requires the existing Pillow extra;
an unavailable decoder returns 503 rather than accepting unvalidated images.

MVTec archives place `train/good`, `test/<category>` and
`ground_truth/<category>/*_mask.png` at the archive root. Test remains held out;
only source-training normal images participate in the deterministic train/validation
split. Missing anomaly masks are reported in the conversion report and do not
become invented pixel ground truth. Product identity is stable across temporary
extraction directories. When at least three normal source-training images are
available, the importer reserves at least two for calibration and one for fitting.

VisA archives require `split_csv/1cls.csv` and its referenced images and masks.
Official test rows remain held out. COCO archives use one annotation JSON per
source split; YOLO archives use `data.yaml` or `dataset.yaml` with relative image
split paths. YOLO images without label files are imported as background images.
Classification archives use `train|val|test/<class>/<image>` folders. Binary
segmentation archives use `train|val|test/images/<image>` and matching PNG files
under each split's `masks/` folder. Validation accepts masks with values 0, 1
or 255 and requires dimensions matching the image.

MOT archives place `<sequence>/img1`, `<sequence>/gt/gt.txt` and `seqinfo.ini` at
the root, or under explicit `train`, `val`/`validation` and `test` directories.
Explicit source splits remain official. Otherwise sequences use deterministic group
assignment. Missing GT marks frames as unlabeled. One-based MOT source positions
are converted to zero-based pixel positions before normalization; source positions,
confidence, ignore status, visibility, frame index and track IDs are retained.

Extraction rejects traversal, symlinks, encrypted members, excessive file counts,
expansion ratios and byte totals. Images and masks are decoded with bounded pixel
counts; mask dimensions must match their image. The importer copies images and masks
into managed storage before hashing a task-aware snapshot, retaining license,
conversion report and source archive checksum. Imported versions are immutable
snapshots; they do not populate the ordinary editable image/class collection.
Known pre-commit failures roll back and remove staged objects. Bytes are retained
for reconciliation if the commit response is ambiguous.

Publish the returned version with
`POST /api/v1/crystal/dataset-versions/{version_id}/publish`, then export it using
`GET /api/v1/crystal/dataset-versions/{version_id}/export`. The ZIP contains the
original immutable `manifest.json`, managed images, masks and `archive-index.json`
mapping managed keys to archive entries. Annotation structures remain task-specific;
anomaly masks and MOT tracks are not converted into fake detection labels.

Ordinary detection version creation accepts `split_policy=group_hash` (default)
or `preserve_source`. The latter requires existing image split assignments and
rejects conflicting groups; it never rehashes them. Published version manifests
remain independent of subsequent editable-item changes. Training validation still
requires held-out partitions; importing an official evaluation-only dataset does
not imply that it is trainable by the currently supported provider.

Full database/API round-trip and object-storage-provider integration have not
been verified by the focused unit fixtures. Tests cover confined extraction,
split conflicts, late held-out items, managed-mask persistence, rollback cleanup
and native export.
