"""P3-03 real-provider probe: 8 fixed capabilities against a real LLMClient.

For each capability one single ``LLMClient.chat_json`` request is sent with the
same whitelisted reasoning payload the runtime uses (P3-09). The returned object
must parse into a legal ``DecisionFrame`` whose ``required_capability`` matches
the probe. Latency, model and whether the deterministic fallback would have been
used are recorded verbatim.

Honesty rules: a missing key, an unreachable endpoint or an invalid frame is
written to the report as a failure reason. Nothing is fabricated, and no probe
result is retried silently.

Usage::

    python scripts/probe_capabilities.py            # 写 docs/archive/2026-12/P3-03-REAL-PROBES.md
    python scripts/probe_capabilities.py --dry-run   # print the plan, no network
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

PLATFORM_ROOT = Path(__file__).resolve().parents[1]
if str(PLATFORM_ROOT) not in sys.path:
    sys.path.insert(0, str(PLATFORM_ROOT))

from pydantic import ValidationError  # noqa: E402

from app.runtime.models import DecisionFrame, TaskContext  # noqa: E402
from app.runtime.reasoner import (  # noqa: E402
    SYSTEM_PROMPT,
    build_prompt_payload,
    payload_bytes,
    strip_reasoning_fields,
)

REPO_ROOT = PLATFORM_ROOT.parent
REPORT_PATH = REPO_ROOT / "docs" / "archive" / "2026-12" / "P3-03-REAL-PROBES.md"
DEFAULT_ENV_FILE = Path("D:/projects/AIAS-docker/.env")


@dataclass
class Probe:
    capability: str
    user_intent: str
    target: str = "https://probe.example"
    extra: dict[str, Any] = field(default_factory=dict)


PROBES: list[Probe] = [
    Probe("recon.http", "先采集目标首页的响应头、路由和 JS 端点"),
    Probe("recon.browser", "页面疑似 JS 渲染，需要浏览器抓取 DOM 和 HAR"),
    Probe("auth.login", "验证登录响应的会话边界与 Cookie 属性"),
    Probe("auth.jwt", "检查 JWT 的算法与签名校验是否可绕过"),
    Probe("authz.idor", "用两个身份访问同一对象，确认是否存在越权"),
    Probe("authz.bfla", "普通用户尝试调用管理员功能接口"),
    Probe("web.sqli", "在查询参数上做布尔与报错基线对照"),
    Probe("web.xss", "在反射参数注入无害标记并观察输出上下文"),
]


def load_api_key(env_file: str | Path | None = None) -> str:
    """Environment first, then the local compose env file. Never logs the key."""
    key = (os.getenv("DEEPSEEK_API_KEY") or "").strip()
    if key:
        return key
    candidate = Path(env_file) if env_file else Path(
        os.getenv("AIAS_ENV_FILE") or DEFAULT_ENV_FILE
    )
    if not candidate.is_file():
        return ""
    try:
        for line in candidate.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            name, _, value = line.partition("=")
            if name.strip() == "DEEPSEEK_API_KEY":
                return value.strip().strip("'\"")
    except OSError:
        return ""
    return ""


def build_context(probe: Probe) -> TaskContext:
    return TaskContext(
        task_id=f"probe-{probe.capability}",
        target=probe.target,
        user_intent=probe.user_intent,
        scope={"read_only": True, "allowed_capabilities": [probe.capability],
               "denied_domains": [], "max_risk": "medium"},
        allowed_capabilities=[probe.capability],
        read_only=True,
        max_risk="medium",
        frontier=[{
            "id": "H1", "dimension": probe.capability.split(".")[-1],
            "claim": f"{probe.target} 的 {probe.capability} 面存在可验证问题",
            "status": "open", "confidence": 0.5, "impact": 0.7, "cost": 0.3,
        }],
        evidence_digest=[],
        recent_decisions=[],
        tree_digest={"total": 1, "open": 1, "verifying": 0, "verified": 0,
                     "dead": 0, "candidate": 0, "attempts": 0, "duplicates": 0},
        target_model={"tech_stack": ["nginx"], "actors": ["anonymous"],
                      "attack_surface": ["/"], "needs_browser": probe.capability == "recon.browser"},
    )


def probe_system_prompt(capability: str) -> str:
    return (
        SYSTEM_PROMPT
        + f"\nThe task scope only allows the capability {capability}: "
        + f"required_capability MUST be exactly {capability}."
    )


def validate_frame(expected_capability: str, data: Any) -> str:
    """Return an error message, or "" when the frame is legal and on-capability."""
    if not isinstance(data, dict):
        return f"frame is not an object: {type(data).__name__}"
    clean, _stripped = strip_reasoning_fields(data)
    clean.setdefault("task_id", f"probe-{expected_capability}")
    try:
        frame = DecisionFrame.model_validate(clean)
    except ValidationError as exc:
        first = exc.errors()[0] if exc.errors() else {}
        location = ".".join(str(part) for part in first.get("loc", ())) or "frame"
        return f"invalid DecisionFrame: {location}: {first.get('msg', 'invalid')}"
    if frame.required_capability != expected_capability:
        return (
            "required_capability mismatch: "
            f"expected {expected_capability}, got {frame.required_capability}"
        )
    return ""


def _now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


async def run_probe(llm: Any, probe: Probe) -> dict[str, Any]:
    context = build_context(probe)
    payload = build_prompt_payload(context)
    result: dict[str, Any] = {
        "capability": probe.capability,
        "user_intent": probe.user_intent,
        "payload_bytes": payload_bytes(payload),
        "ok": False,
        "fallback": False,
        "error": "",
        "latency_ms": None,
        "model": getattr(llm, "last_model", None) or getattr(llm, "model", ""),
        "frame": None,
        "stripped": [],
    }
    started = time.perf_counter()
    try:
        raw = await llm.chat_json(probe_system_prompt(probe.capability), payload)
    except Exception as exc:  # provider failure is recorded, not hidden
        result["latency_ms"] = round((time.perf_counter() - started) * 1000, 2)
        result["fallback"] = True
        result["error"] = f"provider failed: {type(exc).__name__}: {exc}"
        return result

    result["latency_ms"] = round((time.perf_counter() - started) * 1000, 2)
    result["model"] = getattr(llm, "last_model", None) or result["model"]
    clean, stripped = strip_reasoning_fields(raw)
    result["stripped"] = stripped
    error = validate_frame(probe.capability, clean)
    if error:
        result["fallback"] = True
        result["error"] = error
        return result
    clean.setdefault("task_id", context.task_id)
    frame = DecisionFrame.model_validate(clean)
    result["ok"] = True
    result["frame"] = frame.model_dump(mode="json")
    return result


def render_report(results: list[dict[str, Any]], *, meta: dict[str, Any]) -> str:
    passed = sum(1 for item in results if item["ok"])
    lines = [
        "# P3-03 real DeepSeek probes",
        "",
        f"生成时间：{meta.get('generated_at', _now())}",
        "",
        f"结果：**{passed}/{len(results)} 通过**",
        "",
        f"- provider：{meta.get('provider', 'deepseek')}",
        f"- model：{meta.get('model', '')}",
        f"- base_url：{meta.get('base_url', '')}",
        f"- api_key：{meta.get('api_key_state', '')}",
        "",
        "| # | capability | ok | latency_ms | model | fallback | error |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for index, item in enumerate(results, start=1):
        error = (item.get("error") or "").replace("|", "\\|")[:200]
        lines.append(
            f"| {index} | {item['capability']} | {'PASS' if item['ok'] else 'FAIL'} | "
            f"{item.get('latency_ms')} | {item.get('model') or ''} | "
            f"{'yes' if item.get('fallback') else 'no'} | {error} |"
        )
    latencies = [item["latency_ms"] for item in results if item.get("latency_ms") is not None]
    if latencies:
        lines += [
            "",
            f"latency：min={min(latencies):.2f}ms max={max(latencies):.2f}ms "
            f"avg={sum(latencies) / len(latencies):.2f}ms",
        ]
    lines += [
        "",
        "## 每条的能力一致性",
        "",
    ]
    for item in results:
        frame = item.get("frame") or {}
        capability = frame.get("required_capability") or "(no frame)"
        next_action = (frame.get("next_action") or "")[:120]
        lines.append(
            f"- {item['capability']}: required_capability={capability}; next_action={next_action}"
        )
    stripped = [item for item in results if item.get("stripped")]
    lines += [
        "",
        "## 说明",
        "",
        "- 每个能力只发 1 次 `LLMClient.chat_json`，payload 与运行时一致（P3-09 白名单，"
        f"最大 {max((item.get('payload_bytes') or 0) for item in results)} bytes）。",
        "- `fallback=yes` 表示该次调用失败，生产会走确定性 fallback frame（事件里记录 warn）；"
        "这里如实标注，不重试、不伪造。",
        f"- 被剥离的非契约字段（chain-of-thought 等）：{len(stripped)} 条记录。",
        "",
        "复现：`python scripts/probe_capabilities.py`（需要 DEEPSEEK_API_KEY 或 "
        "D:/projects/AIAS-docker/.env）。",
        "",
    ]
    return "\n".join(lines)


def write_report(results: list[dict[str, Any]], meta: dict[str, Any],
                 path: Path | None = None) -> Path:
    target = Path(path) if path else REPORT_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(render_report(results, meta=meta), encoding="utf-8")
    return target


async def run_all(llm: Any) -> list[dict[str, Any]]:
    results = []
    for probe in PROBES:
        results.append(await run_probe(llm, probe))
    return results


def _meta(llm: Any, key_state: str) -> dict[str, Any]:
    return {
        "generated_at": _now(),
        "provider": "deepseek" if str(getattr(llm, "base_url", "")).find("deepseek") >= 0 else "openai-compatible",
        "model": getattr(llm, "model", ""),
        "base_url": getattr(llm, "base_url", ""),
        "api_key_state": key_state,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="P3-03 real LLM capability probes")
    parser.add_argument("--env-file", default=None, help="path to a .env holding DEEPSEEK_API_KEY")
    parser.add_argument("--dry-run", action="store_true", help="print the plan, no network")
    parser.add_argument("--no-write", action="store_true", help="do not rewrite the md report")
    args = parser.parse_args(argv)

    key = load_api_key(args.env_file)
    key_state = "present" if key else "missing"
    if args.dry_run:
        for probe in PROBES:
            payload = build_prompt_payload(build_context(probe))
            print(f"{probe.capability:16s} payload_bytes={payload_bytes(payload):5d} "
                  f"intent={probe.user_intent}")
        print(f"api_key: {key_state}")
        return 0

    if not key:
        results = [{
            "capability": probe.capability, "user_intent": probe.user_intent,
            "payload_bytes": 0, "ok": False, "fallback": True, "latency_ms": None,
            "model": "", "frame": None, "stripped": [],
            "error": "DEEPSEEK_API_KEY missing (env or AIAS_ENV_FILE/.env)",
        } for probe in PROBES]
        written = None if args.no_write else write_report(results, {
            "generated_at": _now(), "provider": "n/a", "model": "", "base_url": "",
            "api_key_state": "missing",
        })
        print("0/8 - API key missing; report states the failure reason verbatim")
        if written:
            print(f"wrote {written}")
        return 1

    os.environ["DEEPSEEK_API_KEY"] = key
    from app.llm import LLMClient

    llm = LLMClient()
    if not llm.available:
        print(f"LLMClient.available=false (model={llm.model}, base_url={llm.base_url})")
        return 1

    results = asyncio.run(run_all(llm))
    passed = sum(1 for item in results if item["ok"])
    if not args.no_write:
        path = write_report(results, _meta(llm, key_state))
        print(f"wrote {path}")
    print(f"{passed}/{len(results)} probes passed")
    for item in results:
        print(f"  {item['capability']:16s} ok={item['ok']} "
              f"latency={item.get('latency_ms')}ms fallback={item.get('fallback')} "
              f"{item.get('error') or ''}")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
