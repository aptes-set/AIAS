"""Budgeted, allowlisted live research campaign.

Pipeline
--------
1. baseline each (endpoint, parameter) with a benign value;
2. send planned mutations, compare with the differential oracle;
3. for every anomaly, re-run (reproducibility) and run a benign control;
4. only anomalies that survive confirmation become findings;
5. confirmed findings are optionally chained by ``chain.py``.

Safety invariants (enforced in code, not docs)
---------------------------------------------
* explicit allowlist + ``authorization_confirmed=True`` required;
* http/https only, no cross-host redirects;
* private/loopback targets only with ``allow_private=True``;
* cloud metadata address always blocked;
* request budget and rate limit;
* destructive methods (DELETE) excluded by default.
"""
from __future__ import annotations

import asyncio
import ipaddress
import socket
import time
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable
from urllib.parse import quote, urlparse

import httpx

from .fuzz import plan_probes
from .oracle import classify_anomaly, compare_responses
from .surface import build_surface

METADATA_HOSTS = {"169.254.169.254", "metadata.google.internal", "100.100.100.200"}
SEVERITY_BY_CWE = {
    "CWE-89": "critical", "CWE-78": "critical", "CWE-22": "critical",
    "CWE-502": "critical", "CWE-1336": "critical", "CWE-95": "critical",
    "CWE-918": "high", "CWE-639": "high", "CWE-79": "high", "CWE-943": "high",
    "CWE-90": "high", "CWE-434": "high", "CWE-601": "medium",
    "CWE-209": "low", "CWE-20": "medium", "CWE-113": "medium",
}
REMEDIATION = {
    "CWE-89": "使用参数化查询/预编译语句，禁止拼接 SQL；对排序字段做白名单映射。",
    "CWE-78": "避免 shell=True；使用参数数组；对输入做严格白名单；降低进程权限。",
    "CWE-22": "规范化路径并校验前缀；使用 basename/白名单；禁止用户控制绝对路径。",
    "CWE-502": "禁止反序列化不可信数据；使用 JSON/签名校验；启用类型白名单。",
    "CWE-1336": "不要动态拼接模板；使用沙箱与白名单变量；对输出做上下文编码。",
    "CWE-79": "按上下文输出编码；启用 CSP；对富文本使用白名单净化。",
    "CWE-918": "出站 URL 使用协议+主机白名单；禁止跟随重定向；阻断内网/元数据地址。",
    "CWE-639": "每次访问都校验资源归属；使用不可枚举 ID；服务端强制租户隔离。",
    "CWE-601": "跳转目标使用白名单或相对路径；禁止直接使用用户输入。",
    "CWE-209": "生产环境关闭堆栈；统一错误页；日志保留服务端。",
    "CWE-20": "对类型/长度/范围做服务端校验；拒绝未知字段。",
}


@dataclass
class SafetyPolicy:
    allowlist: list[str]
    authorization_confirmed: bool = False
    allow_private: bool = False
    allow_methods: tuple[str, ...] = ("GET", "POST", "PUT", "PATCH")
    max_requests: int = 200
    timeout: float = 8.0
    rate_per_second: float = 8.0

    def permits(self, url: str) -> tuple[bool, str]:
        if not self.authorization_confirmed:
            return False, "authorization_confirmed=false"
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https"):
            return False, f"scheme not allowed: {parsed.scheme}"
        host = (parsed.hostname or "").lower()
        if not host:
            return False, "missing host"
        allowed = [a.lower().strip() for a in self.allowlist if a.strip()]
        if not any(host == a or host.endswith("." + a) for a in allowed):
            return False, f"host {host} not in allowlist"
        if host in METADATA_HOSTS:
            return False, "cloud metadata address is always blocked"
        try:
            infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80),
                                       proto=socket.IPPROTO_TCP)
        except OSError:
            # unresolved hostnames are allowed only if explicitly allowlisted;
            # the HTTP client will fail closed.
            return True, "unresolved"
        for info in infos:
            ip = ipaddress.ip_address(info[4][0])
            if ip.is_link_local or ip.is_multicast or ip.is_unspecified:
                return False, f"link-local/multicast target: {ip}"
            if (ip.is_private or ip.is_loopback) and not self.allow_private:
                return False, f"private target {ip} requires allow_private=true"
        return True, "ok"


@dataclass
class ResearchCampaign:
    target: str
    surface: dict
    policy: SafetyPolicy
    budget: int = 120
    seed: int = 20261030
    repeats: int = 2
    client: httpx.AsyncClient | None = None
    events: list[dict] = field(default_factory=list)
    findings: list[dict] = field(default_factory=list)

    def _event(self, phase: str, message: str, **extra):
        self.events.append({"ts": round(time.time(), 3), "phase": phase,
                            "message": message, **extra})

    def _url(self, path: str) -> str:
        base = self.target.rstrip("/")
        if not path.startswith("/"):
            path = "/" + path
        return base + path

    def _spec(self, probe: dict, payload: str) -> dict:
        ep = probe["endpoint"].split(" ", 1)[-1]
        path = probe["path"]
        param = probe["param"]
        method = probe["method"].upper()
        location = probe.get("location", "query")
        url = self._url(path)
        kwargs: dict[str, Any] = {"method": method, "url": url}
        if location == "path" or "{id}" in path:
            kwargs["url"] = self._url(path.replace("{id}", quote(str(payload), safe="")))
        elif location == "body":
            kwargs["json"] = {param: payload}
        elif location == "header":
            kwargs["headers"] = {param: str(payload)}
        else:
            kwargs["params"] = {param: payload}
        return kwargs

    async def _send(self, client: httpx.AsyncClient, spec: dict) -> dict:
        started = time.perf_counter()
        try:
            resp = await client.request(**spec)
            elapsed = (time.perf_counter() - started) * 1000
            return {
                "status": resp.status_code,
                "headers": dict(resp.headers),
                "body": resp.text,
                "elapsed_ms": round(elapsed, 1),
                "url": str(resp.url),
                "request": {k: v for k, v in spec.items() if k != "headers"},
            }
        except httpx.HTTPError as e:
            return {"status": 0, "headers": {}, "body": "", "elapsed_ms": 0,
                    "error": f"{type(e).__name__}: {e}", "request": spec}

    async def run(self) -> dict:
        policy = self.policy
        ok, reason = policy.permits(self.target)
        if not ok:
            return {"error": reason, "findings": [], "events": self.events,
                    "stats": {"requests": 0, "confirmed": 0}}
        plan = plan_probes(self.surface, budget=self.budget, seed=self.seed,
                           allow_methods=policy.allow_methods)
        self._event("plan", f"{len(plan['probes'])} probes across {plan['stats']['endpoints']} endpoints")

        owns_client = self.client is None
        client = self.client or httpx.AsyncClient(trust_env=False, 
            timeout=policy.timeout, follow_redirects=False, verify=True)
        requests_made = 0
        anomalies = 0
        try:
            baselines: dict[tuple[str, str], dict] = {}
            for b in plan["baselines"]:
                key = (b["endpoint"], b["param"])
                if key in baselines:
                    continue
                if requests_made >= policy.max_requests:
                    break
                probe = {"endpoint": b["endpoint"], "method": b["method"], "path": b["path"],
                         "param": b["param"], "location": b["location"]}
                resp = await self._send(client, self._spec(probe, b["payload"]))
                requests_made += 1
                if resp.get("error"):
                    self._event("baseline", f"{b['endpoint']} unreachable: {resp['error'][:120]}")
                baselines[key] = resp
                await self._throttle(policy)

            for probe in plan["probes"]:
                if requests_made >= policy.max_requests:
                    self._event("budget", "request budget exhausted")
                    break
                key = (probe["endpoint"], probe["param"])
                base = baselines.get(key)
                if base is None or base.get("error") or base["status"] == 0:
                    continue
                resp = await self._send(client, self._spec(probe, probe["payload"]))
                requests_made += 1
                await self._throttle(policy)
                cmp = compare_responses(base, resp, marker=probe.get("marker", ""))
                if cmp["anomaly"]:
                    anomalies += 1
                    self._event("anomaly", f"{probe['id']} {probe['family']}:{probe['label']} score={cmp['score']}")
                    confirmed, evidence = await self._confirm(client, probe, base, cmp, policy)
                    requests_made += evidence.get("extra_requests", 0)
                    if confirmed:
                        self.findings.append(self._finding(probe, base, resp, cmp, evidence))
                        self._event("confirmed", f"{probe['id']} -> {self.findings[-1]['cwe']}")

            self.findings = _dedupe_findings(self.findings)
            return {
                "target": self.target,
                "findings": self.findings,
                "events": self.events,
                "stats": {
                    "requests": requests_made,
                    "anomalies": anomalies,
                    "confirmed": len(self.findings),
                    "budget": policy.max_requests,
                    "probes": len(plan["probes"]),
                },
                "plan": {"stats": plan["stats"], "safety": plan["safety"]},
            }
        finally:
            if owns_client:
                await client.aclose()

    async def _throttle(self, policy: SafetyPolicy):
        if policy.rate_per_second > 0:
            await asyncio.sleep(min(1.0, 1.0 / policy.rate_per_second))

    async def _confirm(self, client, probe: dict, base: dict, first: dict,
                       policy: SafetyPolicy) -> tuple[bool, dict]:
        primary = {s.get("kind") or s["type"] for s in first["signals"]}
        repeats: list[dict] = []
        extra = 1
        # benign control: same endpoint/param with a harmless value
        control_payload = probe.get("original") or (
            "1" if probe.get("value_type") == "integer" else "test")
        control = await self._send(client, self._spec(probe, control_payload))
        extra += 1
        control_cmp = compare_responses(base, control, marker="")
        if control_cmp["anomaly"] and control_cmp["score"] >= first["score"]:
            self._event("control", f"{probe['id']} rejected: control also anomalous")
            return False, {"extra_requests": extra, "repeats": repeats,
                           "rejected": "control-anomaly"}

        for _ in range(max(1, self.repeats)):
            r = await self._send(client, self._spec(probe, probe["payload"]))
            extra += 1
            c = compare_responses(base, r, marker=probe.get("marker", ""))
            repeats.append({"score": c["score"], "anomaly": c["anomaly"],
                            "signals": [s.get("kind") or s["type"] for s in c["signals"]]})

        stable = sum(1 for r in repeats
                     if r["anomaly"] and (primary & set(r["signals"]))) >= max(1, self.repeats - 1)
        return stable, {"extra_requests": extra, "repeats": repeats,
                        "control": {"score": control_cmp["score"],
                                    "signals": [s.get("kind") or s["type"] for s in control_cmp["signals"]]}}

    def _finding(self, probe: dict, base: dict, resp: dict, cmp: dict, evidence: dict) -> dict:
        hyps = classify_anomaly(cmp["signals"], family=probe["family"],
                                param=probe["param"], repeated=len(evidence["repeats"]))
        top = hyps[0] if hyps else {"cwe": "CWE-20", "title": "异常输入处理", "confidence": 35,
                                    "rationale": "响应差异", "verify": []}
        cwe = top["cwe"]
        return {
            "id": f"R-{len(self.findings) + 1:03d}",
            "title": f"疑似{top['title']} @ {probe['endpoint']} 参数 {probe['param']}",
            "cwe": cwe,
            "severity": SEVERITY_BY_CWE.get(cwe, "medium"),
            "confidence": top["confidence"],
            "endpoint": probe["endpoint"],
            "method": probe["method"],
            "path": probe["path"],
            "param": probe["param"],
            "family": probe["family"],
            "payload": probe["payload"],
            "label": probe["label"],
            "status": "confirmed" if top["confidence"] >= 60 else "needs_review",
            "hypothesis": top["rationale"],
            "verify": top.get("verify", []),
            "remediation": REMEDIATION.get(cwe, "按 CWE 建议修复并回归验证。"),
            "evidence": {
                "baseline": cmp["baseline"],
                "probe": cmp["probe"],
                "signals": cmp["signals"],
                "repeats": evidence["repeats"],
                "control": evidence.get("control"),
                "request": resp.get("request"),
            },
            "alternatives": hyps[1:],
        }


def _dedupe_findings(findings: list[dict]) -> list[dict]:
    best: dict[tuple, dict] = {}
    for f in findings:
        key = (f["endpoint"], f["param"], f["cwe"])
        if key not in best or f["confidence"] > best[key]["confidence"]:
            best[key] = f
    out = list(best.values())
    out.sort(key=lambda f: (-f["confidence"], f["endpoint"]))
    for i, f in enumerate(out, 1):
        f["id"] = f"R-{i:03d}"
    return out


def plan_campaign(target: str, *, surface: dict | None = None, url: str = "",
                  html: str = "", js: str = "", openapi: dict | None = None,
                  budget: int = 120, allowlist: list[str] | None = None,
                  allow_private: bool = False, seed: int = 20261030) -> dict:
    """Offline plan (no requests). Always safe to call."""
    parsed = urlparse(target)
    host = parsed.hostname or ""
    surface = surface or build_surface(seed_url=url or target, html=html, js=js, openapi=openapi)
    allow = allowlist or ([host] if host else [])
    policy = SafetyPolicy(allowlist=allow, allow_private=allow_private,
                          authorization_confirmed=False)
    ok, reason = policy.permits(target) if target else (False, "missing target")
    plan = plan_probes(surface, budget=budget, seed=seed)
    return {
        "target": target,
        "surface_stats": surface.get("stats", {}),
        "plan": plan,
        "precheck": {"ok": ok, "reason": reason},
        "next": "确认授权后设置 authorization_confirmed=true 并调用 /campaign/run",
    }


async def run_campaign(target: str, surface: dict, *,
                       allowlist: list[str], authorization_confirmed: bool,
                       allow_private: bool = False, budget: int = 120,
                       max_requests: int = 200, seed: int = 20261030,
                       client: httpx.AsyncClient | None = None,
                       events_cb: Callable[[dict], Awaitable[None]] | None = None) -> dict:
    policy = SafetyPolicy(
        allowlist=allowlist, authorization_confirmed=authorization_confirmed,
        allow_private=allow_private, max_requests=max_requests)
    campaign = ResearchCampaign(target=target, surface=surface, policy=policy,
                                budget=budget, seed=seed, client=client)
    result = await campaign.run()
    if events_cb:
        for ev in campaign.events:
            await events_cb(ev)
    return result
