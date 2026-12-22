"""S5-06 · 薯塔索引 + 回流层 —— 四维键（class × context × waf × target_fp）与成功变异写回。

一句话定位（与 :mod:`app.payload.payload_dict` 的冻结三句是同一句话的两半）::

    索引只回答「这类 / 这种语境 / 这台目标上，什么弹药打过」；
    它不回答「打什么」，更不回答「能不能打」。

查 → 变异 → 回流的闭环
----------------------
1. **查**：:meth:`PayloadIndex.lookup` 按类别 + 语境（只按调用方给出的维过滤）+ 目标指纹取候选，
   顺序是 ``seed`` 优先 → 证据强度 → 命中次数 → 首现时间。
2. **变异**：不命中不是否决票。``payload_dict.FALLBACK_HINT`` 把模型推回即兴构造，本模块不参与
   这一步，也不许拿「库里没有」当结论。
3. **回流**：即兴打成功的那条变异由 :meth:`PayloadIndex.record_success` 写回，**必须**带
   ``target_fp`` 与 ``evidence_id``（无证据的「成功」一律不收）。同一 ``target_fp`` 上同形的
   payload 走 :meth:`PayloadIndex.merge_success` 合并：首现 ``evidence_id`` 不动、
   ``evidence_ids`` 继续变长、``hits`` 累加；累计命中 ≥ 阈值后由 :meth:`PayloadIndex.promote`
   提升为 ``seed``，下一次 :meth:`PayloadIndex.lookup` 它就排在最前面 —— 这才叫回流闭环，
   不是记流水账。

四个键维为什么不另抄一份
------------------------
``class`` / ``context`` / ``waf`` / ``target_fp`` 的归一、别名解析、缺维落 ``unset``、``waf``
轴与语境维同源等规则已在字典侧冻结：行的四维键由 :func:`app.payload.payload_dict.index_key` 现算，
查库直接复用 :func:`app.payload.payload_dict.lookup` 的过滤语义。于是「语料建库」与「回流写回」
永远落在同一套键上，不会出现两套归一化互相看不见对方。

「同形」（:func:`payload_shape`）与目标隔离
------------------------------------------
同形 = 折叠空白后的字符串，大小写敏感：``' OR 1=1-- -`` 与 ``'  OR  1=1-- -`` 是同一条弹药，
``'/**/OR 1=1-- -`` 换了混淆手段算另一种形状（``hits`` 混在一起，``promote`` 出来的 ``seed``
就说不清是什么）。建库/写回按 ``target_fp`` 分桶，**同一 ``target_fp`` 才合并**；
:meth:`PayloadIndex.lookup` 给了 ``target_fp`` 时只返回「本目标的行 + 无目标的通吃行」，其它目标
的行不返回（别人的结论不是本目标的证据），不给时全库可查 —— 弹药可移植，查得到不等于打得通。

``evidence_id`` 的语义来源：``services.evidence_schema.EvidenceGroup`` 的组证据 id（一次
「基线观测 + 变更观测」请求对的编号），不是随手生成的 uuid；本模块只要求非空、合并时保留首现
的那个，不重新定义证据模型。边界：**纯内存 / 零网络** —— 只 import ``hashlib`` / ``re`` /
``threading`` / ``datetime`` / ``typing`` 与 ``app.payload.payload_dict``；不发请求、不读库、
不写文件；语料只读（调用方读成 Mapping 再 :meth:`PayloadIndex.build`），不做执行与判定。

真实用法::

    from app.payload.payload_dict import FALLBACK_HINT, build_index
    from reference.legacy_runtime.payload_index import PayloadIndex

    index = PayloadIndex.build(build_index(corpus_items))       # 吃字典的索引输出
    hits = index.lookup("sqli", {"sink": "sql", "quote": "single"}, target_fp=fp)
    if not hits:                                                # 即兴变异，带 FALLBACK_HINT
        ...
    else:                                                       # 打成功 → 回流写回
        index.record_success("sqli", "'/**/OR 1=1-- -", {"sink": "sql", "quote": "single"},
                             target_fp=fp, evidence_id="local-validate:6ac91054",
                             mutated_from="' OR 1=1-- -")
    index.promote()                                             # ≥3 次提升为 seed
    index.export()                                              # 可 JSON 持久化
"""
from __future__ import annotations

import hashlib
import re
import threading
from collections.abc import Iterable, Iterator, Mapping
from datetime import datetime, timezone
from typing import Any, Callable, Sequence

from app.payload import payload_dict as payloads

#: 索引模块版本（回流记录结构变了就抬版本，导出文件据此判兼容）
IDX_VERSION = "s5-06.index.1"
#: 导出格式版本（:meth:`PayloadIndex.export` / :meth:`PayloadIndex.load` 共用）
EXPORT_VERSION = "s5-06.reflux.1"
#: 默认提升阈值：同一 ``target_fp`` 上同形 payload 累计成功 3 次才算 ``seed``
SEED_PROMOTE_THRESHOLD = 3
#: 同形判定规则的自然语言描述（导出文件里带上，免得读文件的人猜）
SHAPE_RULE = "whitespace-collapsed/case-sensitive"
#: 回流行 id 前缀（与语料 id 一眼可分：``px-<class>-<hash10>``）
ROW_ID_PREFIX = "px"

#: 回流行状态强度（合并取更强的一个；``negative`` 最弱，真打通一次就升上去）
_STATE_RANK: dict[str, int] = {"negative": 0, "seeded": 1, "reflux": 2, "verified": 3}
#: 导出里必须保留的计数器（load 后 ``reflux_stats()`` 与导出前逐键相等）
_COUNTER_KEYS: tuple[str, ...] = (
    "records", "writes", "merged", "promoted", "ingest_records", "ingest_merged",
)


# --------------------------------------------------------------------------- 异常
class PayloadIndexError(ValueError):
    """索引 / 回流层的输入错误。统一继承 ``ValueError``：调用方只接一层异常面。"""


class PayloadTextRequired(PayloadIndexError):
    """缺 payload 文本：索引里不放空弹药。"""


class TargetFpRequired(PayloadIndexError):
    """缺 ``target_fp``：同形合并与跨任务迁移都靠它，没有指纹就不该写回。"""


class EvidenceIdRequired(PayloadIndexError):
    """缺 ``evidence_id``：没有证据绑定的「成功」写不进来。"""


class ClassRequired(PayloadIndexError):
    """缺 ``class``：回流必须说明是 17 类里的哪一类。"""


# --------------------------------------------------------------------------- 工具
def payload_shape(payload_text: Any) -> str:
    """同形判定键：payload 折叠空白后的字符串（大小写敏感）。

    只折叠空白、不改大小写：``' OR 1=1-- -`` 与 ``'  OR  1=1-- -`` 是同一形状；
    ``'/**/OR 1=1-- -`` 不是（真换了混淆手段，必须单独记 ``hits``）。
    """
    return re.sub(r"\s+", " ", "" if payload_text is None else str(payload_text)).strip()


def _norm_text(value: Any) -> str:
    """通用归一：``None`` 落空串，其余去首尾空白并小写（与字典侧 ``_norm`` 同口径）。"""
    return "" if value is None else str(value).strip().lower()


def _norm_fp(value: Any) -> str:
    """目标指纹归一：``target_fp`` / ``target_fingerprint`` 两种写法都收成小写串。"""
    return _norm_text(value)


def _norm_class(value: Any) -> str:
    """类别归一 + 别名收口；未知类别抛 ``ValueError``（消息里带合法清单）。"""
    if value is None or not str(value).strip():
        raise ClassRequired("class 不能为空：回流与建库都要说明是哪一类弹药")
    name = payloads.index_key({"class": value})[0]
    payloads.describe_class(name)  # 未知类别 / 别名解析失败都在这里抛
    return name


def _stronger_state(left: Any, right: Any) -> str:
    """两个状态取更强的一个（``negative`` < ``seeded`` < ``reflux`` < ``verified``）。"""
    first, second = _norm_text(left) or "reflux", _norm_text(right) or _norm_text(left) or "reflux"
    return first if _STATE_RANK.get(first, 1) >= _STATE_RANK.get(second, 1) else second


def _copy_row(row: Mapping[str, Any]) -> dict[str, Any]:
    """回流行浅拷贝（可变字段深一层），调用方改了也污染不到索引。"""
    clone = dict(row)
    clone["context"] = dict(row.get("context") or {})
    clone["evidence_ids"] = list(row.get("evidence_ids") or ())
    clone["mutated_from"] = list(row.get("mutated_from") or ())
    return clone


def _row_id(key: Sequence[Any], shape: str, class_name: str) -> str:
    """回流行 id：``px-<class>-<sha1(key+shape)[:10]>``，同键同形永远得到同一个 id。"""
    digest = hashlib.sha1((repr(tuple(key)) + "\u0000" + shape).encode("utf-8")).hexdigest()[:10]
    return f"{ROW_ID_PREFIX}-{class_name or 'unknown'}-{digest}"


def _rank_of(row: Mapping[str, Any]) -> tuple[int, int, int, str, str]:
    """``lookup`` 排序键：seed 优先 → 证据强度 → 命中次数 → 首现时间 → id。

    ``first_seen_at`` 为空（语料行没记首现时间）时用 ``"~"`` 兜底排在同档最后，避免空串在字符串
    比较里抢到最前面。
    """
    return (0 if row.get("seed") else 1, _STATE_RANK.get(_norm_text(row.get("state")), 1),
            -int(row.get("hits") or 0), str(row.get("first_seen_at") or "~"),
            str(row.get("id") or ""))


# --------------------------------------------------------------------------- 主体
class PayloadIndex:
    """四维（class × context × waf × target_fp）弹药索引 + 成功变异回流层。

    内部就两样东西：

    * ``self._index``：``{四维键: [回流行, ...]}``，四维键由
      :func:`app.payload.payload_dict.index_key` 现算，键序与字典侧一致；
    * ``self._counters``：回流记账（回写新建 / 合并命中 / 提升 / 摄取合并）。

    回流行字段：``id`` / ``class`` / ``context``（五维归一值）/ ``waf`` / ``target_fp`` /
    ``payload`` / ``shape`` / ``state`` / ``seed`` / ``hits`` / ``evidence_id``（首现证据）/
    ``evidence_ids``（全部证据）/ ``first_seen_at`` / ``last_seen_at`` / ``promoted_at`` /
    ``mutated_from``（从哪条老弹药变来的）/ ``source``（``corpus`` 或 ``reflux``）/ ``note``。
    """

    __slots__ = ("_index", "_lock", "_clock", "_counters")

    def __init__(self, *, clock: Callable[[], Any] | None = None) -> None:
        """``clock`` 可注入（测试/重放给固定时间），默认取 UTC 当前时间。"""
        self._index: dict[tuple, list[dict[str, Any]]] = {}
        self._lock = threading.RLock()
        self._clock = clock
        self._counters: dict[str, int] = {
            "records": 0, "writes": 0, "merged": 0,
            "promoted": 0, "ingest_records": 0, "ingest_merged": 0}

    # ---------------------------------------------------------------- 构造入口
    @classmethod
    def build(cls, source: Any = None, *, entries: Iterable[Mapping[str, Any]] | None = None,
              clock: Callable[[], Any] | None = None) -> "PayloadIndex":
        """造一份索引：吃 ``payload_dict.build_index`` 的输出、语料条目序列，或空。

        ``source`` 认三种形状：``None``（空索引，回写完全靠运行期）；``Mapping``（
        :func:`app.payload.payload_dict.build_index` 的返回值，键是四元组、值是行列表，行里缺
        ``class`` / ``waf`` / ``target_fp`` 时从键上补齐 —— 键本身就是权威）；可迭代的行（语料
        JSON 条目列表）。另接受另一份 :class:`PayloadIndex`（按 :meth:`to_entries` 复制）。
        """
        index = cls(clock=clock)
        if entries is not None:
            index.ingest_many(entries)
        if source is None:
            return index
        if isinstance(source, PayloadIndex):
            index.ingest_many(source.to_entries())
        elif isinstance(source, Mapping):
            index._ingest_prebuilt(source)
        elif isinstance(source, Iterable) and not isinstance(source, (str, bytes, bytearray)):
            index.ingest_many(source)
        else:
            raise TypeError(
                f"build 吃 build_index 的 Mapping、语料条目序列或 None，收到 {type(source).__name__}")
        return index

    def ingest_many(self, entries: Iterable[Mapping[str, Any]]) -> "PayloadIndex":
        """批量摄取语料条目（等价逐条 :meth:`add`）。"""
        if isinstance(entries, (str, bytes, bytearray)) or not isinstance(entries, Iterable):
            raise TypeError(f"ingest_many 需要可迭代的条目，收到 {type(entries).__name__}")
        for entry in entries:
            self.add(entry)
        return self

    def add(self, entry: Mapping[str, Any]) -> dict[str, Any]:
        """把一条语料条目并进索引，返回落库后的回流行副本。

        同四维键 + 同形的条目**不会**让索引变长：走合并（``hits`` 累加、``evidence_ids`` 追加、
        首现 ``evidence_id`` 不动）。
        """
        if not isinstance(entry, Mapping):
            raise TypeError(f"add 只吃 Mapping 条目，收到 {type(entry).__name__}")
        payload_text = entry.get("payload")
        if not isinstance(payload_text, str) or not payload_text.strip():
            raise PayloadTextRequired("add 的条目缺 payload：索引里不放空弹药")
        _norm_class(entry.get("class", entry.get("payload_class")))
        target_fp = _norm_fp(entry.get("target_fp", entry.get("target_fingerprint")))
        if not target_fp:
            raise TargetFpRequired("add 的条目缺 target_fp：语料条目必须标明来自哪台目标")
        key, shape = payloads.index_key(entry), payload_shape(payload_text)
        extra_ids = [str(i).strip() for i in (entry.get("evidence_ids") or ()) if str(i or "").strip()]
        evidence = str(entry.get("evidence_id") or "").strip()
        with self._lock:
            self._counters["ingest_records"] += 1
            row = self._find(key, shape)
            if row is not None:
                self._counters["ingest_merged"] += 1
                self._absorb(row, evidence_id=evidence, extra_ids=extra_ids,
                             state=_norm_text(entry.get("state")),
                             mutated_from=entry.get("mutated_from"),
                             source=_norm_text(entry.get("source")) or "corpus")
                return _copy_row(row)
            row = self._make_row(key, entry, payload_text, shape, target_fp)
            row["evidence_ids"] = [t for t in dict.fromkeys([evidence, *extra_ids]) if t]
            row["evidence_id"] = row["evidence_ids"][0] if row["evidence_ids"] else ""
            self._index.setdefault(key, []).append(row)
            return _copy_row(row)

    # -------------------------------------------------------------------- 查库
    def lookup(self, cls: str, ctx: Mapping[str, Any] | None = None, target_fp: str | None = None,
               *, include_negative: bool = True, limit: int | None = None) -> list[dict[str, Any]]:
        """按类别 + 语境 + 目标指纹取候选，返回回流行副本列表（按优先级排序）。

        语境过滤**只看调用方给出的维**（``{"sink": "sql"}`` 不会因为没给 ``quote`` 就漏掉
        ``quote=single`` 的行），语义直接复用 :func:`app.payload.payload_dict.lookup`。
        ``target_fp`` 给了非空值时只返回「该目标的行 + 无目标的通吃行」，其它目标的行不返回；
        不给时全库可查。不命中返回 ``[]``：这是「这一格还空着」，不是「打不了」。
        """
        # 查库不抛「未知类别」：类别写错只意味着这一格没命中，调用方继续走即兴
        wanted, fp = payloads.index_key({"class": cls})[0], _norm_fp(target_fp)
        rows: list[dict[str, Any]] = []
        # payload_dict.lookup 只做浅拷贝，这里再包一层 _copy_row：返回的行必须改不动索引
        for row in map(_copy_row, payloads.lookup(self._index, wanted, ctx)):
            if not include_negative and _norm_text(row.get("state")) == "negative":
                continue
            row_fp = _norm_fp(row.get("target_fp"))
            if fp and row_fp and row_fp != fp:
                continue
            rows.append(row)
        rows.sort(key=_rank_of)
        return rows[:limit] if isinstance(limit, int) and limit >= 0 else rows

    def coverage(self) -> dict[str, Any]:
        """索引覆盖：每类条数 / 目标指纹数 / 状态分布 / 各轴去重值（看回流铺开没有）。"""
        classes: dict[str, int] = {name: 0 for name in payloads.PAYLOAD_CLASSES}
        states: dict[str, int] = {}
        waf_values: set[str] = set()
        target_fps: set[str] = set()
        seeds = 0
        for row in self._iter_rows():
            name = _norm_text(row.get("class"))
            classes[name] = classes.get(name, 0) + 1
            state = _norm_text(row.get("state")) or "unknown"
            states[state] = states.get(state, 0) + 1
            waf_values.add(_norm_text(row.get("waf")))
            target_fps.add(_norm_fp(row.get("target_fp")))
            seeds += 1 if row.get("seed") else 0
        return {"version": IDX_VERSION, "classes": classes, "total": len(self),
                "filled_classes": sum(1 for count in classes.values() if count > 0),
                "states": dict(sorted(states.items())), "seeds": seeds,
                "waf": sorted(waf_values), "target_fps": len(target_fps - {""})}

    # ------------------------------------------------------------------ 回流层
    def record_success(self, cls: str, payload_text: str, ctx: Mapping[str, Any] | None = None,
                       *, target_fp: str | None = None, evidence_id: str | None = None,
                       mutated_from: str | None = None, observed_at: Any = None) -> dict[str, Any]:
        """把**即兴打成功的变异**写回库 —— 回流层的入口。

        写回的六个字段（缺一个就不写，见各自的异常）：``payload``（这次真打通的原文，不是库里的
        老条目）/ ``context``（五维语境，缺维落 ``unset``）/ ``target_fp``（**必填**，分桶依据）/
        ``evidence_id``（**必填**，证据组 id）/ ``first_seen_at``（首现时间，合并时不动）/
        ``hits``（命中次数）。``mutated_from`` 记「这条是从哪条老弹药变出来的」，供复盘变异方向；
        返回落库后的回流行副本（``merged`` 标记是否并进了已有行）。
        """
        return self.merge_success({
            "class": cls, "payload": payload_text,
            "context": dict(ctx) if isinstance(ctx, Mapping) else {},
            "target_fp": target_fp, "evidence_id": evidence_id, "mutated_from": mutated_from,
            "state": "reflux", "source": "reflux", "observed_at": observed_at})

    def merge_success(self, success: Mapping[str, Any], *, evidence_id: str | None = None,
                      target_fp: str | None = None, observed_at: Any = None) -> dict[str, Any]:
        """把一条成功记录并进索引：同 ``target_fp`` 同形合并，**保留首现 evidence_id**。

        合并规则（三件都真发生，不是注释）：① ``hits`` 累加（首建行按 1 起算，``negative`` 语料行
        起算 0 —— 它本来就没打通）；② ``evidence_ids`` 追加本次证据，``evidence_id`` 只在空着时
        填，首现的那个 id 永远不被后来的覆盖；③ ``state`` 取更强的一个（``negative`` →
        ``reflux``）、``source`` 升为 ``reflux``、``last_seen_at`` 刷新。不同 ``target_fp`` 或不同
        形状的 payload 一律不合并（后者是另一种弹药，``hits`` 混在一起会让 ``promote`` 出来的
        ``seed`` 说不清是什么）。
        """
        if not isinstance(success, Mapping):
            raise TypeError(f"merge_success 只吃 Mapping 成功记录，收到 {type(success).__name__}")
        entry = dict(success)
        payload_text = entry.get("payload")
        if not isinstance(payload_text, str) or not payload_text.strip():
            raise PayloadTextRequired("回流缺 payload：成功记录必须带上真打通的那条弹药文本")
        _norm_class(entry.get("class", entry.get("payload_class")))
        fp = _norm_fp(target_fp if target_fp is not None else
                      entry.get("target_fp", entry.get("target_fingerprint")))
        if not fp:
            raise TargetFpRequired(
                "回流缺 target_fp：没有目标指纹就无法同形合并、无法跨任务迁移，成功记录不收")
        evidence = evidence_id if evidence_id is not None else entry.get("evidence_id")
        if evidence is None or not str(evidence).strip():
            for candidate in entry.get("evidence_ids") or ():
                if str(candidate or "").strip():
                    evidence = candidate
                    break
        if evidence is None or not str(evidence).strip():
            raise EvidenceIdRequired(
                "回流缺 evidence_id：成功必须绑证据组 id（services.evidence_schema.EvidenceGroup），"
                "无证据的回写一律不收")
        evidence = str(evidence).strip()
        moment = self._moment(observed_at if observed_at is not None else entry.get("observed_at"))
        key, shape = payloads.index_key(entry), payload_shape(payload_text)
        with self._lock:
            self._counters["records"] += 1
            row = self._find(key, shape)
            if row is None:
                row = self._make_row(key, entry, payload_text, shape, fp)
                row["source"], row["first_seen_at"] = "reflux", moment
                row["state"] = _stronger_state(row.get("state"), "reflux")
                self._index.setdefault(key, []).append(row)
                self._counters["writes"] += 1
                merged = False
            else:
                self._counters["merged"] += 1
                row["hits"] = int(row.get("hits") or 0) + 1
                merged = True
            if evidence not in row["evidence_ids"]:
                row["evidence_ids"].append(evidence)
            if not row["evidence_id"]:
                row["evidence_id"] = evidence
            row["state"] = _stronger_state(row.get("state"), "reflux")
            row["source"] = "reflux"
            row["last_seen_at"] = max(str(row.get("last_seen_at") or ""), moment)
            origin = str(entry.get("mutated_from") or "").strip()
            if origin and origin not in row["mutated_from"]:
                row["mutated_from"].append(origin)
            result = _copy_row(row)
        result["merged"] = merged
        return result

    def promote(self, threshold: int = SEED_PROMOTE_THRESHOLD) -> list[dict[str, Any]]:
        """把同形累计命中 ≥ ``threshold`` 的回流行提升为 ``seed``，返回被提升的行。

        这就是「跨任务迁移记账」：同一目标上反复打通的变异从「一次经验」变成「下次先试的弹药」，
        :meth:`lookup` 排序里 ``seed`` 排最前，提升会**真的改变下次的候选顺序**。三道闸必须同时
        满足：``hits >= threshold``、至少绑了一个 ``evidence_id``、还不是 ``seed``。阈值 < 1 直接
        抛 ``ValueError``（提升一切等于没有优先级）。
        """
        if isinstance(threshold, bool) or not isinstance(threshold, int):
            raise ValueError(f"promote 的 threshold 必须是整数，收到 {type(threshold).__name__}")
        if threshold < 1:
            raise ValueError(f"promote 的 threshold 必须 >= 1，收到 {threshold}")
        promoted: list[dict[str, Any]] = []
        moment = self._moment(None)
        with self._lock:
            for row in self._iter_rows():
                if row.get("seed") or int(row.get("hits") or 0) < threshold:
                    continue
                if not row.get("evidence_ids"):
                    continue  # 没有证据绑定不算真成功，不许提升
                row["seed"], row["promoted_at"] = True, moment
                self._counters["promoted"] += 1
                promoted.append(_copy_row(row))
        promoted.sort(key=_rank_of)
        return promoted

    def reflux_stats(self) -> dict[str, int]:
        """回流记账：写入条数 / 合并条数 / 提升条数 / 覆盖 target_fp 数（+ 明细）。

        ``records`` 是回写总次数（= ``writes`` + ``merged``）；``writes`` 是回写**新建**的行数；
        ``merged`` 是回写命中已有行的**合并**次数；``promoted`` 是被提升成 ``seed`` 的行数（累计）；
        ``target_fps`` 是全库覆盖的目标指纹数、``reflux_target_fps`` 是**回流行**覆盖的；
        ``ingest_records`` / ``ingest_merged`` 是建库摄取条数与摄取时撞车合并数；
        ``rows`` / ``reflux_rows`` / ``seed_rows`` / ``mutations`` 是行数与构成。
        """
        rows = list(self._iter_rows())
        reflux_rows = [row for row in rows if _norm_text(row.get("source")) == "reflux"]
        return {
            "records": self._counters["records"], "writes": self._counters["writes"],
            "merged": self._counters["merged"], "promoted": self._counters["promoted"],
            "ingest_records": self._counters["ingest_records"],
            "ingest_merged": self._counters["ingest_merged"],
            "target_fps": len({_norm_fp(row.get("target_fp")) for row in rows} - {""}),
            "reflux_target_fps": len({_norm_fp(r.get("target_fp")) for r in reflux_rows} - {""}),
            "rows": len(rows), "reflux_rows": len(reflux_rows),
            "seed_rows": sum(1 for row in rows if row.get("seed")),
            "mutations": sum(1 for row in rows if row.get("mutated_from"))}

    # ------------------------------------------------------------------ 持久化
    def export(self) -> dict[str, Any]:
        """导出成 JSON 可序列化的字典（行 + 四维轴 + 计数器），供跨进程持久化。"""
        ordered = sorted(self._iter_rows(), key=lambda row: str(row.get("id")))
        return {"version": EXPORT_VERSION, "axes": list(payloads.INDEX_AXES),
                "shape_rule": SHAPE_RULE, "rows": [_copy_row(row) for row in ordered],
                "stats": self.reflux_stats()}

    @classmethod
    def load(cls, payload: Mapping[str, Any], *,
             clock: Callable[[], Any] | None = None) -> "PayloadIndex":
        """从 :meth:`export` 的输出还原索引（四维键按行现算重建，坏行抛错）。"""
        if not isinstance(payload, Mapping):
            raise TypeError(f"load 需要 export() 的 Mapping，收到 {type(payload).__name__}")
        rows = payload.get("rows")
        if not isinstance(rows, (list, tuple)):
            raise ValueError("load 的输入缺 rows 列表：不是 export() 的产物")
        index = cls(clock=clock)
        for row in rows:
            index._restore_row(row)
        stats = payload.get("stats")
        if isinstance(stats, Mapping):
            for name in _COUNTER_KEYS:
                value = stats.get(name, 0)
                if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                    raise ValueError(f"load 的 stats.{name} 必须是非负整数，收到 {value!r}")
                index._counters[name] = value
        return index

    def to_entries(self) -> list[dict[str, Any]]:
        """导出成语料条目（Mapping 列表），可直接喂 ``payload_dict.build_index``。"""
        ordered = sorted(self._iter_rows(), key=lambda row: str(row.get("id")))
        return [{"id": row.get("id"), "class": row.get("class"),
                 "context": dict(row.get("context") or {}), "waf": row.get("waf"),
                 "target_fp": row.get("target_fp"), "payload": row.get("payload"),
                 "state": row.get("state"), "seed": bool(row.get("seed")),
                 "hits": int(row.get("hits") or 0), "evidence_id": row.get("evidence_id"),
                 "evidence_ids": list(row.get("evidence_ids") or ()),
                 "note": row.get("note", "")} for row in ordered]

    # ---------------------------------------------------------------- 只读视图
    def rows(self) -> list[dict[str, Any]]:
        """全部回流行（副本，按 id 排序），调试与报表用。"""
        return [_copy_row(row) for row in sorted(self._iter_rows(), key=lambda r: str(r.get("id")))]

    def seeds(self) -> list[dict[str, Any]]:
        """当前 ``seed`` 行（``lookup`` 里最优先返回的那批）。"""
        return [_copy_row(row) for row in self._iter_rows() if row.get("seed")]

    def reset(self) -> None:
        """清空行与计数器（测试/重放用；不改 ``clock``）。"""
        with self._lock:
            self._index.clear()
            for name in self._counters:
                self._counters[name] = 0

    def __len__(self) -> int:
        return sum(len(bucket) for bucket in self._index.values())

    def __contains__(self, shape_or_id: object) -> bool:
        token = _norm_text(shape_or_id)
        return any(_norm_text(row.get("shape")) == token or _norm_text(row.get("id")) == token
                   for row in self._iter_rows())

    def __repr__(self) -> str:  # pragma: no cover - 只为人读日志
        stats = self.reflux_stats()
        return (f"<PayloadIndex rows={stats['rows']} seeds={stats['seed_rows']} "
                f"reflux={stats['reflux_rows']} fps={stats['target_fps']}>")

    # -------------------------------------------------------------------- 内部
    def _iter_rows(self) -> Iterator[dict[str, Any]]:
        """遍历所有回流行（不加锁；写路径都在锁内完成）。"""
        for bucket in self._index.values():
            for row in bucket:
                yield row

    def _moment(self, observed_at: Any) -> str:
        """把 ``observed_at`` 归一成 ISO 字符串；缺省取 ``clock``。"""
        if observed_at is None:
            observed_at = self._clock() if self._clock is not None else datetime.now(timezone.utc)
        if isinstance(observed_at, str) and observed_at.strip():
            return observed_at.strip()
        if isinstance(observed_at, datetime):
            moment = observed_at if observed_at.tzinfo else observed_at.replace(tzinfo=timezone.utc)
            return moment.isoformat()
        raise PayloadIndexError(
            f"时间戳必须是 datetime 或非空 ISO 字符串，收到 {type(observed_at).__name__}")

    def _find(self, key: tuple, shape: str) -> dict[str, Any] | None:
        """在同四维键的桶里找同形行（桶内行数通常个位数，线性扫够了）。"""
        for row in self._index.get(key, ()):
            if row.get("shape") == shape:
                return row
        return None

    def _make_row(self, key: tuple, entry: Mapping[str, Any], payload_text: str,
                  shape: str, target_fp: str) -> dict[str, Any]:
        """造一条回流行（首现时间留空由调用方按来源补；命中次数按状态起算）。"""
        class_name = key[0]
        state = _norm_text(entry.get("state")) or "reflux"
        return {
            "id": str(entry.get("id") or _row_id(key, shape, class_name)), "class": class_name,
            "context": {str(dim): str(value) for dim, value in key[1]},
            "waf": _norm_text(key[2]), "target_fp": target_fp, "payload": payload_text,
            "shape": shape, "state": state, "seed": bool(entry.get("seed", False)),
            "hits": 0 if state == "negative" else 1, "evidence_id": "", "evidence_ids": [],
            "first_seen_at": "", "last_seen_at": "", "promoted_at": "", "mutated_from": [],
            "source": _norm_text(entry.get("source")) or "corpus", "note": entry.get("note", "")}

    def _absorb(self, row: dict[str, Any], *, evidence_id: str = "",
                extra_ids: Sequence[str] = (), state: str = "",
                mutated_from: Any = None, source: str = "") -> None:
        """把一次摄取/回写并进已有行：证据追加、首现 evidence_id 不动、状态取更强。"""
        row["hits"] = int(row.get("hits") or 0) + 1
        for candidate in [evidence_id, *extra_ids]:
            token = str(candidate or "").strip()
            if token and token not in row["evidence_ids"]:
                row["evidence_ids"].append(token)
            if token and not row["evidence_id"]:
                row["evidence_id"] = token
        if state:
            row["state"] = _stronger_state(row.get("state"), state)
        origin = str(mutated_from or "").strip()
        if origin and origin not in row["mutated_from"]:
            row["mutated_from"].append(origin)
        if source:
            row["source"] = source

    def _ingest_prebuilt(self, source: Mapping[Any, Any]) -> None:
        """摄取 :func:`app.payload.payload_dict.build_index` 的输出（键即权威）。"""
        for key, bucket in source.items():
            parts = self._split_key(key)
            for item in (bucket if isinstance(bucket, (list, tuple)) else [bucket]):
                if not isinstance(item, Mapping):
                    raise TypeError(f"索引桶里的行必须是 Mapping，收到 {type(item).__name__}")
                entry = dict(item)
                if parts is not None:
                    class_name, ctx, waf, fp = parts
                    entry.setdefault("class", class_name)
                    entry.setdefault("waf", waf)
                    entry.setdefault("target_fp", fp)
                    if not isinstance(entry.get("context"), Mapping):
                        entry["context"] = dict(ctx)
                self.add(entry)

    @staticmethod
    def _split_key(key: Any) -> tuple[str, dict[str, str], str, str] | None:
        """把四维键拆回 ``(class, context, waf, target_fp)``；形状不对返回 ``None``。"""
        if not isinstance(key, tuple) or len(key) != len(payloads.INDEX_AXES):
            return None
        if not isinstance(key[1], tuple):
            return None
        ctx: dict[str, str] = {}
        for pair in key[1]:
            if not (isinstance(pair, tuple) and len(pair) == 2):
                return None
            ctx[str(pair[0])] = str(pair[1])
        return str(key[0]), ctx, str(key[2]), str(key[3])

    def _restore_row(self, row: Any) -> None:
        """从导出数据还原一行（字段严格校验，四维键与形状按内容现算）。"""
        if not isinstance(row, Mapping):
            raise TypeError(f"导出数据里的行必须是 Mapping，收到 {type(row).__name__}")
        payload_text = row.get("payload")
        if not isinstance(payload_text, str) or not payload_text.strip():
            raise PayloadTextRequired("导出数据里有行缺 payload，拒绝还原")
        class_name, target_fp = _norm_class(row.get("class")), _norm_fp(row.get("target_fp"))
        if not target_fp:
            raise TargetFpRequired("导出数据里有行缺 target_fp，拒绝还原")
        ctx = row.get("context")
        key = payloads.index_key({"class": class_name, "target_fp": target_fp,
                                  "context": dict(ctx) if isinstance(ctx, Mapping) else {},
                                  "waf": row.get("waf", "")})
        restored = self._make_row(key, row, payload_text, payload_shape(payload_text), target_fp)
        restored["hits"] = max(int(row.get("hits") or 0), 0)  # 命中次数只认非负整数
        restored["seed"] = bool(row.get("seed", False))
        for stamp in ("first_seen_at", "last_seen_at", "promoted_at"):
            restored[stamp] = str(row.get(stamp) or "")
        ids = [str(i).strip() for i in (row.get("evidence_ids") or ()) if str(i or "").strip()]
        first = str(row.get("evidence_id") or "").strip()
        restored["evidence_ids"] = list(dict.fromkeys([first, *ids])) if first else ids
        restored["evidence_id"] = first or (restored["evidence_ids"][0] if restored["evidence_ids"] else "")
        mutated = [str(i).strip() for i in (row.get("mutated_from") or ()) if str(i or "").strip()]
        restored["mutated_from"] = list(dict.fromkeys(mutated))
        if self._find(key, restored["shape"]) is not None:
            raise ValueError(f"导出数据里有重复行（同键同形）: {restored['id']}")
        self._index.setdefault(key, []).append(restored)


# -------------------------------------------------------------- 模块级便捷入口
def build(source: Any = None, *, entries: Iterable[Mapping[str, Any]] | None = None,
          clock: Callable[[], Any] | None = None) -> PayloadIndex:
    """模块级 :meth:`PayloadIndex.build` 快捷入口（``from ... import build`` 直接用）。"""
    return PayloadIndex.build(source, entries=entries, clock=clock)


def lookup(index: PayloadIndex, cls: str, ctx: Mapping[str, Any] | None = None,
           target_fp: str | None = None) -> list[dict[str, Any]]:
    """模块级查库入口：等价 ``index.lookup(cls, ctx, target_fp)``。"""
    if not isinstance(index, PayloadIndex):
        raise TypeError(f"lookup 需要 PayloadIndex，收到 {type(index).__name__}")
    return index.lookup(cls, ctx, target_fp)


__all__ = [
    "ClassRequired", "EXPORT_VERSION", "EvidenceIdRequired", "IDX_VERSION", "PayloadIndex",
    "PayloadIndexError", "PayloadTextRequired", "ROW_ID_PREFIX", "SEED_PROMOTE_THRESHOLD",
    "SHAPE_RULE", "TargetFpRequired", "build", "lookup", "payload_shape",
]
