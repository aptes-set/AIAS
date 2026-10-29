"""CP-4 认证授权分支规划器：信号 → 可执行验证分支（确定性，不依赖 LLM）。

与 `prompts.fallback_branches` 的区别：
- 这里产出的是**带具体 payload、带机械判定规格**的分支（JWT 伪造 token、
  IDOR 双会话 URL 替换、OAuth 回调篡改、GraphQL 探针查询）；
- 不猜域名/路径：URL 必须来自信号或调用方显式传入，否则直接返回 ok=False；
- 判定规格（judge）随分支一起落进 verificationPlan，前端可解释、可复现。

接入点：`VerificationOrchestrator.plan_branches` 先问本模块，命中才用 LLM 兜底，
避免 LLM 在认证类漏洞上编造不存在的参数。
"""
from __future__ import annotations

import re
from typing import Any, Optional

from app.agents.authz import graphql as gql
from app.agents.authz import idor as idor_mod
from app.agents.authz import jwt_toolkit
from app.agents.authz import oauth as oauth_mod
from app.agents.branches import Branch, new_branch
from app.agents.mechanism_library import match as mechanism_match
from app.agents.mechanism_library import rule_context_for

FAMILY_BY_PATTERN = {
    "idor": "idor",
    "privilege-escalation": "idor",
    "jwt-none": "jwt",
    "oauth-redirect": "oauth",
    "graphql-introspection": "graphql",
}

FAMILIES = ("idor", "jwt", "oauth", "graphql")

_URL_RE = re.compile(r"https?://[^\s\"'<>\])]+")


def family_for(signal: str) -> Optional[str]:
    """先看机制库命中，再退化为关键词启发（避免"信号里只写了 eyJ..."落空）。"""
    if not isinstance(signal, str) or not signal.strip():
        return None
    ctx = rule_context_for(signal)
    if ctx.get("matched"):
        fam = FAMILY_BY_PATTERN.get(str(ctx.get("pattern_id")))
        if fam:
            return fam

    low = signal.lower()
    if jwt_toolkit.looks_like_jwt(signal) or "bearer eyj" in low or "alg=none" in low:
        return "jwt"
    if "redirect_uri=" in low or "response_type=" in low or "client_id=" in low:
        return "oauth"
    if "graphql" in low or "/gql" in low or "__schema" in low:
        return "graphql"
    if "idor" in low or "越权" in low or "object reference" in low:
        return "idor"
    return None


def first_url(signal: Any) -> Optional[str]:
    if not isinstance(signal, str):
        return None
    m = _URL_RE.search(signal)
    return m.group(0) if m else None


def _branch(hypothesis: str, *, args: dict, judge: dict,
            steps: Optional[list] = None, pattern_id: Optional[str] = None,
            notes: str = "") -> Branch:
    return new_branch(
        "authz",
        hypothesis,
        tool="http_request",
        args=args,
        steps=list(steps or []),
        judge=judge,
        mechanism_pattern_id=pattern_id,
        notes=notes,
    )


# ---------------------------------------------------------------------------
# JWT
# ---------------------------------------------------------------------------

def plan_jwt(signal: str, *, url: Optional[str] = None, weak_keys: Optional[list[str]] = None,
             max_branches: int = 3) -> dict[str, Any]:
    target = url or first_url(signal)
    tokens = jwt_toolkit.find_jwts(signal)
    if not tokens:
        return {"ok": False, "family": "jwt",
                "reason": "信号中未找到 JWT 样本（需要 Authorization: Bearer eyJ... 或响应体里的 token）"}
    token = tokens[0]
    info = jwt_toolkit.analyze(token, weak_keys=weak_keys)
    if not info.get("valid"):
        return {"ok": False, "family": "jwt", "reason": f"JWT 解析失败: {info.get('error')}"}
    if not target:
        return {"ok": False, "family": "jwt",
                "reason": "信号中未找到受保护接口 URL（需要给出一个带认证的接口）",
                "analysis": info}

    forged = info.get("forged") or {}
    specs: list[tuple[str, str, str]] = []  # (forged_key, hypothesis, note)
    if "alg_none" in forged:
        specs.append((
            "alg_none",
            "服务端接受 alg=none 的无签名 token（JWT 签名校验缺失）",
            "对应机制 jwt-none：把头部 alg 改为 none 并清空签名",
        ))
    if "hs256_weak_key" in forged:
        specs.append((
            "hs256_weak_key",
            "HMAC 弱密钥可离线碰撞，用泄露密钥重签的 token 被接受",
            f"离线碰撞命中密钥 {info.get('weak_key')!r}",
        ))
    if "hs256_privileged" in forged:
        specs.append((
            "hs256_privileged",
            "弱密钥重签 + 声明提权（role=admin）被服务端接受",
            "验证越权声明是否被信任",
        ))
    if not specs:
        specs.append((
            "alg_none",
            "服务端接受 alg=none 的无签名 token（JWT 签名校验缺失）",
            "未发现弱密钥，先验证签名校验是否被完全跳过",
        ))

    branches: list[Branch] = []
    for key, hypothesis, note in specs[:max_branches]:
        forged_token = forged.get(key) or jwt_toolkit.forge_alg_none(
            token, {"role": "admin", "is_admin": True}
        )
        branches.append(_branch(
            hypothesis,
            args={
                "method": "GET",
                "url": target,
                "headers": jwt_toolkit.build_verification_headers(forged_token),
                "label": f"jwt:{key}",
            },
            judge={"kind": "jwt", "forged": key},
            pattern_id="jwt-none",
            notes=note,
        ))
    return {"ok": True, "family": "jwt", "target": target, "analysis": info,
            "branches": branches}


# ---------------------------------------------------------------------------
# IDOR / 越权
# ---------------------------------------------------------------------------

def plan_idor(signal: str, *, url: Optional[str] = None,
              sessions: Optional[dict[str, str]] = None,
              victim_marker: Optional[str] = None,
              max_branches: int = 3) -> dict[str, Any]:
    target = url or first_url(signal)
    if not target:
        return {"ok": False, "family": "idor", "reason": "信号中未找到目标 URL"}

    refs = idor_mod.find_object_refs(target) or idor_mod.find_object_refs(signal)
    if not refs:
        return {"ok": False, "family": "idor",
                "reason": "URL 中未发现对象标识（id/orderId/user_id/...），无法做对象替换对照"}

    ref = refs[0]
    variants = idor_mod.candidate_variants(ref.value) or [ref.value]
    victim_url = idor_mod.replace_object_ref(target, ref.value, variants[0])
    own_url = idor_mod.replace_object_ref(target, ref.value, ref.value)
    attacker = (sessions or {}).get("attacker") or None
    own = (sessions or {}).get("own") or attacker

    steps = idor_mod.build_steps(
        victim_url=victim_url,
        attacker_session=attacker or "",
        own_url=own_url,
        own_session=own or "",
    )
    branches: list[Branch] = [
        _branch(
            f"攻击者会话读取不属于自己的对象 {ref.value}→{variants[0]}（IDOR）",
            args=steps[0]["args"],
            steps=steps,
            judge={"kind": "idor", "victim_marker": victim_marker},
            pattern_id="idor",
            notes="双会话对照：攻击者读受害者对象 vs 读自有对象；缺归属标记时判 uncertain",
        )
    ]

    # 垂直越权：信号里出现 admin 端点时追加一条"普通会话访问管理端点"
    admin = _admin_url(signal, target)
    if admin and len(branches) < max_branches:
        branches.append(_branch(
            "普通权限会话可直接访问管理端点（垂直越权）",
            args={
                "method": "GET",
                "url": admin,
                "sessionId": attacker or "",
                "label": "idor:vertical",
            },
            judge={"kind": "access_granted"},
            pattern_id="privilege-escalation",
            notes="只验证可访问性，不执行管理动作",
        ))
    return {"ok": True, "family": "idor", "target": target, "ref": ref.to_dict(),
            "victim_url": victim_url, "own_url": own_url,
            "branches": branches[:max_branches]}


def _admin_url(signal: str, fallback: str) -> Optional[str]:
    if not isinstance(signal, str):
        return None
    for m in _URL_RE.finditer(signal):
        low = m.group(0).lower()
        if any(k in low for k in ("/admin", "/manage", "/console", "/internal")):
            return m.group(0)
    return None


# ---------------------------------------------------------------------------
# OAuth / GraphQL
# ---------------------------------------------------------------------------

def plan_oauth(signal: str, *, authorize_url: Optional[str] = None,
               evil_host: str = oauth_mod.EVIL_HOST_DEFAULT,
               session: Optional[str] = None, max_branches: int = 3) -> dict[str, Any]:
    planned = oauth_mod.plan(signal, authorize_url=authorize_url,
                             evil_host=evil_host,
                             attacker_session=session or "attacker")
    if not planned.get("ok"):
        return {"ok": False, "family": "oauth", "reason": planned.get("reason")}
    branches = [
        _branch(
            b["hypothesis"],
            args=b["args"],
            judge=b["judge"],
            pattern_id="oauth-redirect",
            notes=b["id"],
        )
        for b in planned["branches"]
    ]
    return {**planned, "family": "oauth", "branches": branches[:max_branches]}


def plan_graphql(signal: str, *, endpoint: Optional[str] = None,
                 session: Optional[str] = None, max_branches: int = 3) -> dict[str, Any]:
    planned = gql.plan(signal, endpoint=endpoint, attacker_session=session or "attacker")
    if not planned.get("ok"):
        return {"ok": False, "family": "graphql", "reason": planned.get("reason")}
    branches = [
        _branch(
            b["hypothesis"],
            args=b["args"],
            judge=b["judge"],
            pattern_id="graphql-introspection",
            notes=b["id"],
        )
        for b in planned["branches"]
    ]
    return {**planned, "family": "graphql", "branches": branches[:max_branches]}


# ---------------------------------------------------------------------------
# 统一入口
# ---------------------------------------------------------------------------

def plan(signal: str, *, family: Optional[str] = None, max_branches: int = 3,
         url: Optional[str] = None, sessions: Optional[dict[str, str]] = None,
         victim_marker: Optional[str] = None, evil_host: str = oauth_mod.EVIL_HOST_DEFAULT,
         weak_keys: Optional[list[str]] = None,
         endpoint: Optional[str] = None) -> dict[str, Any]:
    """按 family 规划；family 为空时自动识别。返回 {"ok","family","branches",...}。"""
    fam = family or family_for(signal)
    if fam not in FAMILIES:
        return {"ok": False, "family": None,
                "reason": "信号未命中 IDOR/JWT/OAuth/GraphQL 任一机制", "branches": []}

    if fam == "jwt":
        return plan_jwt(signal, url=url, weak_keys=weak_keys, max_branches=max_branches)
    if fam == "idor":
        return plan_idor(signal, url=url, sessions=sessions,
                         victim_marker=victim_marker, max_branches=max_branches)
    if fam == "oauth":
        return plan_oauth(signal, authorize_url=url,
                          evil_host=evil_host,
                          session=(sessions or {}).get("attacker"),
                          max_branches=max_branches)
    return plan_graphql(signal, endpoint=endpoint or url,
                        session=(sessions or {}).get("attacker"),
                        max_branches=max_branches)


def plan_summary(planned: dict[str, Any]) -> dict[str, Any]:
    """API/DAG 友好摘要：分支转 dict，附带机制命中信息。"""
    branches = planned.get("branches") or []
    return {
        "ok": bool(planned.get("ok")),
        "family": planned.get("family"),
        "reason": planned.get("reason"),
        "branches": [b.to_dict() if isinstance(b, Branch) else dict(b) for b in branches],
        "count": len(branches),
        "patterns": [m["pattern_id"] for m in mechanism_match(planned.get("target") or "", top_k=3)],
    }
