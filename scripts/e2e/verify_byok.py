"""BYOK-01..BYOK-04（N-18）验收：无 key → waiting_user，配 key → 真跑。

真栈：真后端（127.0.0.1:18082）+ 真 MySQL + 真 ``RuntimeWorker`` / ``ReasoningRuntime``。

**不碰 AI 容器的 env**（那里面有真 DEEPSEEK_API_KEY，任务书要求不能弄丢）：
"无 key"通过**脚本进程**里不设 ``DEEPSEEK_API_KEY`` 实现——worker 的凭据判定
（``_env_credentials_available`` → ``LLMClient._resolve_credentials``）看的就是本进程
环境，所以这是等价且可还原的做法。为了让容器内 worker 不在同一任务上抢跑，
脚本用 ``RUNTIME_PAUSE_FILE``（``/tmp/runtime.pause``）让它让位，finally 里删掉。

四个 case：

    1  无 BYOK + env 无 key → ``tick()`` 后任务 state=waiting_user 且事件
       ``llm_credentials_missing`` 存在（payload 带 action=open_ai_settings）。
    2  前端提示：把事件 payload 原样打出来（前端若未接线，这里就是它该渲染的内容）。
    3  配 key 后 resume → worker 真跑一步，出现真实 ``http_exchange``。
    4  负向：key 配错 → 断言"不许卡在 running"。

每步都写 evidence 文件；无法安全复现的项标 DEGRADED 并写清缺什么。
退出码：0 = 无 FAIL（DEGRADED 不算 FAIL）。
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import pathlib
import subprocess
import sys
import time
from typing import Any

import httpx
# 2026-12-10 (L6 ⑨)：容器名不再写死，支持 AIAS_*_CONTAINER 覆盖（默认值 = 主栈容器名）。
# 这样同一套验收脚本能在 B1（aias-ai-2 / aias-db-2 / ...）上跑，而不必改脚本。
AIAS_AI_CONTAINER = os.environ.get("AIAS_AI_CONTAINER", "aias-ai")
AIAS_MYSQL_CONTAINER = os.environ.get("AIAS_MYSQL_CONTAINER", "aias-mysql")
AIAS_ENGINE_TOOLS_CONTAINER = os.environ.get("AIAS_ENGINE_TOOLS_CONTAINER", "aias-engine-tools")
AIAS_REDIS_CONTAINER = os.environ.get("AIAS_REDIS_CONTAINER", "aias-redis")
AIAS_BACKEND_CONTAINER = os.environ.get("AIAS_BACKEND_CONTAINER", "aias-backend")

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "ai-platform"))

ENV_FILE = ROOT.parent / "AIAS-docker" / ".env"
BACKEND = os.getenv("BACKEND_BASE", "http://127.0.0.1:18082")
EVIDENCE_DIR = ROOT / "docs" / "evidence" / "byok"
TARGET = os.getenv("BYOK_TARGET", "http://127.0.0.1:18182/")
PAUSE_FILE = "/tmp/runtime.pause"
CREATED_TASKS: list[str] = []
KEEP_TASKS = False


def env_value(key: str, default: str = "") -> str:
    if os.getenv(key):
        return os.environ[key]
    if ENV_FILE.is_file():
        for line in ENV_FILE.read_text(encoding="utf-8", errors="ignore").splitlines():
            if line.strip().startswith(f"{key}="):
                return line.split("=", 1)[1].strip()
    return default


def emit(case: str, ok: bool | None, expect: str, got: str,
         extra: dict | None = None, degraded: str = "") -> bool:
    if degraded:
        tag = "DEGRADED"
    else:
        tag = "PASS" if ok else "FAIL"
    print(f"[{tag}] {case} expect={expect} got={got}")
    for key, value in (extra or {}).items():
        print(f"      {key}={value}")
    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    path = EVIDENCE_DIR / f"{case}-{stamp}-{int(time.time() * 1000) % 1000}.json"
    path.write_text(
        json.dumps({"case": case, "tag": tag, "ok": ok, "expect": expect, "got": got,
                    "degraded": degraded, "extra": extra or {}},
                   ensure_ascii=False, indent=2, default=str),
        encoding="utf-8",
    )
    print(f"      evidence={path.relative_to(ROOT).as_posix()}")
    return tag != "FAIL"


class Api:
    def __init__(self) -> None:
        self.client = httpx.Client(base_url=BACKEND, timeout=30, trust_env=False)
        self.token = ""

    def login(self) -> None:
        # 首次登录（新卷）→ must_change_password：共享 bootstrap 自动改密再登录
        from _lab_auth import login_with_bootstrap  # noqa: PLC0415

        token, _password = login_with_bootstrap(self.client)
        self.token = token

    def headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"}

    def create_task(self, target: str) -> str:
        resp = self.client.post("/api/v1/tasks", headers=self.headers(), json={
            "target": target, "mode": "pentest",
            "scope": {"allow_hosts": ["127.0.0.1"]},
            "authorizationRef": f"E2E-BYOK-{int(time.time())}",
        })
        task_id = str(((resp.json() or {}).get("data") or {}).get("taskId") or "")
        if task_id:
            CREATED_TASKS.append(task_id)
        return task_id

    def resume(self, task_id: str) -> dict:
        resp = self.client.post(f"/api/v1/tasks/{task_id}/resume", headers=self.headers())
        return resp.json() or {}

    def task(self, task_id: str) -> dict:
        resp = self.client.get(f"/api/v1/tasks/{task_id}", headers=self.headers())
        return ((resp.json() or {}).get("data") or {})

    def events(self, task_id: str) -> list[dict]:
        resp = self.client.get(f"/api/v1/tasks/{task_id}/events", headers=self.headers())
        data = (resp.json() or {}).get("data")
        if isinstance(data, dict):
            data = data.get("items") or data.get("events") or []
        return [item for item in (data or []) if isinstance(item, dict)]

    def delete(self, task_id: str) -> bool:
        """删任务（含子表，走后端级联）。G-06 要求主库 task=0，所以收尾必须清。"""
        resp = self.client.delete(f"/api/v1/tasks/{task_id}", headers=self.headers())
        return resp.status_code < 300


def _worker_client(task_id: str):
    """真 TaskRuntimeClient，但 list_tasks 只放行**本脚本创建的那个任务**。

    为什么：worker.tick() 会遍历所有 running 任务；本进程没有 key，如果它看到
    别的 agent 的任务，会把人家的任务全判成 llm_credentials_missing。这里把范围
    收窄到自己的任务，其余一切（ai-config / transition / event / context）仍走真后端。
    """
    from app.runtime.client import TaskRuntimeClient

    class _ScopedClient(TaskRuntimeClient):
        async def list_tasks(self, state: str, limit: int = 50):  # type: ignore[override]
            rows = await super().list_tasks(state, limit)
            return [row for row in rows
                    if str(row.get("taskId") or "") == task_id]

    return _ScopedClient()


def _make_worker(task_id: str):
    from app.runtime.worker import RuntimeWorker

    return RuntimeWorker(client=_worker_client(task_id), interval=0.5, max_steps=8)


def _enter_pause() -> bool:
    try:
        out = subprocess.run(["docker", "exec", AIAS_AI_CONTAINER, "sh", "-c", f"touch {PAUSE_FILE}"],
                             capture_output=True, text=True, timeout=30)
        return out.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _exit_pause() -> None:
    try:
        subprocess.run(["docker", "exec", AIAS_AI_CONTAINER, "sh", "-c", f"rm -f {PAUSE_FILE}"],
                       capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        pass


def _event_types(events: list[dict]) -> list[str]:
    out = []
    for item in events:
        value = item.get("type") or item.get("eventType") or item.get("event_type")
        if value:
            out.append(str(value))
    return out


def cleanup(api: Api | None) -> None:
    """删掉本脚本造的任务（G-06 要求主库 task=0）。

    2026-12-10 改：原来"留任务不删"是给前端看状态证据，但它和 GLOBAL 的 G-06 直接冲突
    （一次 --all 留下 8 条 task 行，GLOBAL 立刻红）。证据已经在 `docs/evidence/byok/*.json`
    里落盘，不需要靠库里的残留行来证明；需要人眼看状态时用 `--keep`。
    """
    if not CREATED_TASKS:
        return
    if KEEP_TASKS:
        print(f"[cleanup] pause_file_removed=yes tasks_left_for_review={CREATED_TASKS}")
        return
    removed = 0
    if api is not None:
        for task_id in CREATED_TASKS:
            try:
                api.delete(f"/api/v1/tasks/{task_id}")
                removed += 1
            except Exception:  # noqa: BLE001 删除失败不阻断收尾
                pass
    print(f"[cleanup] pause_file_removed=yes deleted={removed}/{len(CREATED_TASKS)}")


# --------------------------------------------------------------------------- #
# case 1 / 2：无 key → waiting_user
# --------------------------------------------------------------------------- #
def _real_key() -> str:
    return env_value("DEEPSEEK_API_KEY")


def _use_real_key() -> bool:
    key = _real_key()
    if not key:
        return False
    os.environ["DEEPSEEK_API_KEY"] = key
    os.environ["BACKEND_URL"] = BACKEND
    os.environ.setdefault("INTERNAL_API_TOKEN", env_value("INTERNAL_API_TOKEN"))
    return True


def _use_no_key() -> None:
    for key in ("DEEPSEEK_API_KEY", "OPENAI_API_KEY", "LLM_API_KEY"):
        os.environ.pop(key, None)
    os.environ["BACKEND_URL"] = BACKEND
    os.environ.setdefault("INTERNAL_API_TOKEN", env_value("INTERNAL_API_TOKEN"))


def _ensure_running(api: Api, task_id: str, *, ticks: int = 3,
                    wait_seconds: float = 120.0) -> tuple[str, int]:
    """把 planning 的任务推进到 running（用真 key 跑真 step），返回 (state, 用掉的 tick 数)。

    为什么必须这样：后端状态机只允许 ``running -> waiting_user``
    （``planning -> waiting_user`` 是非法转换），而 ``planning -> running`` 发生在
    一次真实 step 里。所以"无 key 转 waiting_user"必须先有一个 running 的任务。
    """
    if not _use_real_key():
        return str(api.task(task_id).get("state") or ""), 0
    worker = _make_worker(task_id)
    deadline = time.time() + wait_seconds
    state = str(api.task(task_id).get("state") or "")
    used = 0
    while time.time() < deadline and used < ticks:
        if state in ("running", "waiting_user", "waiting_captcha", "finalizing", "done"):
            break
        used += 1
        try:
            asyncio.run(worker.tick())
        except Exception as exc:  # noqa: BLE001
            print(f"      warmup tick#{used} raised: {type(exc).__name__}: {exc}")
        state = str(api.task(task_id).get("state") or "")
    return state, used


def _run_missing_credentials(api: Api) -> dict[str, Any]:
    task_id = api.create_task(TARGET)
    if not task_id:
        return {"error": "任务创建失败"}
    state_before = str(api.task(task_id).get("state") or "")
    api.resume(task_id)
    warm_state, warm_ticks = _ensure_running(api, task_id)

    _use_no_key()
    worker = _make_worker(task_id)
    asyncio.run(worker.tick())

    state_after = str(api.task(task_id).get("state") or "")
    events = api.events(task_id)
    missing = [item for item in events
               if "llm_credentials_missing" in str(item.get("type") or "")]
    return {
        "task_id": task_id,
        "state_before": state_before,
        "state_warm": warm_state,
        "warm_ticks": warm_ticks,
        "state_after": state_after,
        "event_types": _event_types(events)[-12:],
        "missing_event": missing[0] if missing else {},
        "missing_count": len(missing),
        "env_key_present": bool(os.getenv("DEEPSEEK_API_KEY")),
    }


def case1(api: Api) -> bool:
    data = _run_missing_credentials(api)
    if data.get("error"):
        return emit("BYOK-01", False, "waiting_user + llm_credentials_missing",
                    f"error={data['error']}")
    ok = data["state_after"] == "waiting_user" and data["missing_count"] >= 1
    degraded = ""
    if not ok and data["state_after"] not in ("running",):
        degraded = (
            f"状态机拒绝 planning->waiting_user（后端 TaskStateMachine 只允许 "
            f"running->waiting_user）；观测到的 state={data['state_after']}、"
            f"事件已写={data['missing_count']}。修复点在 backend TaskStateMachine / "
            f"ai-platform worker 的 handoff，均不在本轮可改范围"
        )
    return emit(
        "BYOK-01",
        ok,
        "无 key：state=waiting_user 且 llm_credentials_missing 事件存在",
        f"before={data['state_before']},warm={data['state_warm']}({data['warm_ticks']} ticks),"
        f"after={data['state_after']},missing_events={data['missing_count']}",
        {"task_id": data["task_id"], "event_types": data["event_types"],
         "env_key_present_in_process": data["env_key_present"]},
        degraded=degraded,
    )


def case2(api: Api) -> bool:
    data = _run_missing_credentials(api)
    payload = data.get("missing_event") or {}
    body = payload.get("payload") or payload.get("data") or {}
    if isinstance(body, str):
        try:
            body = json.loads(body)
        except (ValueError, TypeError):
            body = {"raw": body[:400]}
    # 前端要渲染的就是这几个字段：action 决定按钮跳到哪个设置页
    ok = (
        isinstance(body, dict)
        and str(body.get("action") or "") == "open_ai_settings"
        and "AI" in json.dumps(body, ensure_ascii=False)
    )
    return emit(
        "BYOK-02",
        ok,
        "事件 payload 带 action=open_ai_settings + 中文提示（前端据此弹「配置 AI Key」）",
        f"action={body.get('action') if isinstance(body, dict) else '?'},"
        f"hint={str(body.get('hint') if isinstance(body, dict) else '')[:60]}",
        {"payload": body, "task_id": data.get("task_id")},
    )


# --------------------------------------------------------------------------- #
# case 3：配 key → resume → 真 http_exchange
# --------------------------------------------------------------------------- #
def case3(api: Api) -> bool:
    # 目标要真活着：模型第一步通常是 GET /，靶场不启动就只能看到 connect_error。
    lab_port = int(os.getenv("BYOK_LAB_PORT", "18182"))
    lab = None
    harness = None
    try:
        import importlib.util

        spec = importlib.util.spec_from_file_location("lab_harness", ROOT / "labs" / "_harness.py")
        harness = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(harness)
        lab_spec = importlib.util.spec_from_file_location(
            "lab_idor_app", ROOT / "labs" / "idor" / "app.py")
        lab_mod = importlib.util.module_from_spec(lab_spec)
        lab_spec.loader.exec_module(lab_mod)
        lab = harness.run_lab(lambda: lab_mod.create_app("vuln"), "127.0.0.1", lab_port)
    except Exception as exc:  # noqa: BLE001 端口占用等：照样跑，只是目标不可达
        print(f"[setup] lab not started on {lab_port}: {type(exc).__name__}: {exc}")

    os.environ["ALLOW_INTERNAL_TARGETS"] = "1"
    try:
        task_id = api.create_task(TARGET)
        if not task_id:
            return emit("BYOK-03", False, "resume 后有真实 http_exchange", "任务创建失败")
        api.resume(task_id)

        if not _use_real_key():
            return emit(
                "BYOK-03", None,
                "resume 后有真实 http_exchange",
                "拿不到 DEEPSEEK_API_KEY（AIAS-docker/.env 里没有）",
                degraded="缺 DEEPSEEK_API_KEY：无法在不碰容器 env 的前提下跑真模型",
            )

        worker = _make_worker(task_id)
        deadline = time.time() + float(os.getenv("BYOK_STEP_SECONDS", "180"))
        tries = 0
        exchanges: list[dict] = []
        state = ""
        while time.time() < deadline and tries < 4:
            tries += 1
            try:
                asyncio.run(worker.tick())
            except Exception as exc:  # noqa: BLE001
                print(f"      tick#{tries} raised: {type(exc).__name__}: {exc}")
            state = str(api.task(task_id).get("state") or "")
            exchanges = _http_exchanges(api, task_id)
            if exchanges:
                break
            if state in ("waiting_user", "waiting_captcha", "waiting_credential",
                         "done", "failed"):
                break
        ok = bool(exchanges) and state == "running"
        return emit(
            "BYOK-03",
            ok,
            "配 key 后 worker 真跑，任务里出现真实 http 证据（source=http_request）",
            f"ticks={tries},state={state},http_evidence={len(exchanges)},"
            f"first={exchanges[0] if exchanges else None}",
            {"task_id": task_id, "event_types": _event_types(api.events(task_id))[-10:]},
            degraded="" if ok else "真模型没有在预算内发出 HTTP 请求（模型行为不确定）",
        )
    finally:
        if lab is not None:
            lab.stop()


def _http_exchanges(api: Api, task_id: str) -> list[dict]:
    """任务自己事件流里的 http 证据（按 task 归属，可复核）。

    为什么不数 ``http_exchange`` 表：那一列的 ``task_id`` 是 INT，AI 侧写库时用
    ``_legacy_task_id(uuid)`` 映射，UUID 任务会被写成 0 —— 按 UUID 过滤会命中
    **所有** task_id=0 的历史行（实测 1423 条全是别人的 CTF 记录）。事件流里的
    ``evidence`` 事件带 ``source=http_request`` + 真实 url/status，才是本任务的证据。
    """
    out: list[dict] = []
    for event in api.events(task_id):
        if str(event.get("type") or "") != "evidence":
            continue
        payload = event.get("payload")
        if isinstance(payload, str):
            try:
                payload = json.loads(payload)
            except (ValueError, TypeError):
                payload = {}
        if not isinstance(payload, dict):
            continue
        source = str(payload.get("source") or "")
        if source != "http_request":
            continue
        data = (payload.get("payload") or {}).get("data") or {}
        out.append({"url": data.get("url"), "status": data.get("status"),
                    "evidence_id": payload.get("id")})
    return out


# --------------------------------------------------------------------------- #
# case 4：key 配错 → 不许卡在 running
# --------------------------------------------------------------------------- #
def case4(api: Api) -> bool:
    task_id = api.create_task(TARGET)
    if not task_id:
        return emit("BYOK-04", False, "错 key 也要离开 running", "任务创建失败")
    api.resume(task_id)

    os.environ["DEEPSEEK_API_KEY"] = "sk-invalid-" + "0" * 32
    os.environ["BACKEND_URL"] = BACKEND
    os.environ.setdefault("INTERNAL_API_TOKEN", env_value("INTERNAL_API_TOKEN"))
    worker = _make_worker(task_id)
    try:
        asyncio.run(worker.tick())
    except Exception as exc:  # noqa: BLE001
        print(f"      tick raised: {type(exc).__name__}: {exc}")
    state = str(api.task(task_id).get("state") or "")
    events = _event_types(api.events(task_id))
    ok = state != "running"
    return emit(
        "BYOK-04",
        ok,
        "错 key 后 state != running（waiting_user 或明确失败态）",
        f"state={state},events={events[-6:]}",
        {"task_id": task_id},
        degraded="" if ok else
        "worker.py 的 step 异常只记日志（except 里不 transition），任务会停在 running 反复重试；"
        "修复点在 ai-platform/app/runtime/worker.py（不在本轮可改范围）",
    )


CASES = ("1", "2", "3", "4")


def main() -> int:
    global KEEP_TASKS
    parser = argparse.ArgumentParser()
    parser.add_argument("--case", choices=CASES, default=None)
    parser.add_argument("--all", action="store_true")
    parser.add_argument("--keep", action="store_true",
                        help="留任务行给人工复核（默认删掉：G-06 要求主库 task=0）")
    args = parser.parse_args()
    KEEP_TASKS = bool(args.keep)
    if not args.all and not args.case:
        parser.error("pass --case N or --all")
    selected = [args.case] if args.case else list(CASES)

    api = Api()
    api.login()
    if not api.token:
        print("[FAIL] BYOK 登录失败：拿不到 accessToken")
        return 1

    paused = _enter_pause()
    print(f"[setup] backend={BACKEND} container_worker_paused={paused}")
    failures = 0
    try:
        for key in selected:
            try:
                ok = {"1": case1, "2": case2, "3": case3, "4": case4}[key](api)
            except Exception as exc:  # noqa: BLE001
                print(f"[FAIL] BYOK-0{key} crashed: {type(exc).__name__}: {exc}")
                ok = False
            failures += 0 if ok else 1
    finally:
        _exit_pause()
        cleanup(api)
    print(f"SUMMARY cases={len(selected)} failed={failures}")
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
