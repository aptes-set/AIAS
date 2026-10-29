"""IDOR / 越权对象访问验证（CP-4 · 4.1）。

思路：单请求无法证明越权，必须**双会话对照**：
    攻击者会话访问"受害者对象"  vs  攻击者会话访问"自己的对象"
只有"能读到不属于自己的对象、且对照请求不具备同样能力"才算 success。

判定用对象归属标记（victim_marker，如受害者用户名/邮箱/订单号）做机械校验；
没有标记时最多给 uncertain，交给人工复核——不允许把"200 且内容不同"直接判成功。
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Iterable, Optional

#: URL 查询参数里常见的对象标识名。
OBJECT_PARAM_NAMES = (
    "id", "uid", "user_id", "userId", "userid", "account", "accountId", "account_id",
    "order", "order_id", "orderId", "invoice", "invoiceId", "invoice_id",
    "doc", "docId", "doc_id", "file", "fileId", "file_id", "pid", "item", "item_id",
    "itemId", "rid", "recordId", "record_id", "tid", "ticketId", "ticket_id",
)

_NUM_SEG_RE = re.compile(r"/(\d{1,12})(?=[/?#\s\"'<>)]|$)")
_UUID_SEG_RE = re.compile(
    r"/([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})"
    r"(?=[/?#\s\"'<>)]|$)"
)
_PARAM_RE = re.compile(
    r"(?i)([?&])(" + "|".join(re.escape(n) for n in OBJECT_PARAM_NAMES) + r")=([^&#\s]*)"
)

_LOGIN_HINTS = ("login", "signin", "sign-in", "auth/login", "sso", "passport")
_AUTH_DENY_BODY = (
    "unauthorized", "forbidden", "permission denied", "access denied",
    "not authorized", "无权限", "没有权限", "请先登录", "未登录",
)


@dataclass(frozen=True)
class ObjectRef:
    kind: str          # numeric | uuid | param
    value: str
    position: int
    param: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        return {"kind": self.kind, "value": self.value, "position": self.position,
                "param": self.param}


def find_object_refs(text: Any) -> list[ObjectRef]:
    """从 URL/信号文本里找对象标识（去重保序）。"""
    if not isinstance(text, str):
        return []
    refs: list[ObjectRef] = []
    seen: set[tuple[str, str, Optional[str]]] = set()

    def _add(kind: str, value: str, pos: int, param: Optional[str] = None) -> None:
        key = (kind, value, param)
        if key not in seen:
            seen.add(key)
            refs.append(ObjectRef(kind, value, pos, param))

    for m in _PARAM_RE.finditer(text):
        _add("param", m.group(3), m.start(3), m.group(2))
    for m in _UUID_SEG_RE.finditer(text):
        _add("uuid", m.group(1), m.start(1))
    for m in _NUM_SEG_RE.finditer(text):
        val = m.group(1)
        # 过滤明显的年份/版本号（4 位且 < 2100 且前一段是 v/version），保留其余
        if len(val) == 4 and val.startswith(("19", "20")):
            prefix = text[max(0, m.start(1) - 3):m.start(1)].lower()
            if prefix.endswith(("v", "version/", "ver")):
                continue
        _add("numeric", val, m.start(1))
    refs.sort(key=lambda r: r.position)
    return refs


def candidate_variants(value: str, *, limit: int = 4) -> list[str]:
    """生成相邻对象标识候选（只用于"换成别人的对象"的对照请求）。"""
    out: list[str] = []
    if value.isdigit():
        n = int(value)
        for cand in (n + 1, n - 1, 1, 0, n * 2):
            if cand >= 0 and str(cand) != value and str(cand) not in out:
                out.append(str(cand))
    return out[:limit]


def replace_object_ref(url: str, old: str, new: str) -> str:
    """把 URL 中的对象标识替换为新值（路径段或参数值都覆盖）。"""
    if not isinstance(url, str) or not old:
        return url
    # 路径段：/123/ 或 /123? 或 /123 结尾
    url = re.sub(rf"/({re.escape(old)})(?=[/?#\s\"'<>)]|$)", f"/{new}", url, count=0)
    # 查询参数值
    url = re.sub(
        r"(?i)([?&](?:" + "|".join(re.escape(n) for n in OBJECT_PARAM_NAMES) + r")=)"
        + re.escape(old) + r"(?=[&#]|$)",
        lambda m: m.group(1) + new,
        url,
    )
    return url


def _status(resp: Any) -> int:
    try:
        return int((resp or {}).get("status") or 0)
    except (TypeError, ValueError):
        return 0


def _body(resp: Any) -> str:
    if not isinstance(resp, dict):
        return ""
    return str(resp.get("body") or resp.get("body_preview") or "")


def _location(resp: Any) -> str:
    if not isinstance(resp, dict):
        return ""
    headers = resp.get("headers") or {}
    if isinstance(headers, dict):
        for k, v in headers.items():
            if str(k).lower() == "location":
                return str(v)
    return ""


def is_auth_denied(resp: Any) -> bool:
    st = _status(resp)
    if st in (401, 403):
        return True
    body = _body(resp).lower()
    return any(h in body for h in _AUTH_DENY_BODY)


def is_login_redirect(resp: Any) -> bool:
    loc = _location(resp).lower()
    return bool(loc) and _status(resp) in (301, 302, 303, 307, 308) and any(
        h in loc for h in _LOGIN_HINTS
    )


def judge(attack_resp: Any, control_resp: Any, *,
          victim_marker: Optional[str] = None) -> tuple[str, float, str]:
    """双会话对照判定。返回 (verdict, confidence, note)。

    attack_resp : 攻击者会话访问受害者对象
    control_resp: 攻击者会话访问自己的对象（对照）
    victim_marker: 受害者对象特有标记（用户名/邮箱/单号），命中才允许判 success
    """
    if not isinstance(attack_resp, dict):
        return "uncertain", 0.2, "越权请求无响应"
    if attack_resp.get("error"):
        return "uncertain", 0.2, f"越权请求执行失败: {str(attack_resp.get('error'))[:120]}"

    a_st, c_st = _status(attack_resp), _status(control_resp)
    a_body, c_body = _body(attack_resp), _body(control_resp)

    if is_login_redirect(attack_resp):
        return "fail", 0.7, "越权请求被重定向到登录页（服务端鉴权生效）"
    if is_auth_denied(attack_resp):
        return "fail", 0.8, f"越权请求被拒（status={a_st}），服务端做了对象级鉴权"
    if a_st == 404:
        return "fail", 0.6, "目标对象不存在或对外不可见（404）"
    if a_st >= 500:
        return "uncertain", 0.3, f"服务端错误 {a_st}，无法判定"
    if a_st != 200:
        return "uncertain", 0.35, f"越权请求状态 {a_st}，不足以判定"

    marker = (victim_marker or "").strip()
    if marker:
        if marker in a_body:
            if c_st in (401, 403, 404):
                return "success", 0.93, (
                    f"攻击者会话读到受害者对象（含标记 {marker!r}），对照请求被拒 {c_st}"
                )
            if c_st == 200 and marker not in c_body:
                return "success", 0.9, (
                    f"攻击者会话读到受害者标记 {marker!r}，自有对象响应不含该标记"
                )
            if c_st == 200 and marker in c_body:
                return "uncertain", 0.4, "两个会话都能读到该标记，可能是共享/公开资源"
            return "uncertain", 0.5, f"攻击者读到标记但对照状态 {c_st} 无法解释"
        return "fail", 0.65, f"越权响应未包含受害者标记 {marker!r}，未见数据泄露"

    # 没有归属标记：只能给弱信号
    if a_st == c_st == 200 and a_body and a_body == c_body:
        return "fail", 0.55, "两个会话响应完全一致，未观察到越权差异"
    if c_st in (401, 403) or is_login_redirect(control_resp):
        return "uncertain", 0.55, "攻击者能读、对照不能读，但缺少对象归属标记，需人工确认"
    if a_body != c_body:
        return "uncertain", 0.5, "两账号响应不同，但缺少受害者标记，无法机械证明越权"
    return "uncertain", 0.45, "响应差异不足，需补充归属标记后复测"


def build_steps(
    *,
    victim_url: str,
    attacker_session: str,
    own_url: Optional[str] = None,
    own_session: Optional[str] = None,
    method: str = "GET",
    headers: Optional[dict[str, str]] = None,
) -> list[dict[str, Any]]:
    """构造双步请求：先攻击者读受害者对象，再攻击者读自己的对象做对照。"""
    base_headers = dict(headers or {})
    steps: list[dict[str, Any]] = [{
        "tool": "http_request",
        "args": {
            "method": method.upper(),
            "url": victim_url,
            "headers": base_headers,
            "sessionId": attacker_session,
            "label": "idor:attack",
        },
    }]
    if own_url and own_session is not None:
        steps.append({
            "tool": "http_request",
            "args": {
                "method": method.upper(),
                "url": own_url,
                "headers": base_headers,
                "sessionId": own_session,
                "label": "idor:control",
            },
        })
    return steps


def plan(signal: str, *, attacker_session: str = "attacker", own_session: str = "attacker",
         victim_url: Optional[str] = None, victim_marker: Optional[str] = None,
         method: str = "GET") -> dict[str, Any]:
    """从信号里提取对象标识，给出 IDOR 验证骨架（不执行）。"""
    refs = find_object_refs(signal)
    numeric = [r for r in refs if r.kind in ("numeric", "param")]
    url = victim_url or _first_url(signal)
    if not url or not numeric:
        return {"ok": False, "reason": "信号中缺少 URL 或对象标识（id/orderId/...）",
                "refs": [r.to_dict() for r in refs]}

    ref = numeric[0]
    variants = candidate_variants(ref.value) or [ref.value]
    target = replace_object_ref(url, ref.value, variants[0])
    own_url = replace_object_ref(url, ref.value, ref.value)
    steps = build_steps(
        victim_url=target, attacker_session=attacker_session,
        own_url=own_url, own_session=own_session, method=method,
    )
    return {
        "ok": True,
        "ref": ref.to_dict(),
        "victim_url": target,
        "own_url": own_url,
        "victim_marker": victim_marker,
        "steps": steps,
        "judge": {"kind": "idor", "victim_marker": victim_marker},
    }


def _first_url(text: Any) -> Optional[str]:
    if not isinstance(text, str):
        return None
    m = re.search(r"https?://[^\s\"'<>]+", text)
    return m.group(0) if m else None
