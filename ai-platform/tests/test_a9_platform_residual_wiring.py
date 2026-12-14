"""A9-06 regression suite: residual platform modules/routes wiring."""
from __future__ import annotations

from app.routers import (
    scopesentry_api,
    skillpkg_api,
    trigger_api,
    update_api,
    workspace_api,
)
from app.selfupdate.selfupdate_service import SelfUpdateService
from app.skillpkg import skill_usage, skill_zip
from app.triggers.trigger_service import TriggerService
from app.workspace.workspace_store import WorkspaceStore


def _paths(module):
    return {getattr(route, "path", "") for route in module.router.routes}


def test_residual_platform_routes_are_present():
    workspace = _paths(workspace_api)
    assert "/workspace/{task_id}/files" in workspace
    assert "/workspace/{task_id}/files/{path:path}" in workspace
    triggers = _paths(trigger_api)
    assert "/triggers" in triggers and "/triggers/{trigger_id}/fire" in triggers
    skills = _paths(skillpkg_api)
    assert "/skills" in skills and "/skills/install" in skills and "/skills/usage" in skills
    sync = _paths(scopesentry_api)
    assert "/api/v1/sync/scopesentry/sync" in sync
    update = _paths(update_api)
    assert "/update/check" in update and "/update/rollback" in update


def test_residual_platform_services_importable():
    assert WorkspaceStore is not None
    assert TriggerService is not None
    assert SelfUpdateService is not None
    assert callable(skill_zip.build_skill_zip)
    assert hasattr(skill_usage, "__file__")
