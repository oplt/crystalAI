"""Capability states distinguish workspace permissions from worker evidence."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from backend.modules.crystal import service
from backend.modules.crystal.hardening import production_readiness


@pytest.mark.asyncio
async def test_overview_exposes_authorized_workspace_role(monkeypatch) -> None:
    authorize = AsyncMock(return_value=SimpleNamespace(role="viewer"))
    monkeypatch.setattr(service, "authorize_crystal_operator", authorize)

    overview = await service.get_overview(SimpleNamespace(), "user-1")

    assert overview.role == "viewer"
    authorize.assert_awaited_once()


def test_training_host_files_do_not_claim_worker_validation(monkeypatch, tmp_path) -> None:
    trainer = tmp_path / "trainer"
    trainer.write_text("stub")
    trainer.chmod(0o700)
    monkeypatch.setattr(service.settings, "CRYSTAL_TRAINING_PYTHON", str(trainer))
    monkeypatch.setattr(service.settings, "CRYSTAL_TRAINING_WEIGHTS_DIR", str(tmp_path))

    capability = service._training_capability()

    assert capability.available is True
    assert capability.state == "unvalidated"
    assert capability.eligible_for_production is False
    assert "ai-batch worker" in (capability.reason or "")


def test_robotics_capability_is_explicitly_unvalidated() -> None:
    capabilities = {item.key: item for item in service.evaluate_module_capabilities()}

    robotics = capabilities["robotics"]
    assert robotics.available is True
    assert robotics.state == "unvalidated"
    assert robotics.eligible_for_production is False
    assert "production" in (robotics.reason or "")


def test_production_readiness_retains_unvalidated_checks() -> None:
    readiness = production_readiness()

    assert readiness["eligible_for_production"] is False
    assert "analytics_aggregates" in readiness["unvalidated"]
    assert "robotics_simulation" in readiness["unvalidated"]
