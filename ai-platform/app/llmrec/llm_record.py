"""``app.llmrec.llm_record``：LLM 请求/响应录制 + 按 prompt hash 回放（S7-02）。

为什么要 prompt hash
====================
回放的前提是"这一次请求和上一次是同一个请求"，而不是"时间戳碰巧一样"。
所以 ``normalize_prompt`` 先把 ``request_id`` / ``timestamp`` / 随机 ``nonce``
这类每次都变的噪声字段从 messages 里剥掉，正文里内联的 ``nonce=xxx`` 也打码，
再按键排序做稳定序列化；``prompt_hash`` 取该序列化的 sha256。同一段提示词在
不同时间、不同请求 id、不同随机 nonce 下得到**同一个** hash，这才可回放。
``model`` 参与 hash（不同模型不是同一个请求），这是刻意的。

录制 = 双 store
===============
``RecordStore`` 基类把 ``save / lookup / lookup_all / all / count / get`` 全部
实现好，子类只提供 ``_put`` 与 ``_load_all`` 两个原语：
``MemoryStore``（进程内，deepcopy 隔离）与 ``SqliteStore``（表 ``llm_records``，
``prompt_hash`` 建索引）。两者语义一致，因此同一套用例可以参数化跑两遍。

回放零调用
==========
``replay(hash, fn)`` 命中录制时**直接返回录制响应，绝不调用 fn**；未命中才调用
``fn`` 并把结果落库，于是第二次调用走回放。``wrap(fn)`` 是同一条路径的装饰器形态。

成本归因
========
单价以"每 1K token 的输入/输出美元价"注入（构造期 ``prices=`` 或调用期传入），
``cost_by_intent`` / ``cost_by_provider`` 按维度分桶返回 calls / tokens / cost。
单价查找顺序：model → provider → ``_default`` → 0。

脱敏
====
``authorization`` / ``api_key`` / ``cookie`` 之类敏感键整值替换为 ``MASK``；
``Bearer <token>`` 与 ``sk-xxx`` 形态的密钥在任意文本里打码。打码发生在**落库前**，
所以导出的 JSONL 可以直接进仓库做回归语料。

本模块从不自行发起 LLM 调用：``fn`` 一律由调用方注入（单测里就是计数器）。
"""
from __future__ import annotations

import copy
import functools
import hashlib
import itertools
import json
import re
import sqlite3
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping

PROMPT_HASH_SCHEMA = "v1"
"""hash 载荷的 schema 版本：归一化规则变了就升版本，旧 hash 自然失效。"""

COST_UNIT = 1000.0
"""单价单位：每 1K token。"""

MASK = "***REDACTED***"

VOLATILE_KEYS = frozenset({
    "request_id", "requestid", "req_id", "timestamp", "ts", "created_at",
    "nonce", "random_nonce", "trace_id", "span_id", "idempotency_key",
    "call_id", "run_id", "session_nonce", "uuid",
})
"""每次调用都会变的键：参与 hash 会让回放永远不命中，必须剥掉。"""

_NONCE_IN_TEXT = re.compile(
    r"(?i)\b(nonce|request_id|requestid|req_id|trace_id|span_id|idempotency_key|call_id)"
    r"\s*[=:]\s*[\"']?([A-Za-z0-9_\-.:]{4,})[\"']?"
)
"""正文里内联的 volatile 值（如 "nonce=abc123"）：同一模板每次渲染都会变。"""

_BEARER = re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._\-+/=]{6,}")
_SK_KEY = re.compile(r"\bsk-[A-Za-z0-9_\-]{4,}")

SENSITIVE_KEYS = frozenset({
    "authorization", "proxy_authorization", "x_api_key", "api_key", "apikey",
    "cookie", "set_cookie", "password", "secret", "client_secret", "access_token",
    "refresh_token", "token", "private_key", "x_auth_token",
})


class ReplayMiss(LookupError):
    """``replay`` 未命中且没有提供 ``fn``：既没有录制，也没法现场生成。"""


# --------------------------------------------------------------------- 归一化
def _norm_key(key: Any) -> str:
    return str(key).strip().lower().replace("-", "_")


def _scrub_text(text: str) -> str:
    """把正文里内联的 volatile 值替换成占位符，保留结构可读性。"""
    return _NONCE_IN_TEXT.sub(lambda m: f"{m.group(1)}=<volatile>", text)


def _normalize(value: Any, _depth: int = 0) -> Any:
    if _depth > 32:  # 恶意/畸形嵌套的兜底，避免递归爆栈
        return "<max-depth>"
    if isinstance(value, Mapping):
        out: dict[str, Any] = {}
        for key in sorted(value.keys(), key=lambda k: str(k)):
            if _norm_key(key) in VOLATILE_KEYS:
                continue
            out[str(key)] = _normalize(value[key], _depth + 1)
        return out
    if isinstance(value, (list, tuple)):
        return [_normalize(item, _depth + 1) for item in value]
    if isinstance(value, str):
        return _scrub_text(value)
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return _scrub_text(str(value))


def normalize_prompt(messages: Any, model: str = "") -> dict:
    """返回 prompt 的稳定结构：volatile 字段剔除 + 键排序 + 模型入载荷。"""
    return {
        "schema": PROMPT_HASH_SCHEMA,
        "model": _scrub_text(str(model or "")),
        "messages": _normalize(messages),
    }


def canonical_prompt(messages: Any, model: str = "") -> str:
    """归一化载荷的规范 JSON（键排序、固定分隔符、不转义中文）。"""
    return json.dumps(
        normalize_prompt(messages, model),
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
    )


def prompt_hash(messages: Any, model: str = "") -> str:
    """prompt 指纹：sha256(canonical_prompt)。回放的主键。"""
    payload = canonical_prompt(messages, model).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def request_hash(messages: Any, model: str = "") -> str:
    """``prompt_hash`` 的别名，给"按请求 hash 回放"的调用点用。"""
    return prompt_hash(messages, model)


# ------------------------------------------------------------------------ 脱敏
def redact_text(text: Any) -> Any:
    """文本级打码：``Bearer <token>`` / ``sk-xxx`` 一律替换。"""
    if not isinstance(text, str):
        return text
    text = _BEARER.sub(lambda m: f"{m.group(1)} {MASK}", text)
    return _SK_KEY.sub("sk-" + MASK, text)


def redact_obj(value: Any, _depth: int = 0) -> Any:
    """结构级打码：敏感键整值替换，其余递归。"""
    if _depth > 32:
        return "<max-depth>"
    if isinstance(value, Mapping):
        out: dict[str, Any] = {}
        for key, item in value.items():
            if _norm_key(key) in SENSITIVE_KEYS:
                out[key] = MASK
            else:
                out[key] = redact_obj(item, _depth + 1)
        return out
    if isinstance(value, (list, tuple)):
        return [redact_obj(item, _depth + 1) for item in value]
    if isinstance(value, str):
        return redact_text(value)
    return value


# ------------------------------------------------------------------------ 定价
def normalize_prices(prices: Mapping[str, Any] | None) -> dict[str, dict[str, float]]:
    """把 ``{key: {"in": x, "out": y}}`` / ``{key: x}`` 统一成内部表。"""
    table: dict[str, dict[str, float]] = {}
    for key, spec in (prices or {}).items():
        if isinstance(spec, Mapping):
            cin = float(spec.get("in", spec.get("input", 0.0)))
            cout = float(spec.get("out", spec.get("output", 0.0)))
        else:
            cin = cout = float(spec)
        table[str(key)] = {"in": cin, "out": cout}
    return table


def price_for(table: Mapping[str, Mapping[str, float]], *,
              model: str = "", provider: str = "") -> tuple[float, float]:
    for key in (model, provider, "_default"):
        if key and key in table:
            return float(table[key]["in"]), float(table[key]["out"])
    return 0.0, 0.0


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


_ID_LOCK = threading.Lock()
_ID_COUNTER = itertools.count()


def default_record_id() -> str:
    """单调递增的 record_id：``all()`` 用它给同一微秒内的两条录制定序。

    格式化固定宽度（20 位单调时钟 + 6 位进程内计数 + 8 位随机），所以字典序
    就等于录制顺序；"同一 prompt hash 取最近一次"因此是确定的，而不是靠运气。
    """
    with _ID_LOCK:
        seq = next(_ID_COUNTER)
    return f"{time.monotonic_ns():020d}{seq:06d}{uuid.uuid4().hex[:8]}"


# ------------------------------------------------------------------- 录制实体
LEGACY_FIELD_ALIASES = {
    "id": "record_id",
    "prompt": "request",
    "input_tokens": "tokens_in",
    "output_tokens": "tokens_out",
    "created_at": "ts",
}


def migrate_record_dict(raw: Mapping[str, Any]) -> dict[str, Any]:
    """B9-01：把旧版录制字段迁移到当前 schema（不丢新字段，幂等）。

    旧版可能用 ``id`` / ``prompt`` / ``input_tokens`` / ``output_tokens`` /
    ``created_at``；``request`` 可能是 JSON 字符串。缺少 ``prompt_hash`` 时按当前
    prompt 归一化规则重算；无法重算则保留空串（不伪造 hash）。
    """
    data = dict(raw or {})
    for old, new in LEGACY_FIELD_ALIASES.items():
        if old in data and new not in data:
            data[new] = data.pop(old)
    request = data.get("request")
    if isinstance(request, str):
        try:
            request = json.loads(request or "[]")
        except ValueError:
            request = []
        data["request"] = request
    if not data.get("prompt_hash") and data.get("request"):
        try:
            data["prompt_hash"] = prompt_hash(data["request"], str(data.get("model") or ""))
        except Exception:  # noqa: BLE001 - 迁移不能因一条坏记录打断读取
            pass
    return data


@dataclass
class LlmRecord:
    """一次 LLM 往返的录制行。"""

    record_id: str = ""
    prompt_hash: str = ""
    provider: str = ""
    model: str = ""
    params: dict = field(default_factory=dict)
    tokens_in: int = 0
    tokens_out: int = 0
    response: str = ""
    latency_ms: float = 0.0
    ts: str = ""
    intent_id: str = ""
    task_id: str = ""
    error: str = ""
    request: Any = field(default_factory=list)  # 归一化后的 prompt，供调试

    # -- 序列化 ---------------------------------------------------------
    def to_dict(self) -> dict:
        return {
            "record_id": self.record_id,
            "prompt_hash": self.prompt_hash,
            "provider": self.provider,
            "model": self.model,
            "params": copy.deepcopy(self.params),
            "tokens_in": int(self.tokens_in),
            "tokens_out": int(self.tokens_out),
            "response": self.response,
            "latency_ms": float(self.latency_ms),
            "ts": self.ts,
            "intent_id": self.intent_id,
            "task_id": self.task_id,
            "error": self.error,
            "request": copy.deepcopy(self.request),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "LlmRecord":
        data = migrate_record_dict(data)
        params = data.get("params") or {}
        if isinstance(params, str):
            params = json.loads(params or "{}")
        request = data.get("request") or []
        if isinstance(request, str):
            request = json.loads(request or "[]")
        return cls(
            record_id=str(data.get("record_id") or ""),
            prompt_hash=str(data.get("prompt_hash") or ""),
            provider=str(data.get("provider") or ""),
            model=str(data.get("model") or ""),
            params=dict(params),
            tokens_in=int(data.get("tokens_in") or 0),
            tokens_out=int(data.get("tokens_out") or 0),
            response=str(data.get("response") or ""),
            latency_ms=float(data.get("latency_ms") or 0.0),
            ts=str(data.get("ts") or ""),
            intent_id=str(data.get("intent_id") or ""),
            task_id=str(data.get("task_id") or ""),
            error=str(data.get("error") or ""),
            request=request,
        )

    @classmethod
    def from_row(cls, row: Mapping[str, Any]) -> "LlmRecord":
        return cls.from_dict(dict(row))

    # -- 便利 -----------------------------------------------------------
    @property
    def ok(self) -> bool:
        return not self.error

    @property
    def tokens_total(self) -> int:
        return int(self.tokens_in) + int(self.tokens_out)

    def cost(self, prices: Mapping[str, Any] | None = None) -> float:
        table = normalize_prices(prices)
        cin, cout = price_for(table, model=self.model, provider=self.provider)
        total = (self.tokens_in / COST_UNIT) * cin + (self.tokens_out / COST_UNIT) * cout
        return round(total, 6)


# ------------------------------------------------------------------- 存储层
class RecordStore:
    """录制存储接口；子类只需实现 ``_put`` / ``_load_all``。"""

    name = "base"

    def _put(self, record: LlmRecord) -> None:
        raise NotImplementedError

    def _load_all(self) -> list[LlmRecord]:
        raise NotImplementedError

    # -- 公共语义（两个 store 完全一致）---------------------------------
    def save(self, record: LlmRecord) -> LlmRecord:
        if not isinstance(record, LlmRecord):
            raise TypeError("save() 需要 LlmRecord")
        if not record.record_id:
            raise ValueError("record_id 不能为空")
        self._put(copy.deepcopy(record))
        return record

    def all(self) -> list[LlmRecord]:
        """按 (ts, record_id) 升序返回全部录制：lookup 取末条即"最近一次"。

        ``record_id`` 单调递增（见 ``default_record_id``），所以同一微秒内写入
        的多条录制也有确定顺序，两个 store 的 "最近一次" 判定一致。
        """
        return sorted(self._load_all(), key=lambda r: (r.ts, r.record_id))

    def lookup_all(self, hash_value: str) -> list[LlmRecord]:
        return [rec for rec in self.all() if rec.prompt_hash == hash_value]

    def lookup(self, hash_value: str) -> LlmRecord | None:
        hits = self.lookup_all(hash_value)
        return hits[-1] if hits else None

    def get(self, record_id: str) -> LlmRecord | None:
        for rec in self.all():
            if rec.record_id == record_id:
                return rec
        return None

    def count(self) -> int:
        return len(self._load_all())

    def clear(self) -> None:
        raise NotImplementedError

    def delete(self, record_id: str) -> bool:
        """A9-05：按 record_id 删除一条录制；不存在返回 False。"""
        raise NotImplementedError

    def close(self) -> None:  # 内存 store 无需关闭
        return None


class MemoryStore(RecordStore):
    """进程内 store：读写都过 deepcopy，行为和 sqlite 往返一致。"""

    name = "memory"

    def __init__(self) -> None:
        self._rows: dict[str, LlmRecord] = {}
        self._lock = threading.RLock()

    def _put(self, record: LlmRecord) -> None:
        with self._lock:
            self._rows[record.record_id] = copy.deepcopy(record)

    def _load_all(self) -> list[LlmRecord]:
        with self._lock:
            return [copy.deepcopy(rec) for rec in self._rows.values()]

    def clear(self) -> None:
        with self._lock:
            self._rows.clear()

    def delete(self, record_id: str) -> bool:
        with self._lock:
            return self._rows.pop(str(record_id), None) is not None


class SqliteStore(RecordStore):
    """sqlite3 store：表 ``llm_records``，``prompt_hash`` 建索引。"""

    name = "sqlite"

    COLUMNS = (
        "record_id", "prompt_hash", "provider", "model", "params", "tokens_in",
        "tokens_out", "response", "latency_ms", "ts", "intent_id", "task_id",
        "error", "request",
    )
    SCHEMA = """
        CREATE TABLE IF NOT EXISTS llm_records (
            record_id   TEXT PRIMARY KEY,
            prompt_hash TEXT NOT NULL,
            provider    TEXT NOT NULL DEFAULT '',
            model       TEXT NOT NULL DEFAULT '',
            params      TEXT NOT NULL DEFAULT '{}',
            tokens_in   INTEGER NOT NULL DEFAULT 0,
            tokens_out  INTEGER NOT NULL DEFAULT 0,
            response    TEXT NOT NULL DEFAULT '',
            latency_ms  REAL NOT NULL DEFAULT 0,
            ts          TEXT NOT NULL DEFAULT '',
            intent_id   TEXT NOT NULL DEFAULT '',
            task_id     TEXT NOT NULL DEFAULT '',
            error       TEXT NOT NULL DEFAULT '',
            request     TEXT NOT NULL DEFAULT '[]'
        )
    """
    INDEX = ("CREATE INDEX IF NOT EXISTS idx_llm_records_prompt_hash "
             "ON llm_records(prompt_hash)")

    def __init__(self, path: str | Path = ":memory:") -> None:
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).expanduser().parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute(self.SCHEMA)
            self._conn.execute(self.INDEX)
            self._conn.commit()

    # -- 原语 -----------------------------------------------------------
    def _row_values(self, record: LlmRecord) -> tuple:
        data = record.to_dict()
        return (
            data["record_id"], data["prompt_hash"], data["provider"], data["model"],
            json.dumps(data["params"], ensure_ascii=False, sort_keys=True),
            data["tokens_in"], data["tokens_out"], data["response"],
            data["latency_ms"], data["ts"], data["intent_id"], data["task_id"],
            data["error"],
            json.dumps(data["request"], ensure_ascii=False, sort_keys=True),
        )

    def _put(self, record: LlmRecord) -> None:
        placeholders = ",".join("?" * len(self.COLUMNS))
        sql = (f"INSERT OR REPLACE INTO llm_records ({','.join(self.COLUMNS)}) "
               f"VALUES ({placeholders})")
        with self._lock:
            self._conn.execute(sql, self._row_values(record))
            self._conn.commit()

    def _load_all(self) -> list[LlmRecord]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM llm_records"
            ).fetchall()
        return [LlmRecord.from_row(row) for row in rows]

    # -- 诊断 -----------------------------------------------------------
    def index_rows(self) -> list[tuple[str, str]]:
        """返回 ``[(index_name, column), ...]``，门禁/自检用它证明建了索引。"""
        out: list[tuple[str, str]] = []
        with self._lock:
            for idx in self._conn.execute("PRAGMA index_list(llm_records)"):
                for info in self._conn.execute(f"PRAGMA index_info({idx[1]})"):
                    out.append((str(idx[1]), str(info[2])))
        return out

    def clear(self) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM llm_records")
            self._conn.commit()

    def delete(self, record_id: str) -> bool:
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM llm_records WHERE record_id = ?", (str(record_id),))
            self._conn.commit()
            return cur.rowcount > 0

    def close(self) -> None:
        with self._lock:
            self._conn.close()


# ------------------------------------------------------------------- 回放结果
@dataclass
class ReplayResult:
    prompt_hash: str
    response: str = ""
    replayed: bool = False
    record: LlmRecord | None = None
    latency_ms: float = 0.0

    def __bool__(self) -> bool:
        return self.replayed or bool(self.response)


def _coerce_response(outcome: Any) -> tuple[str, int, int]:
    """把 ``fn`` 的返回值归一成 (响应体, 输入 token, 输出 token)。"""
    if isinstance(outcome, tuple):
        text = outcome[0] if outcome else ""
        tokens_in = outcome[1] if len(outcome) > 1 and outcome[1] is not None else 0
        tokens_out = outcome[2] if len(outcome) > 2 and outcome[2] is not None else 0
        return str(text), int(tokens_in), int(tokens_out)
    if isinstance(outcome, Mapping):
        text = outcome.get("response", outcome.get("text", outcome.get("content", "")))
        return (str(text), int(outcome.get("tokens_in") or 0),
                int(outcome.get("tokens_out") or 0))
    if outcome is None:
        return "", 0, 0
    return str(outcome), 0, 0


def _messages_from_call(args: tuple, kwargs: Mapping[str, Any],
                        messages_kwarg: str | None) -> Any:
    """从被装饰函数的实参里找出 messages（关键字优先，其次首个容器实参）。"""
    if messages_kwarg and messages_kwarg in kwargs:
        return kwargs[messages_kwarg]
    for arg in args:
        if isinstance(arg, (list, tuple, dict)):
            return arg
    return []


# --------------------------------------------------------------------- 录制器
class LlmRecorder:
    """录制 + 回放的门面。store 可注入，单价可注入，时钟/ID 工厂可注入。"""

    def __init__(self, store: RecordStore | None = None, *,
                 db_path: str | Path | None = None,
                 prices: Mapping[str, Any] | None = None,
                 redact: bool = True,
                 clock: Callable[[], str] | None = None,
                 id_factory: Callable[[], str] | None = None) -> None:
        if store is not None and db_path is not None:
            raise ValueError("store 与 db_path 只能给一个")
        if store is not None:
            self.store: RecordStore = store
        elif db_path is not None:
            self.store = SqliteStore(db_path)
        else:
            self.store = MemoryStore()
        self.prices = normalize_prices(prices)
        self.redact = bool(redact)
        self._clock = clock or _utc_now
        self._id_factory = id_factory or default_record_id

    # -- 内部 -----------------------------------------------------------
    def _sanitize(self, value: Any) -> Any:
        return redact_obj(value) if self.redact else value

    def _now(self) -> str:
        return str(self._clock())

    # -- 写入 -----------------------------------------------------------
    def record_request(self, provider: str = "", model: str = "",
                       messages: Any = None, *,
                       params: Mapping[str, Any] | None = None,
                       intent_id: str = "", task_id: str = "",
                       hash_value: str | None = None) -> LlmRecord:
        """开一条待完成录制（请求侧）；``record_response`` 负责收尾并落库。"""
        return LlmRecord(
            record_id=self._id_factory(),
            prompt_hash=hash_value or prompt_hash(messages, model),
            provider=str(provider or ""),
            model=str(model or ""),
            params=dict(self._sanitize(dict(params or {}))),
            response="",
            latency_ms=0.0,
            ts=self._now(),
            intent_id=str(intent_id or ""),
            task_id=str(task_id or ""),
            request=self._sanitize(messages if messages is not None else []),
        )

    def record_response(self, record: LlmRecord, response: Any, *,
                        tokens_in: int | None = None, tokens_out: int = 0,
                        latency_ms: float = 0.0, error: str = "",
                        persist: bool = True) -> LlmRecord:
        """补上响应侧并落库；``tokens_in`` 为 None 表示沿用请求侧的值。"""
        record.response = self._sanitize("" if response is None else str(response))
        if tokens_in is not None:
            record.tokens_in = int(tokens_in)
        record.tokens_out = int(tokens_out)
        record.latency_ms = float(latency_ms)
        record.error = str(error or "")
        if persist:
            self.store.save(record)
        return record

    def record(self, provider: str = "", model: str = "", messages: Any = None,
               response: Any = "", *, params: Mapping[str, Any] | None = None,
               tokens_in: int = 0, tokens_out: int = 0, latency_ms: float = 0.0,
               intent_id: str = "", task_id: str = "", error: str = "") -> LlmRecord:
        """一枪录一条完整的请求/响应。"""
        rec = self.record_request(provider, model, messages, params=params,
                                  intent_id=intent_id, task_id=task_id)
        return self.record_response(rec, response, tokens_in=tokens_in,
                                    tokens_out=tokens_out, latency_ms=latency_ms,
                                    error=error)

    # -- 查询 -----------------------------------------------------------
    def lookup(self, hash_value: str) -> LlmRecord | None:
        return self.store.lookup(hash_value)

    def lookup_all(self, hash_value: str) -> list[LlmRecord]:
        return self.store.lookup_all(hash_value)

    def stats(self) -> dict:
        rows = self.store.all()
        return {
            "records": len(rows),
            "hashes": len({r.prompt_hash for r in rows}),
            "errors": sum(1 for r in rows if r.error),
            "tokens_in": sum(int(r.tokens_in) for r in rows),
            "tokens_out": sum(int(r.tokens_out) for r in rows),
        }

    # -- 回放 -----------------------------------------------------------
    def replay(self, hash_value: str, fn: Callable[..., Any] | None = None, *,
               fn_args: tuple = (), fn_kwargs: Mapping[str, Any] | None = None,
               provider: str = "", model: str = "", messages: Any = None,
               params: Mapping[str, Any] | None = None,
               intent_id: str = "", task_id: str = "") -> ReplayResult:
        """按 prompt hash 回放。

        命中：返回录制响应，``fn`` 一次都不调用（这是回放的定义，不是优化）。
        未命中：调用 ``fn``，把结果落库，返回 ``replayed=False``；下一次命中。
        """
        hit = self.store.lookup(hash_value)
        if hit is not None:
            return ReplayResult(prompt_hash=hash_value, response=hit.response,
                                replayed=True, record=hit)
        if fn is None:
            raise ReplayMiss(f"prompt hash 无录制且未提供 fn: {hash_value}")
        started = time.perf_counter()
        outcome = fn(*fn_args, **(dict(fn_kwargs or {})))
        latency_ms = (time.perf_counter() - started) * 1000.0
        text, tokens_in, tokens_out = _coerce_response(outcome)
        rec = self.record_request(provider, model, messages, params=params,
                                  intent_id=intent_id, task_id=task_id,
                                  hash_value=hash_value)
        self.record_response(rec, text, tokens_in=tokens_in, tokens_out=tokens_out,
                             latency_ms=latency_ms)
        return ReplayResult(prompt_hash=hash_value, response=text, replayed=False,
                            record=rec, latency_ms=latency_ms)

    def replay_messages(self, messages: Any, fn: Callable[..., Any] | None = None,
                        *, model: str = "", **kwargs: Any) -> ReplayResult:
        """按 messages 回放：hash 现算，其余转交 ``replay``。"""
        hash_value = prompt_hash(messages, model)
        return self.replay(hash_value, fn, model=model, messages=messages, **kwargs)

    def wrap(self, fn: Callable[..., Any] | None = None, *, provider: str = "",
             model: str = "", intent_id: str = "", task_id: str = "",
             params: Mapping[str, Any] | None = None,
             messages_kwarg: str | None = "messages") -> Callable[..., Any]:
        """装饰式录制：第一次执行并录制，之后同 prompt hash 直接回放。"""

        def decorator(func: Callable[..., Any]) -> Callable[..., Any]:
            @functools.wraps(func)
            def wrapper(*args: Any, **kwargs: Any) -> str:
                messages = _messages_from_call(args, kwargs, messages_kwarg)
                hash_value = prompt_hash(messages, model)
                hit = self.store.lookup(hash_value)
                if hit is not None:
                    return hit.response
                started = time.perf_counter()
                outcome = func(*args, **kwargs)
                latency_ms = (time.perf_counter() - started) * 1000.0
                text, tokens_in, tokens_out = _coerce_response(outcome)
                rec = self.record_request(provider, model, messages, params=params,
                                          intent_id=intent_id, task_id=task_id,
                                          hash_value=hash_value)
                self.record_response(rec, text, tokens_in=tokens_in,
                                     tokens_out=tokens_out, latency_ms=latency_ms)
                return text

            return wrapper

        return decorator(fn) if fn is not None else decorator

    # -- 成本归因 -------------------------------------------------------
    def _cost_buckets(self, key_name: str,
                      prices: Mapping[str, Any] | None = None) -> dict:
        table = normalize_prices(prices) if prices is not None else self.prices
        buckets: dict[str, dict] = {}
        for rec in self.store.all():
            key = str(getattr(rec, key_name, "") or "(none)")
            cin, cout = price_for(table, model=rec.model, provider=rec.provider)
            bucket = buckets.setdefault(
                key, {"calls": 0, "tokens_in": 0, "tokens_out": 0, "cost": 0.0})
            bucket["calls"] += 1
            bucket["tokens_in"] += int(rec.tokens_in)
            bucket["tokens_out"] += int(rec.tokens_out)
            bucket["cost"] += (rec.tokens_in / COST_UNIT) * cin
            bucket["cost"] += (rec.tokens_out / COST_UNIT) * cout
        for bucket in buckets.values():
            bucket["cost"] = round(bucket["cost"], 6)
        return buckets

    def cost_by_intent(self, prices: Mapping[str, Any] | None = None) -> dict:
        return self._cost_buckets("intent_id", prices)

    def cost_by_provider(self, prices: Mapping[str, Any] | None = None) -> dict:
        return self._cost_buckets("provider", prices)

    def total_cost(self, prices: Mapping[str, Any] | None = None) -> float:
        return round(sum(b["cost"] for b in self._cost_buckets("provider", prices).values()), 6)

    # -- 导入导出 -------------------------------------------------------
    def export_jsonl(self, path: str | Path | None = None) -> str:
        """导出为 JSONL；给 path 时同时写盘（UTF-8，可直接进仓库）。"""
        lines = [json.dumps(rec.to_dict(), ensure_ascii=False, sort_keys=True)
                 for rec in self.store.all()]
        text = ("\n".join(lines) + "\n") if lines else ""
        if path is not None:
            target = Path(path)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8")
        return text

    def import_jsonl(self, source: str | Path) -> int:
        """从 JSONL 文本或文件导入（``export_jsonl`` 的逆操作）。"""
        text = _read_source(source)
        imported = 0
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            self.store.save(LlmRecord.from_dict(json.loads(line)))
            imported += 1
        return imported

    @classmethod
    def from_jsonl(cls, source: str | Path, *, store: RecordStore | None = None,
                   prices: Mapping[str, Any] | None = None,
                   redact: bool = True) -> "LlmRecorder":
        rec = cls(store=store, prices=prices, redact=redact)
        rec.import_jsonl(source)
        return rec

    def close(self) -> None:
        self.store.close()


def _read_source(source: str | Path) -> str:
    """把 "JSONL 文本" 和 "文件路径" 统一成文本。"""
    if isinstance(source, Path):
        return source.read_text(encoding="utf-8")
    text = str(source)
    try:
        candidate = Path(text)
        if "\n" not in text and candidate.exists() and candidate.is_file():
            return candidate.read_text(encoding="utf-8")
    except (OSError, ValueError):
        pass
    return text


_DEFAULT: LlmRecorder | None = None
_DEFAULT_LOCK = threading.Lock()


def get_recorder(**kwargs: Any) -> LlmRecorder:
    """进程级默认录制器（首次调用时按传入参数创建）。"""
    global _DEFAULT
    with _DEFAULT_LOCK:
        if _DEFAULT is None:
            _DEFAULT = LlmRecorder(**kwargs)
        return _DEFAULT


def reset_recorder() -> None:
    """丢弃默认录制器（单测 teardown 用）。"""
    global _DEFAULT
    with _DEFAULT_LOCK:
        if _DEFAULT is not None:
            _DEFAULT.close()
        _DEFAULT = None
