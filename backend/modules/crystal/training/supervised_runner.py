# ruff: noqa: PLC0415
"""CPU-bounded classification and binary semantic-segmentation trainer."""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import math
import random
import runpy
from pathlib import Path

MIN_IMAGE_SIZE = 32
MAX_IMAGE_SIZE = 512
MIN_CLASS_COUNT = 2
MASK_THRESHOLD = 0.5


def _safe_file(root: Path, relative: str) -> Path:
    path = (root / relative).resolve()
    if path == root.resolve() or not path.is_relative_to(root.resolve()) or path.is_symlink():
        raise ValueError("Dataset path escapes the verified package.")
    return path


def verify_package(root: Path) -> tuple[dict, dict, dict]:
    checksums = json.loads((root / "checksums.json").read_text())
    required = {"manifest.json", "training-config.json", "archive-index.json"}
    if not isinstance(checksums, dict) or not required.issubset(checksums):
        raise ValueError("Supervised package checksum manifest is incomplete.")
    for name, checksum in checksums.items():
        path = _safe_file(root, name)
        if hashlib.sha256(path.read_bytes()).hexdigest() != checksum:
            raise ValueError("Supervised package checksum mismatch.")
    manifest = json.loads((root / "manifest.json").read_text())
    options = json.loads((root / "training-config.json").read_text())
    index = json.loads((root / "archive-index.json").read_text())
    if (
        hashlib.sha256((root / "manifest.json").read_bytes()).hexdigest()
        != options["dataset_checksum"]
    ):
        raise ValueError("Dataset snapshot checksum mismatch.")
    if manifest.get("task_type") not in {"classification", "semantic_segmentation"}:
        raise ValueError("Unsupported supervised training task.")
    return manifest, options, index


def _load_sample(root: Path, index: dict, item: dict, task: str, size: int):
    import cv2
    import numpy as np
    import torch

    image_path = _safe_file(root, index[item["storage_key"]])
    image_bytes = image_path.read_bytes()
    if hashlib.sha256(image_bytes).hexdigest() != item["checksum"]:
        raise ValueError("Dataset image checksum mismatch.")
    image = cv2.imdecode(np.frombuffer(image_bytes, dtype=np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        raise ValueError("Dataset image could not be decoded.")
    rgb = cv2.cvtColor(image, cv2.COLOR_BGR2RGB)
    rgb = cv2.resize(rgb, (size, size), interpolation=cv2.INTER_LINEAR)
    input_tensor = torch.from_numpy(np.ascontiguousarray(rgb.transpose(2, 0, 1))).float() / 255.0
    if task == "classification":
        annotations = item.get("annotations", [])
        if len(annotations) != 1 or type(annotations[0].get("class_id")) is not int:
            raise ValueError("Classification images require exactly one class label.")
        return input_tensor, annotations[0]["class_id"]

    annotations = item.get("annotations", [])
    if len(annotations) != 1 or annotations[0].get("class_id") != 1:
        raise ValueError("Binary masks require exactly one foreground annotation.")
    record = annotations[0].get("mask")
    if not isinstance(record, dict):
        raise ValueError("Segmentation annotation is missing its mask object.")
    mask_path = _safe_file(root, index[record["storage_key"]])
    mask_bytes = mask_path.read_bytes()
    if hashlib.sha256(mask_bytes).hexdigest() != record["checksum"]:
        raise ValueError("Dataset mask checksum mismatch.")
    mask = cv2.imdecode(np.frombuffer(mask_bytes, dtype=np.uint8), cv2.IMREAD_GRAYSCALE)
    if mask is None or mask.shape != image.shape[:2]:
        raise ValueError("Segmentation mask dimensions must match its image.")
    if not set(np.unique(mask).tolist()).issubset({0, 1, 255}):
        raise ValueError("Binary segmentation masks may contain only 0, 1 and 255.")
    mask = cv2.resize(mask, (size, size), interpolation=cv2.INTER_NEAREST)
    target = torch.from_numpy(np.ascontiguousarray((mask > 0).astype("float32"))).unsqueeze(0)
    return input_tensor, target


def _load_split(root: Path, manifest: dict, index: dict, task: str, split: str, size: int):
    return [
        _load_sample(root, index, item, task, size)
        for item in manifest["items"]
        if item["split"] == split
    ]


def _classification_model(num_classes: int):
    from torch import nn

    return nn.Sequential(
        nn.Conv2d(3, 8, 3, padding=1),
        nn.ReLU(),
        nn.MaxPool2d(2),
        nn.Conv2d(8, 16, 3, padding=1),
        nn.ReLU(),
        nn.MaxPool2d(2),
        nn.Conv2d(16, 32, 3, padding=1),
        nn.ReLU(),
        nn.AdaptiveAvgPool2d(1),
        nn.Flatten(),
        nn.Linear(32, num_classes),
    )


def _segmentation_model():
    from torch import nn

    return nn.Sequential(
        nn.Conv2d(3, 8, 3, padding=1),
        nn.ReLU(),
        nn.Conv2d(8, 16, 3, padding=1),
        nn.ReLU(),
        nn.Conv2d(16, 8, 3, padding=1),
        nn.ReLU(),
        nn.Conv2d(8, 1, 1),
    )


def _batches(samples: list, batch_size: int, order: list[int]):
    import torch

    for offset in range(0, len(order), batch_size):
        batch = [samples[index] for index in order[offset : offset + batch_size]]
        targets = [item[1] for item in batch]
        target_batch = (
            torch.stack(targets) if isinstance(targets[0], torch.Tensor) else torch.tensor(targets)
        )
        yield torch.stack([item[0] for item in batch]), target_batch


def _validation_loss(model, samples: list, task: str, batch_size: int, loss_fn) -> float:
    import torch

    model.eval()
    total_loss = 0.0
    total_samples = 0
    with torch.inference_mode():
        for images, labels in _batches(samples, batch_size, list(range(len(samples)))):
            expected = labels.long() if task == "classification" else labels.float()
            device = next(model.parameters()).device
            loss = loss_fn(model(images.to(device)), expected.to(device))
            total_loss += float(loss) * len(images)
            total_samples += len(images)
    if not total_samples:
        raise ValueError("A non-empty validation split is required.")
    return total_loss / total_samples


def _metrics_from_predictions(predictions, samples: list, task: str) -> dict:
    import numpy as np

    if task == "classification":
        class_count = predictions.shape[1]
        expected = np.asarray([sample[1] for sample in samples], dtype=np.int64)
        predicted = predictions.argmax(axis=1)
        confusion = np.zeros((class_count, class_count), dtype=np.int64)
        for actual, result in zip(expected.tolist(), predicted.tolist(), strict=True):
            confusion[actual, result] += 1
        class_f1 = []
        for class_id in range(class_count):
            tp = int(confusion[class_id, class_id])
            fp = int(confusion[:, class_id].sum()) - tp
            fn = int(confusion[class_id].sum()) - tp
            class_f1.append(2 * tp / (2 * tp + fp + fn) if 2 * tp + fp + fn else 0.0)
        return {
            "accuracy": float(np.mean(predicted == expected)),
            "macro_f1": sum(class_f1) / len(class_f1),
            "sample_count": len(samples),
        }

    predicted = predictions >= MASK_THRESHOLD
    actual = np.stack([sample[1].numpy() for sample in samples]) >= MASK_THRESHOLD
    tp = int(np.logical_and(predicted, actual).sum())
    fp = int(np.logical_and(predicted, ~actual).sum())
    fn = int(np.logical_and(~predicted, actual).sum())
    union = tp + fp + fn
    f1_denominator = 2 * tp + fp + fn
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    return {
        "precision": precision,
        "recall": recall,
        # Match the evaluation path: two empty masks score perfect overlap. Precision
        # and recall remain zero when their denominator is empty.
        "f1": 2 * tp / f1_denominator if f1_denominator else 1.0,
        "iou": tp / union if union else 1.0,
    }


def _evaluate(model, samples: list, task: str, batch_size: int) -> dict:
    import numpy as np
    import torch

    model.eval()
    outputs = []
    with torch.inference_mode():
        for images, _labels in _batches(samples, batch_size, list(range(len(samples)))):
            output = model(images)
            if task == "semantic_segmentation":
                output = output.sigmoid()
            outputs.extend(output.detach().numpy())
    return _metrics_from_predictions(np.asarray(outputs), samples, task)


def _evaluate_export(session, samples: list, task: str) -> dict:
    import numpy as np

    outputs = []
    # The registered ONNX signature is fixed to batch size one.
    for sample in samples:
        images = sample[0].numpy()[None, ...]
        outputs.extend(session.run(None, {"image": images})[0])
    return _metrics_from_predictions(np.asarray(outputs), samples, task)


def train(root: Path, output: Path) -> dict:
    manifest, options, index = verify_package(root)
    config = options["config"]
    tools = runpy.run_path(str(Path(__file__).with_name("checkpoint_io.py")))
    tools["validate_partitions"](manifest)
    task = manifest["task_type"]
    size = int(config["image_size"])
    classes = sorted(manifest["classes"], key=lambda entry: entry["id"])
    training, validation, test = _load_training_splits(root, manifest, index, task, size, classes)
    model = _fit_model(training, validation, task, classes, config).cpu()
    return _export_and_evaluate(
        model,
        test,
        {"task": task, "classes": classes, "size": size, "config": config, "output": output},
    )


def _load_training_splits(root, manifest, index, task, size, classes):
    if not MIN_IMAGE_SIZE <= size <= MAX_IMAGE_SIZE:
        raise ValueError("Supervised image size must be between 32 and 512.")
    if len(classes) < MIN_CLASS_COUNT:
        raise ValueError("Supervised training requires at least two classes.")
    if task == "semantic_segmentation" and len(classes) != MIN_CLASS_COUNT:
        raise ValueError("Binary semantic segmentation requires background and foreground classes.")
    sample_count = sum(
        item.get("split") in {"train", "validation", "test"} for item in manifest["items"]
    )
    if sample_count * size * size > 16 * 1024 * 1024:
        raise ValueError("Supervised dataset exceeds the pixel memory budget.")
    training, validation, test = (
        _load_split(root, manifest, index, task, split, size)
        for split in ("train", "validation", "test")
    )
    if not training or not validation or not test:
        raise ValueError("Training, validation and held-out test splits must be non-empty.")
    if task == "classification":
        _validate_class_coverage(training, validation, test, len(classes))
    return training, validation, test


def _validate_class_coverage(training, validation, test, class_count):
    expected = set(range(class_count))
    for split_name, samples in (
        ("training", training),
        ("validation", validation),
        ("test", test),
    ):
        present = {sample[1] for sample in samples}
        if present != expected:
            raise ValueError(f"Every class must appear in the {split_name} split.")


def _load_source_checkpoint(model, task: str, config: dict) -> None:
    tools = runpy.run_path(str(Path(__file__).with_name("checkpoint_io.py")))
    path = tools["source_checkpoint"](config, Path(__file__).parent)
    if path is not None:
        tools["load_state"](model, path, replace_classifier_head=task == "classification")


def _fit_model(training, validation, task, classes, config):
    import torch

    random.seed(int(config["seed"]))
    torch.manual_seed(int(config["seed"]))
    torch.set_num_threads(1)
    model = (
        _classification_model(len(classes)) if task == "classification" else _segmentation_model()
    )
    _load_source_checkpoint(model, task, config)
    model.to(config.get("device", "cpu"))
    optimizer = torch.optim.Adam(model.parameters(), lr=float(config["learning_rate"]))
    loss_fn = (
        torch.nn.CrossEntropyLoss() if task == "classification" else torch.nn.BCEWithLogitsLoss()
    )
    batch_size = int(config["batch_size"])
    best_loss = float("inf")
    best_weights = None
    for _ in range(int(config["epochs"])):
        _train_epoch(model, optimizer, loss_fn, training, task, batch_size)
        validation_loss = _validation_loss(model, validation, task, batch_size, loss_fn)
        if not math.isfinite(validation_loss):
            raise ValueError("Validation loss became nonfinite.")
        if validation_loss < best_loss:
            best_loss = validation_loss
            best_weights = copy.deepcopy(model.state_dict())
    if best_weights is None:
        raise ValueError("No valid validation checkpoint was produced.")
    model.load_state_dict(best_weights)
    return model.eval()


def _train_epoch(model, optimizer, loss_fn, training, task, batch_size):
    import torch

    model.train()
    order = list(range(len(training)))
    random.shuffle(order)
    for images, labels in _batches(training, batch_size, order):
        optimizer.zero_grad(set_to_none=True)
        targets = labels.long() if task == "classification" else labels.float()
        device = next(model.parameters()).device
        loss = loss_fn(model(images.to(device)), targets.to(device))
        if not torch.isfinite(loss):
            raise ValueError("Training loss became nonfinite.")
        loss.backward()
        optimizer.step()


def _export_and_evaluate(model, test, context):
    import numpy as np
    import onnx
    import onnxruntime as ort
    import torch

    task = context["task"]
    classes = context["classes"]
    size = context["size"]
    config = context["config"]
    output = context["output"]

    output.mkdir(parents=True, exist_ok=True)
    torch.save(model.state_dict(), output / "source.pt")
    onnx_path = output / "model.onnx"
    example = torch.zeros((1, 3, size, size), dtype=torch.float32)
    task_name = "classification" if task == "classification" else "segmentation"
    output_name = "scores" if task == "classification" else "mask_probabilities"
    export_model = (
        model if task == "classification" else torch.nn.Sequential(model, torch.nn.Sigmoid())
    )
    torch.onnx.export(
        export_model,
        (example,),
        str(onnx_path),
        opset_version=17,
        dynamo=False,
        input_names=["image"],
        output_names=[output_name],
    )
    onnx.checker.check_model(onnx.load(str(onnx_path)))
    session = ort.InferenceSession(str(onnx_path), providers=["CPUExecutionProvider"])
    expected = export_model(example).detach().numpy()
    actual = np.asarray(session.run([output_name], {"image": example.numpy()})[0])
    np.testing.assert_allclose(actual, expected, rtol=1e-4, atol=1e-5)
    pytorch_metrics = _evaluate(model, test, task, int(config["batch_size"]))
    metrics = _evaluate_export(session, test, task)
    if metrics != pytorch_metrics:
        raise ValueError("ONNX held-out evaluation differs from the PyTorch checkpoint.")
    metadata = _model_metadata(task_name, output_name, size, classes)
    (output / "metadata.json").write_text(json.dumps(metadata, sort_keys=True, allow_nan=False))
    (output / "evaluation.json").write_text(json.dumps(metrics, sort_keys=True, allow_nan=False))
    return {
        "onnx_path": str(onnx_path),
        "metrics": {"test": metrics},
        "metadata": metadata,
        "dependencies": {
            "torch": torch.__version__,
            "onnx": onnx.__version__,
            "onnxruntime": ort.__version__,
        },
        "seed": config["seed"],
    }


def _model_metadata(task, output_name, size, classes):
    signature = {
        "input_name": "image",
        "output_name": output_name,
        "input_shape": [1, 3, size, size],
        "mean": [0.0, 0.0, 0.0],
        "std": [255.0, 255.0, 255.0],
        "preprocessing": "stretch_rgb_normalized",
    }
    if task == "classification":
        signature.update(
            output_shape=[1, len(classes)],
            num_classes=len(classes),
            class_names=[entry["name"] for entry in classes],
        )
    else:
        signature.update(output_shape=[1, 1, size, size], mask_layout="NCHW", mask_threshold=0.5)
    return {"task": task, "signature": signature}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, default=Path(__file__).parent)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--result", type=Path)
    parser.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()
    root = args.package.resolve()
    verify_package(root)
    if not args.verify_only:
        if args.output is None or args.result is None:
            parser.error("--output and --result are required for training")
        args.result.write_text(json.dumps(train(root, args.output.resolve()), allow_nan=False))


if __name__ == "__main__":
    main()
