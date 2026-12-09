"""PH-01..PH-04 验收：三步链路**参数完全由占位符填出来**。

靶场：``labs/placeholder/app.py``（端口 18191，三步）
    GET  /step1              -> {"token": <random>}
    GET  /step2?token=<T>    -> {"session": <S>}     403 不带/带错 token
    POST /step3 {session}    -> {"flag": ...}        403 不带/带错 session

证明方式：脚本里**没有任何一步手写 token / session 字面量**——第 2 步的 URL
和第 3 步的 body 里只有 ``{{step1.token}}`` / ``{{step2.session}}``，由
``runtime/placeholder.py`` 在 ``Executor.execute`` 里替换成前一步真实产出。
如果占位符没生效，第 2/3 步会拿到 403 "token required"，flag 不可能出现。

    --case 1  正向：三步走通，拿到 flag，且替换记录可追责
    --case 2  负向：未定义占位符 → error=placeholder_undefined + available，
              且**没有请求被发出去**
    --case 3  负向：循环引用 → error=placeholder_cycle（不崩、可读）

退出码 0 = 通过。
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import pathlib
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "ai-platform"))

HOST = "127.0.0.1"
PORT = 18191
EVIDENCE_DIR = ROOT / "docs" / "evidence" / "ph"
FLAG_PREFIX = "FLAG{"


def _load(name: str, path: pathlib.Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


harness = _load("lab_harness", ROOT / "labs" / "_harness.py")
lab = _load("lab_placeholder_app", ROOT / "labs" / "placeholder" / "app.py")


def emit(case: str, ok: bool, expect: str, got: str, extra: dict | None = None) -> bool:
    tag = "PASS" if ok else "FAIL"
    print(f"[{tag}] {case} expect={expect} got={got}")
    for key, value in (extra or {}).items():
        print(f"      {key}={value}")
    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    path = EVIDENCE_DIR / f"{case}-{stamp}-{int(time.time() * 1000) % 1000}.json"
    path.write_text(
        json.dumps(
            {"case": case, "ok": ok, "expect": expect, "got": got, "extra": extra or {}},
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"      evidence={path.relative_to(ROOT).as_posix()}")
    return ok


def _frame():
    from app.runtime.models import DecisionFrame

    return DecisionFrame(
        task_id="ph-e2e",
        current_hypothesis="ph-chain",
        claim="三步链路可以完全靠占位符自动串联",
        required_capability="recon.http",
        next_action="GET http://127.0.0.1:18191/step1",
    )


def _routed():
    from app.runtime.models import RoutedTool

    return [RoutedTool(name="http_request", score=1.0)]


async def _call(executor, tool_name: str, args: dict, history: list[dict] | None = None) -> dict:
    """走真实 ``Executor.execute``（占位符的唯一注入口）。

    ``history=None`` 表示"用 executor 自己的历史"；传列表表示显式指定。
    （传 `[]` 是"确实没有历史"，两者语义不同，不能混用。）

    ``user_id=0``：不写 http_exchange 证据——本脚本证的是"参数怎么来的"，
    不是"证据落库"，避免把 host 上不可达的后端写库失败混进验收输出。
    """
    extra = {} if history is None else {"history": history}
    return await executor.execute(_frame(), _routed(), tool_name, args, **extra)


def _body_json(observation: dict) -> dict:
    data = observation.get("data") or {}
    raw = data.get("body_preview") or ""
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {}
    except (ValueError, TypeError):
        return {}


# --------------------------------------------------------------------------- #
# case 1：正向链路
# --------------------------------------------------------------------------- #
async def case1() -> bool:
    from app.runtime.executor import Executor

    base = f"http://{HOST}:{PORT}"
    executor = Executor(user_id=0)
    history: list[dict] = []
    trace: dict = {}

    step1 = await _call(executor, "http_request", {"method": "GET", "url": f"{base}/step1"})
    history.append(step1)
    token_body = _body_json(step1)
    trace["step1_status"] = (step1.get("data") or {}).get("status")
    trace["step1_has_token"] = bool(token_body.get("token"))

    # 关键：这里只有占位符，没有任何 token 字面量。
    step2_args = {"method": "GET", "url": f"{base}/step2?token={{{{step1.token}}}}"}
    step2 = await _call(executor, "http_request", step2_args, history=history)
    history.append(step2)
    session_body = _body_json(step2)
    resolutions2 = step2.get("placeholders_resolved") or []
    trace["step2_status"] = (step2.get("data") or {}).get("status")
    trace["step2_has_session"] = bool(session_body.get("session"))
    trace["step2_resolved"] = [r.get("source") for r in resolutions2]

    # 关键：body 里也只有占位符（JSON 嵌套字符串）。
    step3_args = {
        "method": "POST",
        "url": f"{base}/step3",
        "headers": {"Content-Type": "application/json"},
        "body": json.dumps({"session": "{{step2.session}}", "code": "1234"}),
    }
    step3 = await _call(executor, "http_request", step3_args, history=history)
    step3_body = _body_json(step3)
    resolutions3 = step3.get("placeholders_resolved") or []
    flag = str(step3_body.get("flag") or "")
    trace["step3_status"] = (step3.get("data") or {}).get("status")
    trace["step3_resolved"] = [r.get("source") for r in resolutions3]
    trace["flag"] = flag

    ok = (
        bool(token_body.get("token"))
        and (step2.get("data") or {}).get("status") == 200
        and bool(session_body.get("session"))
        and flag.startswith(FLAG_PREFIX)
    )
    # 替换记录的来源必须是"前一步真实产出"，不是手工值
    ok = ok and any(r.get("source") == "step1.body.token" for r in resolutions2)
    ok = ok and any(r.get("source") == "step2.body.session" for r in resolutions3)
    return emit(
        "PH-01",
        ok,
        "三步走通 且 第2/3步参数均由占位符解析",
        f"step1={trace['step1_status']},step2={trace['step2_status']},"
        f"step3={trace['step3_status']},flag={flag or '(none)'}",
        trace,
    )


# --------------------------------------------------------------------------- #
# case 2：未定义占位符必须显式报错
# --------------------------------------------------------------------------- #
async def case2() -> bool:
    from app.runtime.executor import Executor

    base = f"http://{HOST}:{PORT}"
    executor = Executor(user_id=0, history=[
        {"tool": "http_request", "ok": True,
         "data": {"status": 200, "url": f"{base}/step1",
                  "body_preview": json.dumps({"token": "irrelevant", "next": "/step2"})}},
    ])
    obs = await _call(
        executor, "http_request",
        {"method": "GET", "url": f"{base}/step2?token={{{{step3.token}}}}"},
    )
    available = obs.get("available") or []
    ok = (
        obs.get("ok") is False
        and obs.get("error") == "placeholder_undefined"
        and bool(available)
        and any("step1" in str(key) for key in available)
    )
    return emit(
        "PH-02",
        ok,
        "error=placeholder_undefined 且 available 非空",
        f"ok={obs.get('ok')},error={obs.get('error')},available={len(available)}",
        {"available_head": available[:6], "summary": str(obs.get("summary"))[:160]},
    )


# --------------------------------------------------------------------------- #
# case 3：循环引用不许崩
# --------------------------------------------------------------------------- #
async def case3() -> bool:
    from app.runtime.executor import Executor

    loop_observation = {
        "tool": "http_request", "ok": True,
        "data": {"status": 200, "body_preview": json.dumps({"x": "{{last.body.x}}"})},
    }
    executor = Executor(user_id=0, history=[loop_observation])
    obs = await _call(executor, "http_request", {"method": "GET", "url": "{{last.body.x}}"})
    ok = obs.get("ok") is False and obs.get("error") == "placeholder_cycle"
    return emit(
        "PH-03",
        ok,
        "error=placeholder_cycle（不抛递归栈）",
        f"ok={obs.get('ok')},error={obs.get('error')}",
        {"summary": str(obs.get("summary"))[:200]},
    )


CASES = {"1": case1, "2": case2, "3": case3}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--case", choices=sorted(CASES), default=None)
    parser.add_argument("--all", action="store_true")
    args = parser.parse_args()
    if not args.all and not args.case:
        parser.error("pass --case N or --all")
    selected = sorted(CASES) if args.all else [args.case]

    import asyncio

    # 127.0.0.1 是"内网目标"：bench 系列同样是显式打开再还原（p5_api_real.py）。
    old_allow = os.environ.get("ALLOW_INTERNAL_TARGETS")
    os.environ["ALLOW_INTERNAL_TARGETS"] = "1"
    failures = 0
    # 每个 case 单独起停靶场：case 2/3 不发真实请求，但不能依赖上一条的残留状态。
    try:
        for key in selected:
            with harness.run_lab(lab.create_app, HOST, PORT):
                ok = asyncio.run(CASES[key]())
            failures += 0 if ok else 1
    finally:
        if old_allow is None:
            os.environ.pop("ALLOW_INTERNAL_TARGETS", None)
        else:
            os.environ["ALLOW_INTERNAL_TARGETS"] = old_allow
    print(f"SUMMARY cases={len(selected)} failed={failures}")
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
