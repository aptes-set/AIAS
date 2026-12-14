"""门禁 WIRING（第 60 项）接线验收：``provider_pool`` 与 ``llmrec`` 真的在请求路径上被调用。

门禁只查 import 字符串，所以"孤儿模块"照样能全绿 —— 这个文件证明的是**调用真的发生**：

1. ``ProviderPool.acquire(intent_id=...)`` 被调用，且**选中的 provider 的
   base_url / api_key / model 就是本次请求实际用的**（不是 env 里的 key）；
2. 429 → ``report_failure`` 生效 → 下一次重试换到另一个 provider（不是原地重试）；
3. 成功 → ``report_success(key, tokens)`` 把 token 记在对应 intent 维度上；
4. 池全尽（``QUEUED`` + ETA）沿用既有 ``LLM unavailable`` 语义，且一个请求都不发；
5. 一次 ``chat`` 落 1 条 ``LlmRecord``：``prompt_hash`` / response / tokens / latency 可查；
6. 回放开关打开后，同一 prompt **零网络调用**并返回录制响应；
7. store 抛错时 ``chat`` 仍成功返回（录制是旁路，不参与主流程成败）；
8. 没配池时行为与接线前一致（对照 ``test_llm_env_key`` 的既有期望 + 端到端仍打 env）；
9. BYOK 上下文存在时不走池（用户自己的 key 优先，不许用平台池 key 顶替）。

全程 ``httpx.MockTransport`` 注入请求层：真实代码路径照跑，零外网、零 socket。
"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import app.llm as llm_module  # noqa: E402
from app.llm import LLMClient  # noqa: E402
from app.llmrec import MemoryStore, LlmRecorder, prompt_hash  # noqa: E402
from app.providers.provider_pool import KeyHealth, ProviderPool  # noqa: E402

ENV_KEY = "sk-" + "b" * 32
POOL_A_KEY = "sk-" + "a" * 32
POOL_B_KEY = "sk-" + "c" * 32
USER_KEY = "sk-" + "u" * 32

POOL_CREDS = {
    "alpha": {"api_key": POOL_A_KEY, "base_url": "https://alpha.example/v1",
              "model": "alpha-model"},
    "beta": {"api_key": POOL_B_KEY, "base_url": "https://beta.example/v1",
             "model": "beta-model"},
}


# --------------------------------------------------------------------- 夹具


class _PassBucket:
    """不限速令牌桶替身：让用例的耗时只取决于业务逻辑。"""

    async def acquire(self, timeout=None):  # noqa: D401, ARG002 - 与真实签名一致
        return True


@pytest.fixture(autouse=True)
def _fast_llm(monkeypatch):
    """关掉真实退避 sleep 与 LLM 限速桶（否则 429 用例要真睡 1~4 秒）。"""

    async def _no_sleep(*_args, **_kwargs):
        return None

    monkeypatch.setattr(llm_module.asyncio, "sleep", _no_sleep)
    monkeypatch.setattr(llm_module, "get_llm_bucket", lambda: _PassBucket())


@pytest.fixture
def env_deepseek(monkeypatch):
    """只配 env 的 DeepSeek 客户端环境（与 test_llm_env_key 的期望一致）。"""
    monkeypatch.setenv("DEEPSEEK_API_KEY", ENV_KEY)
    monkeypatch.setenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com/v1")
    monkeypatch.setenv("DEEPSEEK_MODEL", "deepseek-chat")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("LLM_REPLAY", raising=False)
    monkeypatch.delenv("LLM_RECORD_DB", raising=False)
    return {"key": ENV_KEY, "base": "https://api.deepseek.com/v1",
            "model": "deepseek-chat"}


def _completion_body(content="PONG", *, model="deepseek-chat",
                     tokens_in=11, tokens_out=3) -> dict:
    return {
        "id": "chatcmpl-wiring",
        "model": model,
        "choices": [{"index": 0,
                     "message": {"role": "assistant", "content": content},
                     "finish_reason": "stop"}],
        "usage": {"prompt_tokens": tokens_in, "completion_tokens": tokens_out},
    }


def _echo_ok(request: httpx.Request) -> httpx.Response:
    """默认 handler：200 + 回显请求里的 model（录制行的 model 才不会失真）。"""
    body = json.loads(request.content.decode("utf-8"))
    return httpx.Response(200, json=_completion_body(model=body.get("model", "")))


def _transport(monkeypatch, handler) -> list[dict]:
    """把 ``app.llm`` 里 new 出来的 AsyncClient 换成 MockTransport，并记录每次请求。"""
    seen: list[dict] = []
    real_client = httpx.AsyncClient

    def _recorded(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        seen.append({
            "url": str(request.url),
            "host": request.url.host,
            "auth": request.headers.get("authorization", ""),
            "model": body.get("model"),
            "body": body,
        })
        return handler(request)

    transport = httpx.MockTransport(_recorded)

    def factory(**kwargs):
        kwargs.pop("transport", None)
        return real_client(transport=transport, **kwargs)

    monkeypatch.setattr(llm_module.httpx, "AsyncClient", factory)
    return seen


class _SpyPool(ProviderPool):
    """真 ``ProviderPool`` + ``acquire`` 调用记录：证明 acquire 真的被调用。"""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.acquire_log: list[dict] = []

    def acquire(self, intent_id, *, exclude=()):
        acquired = super().acquire(intent_id, exclude=exclude)
        self.acquire_log.append({
            "intent_id": intent_id,
            "exclude": tuple(exclude),
            "status": acquired.status.value,
            "key": acquired.key.label if acquired.key is not None else None,
            "eta": acquired.eta_seconds,
        })
        return acquired


def _pool_two_providers(**kwargs) -> _SpyPool:
    """两 provider 各一个 key、权重相同 → SWRR 首轮选 alpha，排除后选 beta。"""
    pool = _SpyPool(**kwargs)
    pool.register_provider("alpha", ["k-alpha"])
    pool.register_provider("beta", ["k-beta"])
    return pool


def _key(pool: ProviderPool, key_id: str):
    return next(k for k in pool.keys() if k.key_id == key_id)


# ===================================================================== 1) 池子
def test_acquire_is_called_and_chosen_provider_drives_real_request(monkeypatch, env_deepseek):
    """核心证据：acquire 被调用，且发出去的请求用的是**被选中的** provider 凭据。"""
    seen = _transport(monkeypatch, _echo_ok)
    pool = _pool_two_providers()
    client = LLMClient().attach_pool(pool, POOL_CREDS)

    out = asyncio.run(client.chat("系统提示", {"q": 1}, intent_id="intent-pool-1"))

    assert out == "PONG"
    assert len(pool.acquire_log) == 1, "每个请求必须过池子选一次 provider/key"
    assert pool.acquire_log[0]["intent_id"] == "intent-pool-1"
    assert pool.acquire_log[0]["status"] == "ready"
    chosen = pool.acquire_log[0]["key"]
    assert chosen == "alpha/k-alpha", f"同权重 SWRR 首轮应选 alpha：{chosen}"
    assert client.last_pool_key == "alpha/k-alpha"

    assert len(seen) == 1
    assert seen[0]["url"] == "https://alpha.example/v1/chat/completions"
    assert seen[0]["auth"] == f"Bearer {POOL_A_KEY}", "Authorization 必须是池里那条 key"
    assert seen[0]["model"] == "alpha-model", "请求体的 model 必须来自被选中的 provider"
    assert ENV_KEY not in seen[0]["auth"], "池路由生效时不许再用 env 的 key"

    # 成功 → report_success(key, tokens)，token 挂 intent 维度
    assert pool.usage_by_intent("intent-pool-1") == {"alpha": 14}
    assert pool.total_usage() == 14
    assert _key(pool, "k-alpha").last_status == 200


def test_429_fails_over_to_the_other_provider(monkeypatch, env_deepseek):
    """429 → report_failure(冷却) → 下一次尝试真的换 provider，而不是原地重试。"""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host.startswith("alpha"):
            return httpx.Response(429, json={"error": "rate limited"})
        return httpx.Response(200, json=_completion_body(
            content="beta 的回答", model="beta-model"))

    seen = _transport(monkeypatch, handler)
    pool = _pool_two_providers()
    client = LLMClient().attach_pool(pool, POOL_CREDS)

    out = asyncio.run(client.chat("系统提示", {"q": 2}, intent_id="intent-failover"))

    assert out == "beta 的回答"
    assert [s["host"] for s in seen] == ["alpha.example", "beta.example"]
    assert seen[1]["auth"] == f"Bearer {POOL_B_KEY}"
    assert seen[1]["model"] == "beta-model"

    assert len(pool.acquire_log) == 2
    assert pool.acquire_log[1]["key"] == "beta/k-beta"
    assert "alpha/k-alpha" in pool.acquire_log[1]["exclude"], \
        "失败过的 key 必须进 exclude，避免原地打转"

    alpha = _key(pool, "k-alpha")
    assert alpha.health is KeyHealth.COOLING
    assert alpha.last_status == 429
    assert alpha.cooldown_until > 0.0
    # 只有成功的 beta 记账（429 不产生 token）
    assert pool.usage_by_intent("intent-failover") == {"beta": 14}


def test_pool_exhausted_keeps_existing_error_semantics_and_sends_nothing(monkeypatch, env_deepseek):
    """池全尽 = QUEUED + ETA：按既有 ``LLM unavailable`` 语义失败，不静默换路由、不发请求。"""
    seen = _transport(monkeypatch, _echo_ok)
    pool = _SpyPool()
    pool.register_provider("alpha", ["k-alpha"])
    key = _key(pool, "k-alpha")
    key.token_quota = 1
    key.tokens_used = 1  # 配额打穿 → 池里没有可用 key

    client = LLMClient().attach_pool(pool, POOL_CREDS)
    assert client.retry >= 1

    with pytest.raises(RuntimeError, match="LLM unavailable: LLM pool queued"):
        asyncio.run(client.chat("系统提示", {"q": 3}, intent_id="intent-queued"))

    assert seen == [], "排队状态不许偷偷发改道请求"
    assert len(pool.acquire_log) == client.retry, "每一轮重试都要重新 acquire"
    assert all(item["status"] == "queued" for item in pool.acquire_log)
    assert pool.acquire_log[0]["eta"] > 0.0


def test_byok_context_bypasses_pool(monkeypatch, env_deepseek):
    """有用户 BYOK 上下文时不走池：平台池 key 不能顶替用户请求（也顺手证明接线没改路由）。"""
    from app.providers.context import UserCredentials, use

    seen = _transport(monkeypatch, _echo_ok)
    pool = _pool_two_providers()
    client = LLMClient().attach_pool(pool, POOL_CREDS)

    creds = UserCredentials(provider="openai", api_key=USER_KEY,
                            base_url="https://user.example/v1", model="user-model")
    with use(creds):
        asyncio.run(client.chat("系统提示", {"q": 9}, intent_id="intent-byok"))

    assert seen[0]["url"] == "https://user.example/v1/chat/completions"
    assert seen[0]["auth"] == f"Bearer {USER_KEY}"
    assert pool.acquire_log == [], "BYOK 场景下一次 acquire 都不该发生"


# ===================================================================== 2) 录制
def test_one_chat_writes_one_record_with_hash_and_response(monkeypatch, env_deepseek):
    seen = _transport(monkeypatch, _echo_ok)
    store = MemoryStore()
    recorder = LlmRecorder(store=store)
    client = LLMClient().attach_recorder(recorder)

    out = asyncio.run(client.chat("系统提示", {"q": "录制"}, intent_id="intent-rec"))

    assert out == "PONG"
    assert len(seen) == 1
    assert store.count() == 1, "一次 chat 必须正好落一条录制"

    messages = [
        {"role": "system", "content": "系统提示"},
        {"role": "user", "content": json.dumps({"q": "录制"}, ensure_ascii=False)},
    ]
    expected_hash = prompt_hash(messages, env_deepseek["model"])
    row = store.all()[0]
    assert row.prompt_hash == expected_hash, "prompt_hash 必须与 prompt 稳定对应"
    assert recorder.lookup(expected_hash) is row or recorder.lookup(expected_hash) is not None
    assert row.response == "PONG"
    assert (row.tokens_in, row.tokens_out) == (11, 3)
    assert row.model == env_deepseek["model"]
    assert row.provider == "deepseek"
    assert row.intent_id == "intent-rec"
    assert row.latency_ms >= 0.0
    assert row.request, "录制里要能看到归一化后的 prompt，否则回放无法定位"


def test_chat_json_records_too(monkeypatch, env_deepseek):
    body = json.dumps({"ok": 1, "why": "json"}, ensure_ascii=False)

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content.decode("utf-8"))
        return httpx.Response(200, json=_completion_body(
            content=body, model=payload.get("model", "")))

    _transport(monkeypatch, handler)
    recorder = LlmRecorder(store=MemoryStore())
    client = LLMClient().attach_recorder(recorder)

    parsed = asyncio.run(client.chat_json("系统提示", {"q": 1}, intent_id="i-json"))

    assert parsed == {"ok": 1, "why": "json"}
    assert recorder.store.count() == 1


def test_replay_hit_makes_zero_network_calls(monkeypatch, env_deepseek):
    seen = _transport(monkeypatch, _echo_ok)
    store = MemoryStore()
    recorder = LlmRecorder(store=store)

    recorder_client = LLMClient().attach_recorder(recorder)
    first = asyncio.run(recorder_client.chat("系统提示", {"q": "回放"}, intent_id="i-rec"))
    assert first == "PONG"
    calls_after_record = len(seen)
    assert calls_after_record == 1

    replayer = LLMClient().attach_recorder(recorder, replay=True)
    replayed = asyncio.run(replayer.chat("系统提示", {"q": "回放"}, intent_id="i-replay"))

    assert replayed == "PONG", "回放必须返回录制下来的响应体"
    assert len(seen) == calls_after_record, "回放命中必须零网络调用（计数断言）"
    assert replayer.last_replayed is True
    assert store.count() == 1, "回放不再写新录制"


def test_replay_miss_still_requests_and_records(monkeypatch, env_deepseek):
    """回放开着但没命中：老老实实发请求并补录一条（回放 ≠ 断网）。"""
    seen = _transport(monkeypatch, _echo_ok)
    recorder = LlmRecorder(store=MemoryStore())
    client = LLMClient().attach_recorder(recorder, replay=True)

    out = asyncio.run(client.chat("系统提示", {"q": "没录过"}, intent_id="i-miss"))

    assert out == "PONG"
    assert len(seen) == 1
    assert client.last_replayed is False
    assert recorder.store.count() == 1


def test_recording_failure_never_breaks_chat(monkeypatch, env_deepseek):
    """store 抛错（模拟 sqlite 盘满）→ chat 照常返回，录制不参与主流程成败。"""

    class _BrokenStore(MemoryStore):
        name = "broken"

        def _put(self, record):
            raise OSError("disk I/O error: pretend sqlite is gone")

    seen = _transport(monkeypatch, _echo_ok)
    recorder = LlmRecorder(store=_BrokenStore())
    client = LLMClient().attach_recorder(recorder)

    out = asyncio.run(client.chat("系统提示", {"q": "写入失败"}, intent_id="i-boom"))

    assert out == "PONG"
    assert len(seen) == 1
    assert recorder.store.count() == 0


def test_replay_store_error_is_also_bypassed(monkeypatch, env_deepseek):
    """回放查询抛错也不能把请求搞挂：退化成"没命中"，继续真发请求。"""

    class _BrokenLookup(MemoryStore):
        def lookup(self, hash_value):
            raise RuntimeError('sqlite: database is locked')

    seen = _transport(monkeypatch, _echo_ok)
    recorder = LlmRecorder(store=_BrokenLookup())
    client = LLMClient().attach_recorder(recorder, replay=True)

    out = asyncio.run(client.chat("系统提示", {"q": "锁库"}, intent_id="i-lock"))

    assert out == "PONG"
    assert len(seen) == 1


# =========================================================== 3) 未配置池 = 原样
def test_no_pool_behaviour_is_unchanged(monkeypatch, env_deepseek):
    """对照既有用例（tests/test_llm_env_key.py）：没配池时行为与接线前完全一致。"""
    seen = _transport(monkeypatch, _echo_ok)
    client = LLMClient()

    assert client.pool is None
    assert client.recorder is None
    assert client.replay_enabled is False
    assert client._resolve_credentials() == (
        env_deepseek["key"], env_deepseek["base"], env_deepseek["model"])

    out = asyncio.run(client.chat("系统提示", {"q": 0}))
    assert out == "PONG"
    assert seen[0]["url"] == env_deepseek["base"].rstrip("/") + "/chat/completions"
    assert seen[0]["auth"] == f"Bearer {env_deepseek['key']}"
    assert seen[0]["model"] == env_deepseek["model"]
    assert client.last_pool_key == ""


def test_garbage_env_key_still_fails_closed(monkeypatch):
    """既有 fail-closed 语义不变：非法 env key 仍然按"未配置"处理。"""
    monkeypatch.setenv("DEEPSEEK_API_KEY", '{"method": "POST", "url": "x"},')
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="No LLM key"):
        LLMClient()._resolve_credentials()


# ==================================================== 4) 其他真实调用路径也接了
def test_chat_with_tools_uses_pool_and_records(monkeypatch, env_deepseek):
    seen = _transport(monkeypatch, _echo_ok)
    pool = _pool_two_providers()
    recorder = LlmRecorder(store=MemoryStore())
    client = LLMClient().attach_pool(pool, POOL_CREDS).attach_recorder(recorder)

    result = asyncio.run(client.chat_with_tools(
        [{"role": "user", "content": "看一下 10.0.0.5"}],
        tools=[{"type": "function", "function": {"name": "scan"}}],
        intent_id="intent-tools"))

    assert result["content"] == "PONG"
    assert result["finish_reason"] == "stop"
    assert result["usage"] == {"prompt_tokens": 11, "completion_tokens": 3}
    assert len(pool.acquire_log) == 1
    assert seen[0]["url"] == "https://alpha.example/v1/chat/completions"
    assert seen[0]["auth"] == f"Bearer {POOL_A_KEY}"
    assert recorder.store.count() == 1
    assert recorder.store.all()[0].intent_id == "intent-tools"


def test_chat_text_uses_pool(monkeypatch, env_deepseek):
    seen = _transport(monkeypatch, _echo_ok)
    pool = _pool_two_providers()
    client = LLMClient().attach_pool(pool, POOL_CREDS)

    out = asyncio.run(client.chat_text("系统提示", "纯文本载荷", intent_id="intent-text"))

    assert out == "PONG"
    assert seen[0]["body"]["messages"][1]["content"] == "纯文本载荷"
    assert len(pool.acquire_log) == 1


def test_pool_credential_resolver_callable(monkeypatch, env_deepseek):
    """凭据绑定也支持 callable：池子选谁，就按谁解析出真实凭据。"""
    seen = _transport(monkeypatch, _echo_ok)
    pool = _pool_two_providers()
    resolved: list[str] = []

    def resolver(key):
        resolved.append(key.label)
        return {"api_key": POOL_A_KEY if key.provider == "alpha" else POOL_B_KEY,
                "base_url": f"https://{key.provider}.example/v1",
                "model": f"{key.provider}-model"}

    client = LLMClient().attach_pool(pool, resolver)
    asyncio.run(client.chat("系统提示", {"q": 5}, intent_id="intent-resolver"))

    assert resolved == ["alpha/k-alpha"]
    assert seen[0]["url"] == "https://alpha.example/v1/chat/completions"
    assert seen[0]["model"] == "alpha-model"
