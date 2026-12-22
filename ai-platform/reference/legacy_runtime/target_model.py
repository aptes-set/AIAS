"""Deterministic TargetModel extraction.

This is intentionally evidence-derived and bounded: no LLM is allowed to
invent tech stack, actors or trust boundaries during P4. Every emitted value
carries provenance in ``sources`` (header | link | form | body | target) so a
reviewer can trace it back to the observation that produced it.

When the page is a JavaScript shell (no parseable links/forms and an explicit
"enable JavaScript" / empty root marker), the extractor refuses to guess and
sets ``needs_browser=true``: browser capture or a human handoff decides.
"""
from __future__ import annotations

import re
from typing import Any, Iterable
from urllib.parse import urlparse

TECH_PATTERNS = {
    "wordpress": ("wp-content", "wp-json", "wordpress"),
    "nginx": ("nginx", "server: nginx"),
    "apache": ("apache", "server: apache"),
    "spring": ("whitelabel error", "jsessionid", "spring"),
    "next.js": ("__next_data__", "_next/static", "next.js"),
    "react": ("react", "data-reactroot"),
    "vue": ("vue", "__vue__"),
    "django": ("csrftoken", "django"),
    "php": ("phpsessid", "x-powered-by: php"),
    "express": ("x-powered-by: express",),
}

ACTOR_PATTERNS = {
    "anonymous": ("login", "signin", "sign-in", "登录", "注册"),
    "authenticated": ("logout", "sign out", "profile", "account", "dashboard"),
    "admin": ("admin", "manage", "后台"),
}

WORKFLOW_PATTERNS = {
    "authentication": ("login", "signin", "sign-in", "oauth", "register", "登录", "注册"),
    "account": ("profile", "account", "user", "dashboard"),
    "checkout": ("checkout", "cart", "order", "pay", "支付", "订单"),
    "upload": ("upload", "file", "attachment", "上传"),
    "admin": ("admin", "manage", "后台"),
}

JS_ONLY_MARKERS = (
    "enable javascript",
    "enable js",
    "javascript is disabled",
    "requires javascript",
    "you need to enable javascript",
)
EMPTY_ROOT_MARKERS = (
    '<div id="root"></div>',
    "<div id='root'></div>",
    '<div id="app"></div>',
    "<div id='app'></div>",
    '<div id="__next"></div>',
    "<div id='__next'></div>",
)

SOURCE_HEADER = "header"
SOURCE_LINK = "link"
SOURCE_FORM = "form"
SOURCE_BODY = "body"
SOURCE_TARGET = "target"
SOURCE_KINDS = (SOURCE_HEADER, SOURCE_LINK, SOURCE_FORM, SOURCE_BODY, SOURCE_TARGET)

MODEL_FIELDS = (
    "tech_stack",
    "actors",
    "objects",
    "workflows",
    "attack_surface",
    "trust_boundaries",
    "evidence_ids",
    "fields",
)


def _sourced(pairs: Iterable[tuple[str, str]]) -> tuple[list[str], list[dict[str, str]]]:
    """Collect (value, source) pairs; first source wins, order preserved."""
    order: list[str] = []
    provenance: dict[str, str] = {}
    for value, source in pairs:
        text = str(value or "").strip()
        if not text:
            continue
        if text not in provenance:
            order.append(text)
            provenance[text] = source
    return order, [{"value": value, "source": provenance[value]} for value in order]


def _path(value: str) -> str:
    if not value:
        return ""
    parsed = urlparse(value)
    path = parsed.path or "/"
    return path if not parsed.query else f"{path}?{parsed.query}"


def _host_of(value: str) -> str:
    if not value:
        return ""
    parsed = urlparse(value)
    return (parsed.hostname or "").lower()


def _same_host(link_host: str, target_host: str) -> bool:
    if not link_host or not target_host:
        return True
    return link_host == target_host or link_host.endswith("." + target_host) or target_host.endswith("." + link_host)


def _links(data: dict[str, Any]) -> list[str]:
    raw = data.get("links") or data.get("urls") or []
    if not isinstance(raw, list):
        return []
    return [str(item) for item in raw if str(item).startswith(("http://", "https://", "/"))][:200]


def _forms(data: dict[str, Any]) -> list[dict[str, Any]]:
    raw = data.get("forms")
    if not isinstance(raw, list):
        return []
    return [item for item in raw if isinstance(item, dict)][:50]


def _needs_browser(body: str, links: list[str], forms: list[dict[str, Any]]) -> bool:
    """JS shell detection: never guess a surface from an unrendered page."""
    if links or forms:
        return False
    text = (body or "").lower()
    if any(marker in text for marker in JS_ONLY_MARKERS):
        return True
    compact = re.sub(r"\s+", "", text)
    return any(marker.replace(" ", "") in compact for marker in EMPTY_ROOT_MARKERS)


def extract_target_model(observation: dict[str, Any], target: str) -> dict[str, Any]:
    data = observation.get("data") if isinstance(observation.get("data"), dict) else {}
    summary = str(observation.get("summary") or "")
    headers = {str(k).lower(): str(v) for k, v in (data.get("headers") or {}).items()}
    body = str(data.get("body_preview") or summary)
    body_blob = body.lower()
    header_blob = " ".join(f"{k}: {v}" for k, v in headers.items()).lower()
    target_blob = str(target or "").lower()

    links = _links(data)
    forms = _forms(data)
    target_host = _host_of(target)
    needs_browser = bool(data.get("needs_browser")) or _needs_browser(body, links, forms)

    # --- attack_surface / objects --------------------------------------------
    surface_pairs: list[tuple[str, str]] = []
    for link in links:
        link_host = _host_of(link)
        if link.startswith(("http://", "https://")) and not _same_host(link_host, target_host):
            continue  # external domain: not our attack surface
        path = _path(link)
        if path:
            surface_pairs.append((path, SOURCE_LINK))
    form_actions: list[str] = []
    form_workflows: list[tuple[str, str]] = []
    field_pairs: list[tuple[str, str]] = []
    fields: list[dict[str, Any]] = []
    auth_form = False
    for form in forms:
        action = str(form.get("action") or "").strip()
        method = str(form.get("method") or "GET").upper()
        if action:
            path = _path(action)
            form_actions.append(path)
            surface_pairs.append((path, SOURCE_FORM))
            form_workflows.append((f"{method} {action}", SOURCE_FORM))
        for item in form.get("inputs") or []:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or "").strip()
            kind = str(item.get("type") or "text").strip().lower()
            label = str(item.get("label") or item.get("placeholder") or "").strip()
            if name:
                field_pairs.append((name, SOURCE_FORM))
                fields.append({
                    "name": name,
                    "type": kind,
                    "label": label,
                    "form_action": action,
                    "source": SOURCE_FORM,
                })
            if kind == "password":
                auth_form = True
    if not surface_pairs:
        surface_pairs.append((_path(target) or "/", SOURCE_TARGET))
    attack_surface, surface_sources = _sourced(surface_pairs)
    objects = list(attack_surface)
    object_sources = list(surface_sources)

    # --- tech_stack ----------------------------------------------------------
    tech_pairs: list[tuple[str, str]] = []
    for name, markers in TECH_PATTERNS.items():
        if any(marker in header_blob for marker in markers):
            tech_pairs.append((name, SOURCE_HEADER))
        elif any(marker in body_blob for marker in markers):
            tech_pairs.append((name, SOURCE_BODY))
        elif any(marker in target_blob for marker in markers):
            tech_pairs.append((name, SOURCE_TARGET))
    for header_key in ("server", "x-powered-by"):
        value = headers.get(header_key, "").strip()
        if value:
            tech_pairs.append((value.split("/")[0].strip(), SOURCE_HEADER))
    tech_stack, tech_sources = _sourced(tech_pairs)

    # --- actors / workflows --------------------------------------------------
    actor_pairs: list[tuple[str, str]] = []
    for name, markers in ACTOR_PATTERNS.items():
        if needs_browser:
            continue  # unrendered shell: no actor inference
        if any(marker in body_blob for marker in markers):
            actor_pairs.append((name, SOURCE_BODY))
        elif any(
            any(marker in path.lower() for marker in markers) for path in attack_surface
        ):
            actor_pairs.append((name, SOURCE_LINK))
    if not actor_pairs:
        actor_pairs.append(("anonymous", SOURCE_TARGET))
    actors, actor_sources = _sourced(actor_pairs)
    if "anonymous" not in actors:
        actors.insert(0, "anonymous")
        actor_sources.insert(0, {"value": "anonymous", "source": SOURCE_TARGET})

    workflow_pairs: list[tuple[str, str]] = []
    if not needs_browser:
        for name, markers in WORKFLOW_PATTERNS.items():
            if any(marker in body_blob for marker in markers):
                workflow_pairs.append((name, SOURCE_BODY))
        for path in attack_surface:
            if any(key in path.lower() for key in (
                "login", "register", "profile", "checkout", "upload", "admin"
            )):
                workflow_pairs.append((path, SOURCE_LINK))
    workflow_pairs.extend(form_workflows)
    if auth_form:
        workflow_pairs.append(("authentication", SOURCE_FORM))
    workflows, workflow_sources = _sourced(workflow_pairs)

    # --- trust boundaries ----------------------------------------------------
    boundary_pairs: list[tuple[str, str]] = [(f"external:{target_host or target}", SOURCE_TARGET)]
    if any(key in headers for key in ("set-cookie", "authorization")):
        boundary_pairs.append(("session-boundary", SOURCE_HEADER))
    if any("admin" in str(item).lower() for item in attack_surface + workflows):
        boundary_pairs.append(("privileged-surface", SOURCE_LINK))
    trust_boundaries, boundary_sources = _sourced(boundary_pairs)

    evidence_ids, evidence_sources = _sourced(
        [(str(item), SOURCE_TARGET) for item in observation.get("evidence_ids") or []]
    )

    return {
        "tech_stack": tech_stack,
        "actors": actors,
        "objects": objects[:80],
        "workflows": workflows[:40],
        "attack_surface": attack_surface[:80],
        "trust_boundaries": trust_boundaries,
        "evidence_ids": evidence_ids,
        "fields": fields[:60],
        "needs_browser": needs_browser,
        "sources": {
            "tech_stack": tech_sources,
            "actors": actor_sources,
            "objects": object_sources[:80],
            "workflows": workflow_sources[:40],
            "attack_surface": surface_sources[:80],
            "trust_boundaries": boundary_sources,
            "evidence_ids": evidence_sources,
            "fields": [{"value": item["name"], "source": SOURCE_FORM} for item in fields[:60]],
        },
    }


def validate_target_model(model: dict[str, Any]) -> list[str]:
    """Cheap contract check used by tests and the runtime self-check (P4-10)."""
    errors: list[str] = []
    for field in MODEL_FIELDS:
        if field not in model:
            errors.append(f"{field}: missing")
        elif not isinstance(model[field], list):
            errors.append(f"{field}: expected list")
    sources = model.get("sources")
    if not isinstance(sources, dict):
        errors.append("sources: missing")
        return errors
    for field in MODEL_FIELDS:
        values = model.get(field) or []
        entries = sources.get(field) or []
        traced = {str(entry.get("value")) for entry in entries if isinstance(entry, dict)}
        for value in values:
            token = str(value.get("name")) if isinstance(value, dict) else str(value)
            if token not in traced:
                errors.append(f"sources.{field}: no provenance for {token!r}")
        for entry in entries:
            if not isinstance(entry, dict):
                errors.append(f"sources.{field}: entry is not an object")
                continue
            if str(entry.get("source")) not in SOURCE_KINDS:
                errors.append(
                    f"sources.{field}: bad source {entry.get('source')!r} for {entry.get('value')!r}"
                )
    return errors
