"""Compatibility rules for retained training sources; no checkpoint loading."""

import re
from pathlib import PurePosixPath
from typing import Any

from backend.modules.crystal.model_registry.models import CrystalModel, CrystalModelVersion
from backend.modules.crystal.training.schemas import APPROVED_BASE_MODELS

TASK_ALIASES = {"detection": "object_detection", "semantic_segmentation": "segmentation"}


def _checkpoint_base(metadata: dict) -> str:
    family = metadata.get("family", "")
    architecture = metadata.get("architecture") or ""
    base = (
        family
        if family in APPROVED_BASE_MODELS
        else PurePosixPath(architecture).name.replace(".yaml", ".pt")
    )
    if base not in APPROVED_BASE_MODELS and metadata.get("scale") in {"n", "s", "m", "l", "x"}:
        base = f"{PurePosixPath(base).stem}{metadata['scale']}.pt"
    if base not in APPROVED_BASE_MODELS or not base.endswith(".pt"):
        raise ValueError("Checkpoint architecture is not an approved detection base.")
    return base


def _family_base(metadata: dict, model: CrystalModel, checkpoint_format: str | None) -> str:
    if model.task_type == "object_detection" and checkpoint_format == "ultralytics.pt":
        return _checkpoint_base(metadata)
    family = metadata.get("family")
    if family in {"efficientad", "patchcore"}:
        raise ValueError(
            "EfficientAD state reuse is unverified; PatchCore requires rebuilding feature memory."
        )
    supported = {
        "classification": "crystal_classifier",
        "segmentation": "crystal_binary_segmenter",
        "anomaly": "crystal_conv_autoencoder",
    }
    if (
        checkpoint_format == "torch.state_dict"
        and isinstance(family, str)
        and supported.get(model.task_type) == family
    ):
        return family
    raise ValueError("Checkpoint family, task or format does not support fine-tuning.")


def _label_initialization(source_names: list[str], task: str, manifest: dict | None) -> dict:
    if manifest is None:
        return {"class_mapping": {}, "class_policy": "identity"}
    dataset_task = manifest.get("task_type", "detection")
    if TASK_ALIASES.get(dataset_task, dataset_task) != task:
        raise ValueError("Checkpoint task does not match the dataset.")
    if task == "anomaly":
        return {"class_mapping": {}, "class_policy": "identity"}
    classes = sorted(manifest.get("classes", []), key=lambda item: item["id"])
    names = [item["name"] for item in classes]
    if names == source_names:
        return {
            "class_mapping": {str(item["id"]): item["id"] for item in classes},
            "class_policy": "identity",
        }
    if len(names) != len(source_names) and len(set(names)) == len(names):
        # Ultralytics transfers compatible weights and adapts class-count-dependent
        # head layers from the dataset YAML. Do not invent a positional label map.
        return {
            "class_mapping": {},
            "class_policy": "adapt_classifier_head"
            if task == "classification"
            else "adapt_detection_head",
        }
    raise ValueError("Class names with the same class count must match exactly.")


def checkpoint_initialization(
    version: CrystalModelVersion, model: CrystalModel | None, manifest: dict | None = None
) -> dict[str, Any]:
    if (
        version.is_inference_only
        or not version.checkpoint_storage_key
        or version.status not in {"uploaded", "ready", "approved"}
    ):
        raise ValueError("Source checkpoint inspection is incomplete or inference-only.")
    if not re.fullmatch(r"[0-9a-f]{64}", version.checkpoint_checksum or ""):
        raise ValueError("Source checkpoint checksum is missing or invalid.")
    metadata = version.checkpoint_metadata_json or {}
    if metadata.get("inspection_status") not in {"converted_and_validated", "training_produced"}:
        raise ValueError("Source checkpoint has no verified inspection metadata.")
    if model is None:
        raise ValueError("Source model no longer exists.")
    base_model = _family_base(metadata, model, version.checkpoint_format)
    inference = version.metadata_json or {}
    if inference.get("mean", [0, 0, 0]) != [0, 0, 0] or inference.get("std", [255, 255, 255]) != [
        255,
        255,
        255,
    ]:
        raise ValueError("Checkpoint preprocessing is not compatible with YOLO training.")
    names = metadata.get("class_names") or inference.get("class_names")
    if (
        not isinstance(names, list)
        or not names
        or any(not isinstance(name, str) or not name.strip() for name in names)
        or len(set(names)) != len(names)
    ):
        raise ValueError("Checkpoint requires explicit unique class names.")
    return {
        "base_model": base_model,
        **_label_initialization(names, model.task_type, manifest),
        "source_checkpoint_checksum": version.checkpoint_checksum,
        "source_checkpoint_key": version.checkpoint_storage_key,
        "source_model_task": model.task_type,
        "source_framework_versions": metadata.get("framework_versions", {}),
    }
