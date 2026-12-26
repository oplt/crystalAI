from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from backend.modules.crystal.datasets.service import _split_for_key
from backend.modules.crystal.training import service
from backend.modules.crystal.training.providers import (
    ExternalTrainingProvider,
    LocalTrainingProvider,
)
from backend.modules.crystal.training.router import create_job
from backend.modules.crystal.training.schemas import TrainingJobCreate
from fastapi import HTTPException


def test_sequence_split_is_reproducible_and_respects_ratios() -> None:
    first = _split_for_key("production-line-a/frame-4", 42, 0.70, 0.15)
    second = _split_for_key("production-line-a/frame-4", 42, 0.70, 0.15)

    assert first == second
    assert first in {"train", "validation", "test"}


@pytest.mark.parametrize("provider", [LocalTrainingProvider, ExternalTrainingProvider])
def test_training_providers_are_unavailable(provider) -> None:
    with pytest.raises(NotImplementedError):
        provider().execute(job_id="job", dataset_version=SimpleNamespace(), config={})


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", ["local", "external"])
async def test_submission_rejected_without_database_or_task(provider, monkeypatch) -> None:

    request = TrainingJobCreate(dataset_version_id="version", name="training", provider=provider)
    authorize = AsyncMock()
    monkeypatch.setattr(service, "authorize_crystal_operator", authorize)
    task = Mock()
    monkeypatch.setattr("backend.workers.tasks.run_crystal_training_task.apply_async", task)
    db = Mock()
    with pytest.raises(HTTPException) as error:
        await service.create_job(
            db,
            user_id="user",
            dataset_version_id=request.dataset_version_id,
            model_id=None,
            name=request.name,
            provider=request.provider,
            config={},
        )
    assert error.value.status_code == 501
    assert db.mock_calls == []
    task.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "provider,detail",
    [
        ("local", "Local model training is not implemented."),
        ("external", "External training export is not implemented yet."),
    ],
)
async def test_submission_handler_returns_501_without_side_effects(provider, detail, monkeypatch):
    monkeypatch.setattr(service, "authorize_crystal_operator", AsyncMock())
    execute = Mock(side_effect=AssertionError("Submission must not execute a provider"))
    monkeypatch.setattr(LocalTrainingProvider, "execute", execute)
    monkeypatch.setattr(ExternalTrainingProvider, "execute", execute)
    task = Mock()
    monkeypatch.setattr("backend.workers.tasks.run_crystal_training_task.apply_async", task)
    db = Mock()
    payload = TrainingJobCreate(dataset_version_id="version", name="training", provider=provider)

    with pytest.raises(HTTPException) as error:
        await create_job(payload=payload, db=db, current_user=SimpleNamespace(id="user"))

    assert error.value.status_code == 501
    assert error.value.detail == detail
    assert db.mock_calls == []
    execute.assert_not_called()
    task.assert_not_called()
