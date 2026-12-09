"""S5 BYOK：runtime worker 用「任务所属用户」的 AI 配置跑 step。

契约：docs/contracts/v8/SCAN-AI-RESTORE-CONTRACT.md §6
- `GET /api/internal/v1/tasks/{id}/ai-config` → {configured, provider, base_url, model, api_key}
- configured=True → `providers.context.use(UserCredentials(...))` 只包住本次 step，结束复位
- configured=False → 走 env；env 也没 key → 转 waiting_user + 事件 llm_credentials_missing
  （不 finalize、不重试）
- `RUNTIME_PAUSE_FILE` 存在 → tick 直接返回（真栈验收时让容器内 worker 让位）

所有用例都在本地假 backend 上跑，不打真实模型。
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent))

from app.llm import LLMClient
from app.providers.context import get_current
from app.runtime import client as client_module
from app.runtime.client import TaskRuntimeClient
from app.runtime.worker import RuntimeWorker

BYOK = {
    "configured": True,
    "provider": "deepseek",
    "base_url": "https://api.deepseek.com/v1",
    "model": "deepseek-chat",
    "api_key": "sk-byok-" + "c" * 32,
}
ENV_KEY = "sk-env-" + "d" * 32
ENV_BASE = "https://api.openai.com/v1"
ENV_MODEL = "gpt-4o-mini"


# --------------------------------------------------------------------- 假件


class _FakeClient:
    def __init__(self, ai_config: dict | None = None, ai_config_error: Exception | None = None,
                 task_id: str = "t1"):
        self.task_id = task_id
        self.ai_config = {"configured": False} if ai_config is None else ai_config
        self.ai_config_error = ai_config_error
        self.listed = 0
        self.events: list[tuple[str, str, dict]] = []
        self.transitions: list[tuple[str, str, str]] = []
        self.finalized: list[tuple[str, str]] = []
        self.put_calls: list[dict] = []

    async def list_tasks(self, state: str, limit: int = 50):
        self.listed += 1
        if state != "running":
            return []
        return [{"taskId": self.task_id, "mode": "recon", "state": state}]

    async def get_task_ai_config(self, task_id: str):
        if self.ai_config_error is not None:
            raise self.ai_config_error
        return dict(self.ai_config)

    async def get_context(self, task_id: str):
        return {"steps": 0, "seconds_spent": 0, "tokens_spent": 0, "context": {}}

    async def put_context(self, task_id: str, *, context=None, steps=None,
                          seconds_spent=None, tokens_spent=None):
        self.put_calls.append({"steps": steps, "context": context})
        return {"ok": True}

    async def append_event(self, task_id: str, event_type: str, payload):
        self.events.append((task_id, event_type, payload if isinstance(payload, dict) else {}))
        return {"type": event_type}

    async def transition(self, task_id: str, to_state: str, *, actor="runtime",
                         reason="", metadata=None):
        self.transitions.append((task_id, to_state, reason))
        return {"taskId": task_id, "state": to_state}

    async def finalize(self, task_id: str, reason: str = ""):
        self.finalized.append((task_id, reason))
        return {"taskId": task_id}


class _CapturingRuntime:
    """step 里记录「contextvar 里是谁」+「LLMClient 真正解析出什么」。"""

    def __init__(self, llm: LLMClient | None = None):
        self.reasoner = SimpleNamespace(llm=llm) if llm is not None else None
        self.calls: list[str] = []
        self.seen: list[dict] = []

    async def step(self, task_id: str, budget: dict | None = None, user_intent: str = ""):
        creds = get_current()
        resolved, error = None, None
        llm = getattr(self.reasoner, "llm", None)
        if llm is not None:
            try:
                resolved = llm._resolve_credentials()
            except RuntimeError as exc:  # 没 key
                error = str(exc)
        self.calls.append(task_id)
        self.seen.append({"context": creds, "resolved": resolved, "error": error})
        return {"ok": True, "usage": {}, "frame": {"decision": "continue"}}


def _env_llm(monkeypatch, api_key: str = ENV_KEY) -> LLMClient:
    """构造一个“只配了 env”的 LLMClient（不动 settings，直接改实例属性）。"""
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    llm = LLMClient()
    llm.api_key = api_key
    llm.base_url = ENV_BASE
    llm.model = ENV_MODEL
    llm.available = bool(api_key)
    return llm


def _worker(client, runtime, **kwargs) -> RuntimeWorker:
    worker = RuntimeWorker(client=client, runtime=runtime, interval=0, **kwargs)
    worker._claim = lambda task_id: asyncio.sleep(0, result=True)  # type: ignore[assignment]
    worker._release = lambda task_id: asyncio.sleep(0, result=None)  # type: ignore[assignment]
    return worker


# ------------------------------------------------------------ 1) BYOK 注入生效


def test_ai_config_is_injected_into_step_and_reset_after(monkeypatch):
    """configured=True → step 内 LLMClient 解析到用户 key/base/model；退出后 context 复位。"""
    llm = _env_llm(monkeypatch, api_key="")  # env 没 key：解析结果只可能来自 BYOK
    client = _FakeClient(ai_config=BYOK)
    runtime = _CapturingRuntime(llm)
    worker = _worker(client, runtime)

    asyncio.run(worker.tick())

    assert runtime.calls == ["t1"], "配了 BYOK 就必须真的跑 step"
    seen = runtime.seen[0]
    assert seen["context"] is not None and seen["context"].api_key == BYOK["api_key"]
    assert seen["context"].provider == "deepseek"
    assert seen["resolved"] == (BYOK["api_key"], BYOK["base_url"], BYOK["model"])
    assert get_current() is None, "step 结束必须 use(None) 复位，凭据不能串到下一个任务"
    assert client.transitions == [] and client.finalized == []


# ------------------------------------------------------- 2) 无 BYOK → env 兜底


def test_no_ai_config_falls_back_to_env_key(monkeypatch):
    llm = _env_llm(monkeypatch)
    client = _FakeClient(ai_config={"configured": False})
    runtime = _CapturingRuntime(llm)
    worker = _worker(client, runtime)

    asyncio.run(worker.tick())

    assert runtime.calls == ["t1"]
    seen = runtime.seen[0]
    assert seen["context"] is None, "没有 BYOK 时不能伪造 context（否则 BYOK 会覆盖 env）"
    assert seen["resolved"] == (ENV_KEY, ENV_BASE, ENV_MODEL)
    assert client.transitions == [] and client.finalized == []


# -------------------------------------------------- 3) 两边都没 key → waiting_user


def test_missing_credentials_pauses_task_without_finalizing(monkeypatch):
    llm = _env_llm(monkeypatch, api_key="")
    client = _FakeClient(ai_config={"configured": False})
    runtime = _CapturingRuntime(llm)
    worker = _worker(client, runtime)

    asyncio.run(worker.tick())

    assert runtime.calls == [], "没凭据时不该调用模型（会白报错并烧 step）"
    assert client.transitions and client.transitions[0][1] == "waiting_user"
    assert "llm_credentials_missing" in client.transitions[0][2]
    events = [e for e in client.events if e[1] == "llm_credentials_missing"]
    assert events, "必须落 llm_credentials_missing 事件给前端提示"
    payload = events[0][2]
    assert payload.get("configured") is False and payload.get("retry") is False
    assert "设置" in payload.get("hint", "") and "AI 配置" in payload.get("hint", "")
    assert client.finalized == [], "缺 key 不能 finalize（任务要等用户配好继续）"
    assert not client.put_calls, "没跑 step 就不该推进预算计数"

    # 第二次 tick 不重复轰炸事件（任务已离开 running，且 worker 有去重集）
    asyncio.run(worker.tick())
    assert len([e for e in client.events if e[1] == "llm_credentials_missing"]) == 1


# ------------------------------------------------------------ 4) pause 文件生效


def test_pause_file_stops_tick_and_removal_resumes(monkeypatch, tmp_path):
    pause = tmp_path / "runtime.pause"
    monkeypatch.setenv("RUNTIME_PAUSE_FILE", str(pause))
    llm = _env_llm(monkeypatch)
    client = _FakeClient(ai_config={"configured": False})
    runtime = _CapturingRuntime(llm)
    worker = _worker(client, runtime)

    pause.write_text("paused for acceptance", encoding="utf-8")
    asyncio.run(worker.tick())
    assert client.listed == 0, "pause 文件存在时 tick 必须立刻 return（连任务列表都不拉）"
    assert runtime.calls == []

    pause.unlink()
    asyncio.run(worker.tick())
    assert runtime.calls == ["t1"], "删掉 pause 文件后应恢复处理"


# ------------------------------------------- 5) ai-config 接口 500 → 不崩、env 兜底


def test_ai_config_error_does_not_crash_and_uses_env(monkeypatch):
    llm = _env_llm(monkeypatch)
    client = _FakeClient(ai_config_error=RuntimeError("task runtime GET /t1/ai-config -> 500"))
    runtime = _CapturingRuntime(llm)
    worker = _worker(client, runtime)

    asyncio.run(worker.tick())  # 不抛就是通过

    assert runtime.calls == ["t1"], "ai-config 挂了也要继续用 env 跑"
    assert runtime.seen[0]["resolved"] == (ENV_KEY, ENV_BASE, ENV_MODEL)
    assert client.transitions == [] and client.finalized == []


# ------------------------------------------------ 6) 客户端契约（MockTransport）


def _mock_backend(monkeypatch, handler):
    transport = httpx.MockTransport(handler)
    real_client = httpx.AsyncClient

    def factory(**kwargs):
        kwargs.pop("transport", None)
        return real_client(transport=transport, **kwargs)

    monkeypatch.setattr(client_module.httpx, "AsyncClient", factory)


def test_client_get_task_ai_config_hits_internal_endpoint(monkeypatch):
    seen: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["token"] = request.headers.get("x-internal-token", "")
        return httpx.Response(200, json={"code": 200, "data": dict(BYOK)})

    _mock_backend(monkeypatch, handler)
    cfg = asyncio.run(
        TaskRuntimeClient(base_url="http://backend:8080", token="tok").get_task_ai_config("t1")
    )

    assert seen["url"] == "http://backend:8080/api/internal/v1/tasks/t1/ai-config"
    assert seen["token"] == "tok", "内部端点必须带 X-Internal-Token"
    assert cfg == BYOK


def test_client_ai_config_404_and_500_degrade_to_not_configured(monkeypatch):
    for status in (404, 500):
        _mock_backend(
            monkeypatch,
            lambda request, code=status: httpx.Response(
                code, json={"code": code, "message": "boom"}
            ),
        )
        cfg = asyncio.run(TaskRuntimeClient(base_url="http://backend:8080").get_task_ai_config("t9"))
        assert cfg == {"configured": False}, f"{status} 必须降级成未配置，不能抛"


def test_client_ai_config_requires_key_to_be_configured(monkeypatch):
    """configured=true 但 api_key 空（后端解密失败）→ 仍按未配置处理。"""
    _mock_backend(
        monkeypatch,
        lambda request: httpx.Response(
            200, json={"code": 200, "data": {"configured": True, "provider": "deepseek",
                                             "base_url": "", "model": "", "api_key": ""}}
        ),
    )
    cfg = asyncio.run(TaskRuntimeClient(base_url="http://backend:8080").get_task_ai_config("t2"))
    assert cfg["configured"] is False
    assert cfg["provider"] == "deepseek", "保留 provider 便于提示用户去哪查（不含 key）"
