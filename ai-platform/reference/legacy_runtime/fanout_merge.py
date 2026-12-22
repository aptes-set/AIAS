"""B2 并行 agent loop 的归并层：动作指纹、证据落库去重、token 归账。

为什么指纹要单独住在 merge 层
==============================
并发跑完 N 个意图会带回 N 份结果，父级必须回答三个问题，而且三个问题的答案
都靠**同一个指纹口径**，所以它不能散落在 runner 和 service 里各写一份：

1. **哪些子任务其实是同一个动作？** → :func:`fingerprint_intent`：
   ``sha1(tool | canonical_json(args) | target_fp)``。两处细节刻意与 service 对齐：

   * 序列化口径 = ``service._fingerprint`` 的 ``ensure_ascii=False, sort_keys=True,
     default=str, separators=(",", ":")`` —— 同一份 args 不会因为键顺序不同被算成
     两个动作；
   * ``target_fp`` = ``service._target_fingerprint``（去空白 / 小写 / 去尾斜杠后取
     sha1 前 12 位，空目标 ``tp-unset``）—— 同一个目标永远落同一个桶。

   口径一致才不会有"父级判重放过、step 内判重拦住"（白烧一次路由 + 一次模型调用）
   或反过来的漏判。既没 tool 也没 args 的意图返回空串（不参与去重）：那不是"同一个
   动作"，把前沿上两个不同节点折成一个才是真 bug。
2. **哪些证据是同一份证据？** → ``(evidence_type, fingerprint)``：同类型 + 同来源 +
   同摘要 = 同一份证据，第二次只写一条 ``{"dedupe_of": ...}`` 事实，不再往 backend
   灌重复证据行（否则并发会把证据列表刷成 N 条一样的，评审无从下手）。
3. **这轮到底花掉多少 token？** → ``graph.token_spend`` 按意图归账，``MergeReport.tokens``
   汇总。图不可用时**只汇总不记账**（降级要看得见，不要假装账已经记上）。

全部调用按鸭子类型 + ``hasattr``/``try`` 保护：图/客户端缺方法、抛异常、签名不同
都只降级，绝不把归并层变成 fan-out 的失败点。
"""

from __future__ import annotations

import hashlib
import inspect
import json
import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Tuple

if TYPE_CHECKING:  # pragma: no cover - 只给类型检查器看，运行时不引入循环依赖
    from reference.legacy_runtime.fanout import FanOutResult

logger = logging.getLogger(__name__)

#: 空目标的目标指纹，与 ``service.PAYLOAD_FP_UNSET`` 同值（两处必须一致）。
TARGET_FP_UNSET = "tp-unset"
DEFAULT_EVIDENCE_TYPE = "tool_result"
#: 重复证据写成什么关系的事实（exploration 图里的 ``attempt`` 族）。
DEDUPE_FACT_REL = "attempt"
EVIDENCE_SUMMARY_MAX = 1200

_TOOL_FIELDS = ("tool", "tool_name", "toolName", "required_capability", "capability")
_ARGS_FIELDS = ("args", "tool_args", "toolArgs", "arguments")
_TARGET_FIELDS = ("target", "url", "target_fp", "targetFp")
_ID_FIELDS = ("intent_id", "intentId", "id")
_TEXT_FIELDS = ("user_intent", "summary", "claim", "title", "name")


# ---------------------------------------------------------------- 基础设施


def canonical_json(value: Any) -> str:
    """与 ``service._fingerprint`` 同口径的规范化 JSON（键排序 + 紧凑分隔符）。"""
    return json.dumps(
        value if value is not None else {},
        ensure_ascii=False,
        sort_keys=True,
        default=str,
        separators=(",", ":"),
    )


def target_fingerprint(target: Any) -> str:
    """目标指纹（与 ``service._target_fingerprint`` 逐字同口径）。"""
    text = str(target or "").strip().lower().rstrip("/")
    if not text:
        return TARGET_FP_UNSET
    return "tp-" + hashlib.sha1(text.encode("utf-8")).hexdigest()[:12]


def _as_int(value: Any) -> Optional[int]:
    """能转成 int 就转（探索图的意图 id 是 int，字符串 id 走别的路径）。"""
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


async def _maybe_await(value: Any) -> Any:
    """鸭子类型调用：同步实现原样返回，awaitable 才 await。"""
    if inspect.isawaitable(value):
        return await value
    return value


def _lookup(intent: Any, names: Sequence[str], default: Any = None) -> Any:
    """从 dict / 对象 / 嵌套 ``payload`` 里按字段名取值（找不到给 default）。"""
    sources: List[Any] = [intent]
    if isinstance(intent, Mapping):
        nested = intent.get("payload")
    else:
        nested = getattr(intent, "payload", None)
    if isinstance(nested, Mapping):
        sources.append(nested)
    for source in sources:
        for name in names:
            if isinstance(source, Mapping):
                value = source.get(name)
            else:
                value = getattr(source, name, None)
            if callable(value):
                # 同名字段的**方法**不算值（``GraphNode.summary()`` 就是典型）：
                # 取到 bound method 会把"人类摘要"变成一堆内存地址。
                continue
            if value not in (None, "", [], {}):
                return value
    return default


# ---------------------------------------------------------------- 指纹


def intent_id_of(intent: Any, fallback: str = "") -> str:
    """意图 → 稳定 id（str 原样、dict 认 intent_id/id、对象认 intent_id/id 属性）。"""
    if isinstance(intent, str):
        return intent.strip() or fallback
    value = _lookup(intent, _ID_FIELDS)
    text = str(value).strip() if value is not None else ""
    return text or fallback


def intent_fields(intent: Any, *, target_fp: str = "") -> Dict[str, Any]:
    """意图 → 标准字段（id/tool/args/summary/target/指纹）。

    runner 用它做去重、service 用它把意图翻译成 ``step`` 参数 —— 同一份解析只写一次，
    否则两边的"意图长什么样"迟早对不上。
    """
    tool = _lookup(intent, _TOOL_FIELDS)
    args = _lookup(intent, _ARGS_FIELDS, {})
    if not isinstance(args, Mapping):
        args = {"value": args}
    text = _lookup(intent, _TEXT_FIELDS)
    target = _lookup(intent, _TARGET_FIELDS)
    resolved_fp = str(target_fp or "").strip() or target_fingerprint(target)
    return {
        "intent_id": intent_id_of(intent),
        "tool": str(tool or "").strip(),
        "args": dict(args),
        "summary": str(text or "").strip(),
        "target": str(target or "").strip(),
        "target_fp": resolved_fp,
    }


def fingerprint_intent(intent: Any, *, target_fp: str = "") -> str:
    """意图的动作指纹：``sha1(tool | canonical_json(args) | target_fp)``。

    既无 tool 也无 args → 返回空串（不参与去重），理由见模块 docstring：
    没有动作语义的两个意图不是重复，硬折成一个会把前沿上的不同分支吞掉。
    纯字符串意图拿 id 当 tool 分量：同一个 id 在这种输入里出现两次 = 同一件事。
    """
    fields = intent_fields(intent, target_fp=target_fp)
    tool = fields["tool"] or (intent.strip() if isinstance(intent, str) else "")
    if not tool and not fields["args"]:
        return ""
    material = f"{tool}|{canonical_json(fields['args'])}|{fields['target_fp']}"
    return hashlib.sha1(material.encode("utf-8")).hexdigest()


def fingerprint_evidence(evidence_type: Any, source: Any = "", summary: Any = "") -> str:
    """证据指纹：同类型 + 同来源 + 同摘要 = 同一份证据。

    payload 刻意不参与：响应体里常带时间戳 / 随机 id / 会话号，掺进去会让
    "同一份证据"永远算不相等，去重等于没做。
    """
    material = "|".join((
        str(evidence_type or DEFAULT_EVIDENCE_TYPE),
        str(source or ""),
        str(summary or "")[:EVIDENCE_SUMMARY_MAX],
    ))
    return hashlib.sha1(material.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------- 证据抽取


def _evidence_rows(result: Any) -> List[Dict[str, Any]]:
    """从子任务返回值里抽出"该落的证据行"（step 返回值 / 显式 evidence 都认）。

    只认三种形状，其余一律当成"没有证据"（不猜、不编 summary）：

    * ``{"evidence": {...}}`` 或 ``{"evidence": [{...}, ...]}``：显式证据行；
    * 本身带 ``type``/``evidence_type`` + ``summary``：它就是一条证据行；
    * ``service.step`` 的返回值（带 ``tool`` 或 ``observation``）：按 ``tool_result``
      落，摘要取 ``observation.summary``，payload 取 observation 本身。
    """
    value = getattr(result, "value", result)
    rows: List[Dict[str, Any]] = []
    if isinstance(value, Mapping):
        explicit = value.get("evidence")
        if isinstance(explicit, Mapping):
            rows.append(dict(explicit))
        elif isinstance(explicit, Sequence) and not isinstance(explicit, (str, bytes)):
            rows.extend(dict(item) for item in explicit if isinstance(item, Mapping))
        if not rows:
            observation = value.get("observation")
            has_type = isinstance(value.get("type") or value.get("evidence_type"), str) \
                and value.get("summary") is not None
            if has_type:
                rows.append(dict(value))
            elif isinstance(observation, Mapping) or value.get("tool"):
                body = observation if isinstance(observation, Mapping) else {}
                rows.append({
                    "type": str(value.get("evidence_type") or DEFAULT_EVIDENCE_TYPE),
                    "source": str(value.get("tool") or value.get("source") or ""),
                    "summary": str(body.get("summary") or value.get("summary") or ""),
                    "payload": dict(body),
                })
    elif isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
        rows.extend(dict(item) for item in value if isinstance(item, Mapping))
    return rows


# ---------------------------------------------------------------- 归并报告


@dataclass
class MergeReport:
    """一轮 fan-out 的归并账：跑了多少、成了多少、写了多少证据、花了多少 token。

    数字口径（好用比"看起来丰富"重要）：
    ``total`` = 入参结果条数；``done``/``failed``/``skipped`` 三者互斥且合计 == total；
    ``tokens`` = 各子自报 token 之和（含失败子已烧掉的那部分，账不能假装没花）；
    ``evidence_written`` = 真写进 backend 的证据行数；``duplicates`` = 被 ``dedupe_of``
    折掉的证据行数。
    """

    total: int = 0
    done: int = 0
    failed: int = 0
    skipped: int = 0
    tokens: int = 0
    evidence_written: int = 0
    duplicates: int = 0
    degraded: List[str] = field(default_factory=list)

    def as_dict(self) -> Dict[str, Any]:
        """JSON 安全视图（返回给调用方/事件，不暴露内部对象）。"""
        return {
            "total": int(self.total),
            "done": int(self.done),
            "failed": int(self.failed),
            "skipped": int(self.skipped),
            "tokens": int(self.tokens),
            "evidence_written": int(self.evidence_written),
            "duplicates": int(self.duplicates),
            "degraded": list(self.degraded),
        }


# ---------------------------------------------------------------- 鸭子类型写入


async def _spend_tokens(graph: Any, amount: int, intent_id: str) -> bool:
    """把一笔 token 记到图上（按意图）；记账失败只降级，不影响归并结果。"""
    spend = getattr(graph, "token_spend", None)
    if amount <= 0 or not callable(spend):
        return False
    target = _as_int(intent_id)
    attempts: List[Any] = []
    if target is not None:
        attempts.append({"intent_id": target})
    attempts.append({})
    for kwargs in attempts:
        try:
            await _maybe_await(spend(amount, **kwargs))
            return True
        except TypeError:      # 签名不认 intent_id → 退化成"记到图级"
            continue
        except Exception as exc:  # noqa: BLE001 超预算/图坏了都不许中断归并
            logger.warning("fanout merge token_spend intent=%s amount=%s failed: %s",
                           intent_id, amount, exc)
            return False
    return False


async def _write_evidence(client: Any, task_id: str, evidence_type: str, source: str,
                          summary: str, payload: Any) -> Optional[Any]:
    """写一条证据；客户端缺失/接口报错 → None（不写、不假装写过）。"""
    add = getattr(client, "add_evidence", None)
    if not callable(add):
        return None
    body = dict(payload) if isinstance(payload, Mapping) else {}
    try:
        return await _maybe_await(
            add(str(task_id), str(evidence_type), str(source),
                str(summary)[:EVIDENCE_SUMMARY_MAX], body))
    except Exception as exc:  # noqa: BLE001
        logger.warning("fanout merge add_evidence task=%s type=%s failed: %s",
                       task_id, evidence_type, exc)
        return None


async def _write_dedupe_fact(graph: Any, payload: Dict[str, Any]) -> bool:
    """重复证据只写一条 ``dedupe_of`` 事实。

    两种签名都认：``add_fact(payload)`` 与 ``exploration.ExplorationGraph`` 的
    ``add_fact(intent_id, payload)``（有 int 意图 id 时优先后者）。
    """
    add_fact = getattr(graph, "add_fact", None)
    if not callable(add_fact):
        return False
    body = dict(payload)
    target = _as_int(body.get("intent_id"))
    calls: List[Any] = []
    if target is not None:
        calls.append((target, body))
    calls.append((body,))
    for args in calls:
        try:
            await _maybe_await(add_fact(*args))
            return True
        except TypeError:      # 签名不认这一形状 → 换下一种
            continue
        except Exception as exc:  # noqa: BLE001
            logger.warning("fanout merge add_fact failed: %s", exc)
            return False
    return False


# ---------------------------------------------------------------- 归并入口


async def merge_results(results: Sequence["FanOutResult"], *, graph: Any = None,
                        client: Any = None, task_id: str,
                        target_fp: str = "", retain_order: bool = True) -> MergeReport:
    """把一轮 fan-out 的结果归并成账：写证据、折重复、记 token。

    只有 ``status == "done"`` 的子才可能落证据 —— 超时/失败/取消的子不该产出证据，
    它们产出的"半截 observation"一旦被当证据，后续推理就会踩空。

    ``retain_order=True`` 时按传入顺序（父级已保序）归并，重复判定以**先入先出**为准；
    传 False 时按 ``elapsed`` 升序（完成早的先落），便于"谁先跑完谁代表这份证据"。
    """
    ordered = list(results or ())
    if not retain_order:
        ordered.sort(key=lambda item: float(getattr(item, "elapsed", 0.0) or 0.0))
    report = MergeReport(total=len(ordered))
    seen: Dict[Tuple[str, str], str] = {}
    for result in ordered:
        status = str(getattr(result, "status", "") or "").strip().lower()
        intent_id = str(getattr(result, "intent_id", "") or "")
        tokens = _as_int(getattr(result, "tokens", 0)) or 0
        if tokens > 0:
            report.tokens += tokens
            if not await _spend_tokens(graph, tokens, intent_id):
                report.degraded.append(f"token_spend:{intent_id}")
        if status != "done":
            if status in ("failed", "timeout", "lease_lost"):
                report.failed += 1
            else:
                report.skipped += 1
            continue
        report.done += 1
        for row in _evidence_rows(result):
            etype = str(row.get("type") or row.get("evidence_type")
                        or DEFAULT_EVIDENCE_TYPE)
            source = str(row.get("source") or "")
            summary = str(row.get("summary") or "")
            fp = str(row.get("fingerprint") or "") or fingerprint_evidence(
                etype, source, summary)
            key = (etype, fp)
            if key in seen:
                report.duplicates += 1
                await _write_dedupe_fact(graph, {
                    "intent_id": intent_id,
                    "dedupe_of": seen[key],
                    "evidence_type": etype,
                    "fingerprint": fp,
                    "rel": DEDUPE_FACT_REL,
                    "target_fp": str(target_fp or "") or TARGET_FP_UNSET,
                })
                continue
            written = await _write_evidence(client, task_id, etype, source,
                                            summary, row.get("payload"))
            if written is None:
                report.degraded.append(f"evidence:{etype}")
                continue
            seen[key] = intent_id or fp
            report.evidence_written += 1
    return report


__all__ = [
    "DEFAULT_EVIDENCE_TYPE",
    "DEDUPE_FACT_REL",
    "MergeReport",
    "TARGET_FP_UNSET",
    "canonical_json",
    "fingerprint_evidence",
    "fingerprint_intent",
    "intent_fields",
    "intent_id_of",
    "merge_results",
    "target_fingerprint",
]
