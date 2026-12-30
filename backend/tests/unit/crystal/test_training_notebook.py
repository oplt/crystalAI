"""Colab notebooks are downloaded through the authenticated job boundary."""

import hashlib
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from backend.modules.crystal.training import router
from fastapi import HTTPException


@pytest.mark.asyncio
@pytest.mark.parametrize("problem", [None, "key", "checksum", "provider", "oversized"])
async def test_notebook_download_is_job_scoped_and_verifies_content(monkeypatch, problem):
    content = b"{}" if problem != "oversized" else b"a" * (64 * 1024 + 1)
    download = AsyncMock(return_value=content)
    monkeypatch.setattr(router, "ObjectStorage", lambda: SimpleNamespace(download_bytes=download))
    job = SimpleNamespace(
        id="job",
        provider="colab",
        portable_export_json={
            "notebook_storage_key": "crystal/training/job/train-colab.ipynb",
            "notebook_checksum": hashlib.sha256(content).hexdigest(),
        },
    )
    if problem == "key":
        job.portable_export_json["notebook_storage_key"] = (
            "crystal/training/another/train-colab.ipynb"
        )
    if problem == "checksum":
        job.portable_export_json["notebook_checksum"] = "a" * 64
    if problem == "provider":
        job.provider = "external"
    get_job = AsyncMock(return_value=job)
    monkeypatch.setattr(router.service, "get_job", get_job)
    if problem:
        with pytest.raises(HTTPException):
            await router.download_training_notebook(
                "job", db=Mock(), current_user=SimpleNamespace(id="user")
            )
    else:
        response = await router.download_training_notebook(
            "job", db=Mock(), current_user=SimpleNamespace(id="user")
        )
        assert response.body == content
        assert response.media_type == "application/x-ipynb+json"
    assert get_job.await_args.kwargs == {"user_id": "user", "job_id": "job"}
    if problem in {"key", "provider"}:
        download.assert_not_awaited()
