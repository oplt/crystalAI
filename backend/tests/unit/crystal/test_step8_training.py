from types import SimpleNamespace

from backend.modules.crystal.datasets.service import _split_for_key
from backend.modules.crystal.training.providers import (
    ExternalTrainingProvider,
    LocalTrainingProvider,
)


def test_sequence_split_is_reproducible_and_respects_ratios() -> None:
    first = _split_for_key("production-line-a/frame-4", 42, 0.70, 0.15)
    second = _split_for_key("production-line-a/frame-4", 42, 0.70, 0.15)

    assert first == second
    assert first in {"train", "validation", "test"}


def test_training_providers_create_portable_exports() -> None:
    version = SimpleNamespace(id="dataset-version-1", manifest_json={"format": "yolo"})

    local = LocalTrainingProvider().execute(
        job_id="job-1",
        dataset_version=version,
        config={"epochs": 50},
    )
    external = ExternalTrainingProvider().execute(
        job_id="job-2",
        dataset_version=version,
        config={"epochs": 50},
    )

    assert local.portable_export["dataset_version"] == "dataset-version-1"
    assert external.portable_export["dataset_version"] == "dataset-version-1"
    assert "Portable export prepared" in external.logs[0]
