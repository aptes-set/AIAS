"""Mission Control: turn 6.0 capabilities into one target-aware plan.

This is the missing orchestration layer: intent/CTF, strategy families,
mechanism library, surface inventory, CVE fingerprints, research/verification/
reflection routing, budgets and tool permissions.  It is deterministic; the LLM
still decides individual tool calls, but it can no longer ignore a capability
just because the prompt did not mention it.
"""
from __future__ import annotations

import json
import re
from typing import Any
from urllib.parse import urlparse

from app.agents.mechanism_library import match as match_mechanisms
from app.agents.strategy import build_strategy
from app.config import settings
from app.intent.ctf import playbook as ctf_playbook
from app.intent.planner import analyze_intent
from app.research.surface import build_surface

SOURCE_HINTS = ("源码", "审计", "0day", "0-day", "补丁", "patch", "diff", "反序列化",
                "phar", "代码", "audit", "source")
ENGINE_HINTS = ("nuclei", "sqlmap", "nikto", "引擎", "poc", "cve")


def _headers_text(baseline: dict) -> str:
    headers = baseline.get("headers") or {}
    try:
        return json.dumps(headers, ensure_ascii=False)
    except Exception:  # noqa: BLE001
        return str(headers)


def _pick_families(signal: str, top_k: int = 3) -> list[dict]:
    strategy = build_strategy()
    low = signal.lower()
    scored = []
    for fam in strategy["families"]:
        hits = [k for k in fam.get("keywords") or [] if k.lower() in low]
        if hits:
            scored.append((len(hits) + fam.get("weight", 0), fam, hits))
    scored.sort(key=lambda x: -x[0])
    if scored:
        return [{**f, "matched_keywords": hits} for _, f, hits in scored[:top_k]]
    return strategy["families"][:top_k]


def _fingerprints(headers: dict, body: str) -> list[dict]:
    """Small deterministic fingerprint set accepted by cve_enrich."""
    headers = {str(k).lower(): v for k, v in (headers or {}).items()}
    out: list[dict] = []
    server = str((headers or {}).get("server") or "")
    powered = str((headers or {}).get("x-powered-by") or "")
    pairs = [("nginx", server), ("apache", server), ("iis", server),
             ("php", powered), ("asp.net", powered)]
    for product, raw in pairs:
        if product in raw.lower():
            m = re.search(r"(\d+\.\d+(?:\.\d+)?)", raw)
            out.append({"vendor": product.split(".")[0], "product": product,
                        "version": m.group(1) if m else "", "source": "header"})
    for name in ("wordpress", "thinkphp", "spring", "struts", "laravel"):
        if name in (body or "").lower()[:20000]:
            out.append({"vendor": name, "product": name, "version": "",
                        "source": "body"})
    # dedupe
    seen = set()
    return [f for f in out if not (f["product"] in seen or seen.add(f["product"]))]


def build_mission(hint: str, url: str, baseline: dict | None = None,
                  intent_profile: dict | None = None) -> dict:
    baseline = baseline or {}
    body = str(baseline.get("body") or "")
    headers = baseline.get("headers") or {}
    signal = "\n".join([hint or "", url, _headers_text(baseline), body[:6000]])
    # The orchestrator passes the LLM-first profile; direct callers/tests keep
    # the deterministic fallback.
    profile = intent_profile or analyze_intent(hint or "授权渗透测试", target=url, mode="auto")
    task_type = profile.get("task_type") or "pentest"
    low = signal.lower()
    is_flag = task_type == "ctf"
    is_source = task_type in ("research", "audit") or any(k in low for k in SOURCE_HINTS)
    mode = "ctf" if is_flag else ("research" if is_source else "pentest")

    surface = {}
    try:
        surface = build_surface(seed_url=url, html=body[:200000],
                                max_endpoints=120)
    except Exception:  # noqa: BLE001
        surface = {"endpoints": [], "stats": {}, "notes": ["surface-failed"]}

    families = _pick_families(signal)
    mechanisms = match_mechanisms(signal, top_k=4)
    ctf_category = (profile.get("ctf") or {}).get("category") if is_flag else ""
    pb = ctf_playbook(ctf_category) if ctf_category else {}
    fps = _fingerprints(headers, body)

    max_exploits = (
        settings.ai_max_exploits_ctf if mode == "ctf"
        else settings.ai_max_exploits_research if mode == "research"
        else settings.ai_max_exploits_pentest
    )
    max_branches = (
        settings.ai_max_branches_ctf if mode in ("ctf", "research")
        else settings.ai_max_branches_default
    )
    capabilities = {
        "baseline": True,
        "recon": True,
        "intent": True,
        "strategy": True,
        "mechanism": True,
        "surface": bool(surface.get("endpoints")),
        "code_audit": bool(body),
        "ctf_playbooks": mode == "ctf",
        "flag_hunter": mode == "ctf",
        "phar_playbook": mode == "ctf",
        "command_playbook": mode == "ctf",
        "engine": mode != "ctf" or any(k in (hint or "").lower() for k in ENGINE_HINTS),
        "verification": True,
        "reflection": mode in ("ctf", "research") or "绕过" in (hint or ""),
        "attack_tree": True,
        "attack_chain": True,
        "cve_enrich": bool(fps),
        "research": mode == "research",
        "browser": bool(re.search(r"<script|fetch\(|axios", body, re.I)),
        "js_analysis": bool(re.search(r"<script|\.js", body, re.I)),
        "evidence": True,
        "five_lenses": True,
    }
    endpoints = surface.get("endpoints") or []
    paths = [str(e.get("path") or "") for e in endpoints]
    has_auth = any("/register" in p or "/login" in p for p in paths)
    capabilities["auth"] = has_auth
    intents_text = ""
    plan = profile.get("plan") or {}
    if isinstance(plan, dict):
        phases = plan.get("phases") or []
        if phases:
            intents_text = "；".join(
                f"{p.get('name')}: " + "、".join(
                    str(s.get('action'))[:80] for s in (p.get('steps') or [])[:3])
                for p in phases[:4])

    prompt_lines = [
        f"任务模式：{mode}（{task_type}/{profile.get('target_type')}）",
        f"用户目标：{'、'.join(profile.get('goals') or []) or hint or '授权测试'}",
        f"重点：{'、'.join(profile.get('focus') or [])[:500]}",
    ]
    if pb:
        prompt_lines += [
            f"CTF 类别：{ctf_category}；{pb.get('summary', '')}",
            "CTF 先做：" + "；".join(pb.get("first_steps") or [])[:800],
            "CTF 技巧：" + "；".join(
                f"{t.get('name')}({t.get('when')})" for t in (pb.get("techniques") or [])[:6]),
        ]
    if intents_text:
        prompt_lines.append(f"意图计划：{intents_text}")
    if families:
        prompt_lines.append("策略 family：" + "、".join(
            f"{f.get('name')}({f.get('weight')})" for f in families))
    if mechanisms:
        prompt_lines.append("机制命中：" + "、".join(
            f"{m.get('name')}->{m.get('tactic')}" for m in mechanisms))
    if endpoints:
        prompt_lines.append("攻击面 Top：" + "、".join(
            f"{e.get('method')} {e.get('path')}" for e in endpoints[:8]))
    constraints = profile.get("constraints") or {}
    hard = [k for k in ("read_only", "no_bruteforce", "no_third_party") if constraints.get(k)]
    if hard:
        prompt_lines.append("硬约束：" + "、".join(hard))

    mission = {
        "mode": mode,
        "plan_hash": (profile.get("plan") or {}).get("plan_hash", ""),
        "plan_version": (profile.get("plan") or {}).get("plan_version", "1.0"),
        "task_type": task_type,
        "target_type": profile.get("target_type"),
        "goals": profile.get("goals") or [],
        "focus": profile.get("focus") or [],
        "ctf_category": ctf_category,
        "ctf_playbook": {"summary": pb.get("summary"), "first_steps": pb.get("first_steps"),
                         "techniques": [t.get("name") for t in (pb.get("techniques") or [])]},
        "families": [{"name": f["name"], "label": f.get("label"), "weight": f.get("weight"),
                      "matched_keywords": f.get("matched_keywords")} for f in families],
        "mechanisms": [{"name": m.get("name"), "tactic": m.get("tactic"),
                        "branch_type": m.get("branch_type"),
                        "confidence": m.get("rule_confidence")} for m in mechanisms],
        "surface": {
            "endpoints": len(endpoints),
            "forms": surface.get("stats", {}).get("forms"),
            "params": surface.get("stats", {}).get("params"),
            "top": [{"method": e.get("method"), "path": e.get("path"),
                     "score": e.get("score")} for e in endpoints[:10]],
        },
        "fingerprints": fps,
        "budget": {
            "max_exploits": max_exploits,
            "max_branches": max_branches,
            "engine_timeout": settings.ai_engine_timeout,
            "flag_probes": settings.ai_flag_max_probes,
        },
        "capabilities": capabilities,
        "constraints": constraints,
        "prompt": "\n".join(prompt_lines),
    }
    return mission


def mission_event(mission: dict) -> dict:
    caps = [k for k, v in (mission.get("capabilities") or {}).items() if v]
    return {
        "type": "mission",
        "mode": mission.get("mode"),
        "ctf_category": mission.get("ctf_category"),
        "families": [f.get("name") for f in mission.get("families") or []],
        "mechanisms": [m.get("name") for m in mission.get("mechanisms") or []],
        "endpoints": (mission.get("surface") or {}).get("endpoints"),
        "capabilities": caps,
        "budget": mission.get("budget"),
    }
