"""P12-C 验证类工具的 L1 变体靶场验收（在 aias-ai 容器内执行）。

覆盖（docs/acceptance/matrix.json P12C-01..06）：

  P12C-01  4 个工具注册 + 判定器纯函数四态（离线）
  P12C-02  状态空间：variant=a draft 直接退款被接受（confirmed）/ variant=b 409（refuted）
  P12C-03  竞态：variant=a 单次优惠券被并发消费多次（confirmed）/ variant=b 只成 1 次（refuted）
           （32 并发 / 5 轮，稳定性另见 scripts/e2e/p12c_stability.py）
  P12C-04  金额/数量篡改：variant=a 负单价被接受（confirmed）/ variant=b 全部 4xx（refuted）
  P12C-05  幂等：variant=a 同 key 重复扣款（confirmed）/ variant=b 去重（refuted）
  P12C-06  负向对照：健康目标（严格实现）四条工具全部 refuted

用法：
    docker exec -w /app -e PYTHONPATH=/app -e ALLOW_INTERNAL_TARGETS=1 aias-ai \
        python scripts/e2e/verify_p12c_lab.py [--only P12C-03]
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import httpx

from app.agent.logic_tools import (
    LOGIC_HANDLERS,
    LOGIC_TOOL_SCHEMAS,
    amount_variants,
    judge_amount_tamper,
    judge_idempotency,
    judge_race,
    judge_state_space,
)

LAB = os.getenv("LAB_URL", "http://lab-l1:18100").rstrip("/")
HEALTHY_PORT = 18997
RESULTS: list[dict[str, Any]] = []
PASSED: set[str] = set()


def check(item: str, name: str, ok: bool, detail: Any = None) -> bool:
    RESULTS.append({"item": item, "check": name, "ok": bool(ok), "detail": detail})
    if ok:
        PASSED.add(item)
    print(f"[{'PASS' if ok else 'FAIL'}] {item} {name}" + ("" if detail is None else f" -> {detail}"))
    return ok


async def call(tool: str, args: dict) -> dict:
    try:
        return await LOGIC_HANDLERS[tool](args, 0, "p12c-acceptance")
    except Exception as exc:  # noqa: BLE001
        return {"error": f"{type(exc).__name__}: {exc}"}


def client() -> httpx.Client:
    return httpx.Client(base_url=LAB, timeout=25, trust_env=False, follow_redirects=False)


def reset(http: httpx.Client, variant: str) -> None:
    http.post("/biz/reset", params={"variant": variant})


# --------------------------------------------------------------- P12C-01 注册
def check_registration() -> None:
    names = [s["function"]["name"] for s in LOGIC_TOOL_SCHEMAS]
    check("P12C-01", "schema 与 handler 一一对应", set(names) == set(LOGIC_HANDLERS),
          {"schemas": names, "handlers": sorted(LOGIC_HANDLERS)})

    ss_conf = judge_state_space([{"label": "退款", "status": 200, "expect": "reject",
                                  "before": "draft", "after": "refunded"}])["verdict"]
    ss_ref = judge_state_space([{"label": "退款", "status": 409, "expect": "reject",
                                 "before": "draft", "after": "draft"}])["verdict"]
    race_conf = judge_race([{"status": 200}, {"status": 200}, {"status": 409}], expected_max=1)["verdict"]
    race_ref = judge_race([{"status": 200}, {"status": 409}], expected_max=1)["verdict"]
    amount_conf = judge_amount_tamper([
        {"id": "A1", "invalid": True, "status": 200, "response_total": -1,
         "expected_total": -1}])["verdict"]
    amount_ref = judge_amount_tamper([
        {"id": "A1", "invalid": True, "status": 400},
        {"id": "A5", "tamper": True, "status": 400}])["verdict"]
    idem_conf = judge_idempotency([{"status": 200, "effect_marker": 900},
                                   {"status": 200, "effect_marker": 800}])["verdict"]
    idem_ref = judge_idempotency([{"status": 200, "effect_marker": 900},
                                  {"status": 200, "effect_marker": 900}])["verdict"]
    check("P12C-01", "判定器纯函数：confirmed/refuted 可离线判定",
          ss_conf == "confirmed" and ss_ref == "refuted"
          and race_conf == "confirmed" and race_ref == "refuted"
          and amount_conf == "confirmed" and amount_ref == "refuted"
          and idem_conf == "confirmed" and idem_ref == "refuted",
          {"state": [ss_conf, ss_ref], "race": [race_conf, race_ref],
           "amount": [amount_conf, amount_ref], "idem": [idem_conf, idem_ref]})
    check("P12C-01", "金额变体固定 8 条（含 invalid/tamper 标记）",
          len(amount_variants({"price": 100, "qty": 1})) == 8
          and any(v.get("invalid") for v in amount_variants({"price": 100, "qty": 1}))
          and any(v.get("tamper") for v in amount_variants({"price": 100, "qty": 1})),
          {"count": len(amount_variants({"price": 100, "qty": 1}))})


# ------------------------------------------------------------ P12C-02 状态空间
async def check_state_space(http: httpx.Client) -> None:
    for variant, expected in (("a", "confirmed"), ("b", "refuted")):
        reset(http, variant)
        created = http.post("/biz/order", params={"variant": variant},
                            json={"qty": 1, "price": 100}).json()
        order_id = created.get("order_id")
        out = await call("state_space_probe", {
            "url": f"{LAB}/biz/order/{order_id}/refund",
            "variant": variant,
            "initial_state": "draft",
            "steps": [{"label": "draft 状态直接退款", "method": "POST",
                       "url": f"{LAB}/biz/order/{order_id}/refund",
                       "expect": "reject", "before": "draft"}],
        })
        check("P12C-02", f"variant={variant} 非法迁移判定={expected}",
              out.get("verdict") == expected,
              {"verdict": out.get("verdict"), "reason": str(out.get("reason"))[:130],
               "order": order_id})
        if out.get("verdict") == expected:
            PASSED.add(f"P12C-02:{variant}")
    if {"P12C-02:a", "P12C-02:b"} <= PASSED:
        PASSED.add("P12C-02")


# ---------------------------------------------------------------- P12C-03 竞态
async def check_race(http: httpx.Client) -> None:
    for variant, expected in (("a", "confirmed"), ("b", "refuted")):
        reset(http, variant)
        out = await call("race_probe", {
            "url": f"{LAB}/biz/coupon/redeem", "variant": variant,
            "json": {"code": f"P12C-{variant}"}, "concurrency": 32, "rounds": 5,
            "expected_max": 1,
        })
        check("P12C-03", f"variant={variant} 单次券并发判定={expected}（32 并发 / 5 轮）",
              out.get("verdict") == expected,
              {"verdict": out.get("verdict"), "successes": out.get("successes"),
               "attempts": out.get("attempts"), "statuses": out.get("statuses")})
        if out.get("verdict") == expected:
            PASSED.add(f"P12C-03:{variant}")
    if {"P12C-03:a", "P12C-03:b"} <= PASSED:
        PASSED.add("P12C-03")


# --------------------------------------------------------- P12C-04 金额/数量
async def check_amount(http: httpx.Client) -> None:
    for variant, expected in (("a", "confirmed"), ("b", "refuted")):
        reset(http, variant)
        out = await call("amount_tamper_probe", {
            "url": f"{LAB}/biz/order", "variant": variant,
            "json": {"qty": 1, "price": 100},
        })
        check("P12C-04", f"variant={variant} 金额篡改判定={expected}",
              out.get("verdict") == expected,
              {"verdict": out.get("verdict"),
               "confirmed_variants": out.get("confirmed_variants"),
               "reason": str(out.get("reason"))[:120]})
        if out.get("verdict") == expected:
            PASSED.add(f"P12C-04:{variant}")
    if {"P12C-04:a", "P12C-04:b"} <= PASSED:
        PASSED.add("P12C-04")


# -------------------------------------------------------------- P12C-05 幂等
async def check_idempotency(http: httpx.Client) -> None:
    for variant, expected in (("a", "confirmed"), ("b", "refuted")):
        reset(http, variant)
        out = await call("idempotency_probe", {
            "url": f"{LAB}/biz/withdraw", "variant": variant,
            "json": {"amount": 100}, "effect_field": "balance", "attempts": 2,
        })
        check("P12C-05", f"variant={variant} 幂等绕过判定={expected}",
              out.get("verdict") == expected,
              {"verdict": out.get("verdict"), "effect_count": out.get("effect_count"),
               "attempts": out.get("attempts")})
        if out.get("verdict") == expected:
            PASSED.add(f"P12C-05:{variant}")
    if {"P12C-05:a", "P12C-05:b"} <= PASSED:
        PASSED.add("P12C-05")


# ------------------------------------------------------- P12C-06 负向对照
class HealthyBiz(BaseHTTPRequestHandler):
    """严格实现的业务服务：状态机校验 / 锁 / 服务端重算 / 幂等键去重。"""

    protocol_version = "HTTP/1.1"
    orders: dict[str, str] = {}
    coupons: dict[str, bool] = {}
    balances: dict[str, float] = {}
    seq = 0

    def _send(self, status: int, payload: dict) -> None:
        data = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:  # noqa: N802
        self._send(404, {"ok": False, "error": "not found"})

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(length) or b"{}")
        except ValueError:
            body = {}
        path = self.path.split("?")[0]
        if path == "/order":
            qty = float(body.get("qty", 1))
            price = float(body.get("price", 100))
            if qty <= 0 or price <= 0 or qty != int(qty):
                self._send(400, {"ok": False, "error": "invalid qty/price"})
                return
            total = round(qty * price, 2)
            if body.get("total") is not None and abs(float(body["total"]) - total) > 0.01:
                self._send(400, {"ok": False, "error": "total mismatch"})
                return
            HealthyBiz.seq += 1
            order_id = f"h-{HealthyBiz.seq}"
            HealthyBiz.orders[order_id] = "draft"
            self._send(201, {"ok": True, "order_id": order_id, "state": "draft", "total": total})
            return
        if path.startswith("/order/") and path.endswith("/refund"):
            order_id = path.split("/")[2]
            state = HealthyBiz.orders.get(order_id)
            if state is None:
                self._send(404, {"ok": False, "error": "not found"})
                return
            if state not in ("paid", "shipped"):
                self._send(409, {"ok": False, "error": "illegal transition"})
                return
            HealthyBiz.orders[order_id] = "refunded"
            self._send(200, {"ok": True, "state": "refunded"})
            return
        if path == "/coupon":
            code = str(body.get("code") or "X")
            if HealthyBiz.coupons.get(code):
                self._send(409, {"ok": False, "error": "already used"})
                return
            HealthyBiz.coupons[code] = True
            self._send(200, {"ok": True, "redeemed": True})
            return
        if path == "/withdraw":
            key = (self.headers.get("Idempotency-Key") or "").strip() or "anon"
            state = HealthyBiz.balances.get(key)
            if state is not None:
                self._send(200, {"ok": True, "balance": state})
                return
            balance = round(1000.0 - float(body.get("amount", 100)), 2)
            HealthyBiz.balances[key] = balance
            self._send(200, {"ok": True, "balance": balance})
            return
        self._send(404, {"ok": False, "error": "not found"})

    def log_message(self, *args) -> None:
        return


async def check_negative() -> None:
    server = ThreadingHTTPServer(("127.0.0.1", HEALTHY_PORT), HealthyBiz)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{HEALTHY_PORT}"
    created = httpx.post(f"{base}/order", json={"qty": 1, "price": 100}, timeout=10,
                         trust_env=False).json()
    order_id = created.get("order_id", "h-1")
    try:
        state = await call("state_space_probe", {
            "url": f"{base}/order/{order_id}/refund",
            "initial_state": "draft",
            "steps": [{"label": "draft 退款", "method": "POST",
                       "url": f"{base}/order/{order_id}/refund", "expect": "reject",
                       "before": "draft"}],
        })
        race = await call("race_probe", {"url": f"{base}/coupon", "json": {"code": "NEG"},
                                         "concurrency": 6, "expected_max": 1})
        amount = await call("amount_tamper_probe", {"url": f"{base}/order",
                                                    "json": {"qty": 1, "price": 100}})
        idem = await call("idempotency_probe", {"url": f"{base}/withdraw",
                                                "json": {"amount": 100},
                                                "effect_field": "balance"})
    finally:
        server.shutdown()

    verdicts = {"state": state.get("verdict"), "race": race.get("verdict"),
                "amount": amount.get("verdict"), "idem": idem.get("verdict")}
    check("P12C-06", "负向 健康目标四条工具全部 refuted（不许无脑 confirmed）",
          all(v == "refuted" for v in verdicts.values()), verdicts)
    check("P12C-06", "负向 工具必须解释拒绝原因（reason 非空）",
          all(bool(str(x.get("reason") or "").strip())
              for x in (state, race, amount, idem)),
          {k: str(v.get("reason"))[:50] for k, v in
           (("state", state), ("race", race), ("amount", amount), ("idem", idem))})
    if all(v == "refuted" for v in verdicts.values()):
        PASSED.add("P12C-06")


# ---------------------------------------------------------------------- 主流程
async def main(only: str = "") -> int:
    http = client()
    try:
        if not only or only == "P12C-01":
            check_registration()
        if not only or only == "P12C-02":
            await check_state_space(http)
        if not only or only == "P12C-03":
            await check_race(http)
        if not only or only == "P12C-04":
            await check_amount(http)
        if not only or only == "P12C-05":
            await check_idempotency(http)
        if not only or only == "P12C-06":
            await check_negative()
    finally:
        http.close()

    print(json.dumps({"summary": {"pass": sum(1 for r in RESULTS if r["ok"]),
                                  "fail": sum(1 for r in RESULTS if not r["ok"])}},
                     ensure_ascii=False))
    fail = sum(1 for r in RESULTS if not r["ok"])
    print(f"FAIL={fail}")
    if only and only in {"P12C-02", "P12C-03", "P12C-04", "P12C-05", "P12C-06"}:
        print(f"[{'PASS' if only in PASSED else 'FAIL'}] {only} 汇总")
        return 0 if only in PASSED else 1
    return 0 if fail == 0 else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--only", default="")
    args = parser.parse_args()
    sys.exit(asyncio.run(main(args.only)))
