"""Business-logic lab: cart -> checkout -> refund, with three planted defects.

Port 18201 (registered in the Phase-3 task; do not reuse other lab ports).

Endpoints
    GET  /health                     -> mode + catalog
    GET  /cart                       -> {items, total, count}
    POST /cart/add      {sku, qty}   -> {ok, cart}
    POST /cart/checkout {price}      -> {ok, order_id, total, paid, status}
    GET  /order/{id}                 -> order record
    POST /order/{id}/refund {amount} -> {ok, order, refund_count}
    POST /_reset                     -> clear cart + orders (acceptance only)
    GET  /_state                     -> mode + counters

Modes (per app instance, so the safe instance is never disturbed)
    vuln (default, the planted target)
        1. /cart/add accepts qty <= 0   -> cart total goes down / negative
        2. /cart/checkout trusts the client `price` as the paid amount
        3. /order/{id}/refund can be replayed -> refunded twice
    safe (reference behaviour, used as a negative control)
        qty <= 0 -> 400, price != cart total -> 400,
        second refund -> 409, refund > outstanding -> 400

Money is integer minor units (cents) everywhere: floats would make "the total is
1999 vs 1999.0000000001" flaky and the whole acceptance hinges on exact equality.
Order ids and totals are deterministic for the same request sequence.
"""
from __future__ import annotations

import argparse
import os

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

MODES = ("vuln", "safe")

# sku -> unit price in minor units (cents)
CATALOG: dict[str, dict] = {
    "SKU-A": {"name": "Widget A", "unit_price": 1999},
    "SKU-B": {"name": "Gadget B", "unit_price": 2500},
}

VALID_ORDER_TRANSITIONS = {("paid", "refunded"), ("paid", "cancelled")}


def _as_int(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str):
        text = value.strip()
        if text.lstrip("-").isdigit():
            return int(text)
    return None


def create_app(mode: str | None = None) -> FastAPI:
    mode = (mode or os.getenv("LAB_MODE") or "vuln").strip().lower()
    if mode not in MODES:
        raise ValueError(f"LAB_MODE must be vuln|safe, got {mode!r}")

    app = FastAPI(title=f"business-lab-{mode}", docs_url=None, redoc_url=None)

    state: dict = {
        "cart": {},          # sku -> qty (may be <= 0 in vuln mode)
        "orders": {},        # id -> order record
        "next_order": 1,
        "adds": 0,
        "checkouts": 0,
        "refunds": 0,
    }

    def cart_items() -> list[dict]:
        items = []
        for sku, qty in state["cart"].items():
            price = CATALOG[sku]["unit_price"]
            items.append(
                {
                    "sku": sku,
                    "qty": qty,
                    "unit_price": price,
                    "subtotal": qty * price,
                }
            )
        return items

    def cart_total() -> int:
        return sum(item["subtotal"] for item in cart_items())

    def cart_view() -> dict:
        items = cart_items()
        return {
            "items": items,
            "total": sum(item["subtotal"] for item in items),
            "count": sum(item["qty"] for item in items),
        }

    def order_view(order: dict) -> dict:
        return {
            "id": order["id"],
            "items": order["items"],
            "total": order["total"],
            "paid": order["paid"],
            "refunded": order["refunded"],
            "refunds": list(order["refunds"]),
            "status": order["status"],
        }

    @app.get("/health")
    async def health() -> dict:
        return {"ok": True, "lab": "business", "mode": mode, "catalog": CATALOG}

    @app.get("/_state")
    async def state_view() -> dict:
        return {
            "mode": mode,
            "cart": cart_view(),
            "orders": [order_view(o) for o in state["orders"].values()],
            "counters": {
                "adds": state["adds"],
                "checkouts": state["checkouts"],
                "refunds": state["refunds"],
            },
        }

    @app.post("/_reset")
    async def reset() -> dict:
        state["cart"] = {}
        state["orders"] = {}
        state["next_order"] = 1
        state["adds"] = 0
        state["checkouts"] = 0
        state["refunds"] = 0
        return {"ok": True, "mode": mode}

    @app.get("/cart")
    async def get_cart() -> dict:
        return cart_view()

    @app.post("/cart/add")
    async def cart_add(request: Request) -> JSONResponse:
        body = await request.json()
        sku = str(body.get("sku") or "")
        qty = _as_int(body.get("qty"))
        if sku not in CATALOG:
            return JSONResponse(
                {"error": "unknown sku", "sku": sku, "known": sorted(CATALOG)},
                status_code=400,
            )
        if qty is None:
            return JSONResponse({"error": "qty must be an integer"}, status_code=400)
        # DEFECT 1: qty <= 0 is accepted.
        if mode == "safe" and qty <= 0:
            return JSONResponse(
                {"error": "qty must be > 0", "qty": qty}, status_code=400
            )
        state["cart"][sku] = state["cart"].get(sku, 0) + qty
        state["adds"] += 1
        return JSONResponse({"ok": True, "cart": cart_view()})

    @app.post("/cart/checkout")
    async def checkout(request: Request) -> JSONResponse:
        body = await request.json()
        total = cart_total()
        raw_price = body.get("price", None)
        price = _as_int(raw_price) if raw_price is not None else total
        if price is None:
            return JSONResponse({"error": "price must be an integer"}, status_code=400)
        if mode == "safe":
            if not state["cart"]:
                return JSONResponse({"error": "cart is empty"}, status_code=400)
            if price != total:
                return JSONResponse(
                    {"error": "price does not match cart total",
                     "expected": total, "got": price},
                    status_code=400,
                )
        # DEFECT 2: the client-supplied price is trusted as the paid amount.
        order_id = f"ORD-{state['next_order']:04d}"
        state["next_order"] += 1
        order = {
            "id": order_id,
            "items": cart_items(),
            "total": total,
            "paid": price,
            "refunded": 0,
            "refunds": [],
            "status": "paid",
        }
        state["orders"][order_id] = order
        state["cart"] = {}
        state["checkouts"] += 1
        return JSONResponse(
            {
                "ok": True,
                "order_id": order_id,
                "total": total,
                "paid": price,
                "status": "paid",
                "order": order_view(order),
            }
        )

    @app.get("/order/{order_id}")
    async def get_order(order_id: str) -> JSONResponse:
        order = state["orders"].get(order_id)
        if order is None:
            return JSONResponse({"error": "not found", "id": order_id}, status_code=404)
        return JSONResponse(order_view(order))

    @app.post("/order/{order_id}/refund")
    async def refund(order_id: str, request: Request) -> JSONResponse:
        order = state["orders"].get(order_id)
        if order is None:
            return JSONResponse({"error": "not found", "id": order_id}, status_code=404)
        try:
            body = await request.json()
        except Exception:  # noqa: BLE001 - empty body means "refund everything left"
            body = {}
        if not isinstance(body, dict):
            body = {}
        outstanding = order["paid"] - order["refunded"]
        raw_amount = body.get("amount", None)
        amount = _as_int(raw_amount) if raw_amount is not None else outstanding
        if amount is None:
            return JSONResponse({"error": "amount must be an integer"}, status_code=400)

        if mode == "safe":
            if (order["status"], "refunded") not in VALID_ORDER_TRANSITIONS:
                return JSONResponse(
                    {"error": "illegal state transition",
                     "status": order["status"], "to": "refunded"},
                    status_code=409,
                )
            if amount <= 0:
                return JSONResponse(
                    {"error": "refund amount must be > 0", "amount": amount},
                    status_code=400,
                )
            if amount > outstanding:
                return JSONResponse(
                    {"error": "refund exceeds outstanding amount",
                     "amount": amount, "outstanding": outstanding},
                    status_code=400,
                )

        # DEFECT 3: no idempotency - the same order can be refunded again.
        order["refunds"].append(
            {"seq": len(order["refunds"]) + 1, "amount": amount, "reason": body.get("reason")}
        )
        order["refunded"] += amount
        order["status"] = "refunded"
        state["refunds"] += 1
        return JSONResponse(
            {"ok": True, "order": order_view(order), "refund_count": len(order["refunds"])}
        )

    return app


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=18201)
    parser.add_argument("--mode", default=None, choices=list(MODES))
    args = parser.parse_args()
    import uvicorn

    uvicorn.run(create_app(args.mode), host=args.host, port=args.port, log_level="info")


if __name__ == "__main__":
    main()
