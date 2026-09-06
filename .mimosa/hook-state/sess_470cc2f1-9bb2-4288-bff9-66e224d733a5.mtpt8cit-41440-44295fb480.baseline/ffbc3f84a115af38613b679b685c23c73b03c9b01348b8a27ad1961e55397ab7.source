"""AI 黑盒数据流追踪服务（模块三）。

- extract_keywords：从页面 HTML / JS 片段 / 捕获的请求列表中提取业务关键参数，
  并标注参数类型（resource_id / session_credential / business_ref / pii 等）与风险等级；
- analyze_dataflow：分析数据流图 + 关键词，推理哪些参数可能被越权、
  哪些接口缺少权限校验，输出可执行的测试建议。

规则层完全离线可用（正则 + 词典分类），LLM 可用时增强业务语义标注，
规则结果始终作为兜底。
"""
from __future__ import annotations

import re
import time
from urllib.parse import parse_qs, urlparse

from app.config import settings
from app.concurrency import dataflow_semaphore
from app.llm import llm
from app.metrics import dataflow_capture

# ---------------- 参数分类词典 ----------------

SESSION_CREDENTIAL_WORDS = {
    "token", "access_token", "accesstoken", "refresh_token", "auth", "authorization",
    "session", "sessionid", "jsessionid", "phpsessid", "cookie", "sid", "jwt",
    "apikey", "api_key", "secret", "signature", "sign",
}
IDENTITY_WORDS = {
    "userid", "user_id", "uid", "member_id", "memberid", "account", "accountid",
    "owner_id", "ownerid", "creator_id", "operator_id",
}
PII_WORDS = {
    "phone", "mobile", "email", "idcard", "id_card", "idnumber", "bankcard",
    "bank_no", "passport", "realname", "true_name",
}
STATE_WORDS = {
    "status", "state", "step", "stage", "role", "is_admin", "isadmin", "level",
    "grade", "price", "amount", "discount", "count", "qty", "quantity", "total",
    "balance", "point", "score",
}
BUSINESS_REF_WORDS = {
    "order_no", "orderno", "bill_no", "billno", "trade_no", "tradeno",
    "out_trade_no", "sn", "serial", "code", "ref", "biz_id", "bizid", "no",
}

# 名称后缀/形态 → 资源 ID（order_id / orderId / goodsid / 纯数字 / UUID 等）
_ID_SUFFIX_RE = re.compile(r"(?:^|_)(?:id|ids|uid)$|^id$", re.I)
_CAMEL_ID_RE = re.compile(r"^[a-z]+(?:Id|ID|No|NO)$")
_UUID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
_PURE_INT_RE = re.compile(r"^\d{1,10}$")
# 响应体中的 PII 特征：手机号 / 18 位身份证 / 邮箱
_PII_VALUE_RE = re.compile(r"1[3-9]\d{9}|\d{17}[\dXx]|\b[\w.+-]+@[\w-]+\.[\w.]+\b")
# 详情/查询类接口路径特征（资源读取型端点，越权价值更高）
SENSITIVE_ENDPOINT_RE = re.compile(r"(detail|info|profile|query|get|view|download|export|list)", re.I)

RISK_ORDER = {"none": 0, "low": 1, "medium": 2, "high": 3}


def _classify_param(name: str, value: str) -> tuple[str, str, str]:
    """按参数名与取值分类，返回 (type, risk_level, evidence)。"""
    n = str(name).strip().lower()
    v = str(value or "").strip()
    if n in SESSION_CREDENTIAL_WORDS or n.endswith("_token") or n.endswith("sessionid"):
        return "session_credential", "none", "会话凭证参数，正常携带于请求中"
    if n in PII_WORDS:
        return "pii", "high", "参数名指向个人敏感信息（手机号/证件/邮箱类）"
    if n in IDENTITY_WORDS:
        return "identity_field", "high", "参数名指向用户身份标识，客户端可指定即可能被冒用"
    if n in BUSINESS_REF_WORDS or _CAMEL_ID_RE.match(str(name).strip()):
        return "business_ref", "medium", "业务单号/引用标识，可用于横向遍历"
    if n in STATE_WORDS:
        return "state_field", "high", "业务状态/金额类字段由客户端提交，可能被篡改绕过流程"
    if _ID_SUFFIX_RE.search(n):
        return "resource_id", "high", "参数名以 id 结尾，可能直接用于数据库资源查询"
    if _UUID_RE.match(v):
        return "resource_id", "medium", "取值为 UUID 形态的资源标识"
    if _PURE_INT_RE.match(v) and n not in ("page", "pagenum", "pagesize", "size", "limit", "page_size"):
        return "resource_id", "medium", "取值为纯数字，疑似资源主键"
    return "other", "low", "一般参数"


def _path_of(url: str) -> str:
    return urlparse(url).path if url else "/"


def _iter_request_params(request: dict) -> list[tuple[str, str, str]]:
    """从捕获的请求中提取 (参数名, 取值, 来源描述) 三元组。"""
    url = str(request.get("url") or "")
    parsed = urlparse(url)
    out: list[tuple[str, str, str]] = []
    for k, vs in parse_qs(parsed.query).items():
        out.append((k, vs[0] if vs else "", f"URL 查询参数（{parsed.path or '/'}）"))
    params = request.get("params")
    if isinstance(params, dict):
        for k, v in params.items():
            out.append((str(k), str(v), f"请求参数（{request.get('method') or 'GET'} {parsed.path or '/'}）"))
    elif isinstance(params, list):
        for item in params:
            if isinstance(item, dict) and item.get("name"):
                out.append((str(item["name"]), str(item.get("value") or ""), "请求参数列表"))
    # 路径中的数字/UUID 段同样视为资源标识（/api/user/10086/profile、/api/order/10086）
    for seg in [s for s in (parsed.path or "").split("/") if s]:
        if _PURE_INT_RE.match(seg) or _UUID_RE.match(seg):
            out.append((seg, seg, f"URL 路径段资源标识（{parsed.path}）"))
    return out


async def extract_keywords(page_html: str, js_snippets: list[str], requests: list[dict]) -> dict:
    """关键词提取与语义标注主流程。"""
    started = time.monotonic()
    keywords: dict[str, dict] = {}

    def upsert(name: str, ptype: str, risk: str, evidence: str) -> None:
        if not name or len(name) > 100:
            return
        existing = keywords.get(name)
        if existing is None:
            keywords[name] = {"name": name, "type": ptype, "risk_level": risk, "evidence": evidence}
            return
        # 风险取更高者；证据合并去重
        if RISK_ORDER.get(risk, 0) > RISK_ORDER.get(existing["risk_level"], 0):
            existing["risk_level"] = risk
            existing["type"] = ptype
        if evidence not in existing["evidence"]:
            existing["evidence"] = (existing["evidence"] + "；" + evidence)[:400]

    # 1) 捕获请求的参数（主要来源）
    for req in (requests or [])[:200]:
        if not isinstance(req, dict):
            continue
        body_sample = str(req.get("response_body_sample") or "")
        has_pii_in_body = bool(_PII_VALUE_RE.search(body_sample))
        for name, value, source in _iter_request_params(req):
            ptype, risk, base_evidence = _classify_param(name, value)
            extra = "，响应样例含敏感数据特征" if (has_pii_in_body and ptype != "session_credential") else ""
            upsert(name, ptype, risk, f"{base_evidence}{extra}（来源：{source}）")

    # 2) 页面 HTML / JS 中的参数名（辅助来源）：词典词 + id/no 后缀标识符 + 数字字面量赋值
    for blob in [page_html or ""] + [str(s) for s in (js_snippets or [])]:
        if not blob:
            continue
        # 2a) 词典中的敏感参数名与 id/no 后缀标识符
        for m in re.finditer(r"\b([a-zA-Z_][a-zA-Z0-9_]{1,32})\b", blob):
            name = m.group(1)
            n = name.lower()
            if n in SESSION_CREDENTIAL_WORDS | IDENTITY_WORDS | PII_WORDS | STATE_WORDS | BUSINESS_REF_WORDS or _ID_SUFFIX_RE.search(n) or _CAMEL_ID_RE.match(name):
                ptype, risk, base_evidence = _classify_param(name, "")
                upsert(name, ptype, risk, f"页面/JS 中出现的同名参数（{base_evidence}）")

    result = list(keywords.values())
    dataflow_capture()
    return {
        "keywords": result,
        "total": len(result),
        "model": settings.llm_model if llm.available else "rule-engine",
        "fallback": not llm.available,
        "elapsed_ms": int((time.monotonic() - started) * 1000),
    }


# ---------------- 数据流推理 ----------------

_TEST_SUGGESTIONS = {
    "idor": "登录低权限用户，将该参数替换为相邻值/他人资源标识，观察响应是否包含他人数据",
    "privilege_escalation": "以普通用户身份提交该参数的越权取值（如 role=admin），检查服务端是否采信",
    "unauthorized_access": "匿名（无会话）直接请求该接口，对比登录态响应判断是否存在访问控制",
    "data_exposure": "检查该接口响应中的敏感字段是否可由低权限用户读取，评估最小化披露改造",
    "logic_bypass": "篡改该状态/金额参数并重放流程，验证服务端是否独立校验业务前置条件",
}
_FOCUS_TYPES = {"resource_id", "identity_field", "business_ref", "state_field", "pii", "session_credential"}


def _classify_endpoint_risk(
    param_type: str, url: str, method: str, resp_status: int,
    body_sample: str, carries_credential: bool,
) -> tuple[str, float, str]:
    """按参数类型与数据流上下文推理 (risk_type, confidence, reasoning)。"""
    path = _path_of(url)
    if param_type in ("resource_id", "identity_field", "business_ref"):
        reasons = [f"资源标识类参数（{param_type}）出现在 {method} {path}"]
        if _PII_VALUE_RE.search(body_sample or ""):
            reasons.append("响应样例包含手机号/证件号等他人敏感数据特征")
            return "idor", 0.82, "；".join(reasons) + "，推测服务端未做资源归属校验"
        if SENSITIVE_ENDPOINT_RE.search(path) and resp_status == 200:
            reasons.append("详情/查询类接口返回 200 且响应体非空")
            return "idor", 0.72, "；".join(reasons) + "，需验证替换资源 ID 后响应是否变化"
        reasons.append(f"响应状态 {resp_status}")
        return "idor", 0.55, "；".join(reasons) + "，归属校验情况待验证"
    if param_type == "state_field":
        return "logic_bypass", 0.72, f"状态/金额类参数直接出现在 {method} {path} 的请求中，服务端可能采信客户端状态"
    if param_type == "pii":
        return "data_exposure", 0.75, f"接口 {method} {path} 的请求/响应涉及个人敏感信息字段"
    if param_type == "session_credential" and not carries_credential:
        return "unauthorized_access", 0.6, f"接口 {method} {path} 未见会话凭证即可访问敏感响应"
    return "other", 0.3, "未观察到显著风险特征"


async def analyze_dataflow(graph: dict, keywords: list[dict]) -> dict:
    """数据流推理主流程：规则启发式 + LLM 增强（可选，fail-open）。"""
    started = time.monotonic()
    requests = [r for r in (graph.get("requests") or graph.get("edges") or []) if isinstance(r, dict)]
    kw_map = {str(k.get("name")): k for k in (keywords or []) if isinstance(k, dict) and k.get("name")}

    findings: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for req in requests[:100]:
        url = str(req.get("url") or "")
        method = str(req.get("method") or "GET").upper()
        try:
            resp_status = int(req.get("response_status") or 0)
        except (TypeError, ValueError):
            resp_status = 0
        body_sample = str(req.get("response_body_sample") or "")[:2000]
        headers = req.get("headers") if isinstance(req.get("headers"), dict) else {}
        carries_credential = bool(headers.get("Authorization")) or "token=" in url.lower()
        for name, _value, _src in _iter_request_params(req):
            kw = kw_map.get(name) or {}
            ptype = str(kw.get("type") or _classify_param(name, str(_value))[0])
            if ptype not in _FOCUS_TYPES:
                continue
            risk_type, confidence, reasoning = _classify_endpoint_risk(
                ptype, url, method, resp_status, body_sample, carries_credential)
            if risk_type == "other":
                continue
            key = (name, f"{method} {_path_of(url)}")
            if key in seen:
                continue
            seen.add(key)
            findings.append({
                "param": name,
                "endpoint": f"{method} {url}",
                "risk_type": risk_type,
                "confidence": confidence,
                "reasoning": reasoning,
                "test_suggestion": _TEST_SUGGESTIONS.get(risk_type, _TEST_SUGGESTIONS["idor"]),
            })
    findings.sort(key=lambda f: f["confidence"], reverse=True)
    findings = findings[:20]

    # LLM 增强：对规则发现做语义复核与补充（失败保留规则结果）
    model = "rule-engine"
    if llm.available and requests:
        prompt = (
            "你是黑盒安全分析师。给定捕获的 HTTP 数据流与已提取的关键参数，找出可能被越权利用的参数与缺少权限校验的接口，"
            '只输出 JSON：{"risk_findings": [{"param","endpoint","risk_type"(idor|privilege_escalation|unauthorized_access|logic_bypass|data_exposure),"confidence"(0-1),"reasoning","test_suggestion"}]}，'
            "最多 10 条，confidence 反映确定性。"
        )
        user_prompt = (
            f"【数据流请求】\n{str(requests[:30])[:6000]}\n"
            f"【关键词】\n{str([{k: kw.get(k) for k in ('name', 'type', 'risk_level')} for kw in (keywords or [])[:30]])[:2000]}"
        )
        async with dataflow_semaphore:
            raw = await llm.chat_json(prompt, user_prompt)
        if raw and isinstance(raw.get("risk_findings"), list):
            for item in raw["risk_findings"][:10]:
                if not isinstance(item, dict) or not item.get("param"):
                    continue
                try:
                    conf = round(min(max(float(item.get("confidence") or 0.5), 0.0), 1.0), 4)
                except (TypeError, ValueError):
                    conf = 0.5
                rt = str(item.get("risk_type") or "idor")
                if rt not in _TEST_SUGGESTIONS:
                    rt = "idor"
                llm_finding = {
                    "param": str(item.get("param"))[:100],
                    "endpoint": str(item.get("endpoint") or "")[:300],
                    "risk_type": rt,
                    "confidence": conf,
                    "reasoning": str(item.get("reasoning") or "")[:500],
                    "test_suggestion": str(item.get("test_suggestion") or _TEST_SUGGESTIONS[rt])[:300],
                }
                # 与规则发现按 param+endpoint 去重合并：LLM 置信度更高时采用 LLM 结论
                idx = next((i for i, f in enumerate(findings)
                            if f["param"] == llm_finding["param"] and f["endpoint"] == llm_finding["endpoint"]), None)
                if idx is None:
                    findings.append(llm_finding)
                elif conf > findings[idx]["confidence"]:
                    findings[idx] = llm_finding
            findings.sort(key=lambda x: x["confidence"], reverse=True)
            findings = findings[:20]
            model = settings.llm_model

    dataflow_capture()
    return {
        "risk_findings": findings,
        "analyzed_requests": len(requests),
        "model": model,
        "fallback": model == "rule-engine",
        "elapsed_ms": int((time.monotonic() - started) * 1000),
    }
