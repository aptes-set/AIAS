"""S8-05 finding 复测：重跑 PoC → 判定 → 写回 finding。

对等 ARTEX ``server/finding_retests.go``：那边一条复测 = 一次独立会话，工具记录**唯一**
结论（reproduced / fixed / inconclusive），会话结束且结论为 fixed 时把 finding 改成已修复，
其它结论保留原状态与原证据。AIAS 没有复测 Agent，语义等价物是「可注入执行器 + 状态机 +
按指纹写回」：

    queued → running → done / error        执行器 = callable(finding) -> dict

三条不能省的设计：

① **同一 finding 同时只允许一个活跃复测**：复测会改 finding 状态，两个并发复测互相覆盖
   （A 判 fixed、B 判 confirmed，谁最后写谁赢），所以重复起直接拒、不排队——排队只是把
   覆盖推后发生。
② **状态机要炸**：queued 只能进 running，running 才能进 done/error；非法迁移抛带错误码的
   :class:`RetestError`，把「把结论写回一个根本没跑起来的复测」挡在写入之前。
③ **执行器异常也是一条结论**：PoC 跑挂必须落 ``state/verdict=error`` 并保留异常原文，
   否则等于静默判 fixed——那是复测最贵的错。

finding 关联用 :func:`app.runtime.optimistic.finding_fingerprint`（task/类型/归一化 url/
参数）而不是 finding id：同一漏洞被不同任务重复发现时 id 会变、指纹不变，复测要改的是
「这个漏洞的当前状态」。依赖全部注入（executor / findings / clock），模块不读墙钟、不发
请求，同一串输入必然得到同一串状态，单测断言的是事实而不是时序。
"""
from __future__ import annotations

import copy
import hashlib
import threading
import time
import uuid
from dataclasses import dataclass, field, replace
from enum import Enum
from typing import Any, Callable, Mapping

__all__ = [
    "ACTIVE_STATES", "TERMINAL_STATES", "TRANSITIONS", "MemoryFindingStore", "Retest",
    "RetestError", "RetestErrorCode", "RetestService", "RetestState", "RetestVerdict",
    "active_retests", "assert_transition", "coerce_verdict", "default_executor",
    "default_service", "fingerprint_of", "finish_retest", "register_retest_candidate",
    "reset_service", "retest_finding", "retests_for_finding", "start_retest",
    "verdict_from_result",
]


# ------------------------------------------------------------------ 判定与状态


class RetestVerdict(str, Enum):
    """复测结论：confirmed 仍在 / fixed 已修 / partial 部分修复 / inconclusive 判不了 /
    error 复测本身失败。多出的 ``partial`` 是必需的：把「半修」记成任一端都是撒谎。"""

    CONFIRMED = "confirmed"
    FIXED = "fixed"
    PARTIAL = "partial"
    INCONCLUSIVE = "inconclusive"
    ERROR = "error"


#: 外部别名 → 枚举值。ARTEX 用 ``reproduced`` 表示「仍存在」，报告层习惯 ``still_exists``；
#: 认不出的值一律抛错，不猜成 ``inconclusive``（那会让一次拼错变成一条合法结论）。
_VERDICT_ALIASES: dict[str, str] = {
    "confirmed": "confirmed", "reproduced": "confirmed", "still_exists": "confirmed",
    "fixed": "fixed", "gone": "fixed", "not_reproduced": "fixed", "patched": "fixed",
    "partial": "partial", "partially_fixed": "partial",
    "inconclusive": "inconclusive", "unknown": "inconclusive", "blocked": "inconclusive",
    "error": "error", "failed": "error",
}


class RetestState(str, Enum):
    """状态机：``queued`` → ``running`` → ``done`` / ``error``（终态不可再迁）。"""

    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    ERROR = "error"


#: 迁移表写成显式数据而不是 if 串：合法迁移能被测试逐条遍历，评审也一眼看完。
TRANSITIONS: dict[str, frozenset[str]] = {
    RetestState.QUEUED.value: frozenset({RetestState.RUNNING.value}),
    RetestState.RUNNING.value: frozenset({RetestState.DONE.value, RetestState.ERROR.value}),
    RetestState.DONE.value: frozenset(),
    RetestState.ERROR.value: frozenset(),
}
#: 活跃态 = 占用「该 finding 唯一复测名额」的状态；终态 = 结论已定、只能走下一次 attempt。
ACTIVE_STATES: frozenset[str] = frozenset({RetestState.QUEUED.value, RetestState.RUNNING.value})
TERMINAL_STATES: frozenset[str] = frozenset({RetestState.DONE.value, RetestState.ERROR.value})


class RetestErrorCode:
    """错误码。HTTP 层把它放进 detail，调用方按码分支而不是猜中文文案。"""

    FINDING_REQUIRED = "finding_required"
    FINDING_NOT_FOUND = "finding_not_found"
    RETEST_NOT_FOUND = "retest_not_found"
    ILLEGAL_TRANSITION = "illegal_transition"
    DUPLICATE_ACTIVE = "duplicate_active"
    VERDICT_INVALID = "verdict_invalid"
    EXECUTOR_UNAVAILABLE = "executor_unavailable"


class RetestError(ValueError):
    """复测的**业务**错误（不是执行器异常）：一律带错误码。"""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"[{code}] {message}")
        self.code, self.message = str(code), str(message)

    def as_dict(self) -> dict[str, str]:
        return {"code": self.code, "message": self.message}


def assert_transition(current: str, target: str) -> None:
    """状态机闸门：非法迁移抛 ``illegal_transition``，文案里带上「允许去哪儿」。"""
    allowed = TRANSITIONS.get(str(current), frozenset())
    if str(target) not in allowed:
        raise RetestError(
            RetestErrorCode.ILLEGAL_TRANSITION,
            f"复测状态不能从 {current} 迁移到 {target}；"
            f"允许：{sorted(allowed) or '无（终态不可迁）'}",
        )


def coerce_verdict(value: Any) -> RetestVerdict:
    """收敛外部结论：认不出抛 ``verdict_invalid``（错误要炸在入口，不许降级成判不了）。"""
    if isinstance(value, RetestVerdict):
        return value
    key = _VERDICT_ALIASES.get(str(value or "").strip().lower())
    if key is None:
        raise RetestError(
            RetestErrorCode.VERDICT_INVALID,
            f"verdict={value!r} 非法；取值域 {[item.value for item in RetestVerdict]}",
        )
    return RetestVerdict(key)


def verdict_from_result(result: Any) -> RetestVerdict:
    """执行器返回值 → 判定。

    优先级：显式 ``verdict`` > ``error`` 非空 > ``partial`` > ``reproduced`` > ``fixed``。
    显式结论永远压过布尔位，这样执行器想给「部分修复」这种细结论时不会被
    ``reproduced=True`` 抢走。
    """
    if not isinstance(result, Mapping):
        return RetestVerdict.INCONCLUSIVE
    if result.get("verdict"):
        try:
            return coerce_verdict(result["verdict"])
        except RetestError:  # 认不出的显式结论 → 继续看布尔位，异常不该决定结论
            pass
    if result.get("error"):
        return RetestVerdict.ERROR
    if result.get("partial") is True:
        return RetestVerdict.PARTIAL
    reproduced = result.get("reproduced", result.get("still_exists"))
    if reproduced is True:
        return RetestVerdict.CONFIRMED
    if reproduced is False or result.get("fixed") is True:
        return RetestVerdict.FIXED
    return RetestVerdict.INCONCLUSIVE


def fingerprint_of(finding: Mapping[str, Any]) -> str:
    """finding → 复测关联指纹（优先走 runtime 的归一化指纹）。

    缺 url / runtime 导入失败时退化成 finding 自身标识的摘要，**绝不抛错**：它挂在
    ``Verifier.write_back`` 的返回路径上，抛一次就会让一次成功的写回看起来像失败。
    退化分支前缀 ``fp_retest_``，运维一眼能看出「这条没有可归一化的 url」。
    """
    record = finding if isinstance(finding, Mapping) else {}
    task_id = record.get("task_id") or ""
    vuln = record.get("vuln_type") or record.get("type") or record.get("title") or ""
    url = record.get("url") or record.get("target") or ""
    try:
        from app.runtime.optimistic import finding_fingerprint

        return finding_fingerprint(task_id, vuln, url, record.get("param") or "")
    except Exception:  # noqa: BLE001 - 归一化失败不能波及写回，退化到局部摘要
        seed = "|".join(
            str(item or "") for item in (task_id, vuln, record.get("id"), record.get("evidence_ref"))
        )
        return "fp_retest_" + hashlib.sha256(seed.encode("utf-8")).hexdigest()[:32]


def _await_sync(awaitable: Any) -> Any:
    """同步跑完 awaitable：没有事件循环就 ``asyncio.run``，有循环则交给临时线程。

    执行器契约是同步 callable，而 ``app.agent.executor.execute_tool`` 是 async；在有
    事件循环的调用栈里再 ``asyncio.run`` 会直接报 "loop already running"，所以那种情况
    下新起线程跑它自己的循环。
    """
    import asyncio

    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(awaitable)
    box: dict[str, Any] = {}

    def _run() -> None:
        try:
            box["value"] = asyncio.run(awaitable)
        except BaseException as exc:  # noqa: BLE001 - 原样带回调用线程
            box["error"] = exc

    worker = threading.Thread(target=_run, name="retest-executor")
    worker.start()
    worker.join()
    if "error" in box:
        raise box["error"]
    return box.get("value")


def default_executor(finding: Mapping[str, Any]) -> dict[str, Any]:
    """默认执行器：薄封装 ``app.agent.executor.execute_tool``（异步 → 同步）。

    只做三件事：取 finding 上记录的重跑工具与参数 → 调一次工具 → 结果回成 dict。
    「怎么重跑 PoC」由 finding 自己带（``retest_tool`` / ``retest_args``），这里不猜、
    不拼 payload——猜出来的复测结论比不复测更危险。没带工具名直接抛
    ``executor_unavailable``，让上层落成 error 结论而不是一条假的 fixed。
    """
    tool = str(finding.get("retest_tool") or "").strip()
    if not tool:
        raise RetestError(
            RetestErrorCode.EXECUTOR_UNAVAILABLE,
            "finding 未记录 retest_tool，默认执行器无法重跑 PoC；请注入 executor",
        )
    from app.agent.executor import execute_tool

    result = execute_tool(
        tool, dict(finding.get("retest_args") or {}), int(finding.get("user_id") or 0),
        str(finding.get("task_id") or ""),
    )
    if hasattr(result, "__await__"):
        result = _await_sync(result)
    if isinstance(result, Mapping):
        return dict(result)
    return {"verdict": RetestVerdict.INCONCLUSIVE.value,
            "detail": f"工具返回非映射：{type(result).__name__}"}


# ---------------------------------------------------------------------- 实体


@dataclass
class Retest:
    """一次复测。``attempt`` 是同一 finding 的第几次（1 起）：同一漏洞「改了再验」是常态，
    历史必须留得住，所以是追加第 N 条而不是覆盖上一条——「验三次才修好」和「一次修好」
    的可信度完全不同。"""

    retest_id: str
    finding_id: str
    task_id: str = ""
    attempt: int = 1
    state: str = RetestState.QUEUED.value
    verdict: str = ""
    started_at: float | None = None
    finished_at: float | None = None
    evidence_ref: str = ""
    error: str = ""
    fingerprint: str = ""
    result: dict[str, Any] = field(default_factory=dict)

    @property
    def active(self) -> bool:
        """是否仍占用「该 finding 的唯一复测名额」。"""
        return self.state in ACTIVE_STATES

    def to_dict(self) -> dict[str, Any]:
        """JSON 友好字典（HTTP 层与测试都消费这个形状）。"""
        return dict(
            retest_id=self.retest_id, finding_id=self.finding_id, task_id=self.task_id,
            attempt=self.attempt, state=self.state, verdict=self.verdict,
            started_at=self.started_at, finished_at=self.finished_at,
            evidence_ref=self.evidence_ref, error=self.error, fingerprint=self.fingerprint,
            result=copy.deepcopy(self.result),
        )


class MemoryFindingStore:
    """按指纹关联的 finding 快照库（内存版）。

    只做「写快照 / 按 id 读 / 按指纹读」三件事；存在的理由不是持久化，而是让写回有地方
    落且可被断言。生产换成 DB 查询即可，写回规则不在这里（在
    :meth:`RetestService.write_back`），所以换存储不会改坏判定。
    """

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._by_id: dict[str, dict[str, Any]] = {}
        self._by_fp: dict[str, str] = {}

    def put(self, finding: Mapping[str, Any], *, fingerprint: str = "") -> str:
        """写入/覆盖一条 finding 快照，返回指纹；缺 id 直接抛错。"""
        record = copy.deepcopy(dict(finding))
        finding_id = str(record.get("id") or record.get("finding_id") or "").strip()
        if not finding_id:
            raise RetestError(RetestErrorCode.FINDING_REQUIRED, "finding 缺少 id，无法登记复测")
        with self._lock:
            fp = str(fingerprint or record.get("fingerprint") or "").strip() or fingerprint_of(record)
            record["fingerprint"] = fp
            self._by_id[finding_id] = record
            self._by_fp[fp] = finding_id
            return fp

    def get(self, finding_id: str) -> dict[str, Any] | None:
        with self._lock:
            record = self._by_id.get(str(finding_id or "").strip())
        return None if record is None else copy.deepcopy(record)

    def by_fingerprint(self, fingerprint: str) -> dict[str, Any] | None:
        with self._lock:
            finding_id = self._by_fp.get(str(fingerprint or ""))
        return None if finding_id is None else self.get(finding_id)

    def findings(self) -> list[dict[str, Any]]:
        with self._lock:
            return [copy.deepcopy(record) for record in self._by_id.values()]


# ---------------------------------------------------------------------- 编排器


class RetestService:
    """复测编排器：起复测 / 跑执行器 / 定结论 / 写回 finding。

    单实例持状态、线程安全（一把 RLock 护住复测表，finding 库自带锁）。依赖全部从构造
    函数注入：``executor`` 换执行器、``findings`` 换存储、``clock`` 换时钟。
    """

    def __init__(
        self,
        *,
        executor: Callable[[Mapping[str, Any]], Any] | None = None,
        findings: MemoryFindingStore | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._executor = executor if executor is not None else default_executor
        self._findings = findings if findings is not None else MemoryFindingStore()
        self._clock = clock if clock is not None else time.time
        self._lock = threading.RLock()
        self._retests: dict[str, Retest] = {}

    def _now(self) -> float:
        return float(self._clock())

    @staticmethod
    def _snapshot(retest: Retest) -> Retest:
        """出参一律是快照：调用方改返回值改不到内部状态。"""
        return replace(retest, result=copy.deepcopy(retest.result))

    @property
    def findings(self) -> MemoryFindingStore:
        return self._findings

    # -------------------------------------------------------------- 候选登记

    def register_candidate(self, finding: Mapping[str, Any]) -> str:
        """把一条 finding 登记为「待复测候选」，返回指纹。

        verifier 写回成功后调这里：写回意味着这条 finding 的可信度变了，值得再验一次现状。
        登记幂等（同指纹覆盖同一条），所以写回重放不会把候选队列灌长。
        """
        if not isinstance(finding, Mapping):
            raise RetestError(
                RetestErrorCode.FINDING_REQUIRED,
                f"finding 必须是 dict，收到 {type(finding).__name__}",
            )
        record = dict(finding)
        record["retest_candidate"] = True
        return self._findings.put(record)

    def candidates(self) -> list[dict[str, Any]]:
        """当前待复测候选（按写回顺序）。"""
        return [item for item in self._findings.findings() if item.get("retest_candidate")]

    def get_finding(self, finding_id: str) -> dict[str, Any] | None:
        """按 id 读 finding 快照（写回之后查这里）。"""
        return self._findings.get(finding_id)

    def get_retest(self, retest_id: str) -> Retest | None:
        with self._lock:
            stored = self._retests.get(str(retest_id or ""))
        return None if stored is None else self._snapshot(stored)

    # ---------------------------------------------------------------- 起复测

    def start_retest(
        self,
        finding_id: str,
        *,
        task_id: str = "",
        attempt: int | None = None,
        executor: Callable[[Mapping[str, Any]], Any] | None = None,
        run: bool = False,
    ) -> Retest:
        """起一条复测（``queued``）；``run=True`` 则一路跑到终态再返回。

        两道前置闸门：finding 必须存在，且该 finding 当前没有活跃复测。校验与建记录在
        同一把锁里——否则「检查没有 → 建记录」之间的窗口足够两个请求都通过检查。
        """
        target_id = str(finding_id or "").strip()
        if not target_id:
            raise RetestError(
                RetestErrorCode.FINDING_REQUIRED, "复测必须关联 finding：finding_id 不能为空"
            )
        with self._lock:
            finding = self._findings.get(target_id)
            if finding is None:
                raise RetestError(
                    RetestErrorCode.FINDING_NOT_FOUND, f"finding {target_id} 未登记，无法发起复测"
                )
            busy = [item for item in self._retests.values()
                    if item.finding_id == target_id and item.state in ACTIVE_STATES]
            if busy:
                raise RetestError(
                    RetestErrorCode.DUPLICATE_ACTIVE,
                    f"finding {target_id} 已有活跃复测 {busy[0].retest_id}"
                    f"（第 {busy[0].attempt} 次，状态 {busy[0].state}）；"
                    "同一 finding 同时只允许一个活跃复测",
                )
            history = [item.attempt for item in self._retests.values()
                       if item.finding_id == target_id]
            retest = Retest(
                retest_id=f"rts_{uuid.uuid4().hex[:12]}",
                finding_id=target_id,
                task_id=str(task_id or finding.get("task_id") or ""),
                attempt=int(attempt if attempt is not None else max(history, default=0) + 1),
                fingerprint=str(finding.get("fingerprint") or ""),
            )
            self._retests[retest.retest_id] = retest
            created = self._snapshot(retest)
        return self.run_retest(created.retest_id, executor=executor) if run else created

    def _enter_running(self, retest_id: str) -> Retest:
        """``queued`` → ``running``，第一次进 running 时记 ``started_at``。"""
        with self._lock:
            stored = self._retests.get(str(retest_id or ""))
            if stored is None:
                raise RetestError(RetestErrorCode.RETEST_NOT_FOUND, f"复测 {retest_id} 不存在")
            assert_transition(stored.state, RetestState.RUNNING.value)
            stored.state = RetestState.RUNNING.value
            if stored.started_at is None:
                stored.started_at = self._now()
            return self._snapshot(stored)

    def run_retest(
        self, retest_id: str, *, executor: Callable[[Mapping[str, Any]], Any] | None = None
    ) -> Retest:
        """跑一次 PoC 并落到终态。

        执行器异常**不外抛**，而是转成一条 error 结论（带异常类型与原文）：这条记录留在
        复测历史里，比一个永远卡在 running 的复测有用得多。
        """
        retest = self._enter_running(retest_id)
        finding = self._findings.get(retest.finding_id) or {}
        runner = executor if executor is not None else self._executor
        try:
            raw = runner(dict(finding))
        except Exception as exc:  # noqa: BLE001 - 执行器异常即一条 error 结论
            return self.finish_retest(
                retest.retest_id, verdict=RetestVerdict.ERROR,
                error=f"{type(exc).__name__}: {exc}",
            )
        result = dict(raw) if isinstance(raw, Mapping) else {}
        return self.finish_retest(
            retest.retest_id,
            verdict=verdict_from_result(raw),
            evidence_ref=str(result.get("evidence_ref") or finding.get("evidence_ref") or ""),
            result=result,
        )

    # ---------------------------------------------------------------- 定结论

    def finish_retest(
        self,
        retest_id: str,
        *,
        verdict: Any,
        evidence_ref: str = "",
        error: str = "",
        result: Mapping[str, Any] | None = None,
    ) -> Retest:
        """给 ``running`` 的复测定结论、写回 finding、落终态。

        结论 → 状态：``error`` 落 ``state=error``，其余落 ``state=done``（之后任何迁移都会
        被 :func:`assert_transition` 拒掉，等于「结论只写一次」）。写回失败不回滚状态机
        （复测这一步真的跑过了），但异常原文会追加进 ``retest.error``，让人能从复测记录里
        看到「结论没落到 finding 上」。
        """
        judge = coerce_verdict(verdict)
        target = RetestState.ERROR.value if judge is RetestVerdict.ERROR else RetestState.DONE.value
        with self._lock:
            stored = self._retests.get(str(retest_id or ""))
            if stored is None:
                raise RetestError(RetestErrorCode.RETEST_NOT_FOUND, f"复测 {retest_id} 不存在")
            assert_transition(stored.state, target)
            stamp = self._now()
            stored.state = target
            stored.verdict = judge.value
            if evidence_ref:
                stored.evidence_ref = str(evidence_ref)
            stored.error = str(error or "")
            stored.result = dict(result or {})
            stored.started_at = stamp if stored.started_at is None else stored.started_at
            stored.finished_at = stamp
            snapshot = self._snapshot(stored)
        try:
            self.write_back(snapshot)
        except Exception as exc:  # noqa: BLE001 - 写回失败只留痕，不改复测结论
            note = ("finding 已不存在，结论未写回" if isinstance(exc, RetestError)
                    else f"finding 写回失败：{type(exc).__name__}: {exc}")
            with self._lock:
                stored = self._retests.get(snapshot.retest_id)
                if stored is not None:
                    stored.error = f"{stored.error}；{note}" if stored.error else note
        return self.get_retest(snapshot.retest_id) or snapshot

    # ------------------------------------------------------------------ 写回

    def write_back(self, retest: Retest) -> dict[str, Any] | None:
        """把复测结论写回 finding（按指纹关联），返回写回后的快照。

        规则与 ARTEX 对齐：``fixed`` → finding.status 改成 fixed（原证据与 evidence_ref 不动，
        复测结论另存历史）；``confirmed`` → ``confirmed_count`` +1（漏洞还在，计数才是唯一
        有信息量的增量）；``partial`` 记 ``partial_count``；``inconclusive`` / ``error`` 只追加
        历史、记 ``last_retest_verdict``，**一律不改 status**——把「判不了」写成「修好了」是
        复测最危险的失败模式。``error`` 结论不消费候选状态：这次没验成，漏洞仍然待复测。
        """
        finding = self._findings.get(retest.finding_id)
        if finding is None:
            raise RetestError(
                RetestErrorCode.FINDING_NOT_FOUND,
                f"finding {retest.finding_id} 已不存在，复测结论无法写回",
            )
        updated = copy.deepcopy(finding)
        updated["fingerprint"] = finding.get("fingerprint") or fingerprint_of(finding)
        if retest.verdict == RetestVerdict.FIXED.value:
            updated["status"] = "fixed"
        if retest.verdict == RetestVerdict.CONFIRMED.value:
            updated["confirmed_count"] = int(updated.get("confirmed_count") or 0) + 1
        if retest.verdict == RetestVerdict.PARTIAL.value:
            updated["partial_count"] = int(updated.get("partial_count") or 0) + 1
        updated["retest_history"] = list(updated.get("retest_history") or ()) + [{
            "retest_id": retest.retest_id, "attempt": retest.attempt, "state": retest.state,
            "verdict": retest.verdict, "evidence_ref": retest.evidence_ref,
            "finished_at": retest.finished_at, "error": retest.error,
        }]
        updated["last_retest_verdict"] = retest.verdict
        updated["retest_updated_at"] = retest.finished_at
        if retest.verdict != RetestVerdict.ERROR.value:
            updated["retest_candidate"] = False      # 验过一次就不在候选队列里了
        self._findings.put(updated, fingerprint=updated["fingerprint"])
        return updated

    # ------------------------------------------------------------------ 查询

    def active_retests(self) -> list[Retest]:
        """活跃复测列表，**按 finding 去重**（同一 finding 只留 attempt 最大的那条）。

        去重在这里做第二道保险：``start_retest`` 已经拒绝重复起，但历史数据可能带进两条
        活跃记录（旧版本、手工改库）。列表里出现两条会让调用方以为有两个并行复测、据此
        判定「有人在覆盖我」——先把重复挡在列表层。
        """
        with self._lock:
            newest: dict[str, Retest] = {}
            for item in self._retests.values():
                if item.state not in ACTIVE_STATES:
                    continue
                current = newest.get(item.finding_id)
                if current is None or (item.attempt, item.retest_id) > (current.attempt,
                                                                       current.retest_id):
                    newest[item.finding_id] = item
            rows = sorted(newest.values(), key=lambda r: (r.started_at or 0.0, r.retest_id))
            return [self._snapshot(item) for item in rows]

    def retests_for_finding(self, finding_id: str) -> list[Retest]:
        """某 finding 的全部复测历史（attempt 升序）。"""
        target = str(finding_id or "").strip()
        with self._lock:
            rows = sorted(
                (item for item in self._retests.values() if item.finding_id == target),
                key=lambda r: (r.attempt, r.retest_id),
            )
            return [self._snapshot(item) for item in rows]

    def stats(self) -> dict[str, int]:
        """按状态计数（运维看板与验收脚本共用）。"""
        counts = {state.value: 0 for state in RetestState}
        with self._lock:
            for item in self._retests.values():
                counts[item.state] = counts.get(item.state, 0) + 1
            counts["total"] = len(self._retests)
            counts["candidates"] = len(self.candidates())
        return counts


# ------------------------------------------------------------------ 默认实例

_DEFAULT_SERVICE: RetestService | None = None
_DEFAULT_LOCK = threading.RLock()


def default_service() -> RetestService:
    """进程内默认编排器（惰性建，双检加锁）——HTTP 层与 write_back 的候选登记共用它。"""
    global _DEFAULT_SERVICE
    with _DEFAULT_LOCK:
        if _DEFAULT_SERVICE is None:
            _DEFAULT_SERVICE = RetestService()
        return _DEFAULT_SERVICE


def reset_service(service: RetestService | None = None) -> RetestService:
    """换掉默认编排器（测试/灰度）；``None`` = 新建一个空的内存版。"""
    global _DEFAULT_SERVICE
    with _DEFAULT_LOCK:
        _DEFAULT_SERVICE = service if service is not None else RetestService()
        return _DEFAULT_SERVICE


def register_retest_candidate(finding: Mapping[str, Any]) -> str:
    """verifier 写回后的唯一入口：登记复测候选，返回指纹（登记失败返回空串）。

    **永不抛错**：它挂在 :meth:`Verifier.write_back` 的返回路径上，抛一次就会让一次成功的
    写回看起来像失败。失败时返回空串、候选队列里就没有这条——复测起点严格跟着 verifier
    的实际成功走，不做「先登记再祈祷写回成功」。
    """
    if not isinstance(finding, Mapping):
        return ""
    try:
        return default_service().register_candidate(finding)
    except Exception:  # noqa: BLE001 - 旁路登记失败不改写回结果
        return ""


def start_retest(finding_id: str, **kwargs: Any) -> Retest:
    """默认编排器上的 ``start_retest``（模块级入口，便于 worker 直接调）。"""
    return default_service().start_retest(finding_id, **kwargs)


def finish_retest(retest_id: str, **kwargs: Any) -> Retest:
    """默认编排器上的 ``finish_retest``（HTTP 层与手工补录共用一个入口）。"""
    return default_service().finish_retest(retest_id, **kwargs)


def active_retests() -> list[Retest]:
    """默认编排器上的活跃复测列表（已按 finding 去重）。"""
    return default_service().active_retests()


def retests_for_finding(finding_id: str) -> list[Retest]:
    """默认编排器上某 finding 的复测历史。"""
    return default_service().retests_for_finding(finding_id)


def retest_finding(
    finding: Mapping[str, Any] | str,
    *,
    task_id: str = "",
    executor: Callable[[Mapping[str, Any]], Any] | None = None,
) -> Retest:
    """一条 finding 走完整复测：登记候选 → 起复测 → 跑 PoC → 判定 → 写回。

    ``finding`` 既可以是一条 finding 记录（顺带登记为候选），也可以是已登记 finding 的 id。
    这是「一按就验」的入口；要分步（先 queued、人工定结论）就用 ``start_retest`` +
    ``finish_retest``。
    """
    service = default_service()
    if isinstance(finding, Mapping):
        service.register_candidate(finding)
        finding_id = str(finding.get("id") or finding.get("finding_id") or "")
    else:
        finding_id = str(finding or "")
    return service.start_retest(finding_id, task_id=task_id, executor=executor, run=True)
