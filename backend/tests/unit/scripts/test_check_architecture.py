from pathlib import Path

import pytest
from backend.scripts import check_architecture


def _route_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, source: str) -> Path:
    monkeypatch.setattr(check_architecture, "ROOT", tmp_path)
    path = tmp_path / "backend/modules/example/router.py"
    path.parent.mkdir(parents=True)
    path.write_text(source, encoding="utf-8")
    return path


def test_route_checker_rejects_direct_session_operations(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _route_file(tmp_path, monkeypatch, "async def endpoint(db):\n    await db.commit()\n")

    assert any("direct session operation" in item for item in check_architecture.check_file(path))


def test_route_checker_rejects_repository_imports(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _route_file(
        tmp_path,
        monkeypatch,
        "from backend.modules.example.repository import find_item\n",
    )

    assert any(".repository" in item for item in check_architecture.check_file(path))


def test_route_checker_accepts_service_delegation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _route_file(
        tmp_path,
        monkeypatch,
        "from backend.modules.example.service import run\n\n"
        "async def endpoint():\n    return await run()\n",
    )

    assert check_architecture.check_file(path) == []
