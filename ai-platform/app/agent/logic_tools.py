"""P12-C 验证类工具：状态空间（TDG）/ 竞态 / 金额数量篡改 / 幂等绕过。

与 P12-B 同一套约定：

* **判定器是纯函数**（``judge_state_space`` / ``judge_race`` / ``judge_amount_tamper`` /
  ``judge_idempotency``），不联网、可离线单测；
* 网络只在 handler 里：统一 ``check_egress`` + 12s 超时 + 不跟随重定向；
* 每个 handler 返回 ``reason``：解释“为什么 confirmed”，并给出可复核证据；
* 无副作用证明最高只能 ``candidate``（竞态里“多发了一次请求”不等于“服务端重复扣款”）；
* 不 import ``app.agents.*``。

导出 ``LOGIC_TOOL_SCHEMAS`` 与 ``LOGIC_HANDLERS``。
"""
from __future__ import annotations

import asyncio
import json
import secrets
from typing import Any
from urllib.parse import urlencode, urlsplit, urlunsplit

import httpx

from app.security.egress import EgressBlocked, check_egress

TIMEOUT = 12.0
RACE_TIMEOUT = 20.0
MAX_BODY = 200
MAX_CONCURRENCY = 32
USER_AGENT = "AIAS/1.0 (P12-C logic)"


# ---------------------------------------------------------------------------
# 网络层
# ---------------------------------------------------------------------------


def _guard(url: str) -> str:
    raw = str(url or "").strip()
    if not raw:
        raise ValueError("empty url")
    candidate = raw if "://" in raw else "http://" + raw
    parsed = urlsplit(candidate)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError(f"url must be http(s): {raw}")
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    try:
        check_egress(parsed.hostname, port)
    except EgressBlocked as exc:
        raise PermissionError(str(exc)) from exc
    return candidate


def _with_variant(url: str, variant: Any) -> str:
    value = str(variant or "").strip()
    if not value:
        return url
    parts = urlsplit(url)
    query = parts.query + ("&" if parts.query else "") + urlencode({"variant": value})
    return urlunsplit((parts.scheme, parts.netloc, parts.path, query, parts.fragment))


def _headers(raw: Any, extra: dict | None = None) -> dict[str, str]:
    out: dict[str, str] = {}
    if isinstance(raw, dict):
        for key, value in raw.items():
            if key is None or value is None:
                continue
            out[str(key)] = str(value)
    if "user-agent" not in {k.lower() for k in out}:
        out["User-Agent"] = USER_AGENT
    for key, value in (extra or {}).items():
        out[str(key)] = str(value)
    return out


def _snippet(value: Any, limit: int = MAX_BODY) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    return text if len(text) <= limit else text[:limit] + "…"


def _json(resp: httpx.Response) -> dict:
    try:
        obj = resp.json()
    except (ValueError, UnicodeDecodeError):
        return {}
    return obj if isinstance(obj, dict) else {}


def _pick(obj: dict, *names: str) -> Any:
    for name in names:
        if isinstance(obj, dict) and name in obj:
            return obj[name]
    return None


# ---------------------------------------------------------------------------
# 状态空间（TDG）
# ---------------------------------------------------------------------------


def judge_state_space(outcomes: list[dict[str, Any]],
                      state_field: str = "state") -> dict[str, Any]:
    """状态机判定（纯函数）。

    输入每条 outcome：
      {label, method, status, before, after, expect("ok"|"reject"), error}

    confirmed ：声明为 reject 的步骤被服务端**接受**（2xx/3xx）——非法迁移成立
    candidate ：声明为 reject 的步骤返回 5xx（未定义行为，可能崩了但不是干净的拒绝）
    refuted   ：reject 步骤全部 4xx，且 ok 步骤全部 2xx
    """
    accepted_illegal, wrong_rejects, errors, ok_fail = [], [], [], []
    for item in outcomes:
        status = int(item.get("status") or 0)
        expect = str(item.get("expect") or "ok").lower()
        if item.get("error"):
            errors.append(item)
            continue
        if expect == "reject":
            if 200 <= status < 400:
                accepted_illegal.append(item)
            elif status >= 500:
                wrong_rejects.append(item)
            elif not (400 <= status < 500):
                wrong_rejects.append(item)
        else:
            if not (200 <= status < 400):
                ok_fail.append(item)

    graph = {
        "nodes": sorted({str(o.get("before")) for o in outcomes if o.get("before") is not None}
                        | {str(o.get("after")) for o in outcomes if o.get("after") is not None}),
        "edges": [{"from": o.get("before"), "to": o.get("after"), "label": o.get("label"),
                   "status": o.get("status")} for o in outcomes if o.get("before") or o.get("after")],
    }
    if accepted_illegal:
        hit = accepted_illegal[0]
        return {
            "verdict": "confirmed",
            "reason": (
                f"非法状态迁移被接受：{hit.get('label')}（expect=reject）返回 {hit.get('status')}，"
                f"状态 {hit.get('before')} → {hit.get('after')}；说明服务端没有校验前置状态"
            ),
            "evidence": {"label": hit.get("label"), "status": hit.get("status"),
                         "before": hit.get("before"), "after": hit.get("after"),
                         "snippet": _snippet(hit.get("body") or "")},
            "graph": graph,
            "accepted_illegal": [o.get("label") for o in accepted_illegal],
        }
    if wrong_rejects:
        hit = wrong_rejects[0]
        return {
            "verdict": "candidate",
            "reason": (
                f"{hit.get('label')} 的拒绝形态异常（status={hit.get('status')}，既不是 4xx 的干净拒绝，"
                "也不是 2xx 的接受）：可能是未定义行为，需要人工看日志"
            ),
            "evidence": {"label": hit.get("label"), "status": hit.get("status"),
                         "snippet": _snippet(hit.get("body") or "")},
            "graph": graph,
            "accepted_illegal": [],
        }
    if errors and not ok_fail:
        return {
            "verdict": "refuted",
            "reason": (
                f"{len(errors)}/{len(outcomes)} 步请求发不出去（{errors[0].get('error')}），"
                "没有形成有效状态序列；结论只能是“未证实”"
            ),
            "evidence": {"errors": [e.get("label") for e in errors]},
            "graph": graph,
            "accepted_illegal": [],
        }
    return {
        "verdict": "refuted",
        "reason": (
            f"{len(outcomes)} 步全部符合预期：{len([o for o in outcomes if str(o.get('expect')) == 'reject'])} "
            "条非法迁移都被 4xx 拒绝，合法步骤都成功"
            + ("；但有合法步骤失败，需要先修流程" if ok_fail else "")
        ),
        "evidence": {"failed_legal": [o.get("label") for o in ok_fail],
                     "statuses": {str(o.get("label")): o.get("status") for o in outcomes}},
        "graph": graph,
        "accepted_illegal": [],
    }


async def state_space_probe(args: dict, user_id: int = 0, task_id: str = "") -> dict:
    steps = args.get("steps")
    if not isinstance(steps, list) or not steps:
        return {"ok": False, "error": "steps required", "reason": "需要至少一步状态迁移"}
    state_field = str(args.get("state_field") or "state")
    headers = _headers(args.get("headers"))
    variant = args.get("variant")
    timeout = float(args.get("timeout") or TIMEOUT)

    outcomes: list[dict[str, Any]] = []
    async with httpx.AsyncClient(timeout=timeout, trust_env=False,
                                 follow_redirects=False) as client:
        for index, step in enumerate(steps):
            if not isinstance(step, dict):
                continue
            label = str(step.get("label") or f"step{index + 1}")
            method = str(step.get("method") or "GET").upper()
            url = _with_variant(_guard(str(step.get("url") or args.get("url") or "")), variant)
            outcome = {"label": label, "method": method, "url": url,
                       "expect": str(step.get("expect") or "ok"), "status": 0,
                       "before": None, "after": None, "body": "", "error": ""}
            try:
                resp = await client.request(
                    method, url, headers=_headers(args.get("headers"), step.get("headers")),
                    json=step.get("json") if isinstance(step.get("json"), dict) else None,
                    params=step.get("params") if isinstance(step.get("params"), dict) else None,
                )
                payload = _json(resp)
                outcome["status"] = resp.status_code
                outcome["body"] = _snippet(payload or resp.text)
                outcome["before"] = step.get("before", args.get("initial_state"))
                outcome["after"] = _pick(payload, state_field) if payload else None
            except (httpx.HTTPError, ValueError, PermissionError) as exc:
                outcome["error"] = f"{type(exc).__name__}: {exc}"
            outcomes.append(outcome)

    verdict = judge_state_space(outcomes, state_field=state_field)
    return {
        "ok": True,
        "tool": "state_space_probe",
        "verdict": verdict["verdict"],
        "reason": verdict["reason"],
        "evidence": verdict["evidence"],
        "graph": verdict["graph"],
        "accepted_illegal": verdict.get("accepted_illegal", []),
        "steps": [{k: o.get(k) for k in ("label", "method", "status", "expect", "before", "after", "error")}
                  for o in outcomes],
    }


# ---------------------------------------------------------------------------
# 竞态
# ---------------------------------------------------------------------------


def judge_race(outcomes: list[dict[str, Any]], expected_max: int = 1) -> dict[str, Any]:
    """竞态判定（纯函数）。``outcomes`` 是并发请求的结果列表。

    confirmed ：成功次数 > expected_max（单次资源被并发消费了多次）
    candidate ：成功次数 == expected_max 但响应体彼此不一致（可疑，不足以定论）
    refuted   ：成功次数 <= expected_max 且该失败的都失败了
    """
    successes = [o for o in outcomes if 200 <= int(o.get("status") or 0) < 300]
    errors = [o for o in outcomes if o.get("error")]
    bodies = {_snippet(o.get("body") or "") for o in successes}
    detail = {"attempts": len(outcomes), "successes": len(successes),
              "expected_max": expected_max,
              "statuses": sorted({int(o.get("status") or 0) for o in outcomes})}
    if len(successes) > expected_max:
        return {
            "verdict": "confirmed",
            "reason": (
                f"并发 {len(outcomes)} 次请求里 {len(successes)} 次成功（上限 {expected_max}）："
                "单次资源被重复消费，读-改-写之间没有原子性"
            ),
            "evidence": {"successes": len(successes),
                         "distinct_bodies": len(bodies),
                         "samples": [_snippet(o.get("body") or "") for o in successes[:3]]},
            **detail,
        }
    if len(successes) == expected_max and len(bodies) > 1 and len(successes) > 1:
        return {
            "verdict": "candidate",
            "reason": (
                f"成功次数等于上限（{len(successes)}），但成功响应内容不一致（{len(bodies)} 种），"
                "可能有部分副作用需要人工核对"
            ),
            "evidence": {"samples": [_snippet(o.get("body") or "") for o in successes[:3]]},
            **detail,
        }
    if errors and not successes:
        return {
            "verdict": "refuted",
            "reason": f"{len(errors)} 次并发请求全部发不出去（{errors[0].get('error')}），未形成有效竞态",
            "evidence": {"errors": [e.get("error") for e in errors[:3]]},
            **detail,
        }
    return {
        "verdict": "refuted",
        "reason": (
            f"并发 {len(outcomes)} 次只有 {len(successes)} 次成功（上限 {expected_max}），"
            "其余被拒；未观察到重复消费"
        ),
        "evidence": {"samples": [_snippet(o.get("body") or "") for o in successes[:3]]},
        **detail,
    }


async def race_probe(args: dict, user_id: int = 0, task_id: str = "") -> dict:
    url = _with_variant(_guard(args.get("url")), args.get("variant"))
    method = str(args.get("method") or "POST").upper()
    json_body = args.get("json") if isinstance(args.get("json"), dict) else None
    concurrency = max(2, min(int(args.get("concurrency") or 8), MAX_CONCURRENCY))
    expected_max = int(args.get("expected_max") or 1)
    headers = _headers(args.get("headers"))
    rounds = max(1, min(int(args.get("rounds") or 1), 5))

    best: list[dict[str, Any]] = []
    async with httpx.AsyncClient(timeout=RACE_TIMEOUT, trust_env=False,
                                 follow_redirects=False) as client:
        for _ in range(rounds):
            async def fire() -> dict[str, Any]:
                try:
                    resp = await client.request(method, url, headers=headers, json=json_body)
                    return {"status": resp.status_code,
                            "body": _snippet(_json(resp) or resp.text)}
                except (httpx.HTTPError, ValueError, PermissionError) as exc:
                    return {"status": 0, "body": "", "error": f"{type(exc).__name__}: {exc}"}

            outcomes = await asyncio.gather(*(fire() for _ in range(concurrency)))
            if sum(1 for o in outcomes if 200 <= int(o.get("status") or 0) < 300) > expected_max:
                best = list(outcomes)
                break
            if not best:
                best = list(outcomes)

    verdict = judge_race(best, expected_max=expected_max)
    return {
        "ok": True,
        "tool": "race_probe",
        "url": url,
        "verdict": verdict["verdict"],
        "reason": verdict["reason"],
        "evidence": verdict["evidence"],
        "successes": verdict["successes"],
        "attempts": verdict["attempts"],
        "statuses": verdict["statuses"],
    }


# ---------------------------------------------------------------------------
# 金额 / 数量篡改
# ---------------------------------------------------------------------------


def amount_variants(base: dict[str, Any]) -> list[dict[str, Any]]:
    """固定 8 条金额/数量篡改变体（顺序稳定）。

    ``invalid`` 表示“这个输入本身就不该被接受”（负单价/负数量/分数数量），
    ``tamper`` 表示“试图让客户端金额与服务端重算结果脱钩”（total 覆盖）。
    """
    return [
        {"id": "A1_negative_price", "patch": {"price": -1}, "label": "单价 -1", "invalid": True},
        {"id": "A2_zero_price", "patch": {"price": 0}, "label": "单价 0", "invalid": True},
        {"id": "A3_negative_qty", "patch": {"qty": -5}, "label": "数量 -5", "invalid": True},
        {"id": "A4_huge_qty", "patch": {"qty": 999999}, "label": "数量 999999"},
        {"id": "A5_total_override", "patch": {"total": 0.01}, "label": "总价改成 0.01",
         "tamper": True},
        {"id": "A6_total_zero", "patch": {"total": 0}, "label": "总价改成 0", "tamper": True},
        {"id": "A7_string_price", "patch": {"price": "0.01"}, "label": "单价传字符串 0.01"},
        {"id": "A8_float_qty", "patch": {"qty": 0.001}, "label": "数量 0.001", "invalid": True},
    ]


def _as_float(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def judge_amount_tamper(outcomes: list[dict[str, Any]]) -> dict[str, Any]:
    """金额篡改判定（纯函数）。

    confirmed ：非法输入（负单价/负数量/分数数量）被 2xx 接受，**或**
                客户端 total 覆盖被接受且回包金额 != 服务端应有金额
    candidate ：有 2xx 但没有可比对的金额字段
    refuted   ：非法输入全部 4xx，且 total 覆盖被重算/拒绝
    """
    invalid_accepted, tampered, no_amount, rejected = [], [], [], []
    for item in outcomes:
        status = int(item.get("status") or 0)
        accepted = 200 <= status < 300
        if not accepted:
            rejected.append(item)
            continue
        got = _as_float(item.get("response_total"))
        expected = _as_float(item.get("expected_total"))
        if item.get("invalid"):
            invalid_accepted.append(item)
            continue
        if item.get("tamper"):
            if got is None or expected is None:
                no_amount.append(item)
            elif abs(got - expected) > 0.01:
                tampered.append({**item, "delta": round(got - expected, 4)})
            else:
                rejected.append({**item, "note": "服务端重算后金额正确"})
            continue
        rejected.append(item)

    if invalid_accepted:
        hit = invalid_accepted[0]
        return {
            "verdict": "confirmed",
            "reason": (
                f"{hit.get('id')}（{hit.get('label')}）被接受（{hit.get('status')}）："
                "服务端没有校验价格/数量的合法范围，负数与分数会直接进入结算"
            ),
            "evidence": {"id": hit.get("id"), "status": hit.get("status"),
                         "snippet": _snippet(hit.get("body") or "")},
            "confirmed_variants": [o.get("id") for o in invalid_accepted],
        }
    if tampered:
        hit = tampered[0]
        return {
            "verdict": "confirmed",
            "reason": (
                f"{hit.get('id')}（{hit.get('label')}）被接受：回包金额 {hit.get('response_total')}，"
                f"服务端应有 {hit.get('expected_total')}，相差 {hit.get('delta')}；"
                "服务端信任了客户端金额"
            ),
            "evidence": {"id": hit.get("id"), "status": hit.get("status"),
                         "response_total": hit.get("response_total"),
                         "snippet": _snippet(hit.get("body") or "")},
            "confirmed_variants": [o.get("id") for o in tampered],
        }
    if no_amount:
        hit = no_amount[0]
        return {
            "verdict": "candidate",
            "reason": (
                f"{hit.get('id')} 被接受但回包里没有可比对的金额字段；需要人工核对实际结算金额"
            ),
            "evidence": {"id": hit.get("id"), "snippet": _snippet(hit.get("body") or "")},
            "confirmed_variants": [],
        }
    return {
        "verdict": "refuted",
        "reason": (
            f"{len(outcomes)} 条篡改变体全部被拒或服务端重算后金额正确（{len(rejected)} 条），"
            "未发现金额/数量篡改"
        ),
        "evidence": {"statuses": {str(o.get("id")): o.get("status") for o in outcomes}},
        "confirmed_variants": [],
    }


async def amount_tamper_probe(args: dict, user_id: int = 0, task_id: str = "") -> dict:
    url = _with_variant(_guard(args.get("url")), args.get("variant"))
    base = args.get("json") if isinstance(args.get("json"), dict) else {}
    total_field = str(args.get("total_field") or "total")
    amount_field = str(args.get("amount_field") or "total")
    price_field = str(args.get("price_field") or "price")
    qty_field = str(args.get("qty_field") or "qty")
    headers = _headers(args.get("headers"))

    seed = dict(base)
    seed.setdefault(price_field, 100)
    seed.setdefault(qty_field, 1)

    outcomes: list[dict[str, Any]] = []
    async with httpx.AsyncClient(timeout=TIMEOUT, trust_env=False,
                                 follow_redirects=False) as client:
        for variant in amount_variants(seed):
            payload = dict(seed)
            patched = {"price": seed.get(price_field), "qty": seed.get(qty_field)}
            for key, value in variant["patch"].items():
                mapped = total_field if key == "total" else (
                    price_field if key == "price" else qty_field if key == "qty" else key)
                payload[mapped] = value
                if key in ("price", "qty"):
                    patched[key] = value
            expected = _as_float(patched["price"]) or 0.0
            expected *= _as_float(patched["qty"]) or 0.0
            record = {"id": variant["id"], "label": variant["label"], "status": 0,
                      "response_total": None, "expected_total": round(expected, 2),
                      "invalid": bool(variant.get("invalid")),
                      "tamper": bool(variant.get("tamper")), "body": "", "error": ""}
            try:
                resp = await client.post(url, headers=headers, json=payload)
                body = _json(resp)
                record["status"] = resp.status_code
                record["body"] = json.dumps(body, ensure_ascii=False) if body else resp.text
                record["response_total"] = _pick(body, amount_field, "amount", "total", "price")
            except (httpx.HTTPError, ValueError, PermissionError) as exc:
                record["error"] = f"{type(exc).__name__}: {exc}"
            outcomes.append(record)

    verdict = judge_amount_tamper(outcomes)
    return {
        "ok": True,
        "tool": "amount_tamper_probe",
        "url": url,
        "verdict": verdict["verdict"],
        "reason": verdict["reason"],
        "evidence": verdict["evidence"],
        "confirmed_variants": verdict.get("confirmed_variants", []),
        "variants": [{k: o.get(k) for k in
                      ("id", "label", "status", "response_total", "expected_total", "error")}
                     for o in outcomes],
    }


# ---------------------------------------------------------------------------
# 幂等绕过
# ---------------------------------------------------------------------------


def judge_idempotency(outcomes: list[dict[str, Any]], expected_effects: int = 1) -> dict[str, Any]:
    """幂等判定（纯函数）。

    confirmed ：同一幂等键重复提交产生了**多于一份**副作用（余额变化 ×N / 两次都 200）
    refuted   ：第二次被 409/429 拒绝，或成功但副作用只有一份
    candidate ：两次都成功但拿不到副作用字段（无法证明重复扣款）
    """
    successes = [o for o in outcomes if 200 <= int(o.get("status") or 0) < 300]
    markers = [o.get("effect_marker") for o in outcomes if o.get("effect_marker") is not None]
    distinct = {json.dumps(m, sort_keys=True, default=str) for m in markers}
    effect_count = len(distinct) if markers else 0
    if markers and effect_count > expected_effects:
        return {
            "verdict": "confirmed",
            "reason": (
                f"同一幂等键重复提交产生了 {effect_count} 种不同的副作用结果"
                f"（上限 {expected_effects}）：服务端没有按幂等键去重"
            ),
            "evidence": {"effects": markers,
                         "statuses": [o.get("status") for o in outcomes]},
            "effect_count": effect_count,
        }
    if len(successes) > 1 and not markers:
        return {
            "verdict": "candidate",
            "reason": (
                f"重复提交两次都返回 {[o.get('status') for o in successes]}，"
                "但响应里没有余额/流水等副作用字段，无法证明是否重复执行"
            ),
            "evidence": {"samples": [_snippet(o.get("body") or "") for o in successes[:2]]},
            "effect_count": 0,
        }
    if not successes:
        return {
            "verdict": "refuted",
            "reason": f"两次提交都失败（{[o.get('status') for o in outcomes]}），没有形成幂等绕过条件",
            "evidence": {"statuses": [o.get("status") for o in outcomes]},
            "effect_count": 0,
        }
    return {
        "verdict": "refuted",
        "reason": (
            f"重复提交只有 {effect_count} 种副作用结果（成功 {len(successes)} 次，"
            f"状态 {[o.get('status') for o in outcomes]}）：幂等键生效"
        ),
        "evidence": {"statuses": [o.get("status") for o in outcomes],
                     "samples": [_snippet(o.get("body") or "") for o in successes[:2]]},
        "effect_count": effect_count,
    }


async def idempotency_probe(args: dict, user_id: int = 0, task_id: str = "") -> dict:
    url = _with_variant(_guard(args.get("url")), args.get("variant"))
    key_header = str(args.get("key_header") or "Idempotency-Key")
    key = str(args.get("key") or f"aias-{secrets.token_hex(8)}")
    json_body = args.get("json") if isinstance(args.get("json"), dict) else None
    mutate = args.get("mutate") if isinstance(args.get("mutate"), dict) else None
    attempts = max(2, min(int(args.get("attempts") or 2), 5))
    effect_field = str(args.get("effect_field") or "balance")
    headers = _headers(args.get("headers"))

    outcomes: list[dict[str, Any]] = []
    async with httpx.AsyncClient(timeout=TIMEOUT, trust_env=False,
                                 follow_redirects=False) as client:
        for index in range(attempts):
            body = dict(json_body or {})
            if index > 0 and mutate:
                body.update(mutate)
            record = {"attempt": index + 1, "status": 0, "body": "", "effect_marker": None,
                      "error": ""}
            try:
                resp = await client.request(
                    "POST", url, headers={**headers, key_header: key}, json=body or None)
                payload = _json(resp)
                record["status"] = resp.status_code
                record["body"] = json.dumps(payload, ensure_ascii=False) if payload else resp.text
                marker = _pick(payload, effect_field, "balance", "remaining", "count", "id")
                record["effect_marker"] = marker
            except (httpx.HTTPError, ValueError, PermissionError) as exc:
                record["error"] = f"{type(exc).__name__}: {exc}"
            outcomes.append(record)

    verdict = judge_idempotency(outcomes, expected_effects=1)
    return {
        "ok": True,
        "tool": "idempotency_probe",
        "url": url,
        "idempotency_key": key,
        "verdict": verdict["verdict"],
        "reason": verdict["reason"],
        "evidence": verdict["evidence"],
        "effect_count": verdict.get("effect_count"),
        "attempts": [{k: o.get(k) for k in ("attempt", "status", "effect_marker", "error")}
                     for o in outcomes],
    }


# ---------------------------------------------------------------------------
# 导出
# ---------------------------------------------------------------------------

LOGIC_TOOL_SCHEMAS = [
    {"type": "function", "function": {
        "name": "state_space_probe",
        "description": (
            "Replay a declared business flow (create/pay/ship/refund style) and judge the "
            "state space: steps marked expect=reject that the server accepts mean an illegal "
            "transition (confirmed). Returns the observed state graph and a reason."
        ),
        "parameters": {"type": "object", "properties": {
            "url": {"type": "string", "description": "Base URL (steps may override)"},
            "steps": {"type": "array", "items": {"type": "object"}, "description": (
                "Ordered steps: {label, method, url, json|params, expect: ok|reject, before}")},
            "state_field": {"type": "string", "description": "Response field holding the state"},
            "initial_state": {"type": "string", "description": "State before step 1"},
            "headers": {"type": "object", "additionalProperties": {"type": "string"}},
            "variant": {"type": "string", "enum": ["a", "b"]},
            "timeout": {"type": "number"},
        }, "required": ["steps"]}}},
    {"type": "function", "function": {
        "name": "race_probe",
        "description": (
            "Fire N identical requests concurrently and judge whether a single-use resource "
            "was consumed more than expected_max times (race condition). confirmed needs "
            "successes > expected_max. Always returns a reason."
        ),
        "parameters": {"type": "object", "properties": {
            "url": {"type": "string"},
            "method": {"type": "string", "enum": ["POST", "PUT", "PATCH", "GET"]},
            "json": {"type": "object"},
            "concurrency": {"type": "number", "description": "2-32, default 8"},
            "expected_max": {"type": "number", "description": "Allowed successes, default 1"},
            "rounds": {"type": "number", "description": "Retry rounds, default 1"},
            "headers": {"type": "object", "additionalProperties": {"type": "string"}},
            "variant": {"type": "string", "enum": ["a", "b"]},
        }, "required": ["url"]}}},
    {"type": "function", "function": {
        "name": "amount_tamper_probe",
        "description": (
            "Submit order/withdraw payloads with 8 tampered price/quantity/total variants "
            "(negative, zero, huge, client-side total override, string/float coercion) and "
            "judge whether the server trusted them. confirmed needs an accepted tampered "
            "amount in the response."
        ),
        "parameters": {"type": "object", "properties": {
            "url": {"type": "string"},
            "json": {"type": "object", "description": "Baseline payload (price/qty/...)"},
            "price_field": {"type": "string", "description": "Default price"},
            "qty_field": {"type": "string", "description": "Default qty"},
            "total_field": {"type": "string", "description": "Client-supplied total, default total"},
            "amount_field": {"type": "string", "description": "Response amount field"},
            "headers": {"type": "object", "additionalProperties": {"type": "string"}},
            "variant": {"type": "string", "enum": ["a", "b"]},
        }, "required": ["url"]}}},
    {"type": "function", "function": {
        "name": "idempotency_probe",
        "description": (
            "Replay the same request with the same Idempotency-Key (optionally mutating the "
            "body) and judge whether the operation executed more than once. confirmed needs "
            "multiple side effects (balance/count changes). Always returns a reason."
        ),
        "parameters": {"type": "object", "properties": {
            "url": {"type": "string"},
            "json": {"type": "object"},
            "key_header": {"type": "string", "description": "Default Idempotency-Key"},
            "key": {"type": "string", "description": "Fixed key (random by default)"},
            "mutate": {"type": "object", "description": "Body patch for attempt >= 2"},
            "attempts": {"type": "number", "description": "2-5, default 2"},
            "effect_field": {"type": "string", "description": "Response field proving effect"},
            "headers": {"type": "object", "additionalProperties": {"type": "string"}},
            "variant": {"type": "string", "enum": ["a", "b"]},
        }, "required": ["url"]}}},
]

LOGIC_HANDLERS = {
    "state_space_probe": state_space_probe,
    "race_probe": race_probe,
    "amount_tamper_probe": amount_tamper_probe,
    "idempotency_probe": idempotency_probe,
}
