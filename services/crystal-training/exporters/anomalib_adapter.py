"""Offline EfficientAD and PatchCore fitting with Crystal's scalar ONNX score contract."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

import numpy as np
import onnx
import onnxruntime as ort
import torch
from torch import nn

from exporters.calibration import fit_normal_calibration

_FAMILIES = {
    "efficientad": "student_teacher_discrepancy",
    "patchcore": "patch_feature_distance",
}


class ScoreModel(nn.Module):
    def __init__(self, model: nn.Module, family: str, low: float = 0, high: float = 1):
        super().__init__()
        if family not in _FAMILIES or high <= low:
            raise ValueError("Unsupported anomaly score adapter or calibration range.")
        self.model = model.eval()
        self.family = family
        self.register_buffer("low", torch.tensor(low, dtype=torch.float32))
        self.register_buffer("span", torch.tensor(high - low, dtype=torch.float32))
        self.register_buffer(
            "mean", torch.tensor([0.485, 0.456, 0.406]).reshape(1, 3, 1, 1)
        )
        self.register_buffer(
            "std", torch.tensor([0.229, 0.224, 0.225]).reshape(1, 3, 1, 1)
        )
        # The legacy ONNX exporter calls train() on the top-level module when it
        # is in training mode, which recurses into submodules and would flip
        # self.model back to training mode. Keep the whole tree in eval mode.
        self.eval()

    def raw(self, image: torch.Tensor) -> torch.Tensor:
        if self.family == "patchcore":
            image = (image - self.mean) / self.std
        return self.model(image).pred_score.reshape(-1, 1).float()

    def forward(self, image: torch.Tensor) -> torch.Tensor:
        return torch.clamp((self.raw(image) - self.low) / self.span, 0, 1)


def _materialize(root: Path, manifest: dict, index: dict) -> Path:
    dataset = root / "anomalib-data"
    for number, item in enumerate(manifest["items"]):
        split = item["split"]
        annotations = item["annotations"]
        if len(annotations) != 1 or type(annotations[0].get("is_anomaly")) is not bool:
            raise ValueError("Anomaly images require explicit labels.")
        anomalous = annotations[0]["is_anomaly"]
        if split in {"train", "validation"} and anomalous:
            raise ValueError(
                "Anomalous images cannot enter model fitting or calibration."
            )
        source = root / index[item["storage_key"]]
        if source.is_symlink() or not source.resolve().is_relative_to(root):
            raise ValueError("Anomaly image escapes the package root.")
        if split == "validation":
            continue
        target_split = "train" if split == "train" else "test"
        target = dataset / target_split / ("anomaly" if anomalous else "normal")
        target.mkdir(parents=True, exist_ok=True)
        os.link(source, target / f"{number:06d}{source.suffix.lower()}")
    return dataset


def _fit(
    root: Path, manifest: dict, index: dict, config: dict, output: Path
) -> nn.Module:
    from anomalib.data import Folder
    from anomalib.engine import Engine
    from anomalib.models import EfficientAd, Patchcore

    family = config["base_model"]
    size = config["image_size"]
    dataset = _materialize(root, manifest, index)
    module = (
        Patchcore(
            pre_processor=Patchcore.configure_pre_processor(image_size=(size, size))
        )
        if family == "patchcore"
        else EfficientAd(
            imagenet_dir=dataset / "train",
            lr=config["learning_rate"],
            pre_processor=EfficientAd.configure_pre_processor(image_size=(size, size)),
        )
    )
    data = Folder(
        name="crystal-snapshot",
        root=dataset,
        normal_dir="train/normal",
        normal_test_dir="test/normal",
        abnormal_dir="test/anomaly",
        val_split_mode="from_train",
        test_split_mode="from_dir",
        num_workers=0,
        train_batch_size=1,
        eval_batch_size=1,
        seed=config["seed"],
    )
    torch.manual_seed(config["seed"])
    engine = Engine(
        max_epochs=1 if family == "patchcore" else config["epochs"],
        max_steps=-1 if family == "patchcore" else config["epochs"],
        accelerator="gpu" if config.get("device", "cpu").startswith("cuda") else "cpu",
        devices=[int(config["device"].split(":")[1])]
        if config.get("device", "cpu").startswith("cuda")
        else 1,
        default_root_dir=str(output / "anomalib-runs"),
        logger=False,
        enable_checkpointing=False,
        # anomalib 2.9 adds a ModelCheckpoint callback unless barebones is set;
        # lightning >= 2.6 rejects enable_checkpointing=False with that callback.
        barebones=True,
    )
    engine.fit(model=module, datamodule=data)
    return module.model.cpu().eval()


def train_and_export(
    root: Path,
    output: Path,
    manifest: dict,
    index: dict,
    options: dict,
    validation: list[torch.Tensor],
) -> tuple[dict, dict, dict]:
    config = options["config"]
    if config.get("init_mode", "base") != "base":
        raise ValueError(
            "EfficientAD state reuse is unverified; PatchCore requires rebuilding feature memory."
        )
    family = config["base_model"]
    if family not in _FAMILIES or not validation:
        raise ValueError(
            "Unsupported Anomalib family or missing normal validation images."
        )
    os.environ.update(
        HF_HUB_OFFLINE=os.environ.get("HF_HUB_OFFLINE", "1"),
        TRANSFORMERS_OFFLINE=os.environ.get("TRANSFORMERS_OFFLINE", "1"),
        TORCH_HOME=os.environ.get("TORCH_HOME", "/opt/crystal-training/cache/torch"),
    )
    raw_model = _fit(root, manifest, index, config, output)
    wrapper = ScoreModel(raw_model, family)
    with torch.inference_mode():
        raw_scores = [float(wrapper.raw(image).item()) for image in validation]
    checkpoint = output / "source.pt"
    torch.save(raw_model.state_dict(), checkpoint)
    calibration, report = fit_normal_calibration(
        raw_scores,
        labels=[False] * len(raw_scores),
        split="validation",
        dataset_version_id=options["dataset_version_id"],
        dataset_checksum=options["dataset_checksum"],
        checkpoint_checksum=hashlib.sha256(checkpoint.read_bytes()).hexdigest(),
        width=config["image_size"],
        height=config["image_size"],
        dependency_versions={
            "torch": torch.__version__,
            "anomalib": __import__("anomalib").__version__,
        },
        model_family=family,
        aggregation=_FAMILIES[family],
    )
    wrapper = ScoreModel(
        raw_model, family, calibration["raw_low"], calibration["raw_high"]
    )
    destination = output / "score.onnx"
    torch.onnx.export(
        wrapper,
        validation[0],
        str(destination),
        opset_version=17,
        dynamo=False,
        input_names=["image"],
        output_names=["score"],
    )
    onnx.checker.check_model(onnx.load(str(destination)))
    session = ort.InferenceSession(str(destination), providers=["CPUExecutionProvider"])
    deltas = []
    with torch.inference_mode():
        for image in validation:
            expected = wrapper(image).numpy()
            actual = session.run(["score"], {"image": image.numpy()})[0]
            if actual.shape != (1, 1) or not np.isfinite(actual).all():
                raise ValueError("Anomalib ONNX export returned an invalid score.")
            np.testing.assert_allclose(actual, expected, rtol=1e-4, atol=1e-5)
            deltas.append(float(np.max(np.abs(actual - expected))))
    export_report = {
        "onnx_checksum": hashlib.sha256(destination.read_bytes()).hexdigest(),
        "max_absolute_delta": max(deltas),
        "sample_count": len(deltas),
    }
    return calibration, report, export_report
