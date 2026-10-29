"""CP-4 多步分支判定（纯函数，无网络）。

单请求分支继续走 `verification.judge_expectation`；本模块只负责"需要多条响应
对照"的分支（IDOR 双会话、OAuth 跳转链、JWT 伪造接受度、GraphQL 探针）。

所有 judge 都返回 (verdict, confidence, note)，verdict ∈ success/fail/uncertain，
与 Branch.local_verdict 取值一致。任何无法机械判定的情况一律 uncertain。
"""
from __future__ import annotations

from typing import Any

from app.agents.authz import graphql as gql
from app.agents.authz import idor as idor_mod
from app.agents.authz import oauth as oauth_mod
from app.agents.authz.jwt_toolkit import AUTH_FAILURE_MARKERS


def _status(resp: Any) -> int:
    try:
        return int((resp or {}).get("status") or 0)
    except (TypeError, ValueError):
        return 0


def _body(resp: Any) -> str:
    if not isinstance(resp, dict):
        return ""
    return str(resp.get("body") or resp.get("body_preview") or "")


def _headers(resp: Any) -> dict:
    if not isinstance(resp, dict):
        return {}
    h = resp.get("headers")
    return h if isinstance(h, dict) else {}


def _location(resp: Any) -> str:
    for k, v in _headers(resp).items():
        if str(k).lower() == "location":
            return str(v)
    return ""


def judge_jwt(resp: Any, spec: dict | None = None) -> tuple[str, float, str]:
    """判定"伪造 token 是否被服务端接受"。"""
    spec = spec or {}
    if not isinstance(resp, dict):
        return "uncertain", 0.2, "无响应"
    if resp.get("error"):
        return "uncertain", 0.2, f"请求失败: {str(resp.get('error'))[:120]}"
    st, body = _status(resp), _body(resp).lower()
    if st in (401, 403):
        return "fail", 0.85, f"伪造 token 被拒（{st}），服务端做了验签/签发校验"
    loc = _location(resp).lower()
    if st in (301, 302, 303, 307, 308) and any(k in loc for k in ("login", "signin", "sso")):
        return "fail", 0.75, "伪造 token 被重定向到登录页"
    if st in (400, 422):
        return "uncertain", 0.45, f"{st} 可能是解析失败而非验签拒绝，需人工确认"
    if st >= 500:
        return "uncertain", 0.3, f"服务端错误 {st}"
    if st == 200:
        if any(m in body for m in AUTH_FAILURE_MARKERS):
            return "fail", 0.8, "响应含认证失败特征，伪造 token 未被接受"
        return "success", 0.85, "伪造 token 被接受（200 且无认证失败特征）"
    if st in (204, 201):
        return "success", 0.75, f"伪造 token 被接受（{st}）"
    return "uncertain", 0.35, f"状态 {st} 无法判定"


def judge_access(resp: Any) -> tuple[str, float, str]:
    """判定"普通会话是否可直接访问受保护端点"（垂直越权的最小验证）。"""
    if not isinstance(resp, dict):
        return "uncertain", 0.2, "无响应"
    if resp.get("error"):
        return "uncertain", 0.2, f"请求失败: {str(resp.get('error'))[:120]}"
    st, body = _status(resp), _body(resp).lower()
    if st in (401, 403):
        return "fail", 0.8, f"受保护端点拒绝访问（{st}）"
    loc = _location(resp).lower()
    if st in (301, 302, 303, 307, 308) and any(k in loc for k in ("login", "signin", "sso")):
        return "fail", 0.75, "被重定向到登录页，鉴权生效"
    if st == 200:
        if idor_mod.is_auth_denied(resp):
            return "fail", 0.75, "响应含无权限特征"
        return "success", 0.65, "普通会话收到 200 且无鉴权拒绝特征（需人工确认是否真实管理界面）"
    return "uncertain", 0.35, f"状态 {st} 无法判定"


def judge_single(kind: str, results: list[dict], spec: dict | None = None
                 ) -> tuple[str, float, str]:
    spec = spec or {}
    # OAuth 有登录/同意前置步骤：判定看最后一步（authorize/callback）的响应
    first = results[-1] if kind.startswith("oauth_") and results else (
        results[0] if results else {})
    if kind == "jwt":
        return judge_jwt(first, spec)
    if kind == "access_granted":
        return judge_access(first)
    if kind == "oauth_redirect":
        return oauth_mod.judge_redirect_uri(first, evil_host=spec.get("evil_host") or oauth_mod.EVIL_HOST_DEFAULT)
    if kind == "oauth_state":
        return oauth_mod.judge_state(first, state_was_present=bool(spec.get("state_was_present", True)))
    if kind == "oauth_implicit":
        return oauth_mod.judge_implicit(first)
    if kind == "oauth_pkce":
        return oauth_mod.judge_pkce(first, challenge_was_present=bool(spec.get("challenge_was_present", True)))
    if kind == "graphql_introspection":
        return gql.judge_introspection(first)
    if kind == "graphql_alias":
        return gql.judge_alias_batch(first, expect_aliases=int(spec.get("expect_aliases") or gql.ALIAS_COUNT))
    if kind == "graphql_depth":
        return gql.judge_depth(first, depth=int(spec.get("depth") or 8))
    return "uncertain", 0.2, f"未知判定类型 {kind!r}"


def judge_steps(spec: dict | None, results: list[dict]) -> tuple[str, float, str]:
    """按 judge 规格判定多步分支。results 与 branch.steps 一一对应。"""
    spec = spec or {}
    kind = str(spec.get("kind") or "")
    if not kind:
        return "uncertain", 0.25, "分支缺少 judge 规格"

    if kind == "idor":
        if len(results) < 2:
            return "uncertain", 0.35, "IDOR 需要双会话对照响应，实际只有一条"
        return idor_mod.judge(
            results[0], results[1], victim_marker=spec.get("victim_marker")
        )
    return judge_single(kind, results, spec)
