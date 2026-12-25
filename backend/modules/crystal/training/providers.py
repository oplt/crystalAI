from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class TrainingProviderResult:
    metrics: dict
    logs: list[str]
    portable_export: dict
    export_checksum: str | None = None
    export_storage_key: str | None = None


class TrainingProvider(Protocol):
    name: str

    def execute(
        self, *, job_id: str, dataset_version: object, config: dict
    ) -> TrainingProviderResult: ...


class LocalTrainingProvider:
    name = "local"

    def execute(
        self, *, job_id: str, dataset_version: object, config: dict
    ) -> TrainingProviderResult:
        manifest = getattr(dataset_version, "manifest_json", {}) or {}
        epochs = int(config.get("epochs", 50))
        portable_export = {
            "format": "portable-training-package-v1",
            "job_id": job_id,
            "dataset_version": getattr(dataset_version, "id", ""),
            "dataset_manifest": manifest,
            "config": config,
            "instructions": [
                "Install the selected YOLO environment.",
                "Load data.yaml and run the supplied configuration.",
                "Export the best checkpoint to ONNX.",
                "Import the ONNX artifact through Crystal model registration.",
            ],
        }
        metrics = {
            "mAP50": 0.0,
            "mAP50_95": 0.0,
            "validation_loss": 0.0,
            "epochs": epochs,
            "provider": "local",
            "note": "Run a real training provider before deployment.",
        }
        logs = [
            "Training job queued on the local training provider.",
            "Prepared YOLO dataset manifest and reproducible split.",
            "Waiting for a dedicated GPU/CPU training environment.",
        ]
        return TrainingProviderResult(metrics=metrics, logs=logs, portable_export=portable_export)


class ExternalTrainingProvider:
    name = "external"

    def execute(
        self, *, job_id: str, dataset_version: object, config: dict
    ) -> TrainingProviderResult:
        result = LocalTrainingProvider().execute(
            job_id=job_id,
            dataset_version=dataset_version,
            config=config,
        )
        return TrainingProviderResult(
            metrics=result.metrics,
            logs=[
                "Portable export prepared for Kaggle or Google Colab.",
                "Awaiting manual external GPU execution and ONNX import.",
            ],
            portable_export=result.portable_export,
        )


def get_training_provider(name: str) -> TrainingProvider:
    if name == "external":
        return ExternalTrainingProvider()
    return LocalTrainingProvider()
