"""Artifact access for LLM-Core browser captures (task-scoped, path-safe)."""
from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import FileResponse, JSONResponse

router = APIRouter()
ARTIFACT_ROOT = Path("/app/data/artifacts")


@router.get("/api/v1/agent/users/{user_id}/tasks/{task_id}/artifact")
async def get_artifact(user_id: int, task_id: str, path: str = Query(default="")):
    try:
        from app.agent.task_registry import get_registry

        task = get_registry().get(task_id)
        if task is not None and task.user_id != user_id:
            raise HTTPException(status_code=403, detail="artifact belongs to another user")
    except HTTPException:
        raise
    except Exception:  # noqa: BLE001
        pass
    root = (ARTIFACT_ROOT / task_id).resolve()
    target = (root / path).resolve()
    try:
        target.relative_to(root)
    except ValueError:
        raise HTTPException(status_code=403, detail="artifact path escaped task root")
    if not target.exists():
        raise HTTPException(status_code=404, detail="artifact not found")
    if target.is_dir():
        files = []
        for p in sorted(target.rglob("*")):
            if p.is_file():
                files.append({
                    "name": str(p.relative_to(root)),
                    "size": p.stat().st_size,
                    "suffix": p.suffix,
                })
        return {"task_id": task_id, "path": str(target.relative_to(root)),
                "files": files[:500]}
    return FileResponse(target, filename=target.name)
