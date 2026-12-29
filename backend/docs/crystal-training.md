# Crystal training

The training form reads base models and devices from the backend capability response.
YOLO11 and YOLO26 PyTorch checkpoints support detection datasets with YOLO bounding boxes.
Uploaded ONNX artifacts remain in the inference registry: ONNX exports cannot be fine-tuned.
`model_id` on a training job selects the destination registry model, not input weights.

For an imported MVTec AD dataset, select `crystal_conv_autoencoder` and image size **64**.
The existing anomaly trainer learns reconstruction from explicitly normal training images.
It calibrates scores using at least two normal validation images, then evaluates normal
and anomalous held-out test images. Source benchmark test images must stay in the test split.
This produces image anomaly scores; masks are retained in the package but this model does
not train a pixel segmentation model. The trainer uses CPU, full batches and learning rate
0.001. Batch size applies to YOLO training only. Large image collections or resolutions
remain subject to the existing trainer pixel budget.

## External execution

Create a job with provider `external`, download its package and extract it privately.
Use the existing locked `services/crystal-training` environment:

```sh
python train_anomaly.py --verify-only
python train_anomaly.py --output /path/to/output
```

Import `score.onnx`, the values from `evaluation.json` (precision, recall, F1 and accuracy),
and `metadata.json` into the same job. Calibration metadata must identify the exact dataset
version and checksum. Imported evaluation remains marked `external_unverified`; normal
model validation and promotion requirements still apply.

## Local execution

Configure `CRYSTAL_TRAINING_PYTHON` on the existing AI batch worker to point to the separate
training environment. For YOLO, set `CRYSTAL_TRAINING_WEIGHTS_DIR` to the directory of
operator-installed approved `.pt` weights; jobs never implicitly download weights.

The API and worker also need the existing `services/crystal-training/exporters` and `scripts`
directories. The default source path is relative to the project root. Set
`CRYSTAL_TRAINING_SOURCE_DIR` if those sources are installed elsewhere. The API and AI batch
worker container images copy these resources alongside the backend.

Restart the existing AI batch worker after updating its code/configuration. It publishes
expiring capability reports after checking the configured interpreter, trainer dependencies,
weights and devices. Local submission is available only while a matching worker report is
fresh. Redis failures or missing trainer dependencies leave local training unavailable;
external package export/import remains independently available.
