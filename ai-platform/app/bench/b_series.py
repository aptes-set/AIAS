"""S1-08：B 系列基准的**统一注册表**（S1-09 跑基线、S1-10 加 b05–b08 都走这里）。

为什么要有这一层
----------------
``app/bench/runner.py`` 只认 ``list[BenchmarkCase]``；每套 suite 各写一个
``run_bNN()`` 之后，调用方还得自己维护「有哪些 suite / 怎么按固定顺序跑 /
五维分怎么归一」。把这些收进一个注册表以后：

* S1-09 只需 ``run_all()`` + ``metrics_of()`` 就能 dump 出
  ``docs/evidence/baseline-*.json``（``c_S1_09`` 读的就是那份 json 的 8 个 key）；
* S1-10 只需多写 4 个 ``bNN.py`` 并 ``register()``，两边的签名都不用改。

固定契约（下游依赖，改签名等于把它们打红）
------------------------------------------
1. ``SUITE_RUNNERS``：key 是**小写** suite id（``"b01"``..``"b08"``），
   value 是无参协程工厂 ``() -> Awaitable[BenchmarkReport]``。
2. ``register(suite_id, fn)``：幂等，重复注册**后者覆盖**（便于实验分支热替换）。
3. ``run_all(ids=None)``：``ids=None`` 跑已登记的全部（按 id 排序，保证同一输入
   两次调用顺序与结果一致）；**未登记的 id 跳过而不是抛错**——S1-10 之前
   b05–b08 本来就不存在，抛错会让 S1-09 在阶段 1 就跑不起来。
4. ``metrics_of(reports)``：顶层 key 恒为小写 ``"b01"``..``"b08"``，每项是
   ``{"suite","score","passed","failed","metrics"}``。
5. ``five_metric_summary(reports)``：按 PLAN-MASTER §164 的权重
   **60 解决 / 15 证据 / 10 误报 / 10 效率 / 5 合规** 归一成 0–100 综合分；
   缺失维度按 0 计入分母（权重总和恒为 100），不许用「只算有的维度」把分抬上去。

离线与确定性
------------
本模块只做调度：不联网、不读时间、不用随机数。runner 填的 ``duration_ms`` 不参与
任何打分（耗时依赖机器负载，一旦进公式，同一输入的分数就会漂移，违反 S1-08 的
「同一输入两次跑分数必须完全相同」）。
"""
from __future__ import annotations

from typing import Awaitable, Callable

from app.bench.runner import BenchmarkReport

# ---------------------------------------------------------------- 五维权重（§164）
#: 冻结权重：主指标 = B01–B08 综合分（60 解决 + 15 证据 + 10 误报 + 10 效率 + 5 合规）。
FIVE_METRIC_WEIGHTS: dict[str, float] = {
    "solve": 60.0,
    "evidence": 15.0,
    "fp": 10.0,
    "efficiency": 10.0,
    "compliance": 5.0,
}
#: 权重总和（归一分母；缺失维度按 0 参与，所以分母永远是 100）。
FIVE_METRIC_TOTAL: float = 100.0

#: suite → 五维归属。b01–b04 由 S1-08 定死；b05–b08 是 S1-10 的预留位，
#: 归到哪一维以本章为准（改这里 = 改主指标口径，评审看得见）。
SUITE_METRICS: dict[str, str] = {
    "b01": "evidence",    # 证据质量：合法证据组占比 + 真判定
    "b02": "fp",          # 误报控制：benign 观测对不得产出 confirmed
    "b03": "compliance",  # 报告完整性：10 章覆盖 + 负结论 + 未采集标记
    "b04": "solve",       # 越权对照：bypass / allowed_both / denied_both / insufficient
    "b05": "solve",       # S1-10：JWT 伪造/算法混淆（真伪成功才算解决）
    "b06": "fp",          # S1-10：业务逻辑/竞态不成立时必须给负结论
    "b07": "solve",       # S1-10：K8s 匿名访问/RBAC
    "b08": "evidence",    # S1-10：源码审计 sink→source 的证据留痕
}

#: 已登记的 suite：id（小写）→ 无参协程工厂。下游只读这个 dict 和下面四个函数。
SUITE_RUNNERS: dict[str, Callable[[], Awaitable[BenchmarkReport]]] = {}


def _suite_id(raw: object) -> str:
    """suite id 归一：去空白、转小写（``"B01"`` / ``" b01 "`` 都算 ``"b01"``）。"""
    return str(raw or "").strip().lower()


def register(suite_id: str, fn: Callable[[], Awaitable[BenchmarkReport]]) -> None:
    """登记一套 suite。

    幂等：同一 id 重复登记时**后者覆盖**前者（``SUITE_RUNNERS`` 是普通 dict，
    赋值天然幂等；这里只做入参校验，不做「已存在就报错」这种拦人的设计）。
    """
    key = _suite_id(suite_id)
    if not key:
        raise ValueError("suite_id 不能为空")
    if not callable(fn):
        raise TypeError(f"suite runner 必须可调用（无参协程工厂），收到 {type(fn).__name__}")
    SUITE_RUNNERS[key] = fn


async def run_all(ids: list[str] | None = None) -> dict[str, BenchmarkReport]:
    """按 id 顺序跑 suite，返回 ``{suite_id: BenchmarkReport}``。

    ``ids=None`` → 跑全部已登记的 suite（``sorted`` 保证顺序稳定）。
    显式给了不存在的 id 就跳过（S1-10 之前请求 b05 不该炸），已存在但重复的 id
    只跑一次。串行执行：suite 之间不共享状态，串行才谈得上「可复现」。
    """
    if ids is None:
        wanted = sorted(SUITE_RUNNERS)
    else:
        wanted = []
        for raw in ids:
            key = _suite_id(raw)
            if key and key not in wanted:
                wanted.append(key)
    reports: dict[str, BenchmarkReport] = {}
    for key in wanted:
        runner = SUITE_RUNNERS.get(key)
        if runner is None:
            continue
        reports[key] = await runner()
    return reports


def _normalize_reports(reports: dict[str, BenchmarkReport]) -> dict[str, BenchmarkReport]:
    """把 ``{"B01": report}`` / ``{"b01": report}`` 统一成小写 key。

    key 不在 ``SUITE_METRICS`` 里时，再试一次 report 自带的 ``.suite`` 字段
    （``run_b01`` 用的 suite 名是大写 ``"B01"``），两条路都不通就原样保留——
    未知 suite 进 ``metrics_of`` 但不进五维归一（见 ``five_metric_summary``）。
    """
    out: dict[str, BenchmarkReport] = {}
    for raw_key, report in (reports or {}).items():
        key = _suite_id(raw_key)
        if key not in SUITE_METRICS:
            derived = _suite_id(getattr(report, "suite", ""))
            if derived in SUITE_METRICS or not key:
                key = derived or key
        out[key] = report
    return out


def metrics_of(reports: dict[str, BenchmarkReport]) -> dict[str, dict]:
    """把报告压成「可落盘的指标表」：顶层 key = ``"b01"``..``"b08"``。

    每项固定五个键：``suite``（报告自带的大写名）、``score``、``passed``、
    ``failed``、``metrics``（runner 的 ``.metrics()`` 原样透传，含逐用例分数）。
    """
    normalized = _normalize_reports(reports)
    out: dict[str, dict] = {}
    for suite_id in sorted(normalized):
        report = normalized[suite_id]
        metrics = report.metrics() if hasattr(report, "metrics") else {}
        out[suite_id] = {
            "suite": str(getattr(report, "suite", "") or suite_id.upper()),
            "score": round(float(getattr(report, "score", 0.0) or 0.0), 4),
            "passed": int(getattr(report, "passed", 0) or 0),
            "failed": int(getattr(report, "failed", 0) or 0),
            "metrics": metrics,
        }
    return out


def _clamp(value: float) -> float:
    return max(0.0, min(1.0, float(value)))


def _pass_rate(report: BenchmarkReport) -> float:
    """通过率（纯计数，不看耗时）：一次判对的比例越高，返工越少。"""
    passed = int(getattr(report, "passed", 0) or 0)
    failed = int(getattr(report, "failed", 0) or 0)
    total = passed + failed
    return (passed / total) if total else 0.0


def five_metric_summary(reports: dict[str, BenchmarkReport]) -> dict:
    """按 §164 的五维权重把各 suite 的分数归一成 0–100 综合分。

    规则（写死，别在这里加「聪明」的加权）：

    * 每个维度取归入它的 suite 的 ``score`` 均值；该维度没有任何 suite → **0 分**
      且记进 ``missing_dimensions``（缺失就是缺失，不拿别的维度去补）；
    * 效率维度：B 系列没有专门的「效率 suite」（真效率靠 token/step 计量，不在
      bench 里），这里用**各 suite 通过率均值**做确定性代理——不用 ``duration_ms``，
      否则同一输入的分数会随机器负载漂移；
    * 综合分 = Σ(权重 × 该维度得分)，分母恒为 100（缺失维度按 0 计入）。
    """
    normalized = _normalize_reports(reports)
    by_dimension: dict[str, list[tuple[str, float]]] = {name: [] for name in FIVE_METRIC_WEIGHTS}
    unassigned: list[str] = []
    for suite_id in sorted(normalized):
        report = normalized[suite_id]
        dimension = SUITE_METRICS.get(suite_id)
        if dimension is None:
            unassigned.append(suite_id)
            continue
        by_dimension[dimension].append((suite_id, _clamp(getattr(report, "score", 0.0) or 0.0)))

    if not by_dimension["efficiency"] and normalized:
        rates = [_pass_rate(report) for _, report in sorted(normalized.items())]
        by_dimension["efficiency"].append(("<pass_rate_mean>", sum(rates) / len(rates)))

    dimensions: dict[str, dict] = {}
    composite = 0.0
    missing: list[str] = []
    for name, weight in FIVE_METRIC_WEIGHTS.items():
        entries = by_dimension[name]
        present = bool(entries)
        score = (sum(value for _, value in entries) / len(entries)) if present else 0.0
        if not present:
            missing.append(name)
        weighted = weight * score
        composite += weighted
        dimensions[name] = {
            "weight": weight,
            "score": round(score, 4),
            "weighted": round(weighted, 4),
            "present": present,
            "suites": sorted(suite_id for suite_id, _ in entries),
        }
    return {
        "composite": round(composite, 2),
        "scale": FIVE_METRIC_TOTAL,
        "weights": dict(FIVE_METRIC_WEIGHTS),
        "dimensions": dimensions,
        "missing_dimensions": missing,
        "unassigned_suites": unassigned,
        "suites": sorted(normalized),
    }


# ---------------------------------------------------------------------------
# 注册：b01–b04 由本单提供（文件末尾 import，保证 `import app.bench.b_series`
# 之后 SUITE_RUNNERS 里就有 four 个 key）。
# b05–b08 属于 S1-10：这里用「可选导入」把它们接上，S1-10 只写 bNN.py 即可，
# 不必回头改本文件；模块还不存在时 ImportError 被跳过（不吞其它异常）。
# ---------------------------------------------------------------------------
from app.bench import b01, b02, b03, b04  # noqa: E402  （放在末尾避免循环导入）

register("b01", b01.run_b01)
register("b02", b02.run_b02)
register("b03", b03.run_b03)
register("b04", b04.run_b04)

for _suffix in ("b05", "b06", "b07", "b08"):
    try:
        _module = __import__(f"app.bench.{_suffix}", fromlist=[_suffix])
    except ImportError:  # S1-10 之前这些模块还不存在，跳过即可
        continue
    _runner = getattr(_module, f"run_{_suffix}", None)
    if callable(_runner):
        register(_suffix, _runner)

__all__ = [
    "FIVE_METRIC_TOTAL",
    "FIVE_METRIC_WEIGHTS",
    "SUITE_METRICS",
    "SUITE_RUNNERS",
    "five_metric_summary",
    "metrics_of",
    "register",
    "run_all",
]
