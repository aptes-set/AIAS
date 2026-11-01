"""ToolManifest: one typed contract for every tool.

The LLM should choose tools by capability/preconditions/evidence, not by name.
"""
from __future__ import annotations

from typing import Any


def manifest_for(name: str) -> dict[str, Any]:
    from app.kernel.registry import get_spec

    spec = get_spec(name)
    if spec is None:
        return {}
    return {
        "name": spec.name,
        "description": spec.description,
        "risk": spec.risk,
        "side_effects": spec.side_effects,
        "requires_approval": bool(spec.requires_approval),
        "domains": list(spec.domains),
        "primitives": list(spec.primitives),
        "input_schema": {},
        "evidence_types": _evidence_types(spec.domains, spec.name),
        "failure_modes": ["timeout", "blocked", "invalid_args", "target_error"],
    }


def all_manifests() -> list[dict[str, Any]]:
    from app.kernel.registry import registered_names

    return [m for m in (manifest_for(n) for n in registered_names()) if m]


def search_manifests(query: str, limit: int = 40) -> list[dict[str, Any]]:
    q = (query or "").lower().strip()
    hits = []
    for m in all_manifests():
        blob = f"{m['name']} {m['description']} {' '.join(m['domains'])}".lower()
        if not q or q in blob:
            hits.append(m)
    return hits[:limit]


def _evidence_types(domains: tuple[str, ...], name: str) -> list[str]:
    if name.startswith("browser") or "browser" in name:
        return ["har", "js", "console", "screenshot", "dom"]
    if "http" in name or "web" in domains:
        return ["http_exchange"]
    if "ctf" in domains:
        return ["ctf_attachment", "ctf_submit"]
    if "binary" in domains or "forensics" in domains:
        return ["file", "hash", "timeline"]
    if "crypto" in domains:
        return ["computation"]
    return ["tool_result"]
