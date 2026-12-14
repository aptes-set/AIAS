"""六类触发器的规格模型与校验。

ARTEX 的触发器是**六种布尔条件并列**（interval / on_finding / on_goal_met /
on_task_timeout / on_tool_call / on_task_create，见 db/triggers.go:14-32），
校验只有两条：至少选一种条件、``on_tool_call`` 必须给出非空工具集
（server/triggers.go:43-51）。AIAS 把同一件事做得更严格一点——**一个触发器一种
条件**，因为「六个别布尔 + 六段消息」在数据库里会退化成一张宽表，前端每加一种
条件就要加一列。这里改成 ``kind + spec``：``kind`` 决定走哪套语义，``spec`` 是
该语义自己的参数（cron 表达式 / 间隔秒数 / finding 过滤表达式……）。

本任务要求的六类：

===========  ==========================================  ==============================
kind         何时触发                                    关键参数
===========  ==========================================  ==============================
cron         日历时间到（5 段 cron，分 时 日 月 周）       ``expr``
interval     距上次触发满 N 秒                            ``interval_sec``
finding      本任务的 finding 数量/严重度达到阈值          ``min_count`` / ``severities`` / ``filter``
goal         目标达成（``met``）或未达成（``unmet``）     ``expect``
tool_call    指定工具被调用过                              ``tools``（非空）
manual       只由人点「立即触发」                          —
===========  ==========================================  ==============================

**cron 是本文件最需要解释的部分。** 手写 5 段解析器的坑不在解析，在「这一段到底
是不是受限」：``* * * * *`` 里 day-of-month 与 day-of-week 都没受限，语义是
「每天每分钟」；但 ``0 3 1 * 1`` 两者都受限，POSIX cron 的规定是**或**（每月 1 号
或每周一）。把这个「或」写错，日历触发器就会变成「每月 1 号且是周一」——
一年只响一次，而且很难在测试里发现，因为绝大多数表达式只受限一端。

``IntervalSpec`` 的边界同样是「不设或设太松都出事」：太松（1 秒）会让一个
watchdog 类触发器把 agent 循环打满；太紧（比如最小 60 秒）又没法做「30 秒看一眼
回调」的用例。取 5 秒下限 + 30 天上限，并在报错里写清范围。

``FindingSpec.filter`` 是一个**刻意做小**的表达式：只允许
``field op value`` 用 ``and``/``,`` 连接，字段与操作符都白名单化。理由与
「为什么不 eval」无关——是因为 eval 出来的布尔值无法解释给用户看，
而这个过滤器的核心用途恰恰是「为什么这条 finding 没触发」。
"""

from __future__ import annotations

import calendar
import re
import time
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from enum import Enum
from typing import Any, Iterable, Mapping, Sequence


# ---------------------------------------------------------------- 异常与常量


class TriggerError(ValueError):
    """触发器相关错误的基类。路由层回 4xx。"""

    status_code = 400


class TriggerSpecError(TriggerError):
    """spec 不合法（cron 写错、间隔越界、工具集为空……）。"""


class TriggerNotFound(TriggerError):
    """触发器不存在。"""

    status_code = 404


#: 严重度序数。finding 阈值比较与 ``severity>=high`` 都靠它。
SEVERITY_ORDER: dict[str, int] = {
    "info": 0,
    "low": 1,
    "medium": 2,
    "high": 3,
    "critical": 4,
}


#: 允许的触发条件类型。
class TriggerKind(str, Enum):
    CRON = "cron"
    INTERVAL = "interval"
    FINDING = "finding"
    GOAL = "goal"
    TOOL_CALL = "tool_call"
    MANUAL = "manual"

    @classmethod
    def parse(cls, value: str | "TriggerKind") -> "TriggerKind":
        if isinstance(value, cls):
            return value
        text = str(value or "").strip().lower().replace("-", "_")
        try:
            return cls(text)
        except ValueError as exc:
            allowed = ", ".join(item.value for item in cls)
            raise TriggerSpecError(
                f"未知触发条件 {value!r}：只允许 {allowed}"
            ) from exc


#: interval 边界：下限挡住「每步都触发」的风暴，上限挡住「10 年后再触发」的手滑。
MIN_INTERVAL_SECONDS = 5.0
MAX_INTERVAL_SECONDS = 30 * 24 * 3600.0

#: cron 向后搜索的上限天数。带月份限制的表达式（``0 0 1 1 *``）最坏要走满一年。
MAX_CRON_SCAN_DAYS = 400

#: cron 各字段取值范围。星期允许 0-7（0 与 7 都是周日，解析后归一化成 0）。
_CRON_FIELD_BOUNDS = ((0, 59), (0, 23), (1, 31), (1, 12), (0, 7))
_CRON_FIELD_NAMES = ("分钟", "小时", "日", "月", "星期")


# ---------------------------------------------------------------- cron


def _parse_cron_field(text: str, name: str, low: int, high: int) -> tuple[set[int], bool]:
    """解析一段 cron 子表达式，返回 ``(取值集合, 是否受限)``。

    ``是否受限`` 是给 day-of-month / day-of-week 用的：只有「完全没写 ``*``」
    才算受限，``*/1`` 虽然等价于 ``*``，但按 POSIX 语义它仍是受限的——
    这里跟随 POSIX 而不是自作聪明，因为用户写 ``*/2`` 时显然想要「受限」。
    """
    raw = text.strip()
    if not raw:
        raise TriggerSpecError(f"cron 的{name}字段为空")
    restricted = raw != "*"
    values: set[int] = set()
    for chunk in raw.split(","):
        piece = chunk.strip()
        if not piece:
            raise TriggerSpecError(f"cron 的{name}字段有空的列表项：{text!r}")
        step = 1
        if "/" in piece:
            piece, _, step_text = piece.partition("/")
            try:
                step = int(step_text)
            except ValueError as exc:
                raise TriggerSpecError(
                    f"cron 的{name}字段步长不是整数：{chunk!r}"
                ) from exc
            if step <= 0:
                raise TriggerSpecError(f"cron 的{name}字段步长必须为正数：{chunk!r}")
        if piece in ("*", ""):
            start, end = low, high
        elif "-" in piece.lstrip("-"):
            left, _, right = piece.partition("-")
            try:
                start, end = int(left), int(right)
            except ValueError as exc:
                raise TriggerSpecError(
                    f"cron 的{name}字段范围不是整数：{chunk!r}"
                ) from exc
        else:
            try:
                start = end = int(piece)
            except ValueError as exc:
                raise TriggerSpecError(
                    f"cron 的{name}字段含非数字项 {piece!r}"
                    f"（只支持数字、*、列表、范围、步长）"
                ) from exc
        if start > end:
            raise TriggerSpecError(
                f"cron 的{name}字段范围颠倒：{chunk!r}（{start}>{end}）"
            )
        if start < low or end > high:
            raise TriggerSpecError(
                f"cron 的{name}字段越界：{chunk!r} 应在 {low}-{high} 之间"
            )
        for value in range(start, end + 1, step):
            values.add(value)
    if not values:
        raise TriggerSpecError(f"cron 的{name}字段没有可用于匹配的取值：{text!r}")
    return values, restricted


@dataclass(frozen=True)
class CronSpec:
    """5 段 cron（分 时 日 月 周）的解析结果。

    星期沿用 cron 习惯：0 与 7 都是周日，内部统一成 0-6（``datetime.weekday()``
    是 0=周一，转换在 ``_day_matches`` 里做，别在两处各转一次）。
    """

    source: str
    minutes: frozenset[int]
    hours: frozenset[int]
    days: frozenset[int]
    months: frozenset[int]
    weekdays: frozenset[int]
    dom_restricted: bool = False
    dow_restricted: bool = False

    @classmethod
    def parse(cls, expr: str) -> "CronSpec":
        if not isinstance(expr, str) or not expr.strip():
            raise TriggerSpecError("cron 表达式不能为空")
        normalized = " ".join(expr.split())
        parts = normalized.split(" ")
        if len(parts) != 5:
            raise TriggerSpecError(
                f"cron 表达式必须是 5 段（分 时 日 月 周），收到 {len(parts)} 段：{expr!r}"
            )
        minutes, _ = _parse_cron_field(parts[0], _CRON_FIELD_NAMES[0], *_CRON_FIELD_BOUNDS[0])
        hours, _ = _parse_cron_field(parts[1], _CRON_FIELD_NAMES[1], *_CRON_FIELD_BOUNDS[1])
        days, dom_restricted = _parse_cron_field(
            parts[2], _CRON_FIELD_NAMES[2], *_CRON_FIELD_BOUNDS[2])
        months, _ = _parse_cron_field(parts[3], _CRON_FIELD_NAMES[3], *_CRON_FIELD_BOUNDS[3])
        weekdays_raw, dow_restricted = _parse_cron_field(
            parts[4], _CRON_FIELD_NAMES[4], *_CRON_FIELD_BOUNDS[4])
        # 7 == 周日：先归一化再落库，否则 matches 里要记得处理两个值。
        weekdays = {0 if value == 7 else value for value in weekdays_raw}
        return cls(
            source=normalized,
            minutes=frozenset(minutes),
            hours=frozenset(hours),
            days=frozenset(days),
            months=frozenset(months),
            weekdays=frozenset(weekdays),
            dom_restricted=dom_restricted,
            dow_restricted=dow_restricted,
        )

    # ------------------------------------------------------------ 匹配

    def _day_matches(self, day: date) -> bool:
        if day.month not in self.months:
            return False
        dom_ok = day.day in self.days
        # Python: 周一=0 … 周日=6；cron: 周日=0 … 周六=6（已归一化）。
        cron_dow = (day.weekday() + 1) % 7
        dow_ok = cron_dow in self.weekdays
        if self.dom_restricted and self.dow_restricted:
            return dom_ok or dow_ok      # POSIX：两者都受限时取「或」
        if self.dom_restricted:
            return dom_ok
        if self.dow_restricted:
            return dow_ok
        return True                      # 两者都不受限 = 每天

    def matches(self, moment: datetime) -> bool:
        """某一分钟是否命中（秒与微秒被忽略）。"""
        return (
            moment.minute in self.minutes
            and moment.hour in self.hours
            and self._day_matches(moment.date())
        )

    # ------------------------------------------------------------ 下一次

    def next_fire(self, after: float, *, scan_days: int = MAX_CRON_SCAN_DAYS) -> float | None:
        """严格晚于 ``after`` 的下一个命中时刻（unix 秒，落在整分钟上）。

        实现方式是「按天跳、按小时/分钟枚举」：一天最多 24×60 = 1440 个候选，
        但只有**日期命中**的那天才会真的去枚举时分，所以 ``0 0 1 1 *``
        也只是扫 400 个日期 + 1 次时分枚举，而不是 52 万分钟。
        """
        base = datetime.fromtimestamp(float(after)).replace(second=0, microsecond=0)
        base += timedelta(minutes=1)
        first_day = base.date()
        day = first_day
        hours = sorted(self.hours)
        minutes = sorted(self.minutes)
        for _ in range(max(1, int(scan_days))):
            if self._day_matches(day):
                for hour in hours:
                    if day == first_day and hour < base.hour:
                        continue
                    for minute in minutes:
                        if day == first_day and hour == base.hour and minute < base.minute:
                            continue
                        return datetime(day.year, day.month, day.day,
                                        hour, minute).timestamp()
            day += timedelta(days=1)
        return None

    def due_slot(self, now: float, since: float) -> float | None:
        """``since`` 之后第一个命中时刻，若它已经到点（``<= now``）就返回它。

        返回的是**槽位**（计划时刻）而不是 ``now``：同一个槽位重复评估必然得到
        同一个值，服务层据此做 key 去重，进程重启也不会在同一分钟内重复触发。
        """
        if now < since:
            return None
        slot = self.next_fire(float(since))
        if slot is None or slot > float(now):
            return None
        return slot

    def as_spec(self) -> dict[str, str]:
        return {"expr": self.source}


# ---------------------------------------------------------------- interval


@dataclass(frozen=True)
class IntervalSpec:
    """固定间隔触发。

    ``interval_sec`` 是「两次触发之间的最小间隔」，不是「线程每 N 秒醒一次」：
    服务层只在被调用（每步 evaluate / 定时 due 查询）时判断，所以实际间隔
    ≥ N 秒；崩溃恢复后最多补一次，不会把错过的 N 个周期全补出来。
    """

    interval_sec: float

    @classmethod
    def parse(cls, value: Any) -> "IntervalSpec":
        try:
            seconds = float(value)
        except (TypeError, ValueError) as exc:
            raise TriggerSpecError(f"interval_sec 必须是数字，收到 {value!r}") from exc
        if seconds != seconds:  # NaN
            raise TriggerSpecError("interval_sec 不能是 NaN")
        if seconds < MIN_INTERVAL_SECONDS:
            raise TriggerSpecError(
                f"interval_sec 不能小于 {MIN_INTERVAL_SECONDS:g} 秒（收到 {seconds:g}）："
                "过短的间隔会让触发器在每个 agent 步都重复起任务"
            )
        if seconds > MAX_INTERVAL_SECONDS:
            raise TriggerSpecError(
                f"interval_sec 不能大于 {MAX_INTERVAL_SECONDS:g} 秒（30 天）"
            )
        return cls(interval_sec=seconds)

    def due_slot(self, now: float, since: float) -> float | None:
        """到点则返回**最近一个**槽位；错过多个周期只补一次。"""
        if now < since:
            return None
        elapsed = float(now) - float(since)
        if elapsed < self.interval_sec:
            return None
        steps = int(elapsed // self.interval_sec)
        return float(since) + steps * self.interval_sec

    def as_spec(self) -> dict[str, float]:
        return {"interval_sec": self.interval_sec}


# ---------------------------------------------------------------- finding


_CLAUSE_RE = re.compile(
    r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*(>=|<=|==|!=|=>|=<|>|<|=)\s*(\S+)\s*$"
)

#: finding 过滤表达式允许的字段。加字段要同时加比较语义，不然「能写但不生效」。
FINDING_FILTER_FIELDS = {
    "severity": "severity",
    "confidence": "confidence",
    "count": "count",
    "vuln_class": "vuln_class",
    "vulnclass": "vuln_class",
    "vuln_type": "vuln_class",
    "tool": "tool",
    "title": "title",
    "status": "status",
}

_NUMERIC_FILTER_FIELDS = {"confidence", "count"}
_SEVERITY_FILTER_FIELDS = {"severity"}


def severity_ordinal(value: Any) -> int:
    """把严重度统一成序数；未知值按 ``info``（最低）处理。"""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return int(value)
    text = str(value or "").strip().lower()
    if text.isdigit():
        return int(text)
    return SEVERITY_ORDER.get(text, 0)


@dataclass(frozen=True)
class FilterClause:
    """一条 ``field op value`` 比较。"""

    field: str
    op: str
    raw_value: str
    number: float | None = None

    @classmethod
    def parse(cls, text: str) -> "FilterClause":
        match = _CLAUSE_RE.match(text)
        if not match:
            raise TriggerSpecError(
                f"finding 过滤表达式片段无法解析：{text!r}"
                "（应形如 severity>=high、confidence>=0.6）"
            )
        raw_field, op, raw_value = match.group(1), match.group(2), match.group(3)
        key = FINDING_FILTER_FIELDS.get(raw_field.lower())
        if key is None:
            allowed = ", ".join(sorted(set(FINDING_FILTER_FIELDS)))
            raise TriggerSpecError(
                f"finding 过滤表达式字段 {raw_field!r} 不被支持：只允许 {allowed}"
            )
        op = {"=>": ">=", "=<": "<=", "=": "=="}.get(op, op)
        number: float | None = None
        if key in _NUMERIC_FILTER_FIELDS:
            try:
                number = float(raw_value)
            except ValueError as exc:
                raise TriggerSpecError(
                    f"finding 过滤表达式 {raw_field}{op}{raw_value}：{raw_field} 需要数字"
                ) from exc
        elif key in _SEVERITY_FILTER_FIELDS:
            if not (raw_value.strip().isdigit() or raw_value.strip().lower() in SEVERITY_ORDER):
                allowed = "/".join(SEVERITY_ORDER)
                raise TriggerSpecError(
                    f"finding 过滤表达式严重度 {raw_value!r} 非法：只允许 {allowed} 或 0-4"
                )
        return cls(field=key, op=op, raw_value=raw_value, number=number)

    def _left(self, finding: Mapping[str, Any]) -> Any:
        if self.field == "severity":
            return severity_ordinal(finding.get("severity"))
        if self.field == "vuln_class":
            return str(finding.get("vuln_class") or finding.get("vulnclass")
                       or finding.get("vuln_type") or finding.get("type") or "").lower()
        if self.field == "count":
            return float(finding.get("count") or 0)
        if self.field == "confidence":
            try:
                return float(finding.get("confidence") or 0.0)
            except (TypeError, ValueError):
                return 0.0
        return str(finding.get(self.field) or "").lower()

    def _right(self) -> Any:
        if self.field == "severity":
            return severity_ordinal(self.raw_value)
        if self.number is not None:
            return self.number
        return str(self.raw_value or "").strip().lower()

    def matches(self, finding: Mapping[str, Any]) -> bool:
        left, right = self._left(finding), self._right()
        if self.op == ">=":
            return left >= right
        if self.op == "<=":
            return left <= right
        if self.op == ">":
            return left > right
        if self.op == "<":
            return left < right
        if self.op == "!=":
            return left != right
        return left == right

    def as_dict(self) -> dict[str, str]:
        return {"field": self.field, "op": self.op, "value": self.raw_value}


@dataclass(frozen=True)
class FindingSpec:
    """finding 触发的规格：数量阈值 + 严重度集合 + 可选过滤表达式。

    三个条件的组合语义是**与**：先按 ``filter``/``severities`` 筛，再比数量。
    ``min_count=2`` 的意思是「至少 2 条**命中筛选条件**的 finding」，
    不是「总 finding 数 ≥2 且有一条高危」——后者会让「2 条 info」也触发高危告警。
    """

    min_count: int = 1
    severities: frozenset[str] = frozenset()
    clauses: tuple[FilterClause, ...] = ()
    expression: str = ""

    @classmethod
    def parse(cls, spec: Mapping[str, Any] | None) -> "FindingSpec":
        data = dict(spec or {})
        raw_count = data.get("min_count", data.get("count", 1))
        try:
            min_count = int(raw_count)
        except (TypeError, ValueError) as exc:
            raise TriggerSpecError(f"finding.min_count 必须是整数，收到 {raw_count!r}") from exc
        if min_count < 1:
            raise TriggerSpecError("finding.min_count 至少为 1")
        if min_count > 10_000:
            raise TriggerSpecError("finding.min_count 过大（上限 10000）")

        raw_severities = data.get("severities") or data.get("severity") or ()
        if isinstance(raw_severities, str):
            raw_severities = [raw_severities]
        severities: set[str] = set()
        for item in raw_severities:
            text = str(item).strip().lower()
            if not text:
                continue
            if text not in SEVERITY_ORDER:
                allowed = "/".join(SEVERITY_ORDER)
                raise TriggerSpecError(
                    f"finding.severities 含未知严重度 {item!r}：只允许 {allowed}"
                )
            severities.add(text)

        expression = str(data.get("filter") or data.get("expression") or "").strip()
        clauses: list[FilterClause] = []
        if expression:
            for chunk in re.split(r"(?i)\s+and\s+|;", expression):
                if chunk.strip():
                    clauses.append(FilterClause.parse(chunk))
        return cls(min_count=min_count,
                   severities=frozenset(severities),
                   clauses=tuple(clauses),
                   expression=expression)

    def matches(self, finding: Mapping[str, Any]) -> bool:
        """单条 finding 是否计入阈值。"""
        if self.severities:
            text = str(finding.get("severity") or "").strip().lower()
            if text not in self.severities:
                return False
        for clause in self.clauses:
            if not clause.matches(finding):
                return False
        return True

    def count(self, findings: Iterable[Mapping[str, Any]]) -> int:
        return sum(1 for item in findings if isinstance(item, Mapping) and self.matches(item))

    def reached(self, findings: Iterable[Mapping[str, Any]]) -> bool:
        return self.count(findings) >= self.min_count

    def as_spec(self) -> dict[str, Any]:
        out: dict[str, Any] = {"min_count": self.min_count}
        if self.severities:
            out["severities"] = sorted(self.severities)
        if self.expression:
            out["filter"] = self.expression
        return out


# ---------------------------------------------------------------- goal


#: goal 触发只认两个终态：达成 / 未达成。中间态（pending）不触发，
#: 否则「每步都在 pending」的触发器会把主循环淹掉。
GOAL_STATES = ("met", "unmet")


@dataclass(frozen=True)
class GoalSpec:
    expect: str = "met"

    @classmethod
    def parse(cls, spec: Mapping[str, Any] | str | None) -> "GoalSpec":
        if isinstance(spec, str):
            raw = spec
        elif isinstance(spec, Mapping):
            raw = str(spec.get("expect") or spec.get("state") or "met")
        else:
            raw = "met"
        text = raw.strip().lower()
        if text not in GOAL_STATES:
            raise TriggerSpecError(
                f"goal.expect 只能是 {'/'.join(GOAL_STATES)}，收到 {raw!r}"
            )
        return cls(expect=text)

    def reached(self, goal_status: str) -> bool:
        status = str(goal_status or "").strip().lower()
        if status not in GOAL_STATES:
            return False
        return status == self.expect

    def as_spec(self) -> dict[str, str]:
        return {"expect": self.expect}


# ---------------------------------------------------------------- tool_call


@dataclass(frozen=True)
class ToolCallSpec:
    """指定工具被调用时触发。

    ``tools`` 必须非空（ARTEX 在 API 层就拒掉空的 on_tool_call，见
    server/triggers.go:47-49）。空集合的语义是「任意工具」，而这个触发器
    绝大多数用途是「只在 submit_flag 之后看一下」，放任空集合等于给了个
    「每步都触发」的开关，所以宁可报错。
    """

    tools: frozenset[str]

    @classmethod
    def parse(cls, spec: Mapping[str, Any] | Sequence[str] | str | None) -> "ToolCallSpec":
        if isinstance(spec, str):
            raw: Iterable[Any] = [spec]
        elif isinstance(spec, Mapping):
            raw = spec.get("tools") or spec.get("tool_names") or ()
        elif spec is None:
            raw = ()
        else:
            raw = spec
        tools: set[str] = set()
        for item in raw:
            text = str(item).strip()
            if text:
                tools.add(text)
        if not tools:
            raise TriggerSpecError(
                "tool_call 触发器必须指定至少一个工具（tools 不能为空）"
            )
        if len(tools) > 200:
            raise TriggerSpecError("tool_call.tools 过多（上限 200）")
        return cls(tools=frozenset(tools))

    def matches(self, tool_name: str) -> bool:
        return str(tool_name or "").strip() in self.tools

    def as_spec(self) -> dict[str, list[str]]:
        return {"tools": sorted(self.tools)}


# ---------------------------------------------------------------- manual


@dataclass(frozen=True)
class ManualSpec:
    """手动触发：没有任何自动条件，只能由人 POST /triggers/{id}/fire。

    仍然保留成 spec 对象，是为了让服务层对六类触发器的处理完全同构——
    多一个 ``None`` 分支就是多一处「忘了处理」的机会。
    """

    @classmethod
    def parse(cls, spec: Mapping[str, Any] | None = None) -> "ManualSpec":
        return cls()

    def as_spec(self) -> dict[str, Any]:
        return {}


ParsedSpec = CronSpec | IntervalSpec | FindingSpec | GoalSpec | ToolCallSpec | ManualSpec


def parse_spec(kind: TriggerKind | str, spec: Mapping[str, Any] | None) -> ParsedSpec:
    """按 kind 解析 spec。这是六类语义的唯一入口。"""
    parsed_kind = TriggerKind.parse(kind)
    data = dict(spec or {})
    if parsed_kind is TriggerKind.CRON:
        return CronSpec.parse(str(data.get("expr") or data.get("expression") or ""))
    if parsed_kind is TriggerKind.INTERVAL:
        value = data.get("interval_sec", data.get("seconds", data.get("interval")))
        return IntervalSpec.parse(value)
    if parsed_kind is TriggerKind.FINDING:
        return FindingSpec.parse(data)
    if parsed_kind is TriggerKind.GOAL:
        return GoalSpec.parse(data)
    if parsed_kind is TriggerKind.TOOL_CALL:
        return ToolCallSpec.parse(data)
    return ManualSpec.parse(data)


def spec_to_dict(parsed: ParsedSpec) -> dict[str, Any]:
    """把解析对象还原成可持久化的 spec（规范化后的形式）。"""
    return parsed.as_spec()


# ---------------------------------------------------------------- 触发器实体


def _now() -> float:
    return float(time.time())


@dataclass
class Trigger:
    """一个触发器：条件（kind+spec）+ 触发后要起什么任务（url/hint/mode）。

    ``task_id`` 是「绑定的任务」而不是「要创建的任务」：非空时，去重 key 里带上
    它，于是同一个 key 在**同一个任务**内只触发一次；为空表示全局触发器
    （例如定时巡检），key 里用 ``-`` 占位。
    """

    trigger_id: str
    name: str
    kind: TriggerKind
    spec: dict[str, Any] = field(default_factory=dict)
    url: str = ""
    hint: str = ""
    mode: str = "auto"
    user_id: int = 0
    task_id: str = ""
    message: str = ""
    enabled: bool = True
    cooldown_seconds: float = 0.0
    created_at: float = 0.0
    updated_at: float = 0.0
    last_fire: float | None = None
    fire_count: int = 0

    def __post_init__(self) -> None:
        self.kind = TriggerKind.parse(self.kind)
        stamp = _now()
        if not self.created_at:
            self.created_at = stamp
        if not self.updated_at:
            self.updated_at = stamp
        self.cooldown_seconds = float(self.cooldown_seconds or 0.0)
        if self.cooldown_seconds < 0:
            raise TriggerSpecError("cooldown_seconds 不能为负")
        self.fire_count = int(self.fire_count or 0)

    # ------------------------------------------------------------ 校验

    def validate(self) -> "Trigger":
        """建/改触发器时调用：名字、spec、冷却窗口。返回自身方便链式调用。"""
        if not str(self.name or "").strip():
            raise TriggerSpecError("触发器必须有名字")
        if len(self.name) > 120:
            raise TriggerSpecError("触发器名字过长（上限 120 字符）")
        if self.mode not in ("recon", "auto", "guided", "deep", "continuous"):
            raise TriggerSpecError(
                f"mode {self.mode!r} 非法：只允许 recon/auto/guided/deep/continuous"
            )
        parse_spec(self.kind, self.spec)  # 解析失败会抛 TriggerSpecError
        if self.cooldown_seconds > 7 * 24 * 3600:
            raise TriggerSpecError("cooldown_seconds 过大（上限 7 天）")
        return self

    def parsed(self) -> ParsedSpec:
        return parse_spec(self.kind, self.spec)

    # ------------------------------------------------------------ 去重 key

    def dedupe_key(self, slot: str) -> str:
        """去重 key：同一个 (任务, 触发器, 槽位) 只允许触发一次。

        槽位（slot）由各 spec 给出：cron 是计划分钟、interval 是周期序号、
        finding 是命中的 finding 身份集合摘要、goal 是目标状态、
        tool_call 是调用 id。
        """
        scope = self.task_id or "-"
        return f"{scope}|{self.kind.value}|{self.trigger_id}|{slot}"

    def cooling(self, now: float) -> bool:
        """是否还在冷却窗口内（``last_fire + cooldown > now``）。"""
        if not self.cooldown_seconds or self.last_fire is None:
            return False
        return float(now) < float(self.last_fire) + self.cooldown_seconds

    # ------------------------------------------------------------ 序列化

    def to_dict(self) -> dict[str, Any]:
        return {
            "trigger_id": self.trigger_id,
            "name": self.name,
            "kind": self.kind.value,
            "spec": dict(self.spec),
            "url": self.url,
            "hint": self.hint,
            "mode": self.mode,
            "user_id": int(self.user_id),
            "task_id": self.task_id,
            "message": self.message,
            "enabled": bool(self.enabled),
            "cooldown_seconds": float(self.cooldown_seconds),
            "created_at": float(self.created_at),
            "updated_at": float(self.updated_at),
            "last_fire": None if self.last_fire is None else float(self.last_fire),
            "fire_count": int(self.fire_count),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "Trigger":
        last_fire = data.get("last_fire")
        return cls(
            trigger_id=str(data.get("trigger_id") or data.get("id") or ""),
            name=str(data.get("name") or ""),
            kind=TriggerKind.parse(data.get("kind") or "manual"),
            spec=dict(data.get("spec") or {}),
            url=str(data.get("url") or ""),
            hint=str(data.get("hint") or ""),
            mode=str(data.get("mode") or "auto"),
            user_id=int(data.get("user_id") or 0),
            task_id=str(data.get("task_id") or ""),
            message=str(data.get("message") or ""),
            enabled=bool(data.get("enabled", True)),
            cooldown_seconds=float(data.get("cooldown_seconds") or 0.0),
            created_at=float(data.get("created_at") or 0.0),
            updated_at=float(data.get("updated_at") or 0.0),
            last_fire=None if last_fire is None else float(last_fire),
            fire_count=int(data.get("fire_count") or 0),
        )

    @classmethod
    def new(cls, name: str, kind: TriggerKind | str, spec: Mapping[str, Any] | None = None,
            **kwargs: Any) -> "Trigger":
        """构造一个新触发器（自动生成 id 与时间戳）并校验。"""
        parsed_kind = TriggerKind.parse(kind)
        trigger = cls(
            trigger_id=kwargs.pop("trigger_id", "") or uuid.uuid4().hex[:16],
            name=name,
            kind=parsed_kind,
            spec=spec_to_dict(parse_spec(parsed_kind, spec)),
            **kwargs,
        )
        return trigger.validate()

    def describe(self) -> str:
        """一句话描述（错误信息与审计日志用）。"""
        spec = self.spec
        if self.kind is TriggerKind.CRON:
            detail = str(spec.get("expr", ""))
        elif self.kind is TriggerKind.INTERVAL:
            detail = f"{float(spec.get('interval_sec', 0) or 0):g}s"
        elif self.kind is TriggerKind.FINDING:
            detail = (f">={spec.get('min_count', 1)} 条"
                      + (f" 严重度 {'/'.join(spec.get('severities') or [])}"
                         if spec.get("severities") else "")
                      + (f" 过滤 {spec.get('filter')}" if spec.get("filter") else ""))
        elif self.kind is TriggerKind.GOAL:
            detail = f"目标{spec.get('expect', 'met')}"
        elif self.kind is TriggerKind.TOOL_CALL:
            detail = "/".join(spec.get("tools") or [])
        else:
            detail = "手动"
        return f"{self.name}({self.kind.value}: {detail})"


@dataclass
class TriggerFiring:
    """一次触发记录（审计 + 幂等凭据）。

    ``spawned_task_id`` 为空表示「判定该触发，但没能起任务」（工厂异常），
    这种记录必须保留：否则下一次评估会把同一个槽位再判一次，日志里看不出
    「为什么没起任务」。
    """

    firing_id: str
    trigger_id: str
    key: str
    at: float
    reason: str = ""
    spawned_task_id: str = ""
    task_id: str = ""
    message: str = ""
    error: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "firing_id": self.firing_id,
            "trigger_id": self.trigger_id,
            "key": self.key,
            "at": float(self.at),
            "reason": self.reason,
            "spawned_task_id": self.spawned_task_id,
            "task_id": self.task_id,
            "message": self.message,
            "error": self.error,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "TriggerFiring":
        return cls(
            firing_id=str(data.get("firing_id") or ""),
            trigger_id=str(data.get("trigger_id") or ""),
            key=str(data.get("key") or ""),
            at=float(data.get("at") or 0.0),
            reason=str(data.get("reason") or ""),
            spawned_task_id=str(data.get("spawned_task_id") or ""),
            task_id=str(data.get("task_id") or ""),
            message=str(data.get("message") or ""),
            error=str(data.get("error") or ""),
        )

    @classmethod
    def create(cls, trigger: Trigger, key: str, *, at: float, reason: str = "",
               spawned_task_id: str = "", error: str = "") -> "TriggerFiring":
        return cls(
            firing_id=uuid.uuid4().hex[:16],
            trigger_id=trigger.trigger_id,
            key=key,
            at=float(at),
            reason=reason,
            spawned_task_id=spawned_task_id,
            task_id=trigger.task_id,
            message=trigger.message,
            error=error,
        )


def cron_weekday_name(day: date) -> str:
    """把日期转成中文星期名（报错与日志里比数字好读）。"""
    names = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")
    return names[day.weekday()]


def next_month_start(moment: float) -> float:
    """下个月 1 号 00:00 的时间戳（cron「本月已过」时的兜底提示用）。"""
    current = datetime.fromtimestamp(float(moment))
    year, month = ((current.year + 1, 1) if current.month == 12
                   else (current.year, current.month + 1))
    return datetime(year, month, 1).timestamp()


def days_in_month(year: int, month: int) -> int:
    return calendar.monthrange(year, month)[1]


__all__ = [
    "CronSpec",
    "FINDING_FILTER_FIELDS",
    "FilterClause",
    "FindingSpec",
    "GOAL_STATES",
    "GoalSpec",
    "IntervalSpec",
    "MAX_CRON_SCAN_DAYS",
    "MAX_INTERVAL_SECONDS",
    "MIN_INTERVAL_SECONDS",
    "ManualSpec",
    "ParsedSpec",
    "SEVERITY_ORDER",
    "ToolCallSpec",
    "Trigger",
    "TriggerError",
    "TriggerFiring",
    "TriggerKind",
    "TriggerNotFound",
    "TriggerSpecError",
    "cron_weekday_name",
    "days_in_month",
    "next_month_start",
    "parse_spec",
    "severity_ordinal",
    "spec_to_dict",
]
