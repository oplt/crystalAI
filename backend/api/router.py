from fastapi import APIRouter

from backend.api.dev_services import router as dev_services_router
from backend.api.observability import router as observability_router
from backend.core.observability.metrics import register_metrics_collector
from backend.modules.admin.router import router as admin_router
from backend.modules.admin.settings.router import router as settings_router
from backend.modules.crystal.operational_metrics import collect_outbox_metrics_from_session
from backend.modules.crystal.router import router as crystal_router
from backend.modules.identity.auth_routes import router as auth_router
from backend.modules.identity.organizations.router import router as organizations_router
from backend.modules.identity.router import profile_router, users_router
from backend.modules.integrations.router import router as integrations_router
from backend.modules.mcp.router import router as mcp_router


def build_api_router() -> APIRouter:
    register_metrics_collector(collect_outbox_metrics_from_session)
    router = APIRouter(prefix="/api/v1")
    router.include_router(auth_router, prefix="/auth", tags=["auth"])
    router.include_router(users_router, prefix="/users", tags=["users"])
    router.include_router(profile_router, prefix="/profile", tags=["profile"])
    for module_router, prefix, tag in (
        (dev_services_router, "/dev", "dev"),
        (mcp_router, "/mcp", "mcp"),
        (crystal_router, "/crystal", "crystal"),
        (organizations_router, "/organizations", "organizations"),
        (observability_router, "/observability", "observability"),
        (settings_router, "/settings", "settings"),
        (admin_router, "/admin", "admin"),
        (integrations_router, "/integrations", "integrations"),
    ):
        router.include_router(module_router, prefix=prefix, tags=[tag])
    return router


api_router = build_api_router()
