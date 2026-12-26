"""Real membership, HTTP, SQL scope and evidence authorization regressions."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from backend.core.db.base import Base
from backend.core.db.dependencies import get_db
from backend.modules.crystal.cameras.models import CrystalCamera
from backend.modules.crystal.cameras.service import CameraService, hash_runtime_token
from backend.modules.crystal.inspections.models import CrystalInspection
from backend.modules.crystal.inspections.service import InspectionService
from backend.modules.crystal.models import CrystalWorkspaceMember
from backend.modules.crystal.permissions import authorize_crystal_operator
from backend.modules.crystal.recipes import service as recipes
from backend.modules.crystal.repository import workspace_get
from backend.modules.crystal.router import router
from backend.modules.crystal.stations.models import CrystalStation
from backend.modules.identity.dependencies import get_current_principal
from backend.modules.identity.models import User
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import MetaData, create_engine, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session


class AsyncDb:
    def __init__(self, session):
        self.session = session

    async def scalar(self, statement):
        return self.session.scalar(statement)

    async def execute(self, statement):
        return self.session.execute(statement)


@pytest.fixture
def database(tmp_path):
    engine = create_engine(
        f"sqlite:///{tmp_path / 'authorization.db'}", connect_args={"check_same_thread": False}
    )
    metadata = MetaData()
    User.__table__.to_metadata(metadata)
    for name, table in Base.metadata.tables.items():
        if name.startswith("crystal_"):
            table.to_metadata(metadata)
    metadata.create_all(engine)
    with Session(engine, expire_on_commit=False) as session:
        for user in ("owner", "editor", "viewer", "outsider"):
            session.add(User(id=user, email=f"{user}@example.test", password_hash=user))
        session.flush()
        for role in ("owner", "editor", "viewer"):
            session.add(CrystalWorkspaceMember(user_id=role, role=role))
        session.add(CrystalStation(id="station", name="Shared", created_by_id="owner"))
        session.commit()
        yield AsyncDb(session)
    engine.dispose()


@pytest.mark.asyncio
@pytest.mark.parametrize("role", ["owner", "editor", "viewer", "outsider"])
@pytest.mark.parametrize("editor", [False, True])
async def test_explicit_role_required(database, role, editor):
    if role == "outsider" or (role == "viewer" and editor):
        with pytest.raises(HTTPException) as error:
            await authorize_crystal_operator(database, role, editor=editor)
        assert error.value.status_code == 403
    else:
        member = await authorize_crystal_operator(database, role, editor=editor)
        assert member.role == role


def client_for(database, user):
    app = FastAPI()
    app.include_router(router, prefix="/crystal")
    app.dependency_overrides[get_db] = lambda: database
    app.dependency_overrides[get_current_principal] = lambda: SimpleNamespace(id=user)
    return TestClient(app)


@pytest.mark.parametrize(
    "path",
    [
        "/status",
        "/overview",
        "/production-readiness",
        "/stations",
        "/stations/station",
        "/cameras",
        "/recipes",
        "/deployments",
        "/models",
        "/datasets",
        "/training/jobs",
        "/inspections",
        "/inspections/history",
        "/inspections/foreign/evidence",
        "/inspections/foreign/result",
    ],
)
def test_authenticated_nonmember_cannot_read_any_resource(database, path):
    with client_for(database, "outsider") as client:
        response = client.get(f"/crystal{path}", headers={"X-Workspace-Id": "crystal"})
    assert response.status_code == 403


@pytest.mark.parametrize(
    "path",
    [
        "/stations",
        "/models",
        "/recipes",
        "/datasets",
        "/deployments",
        "/training/jobs",
        "/inspections",
    ],
)
def test_viewer_cannot_submit_writes(database, path):
    with client_for(database, "viewer") as client:
        response = client.post(f"/crystal{path}", json={})
    assert response.status_code == 403


@pytest.mark.asyncio
async def test_revocation_is_immediate(database):
    member = database.session.get(CrystalWorkspaceMember, "editor")
    member.active = False
    database.session.commit()
    with pytest.raises(HTTPException):
        await authorize_crystal_operator(database, "editor", editor=True)


@pytest.mark.asyncio
async def test_nonmember_cannot_get_evidence_or_mint_storage_url(database):
    storage = AsyncMock()
    inspection = CrystalInspection(
        id="evidence",
        model_version_id="model",
        image_storage_key="private/evidence.png",
        image_checksum="checksum",
        created_by_id="owner",
    )
    database.session.add(inspection)
    database.session.commit()
    with pytest.raises(HTTPException) as error:
        await InspectionService(database, storage=storage).get_evidence(
            user_id="outsider", inspection_id=inspection.id
        )
    assert error.value.status_code == 403
    assert storage.method_calls == []


@pytest.mark.asyncio
async def test_nonmember_cannot_attach_a_model_to_recipe(database):
    with pytest.raises(HTTPException) as error:
        await recipes.create_version(
            database,
            user_id="outsider",
            recipe_id="recipe",
            version="1",
            model_version_id="model",
            preprocessing={},
            regions=[],
            rules=[],
            timeout_settings={},
            evidence_retention={},
        )
    assert error.value.status_code == 403


@pytest.mark.asyncio
async def test_runtime_token_requires_active_editor_membership(database):
    camera = CrystalCamera(
        id="camera",
        station_id="station",
        name="Camera",
        source_type="mock",
        created_by_id="editor",
        status="active",
        token_hash=hash_runtime_token("runtime-token"),
    )
    database.session.add(camera)
    database.session.commit()
    service = CameraService(database)
    assert (await service.authenticate_runtime("runtime-token")).id == camera.id
    database.session.get(CrystalWorkspaceMember, "editor").role = "viewer"
    database.session.commit()
    with pytest.raises(HTTPException) as error:
        await service.authenticate_runtime("runtime-token")
    assert error.value.status_code == 403


@pytest.mark.asyncio
async def test_single_workspace_cannot_be_overridden_and_queries_filter_corrupt_rows(database):
    # The database rejects a second tenant in this deliberately single-workspace policy.
    database.session.add(
        CrystalStation(id="foreign", name="Foreign", created_by_id="outsider", workspace_id="other")
    )
    with pytest.raises(IntegrityError):
        database.session.flush()
    database.session.rollback()
    # Simulate a corrupt legacy row to independently verify the SQL predicate.
    database.session.execute(text("PRAGMA ignore_check_constraints = ON"))
    database.session.add(
        CrystalStation(id="foreign", name="Foreign", created_by_id="outsider", workspace_id="other")
    )
    database.session.commit()
    assert await workspace_get(database, CrystalStation, "foreign") is None
    with client_for(database, "viewer") as client:
        assert [row["id"] for row in client.get("/crystal/stations").json()] == ["station"]
        assert client.get("/crystal/stations/foreign").status_code == 404
