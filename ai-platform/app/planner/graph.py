"""原语图：把 app.catalog 的原语变成可查询的图。

三条查询（搜索全靠它们）：
- :meth:`Graph.applicable`   当前事实下可执行的原语
- :meth:`Graph.producers`    能产出某个谓词的原语（**反向规划**）
- :meth:`Graph.preconditions` 某个原语还缺什么

事实与条款的匹配规则（ADR-002 §2.4）：
- 事实参数 ``*`` = 任意值（未确定）；
- 条款参数 ``$var`` = 绑定变量（执行时填充），可匹配任何值；
- 条款参数是字面量时必须相等。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable

from app.catalog import PRIMITIVES, Primitive
from app.catalog.gadgets import GADGETS, Gadget


@dataclass(frozen=True)
class Fact:
    predicate: str
    args: tuple[tuple[str, str], ...] = ()

    @staticmethod
    def of(predicate: str, **args) -> "Fact":
        return Fact(predicate, tuple(sorted((k, str(v)) for k, v in args.items())))

    def arg(self, name: str) -> str:
        for key, value in self.args:
            if key == name:
                return value
        return ""

    @property
    def args_dict(self) -> dict[str, str]:
        return dict(self.args)

    def __str__(self) -> str:  # pragma: no cover - 日志用
        if not self.args:
            return self.predicate
        inner = ", ".join(f"{k}={v}" for k, v in self.args)
        return f"{self.predicate}({inner})"


def _is_var(value: str) -> bool:
    return isinstance(value, str) and value.startswith("$")


def matches(fact: Fact, clause: dict) -> bool:
    """事实是否满足一条（可能带变量的）条款。

    参数值支持三种写法：
    - ``$var``  绑定变量（执行时填充），匹配任何值；
    - ``*``     通配，匹配任何值；
    - ``a|b``   枚举可选（目录里用 ``jwt_secret|session_key`` 这种写法）。
    """
    if fact.predicate != clause.get("predicate"):
        return False
    for name, value in (clause.get("args") or {}).items():
        if _is_var(value) or value == "*":
            continue
        actual = fact.arg(name)
        if not actual:
            return False
        if actual == "*":
            continue
        options = str(value).split("|")
        if len(options) > 1:
            if str(actual) not in options:
                return False
            continue
        if str(actual) != str(value):
            return False
    return True


def bind(fact: Fact, clause: dict) -> dict[str, str]:
    """从匹配的事实里抽出变量绑定（``$path`` → 实际值）。"""
    out: dict[str, str] = {}
    for name, value in (clause.get("args") or {}).items():
        if _is_var(value):
            actual = fact.arg(name)
            if actual:
                out[value[1:]] = actual
    return out


@dataclass
class Graph:
    primitives: tuple[Primitive, ...] = PRIMITIVES
    _by_predicate: dict[str, list[Primitive]] = field(default_factory=dict, init=False)

    def __post_init__(self) -> None:
        self._by_predicate = {}
        for prim in self.primitives:
            for effect in prim.effects:
                self._by_predicate.setdefault(effect["predicate"], []).append(prim)

    # ---------------------------------------------------------------- 查询

    def producers(self, predicate: str) -> list[Primitive]:
        """反向规划：哪些原语能产出该谓词。"""
        return list(self._by_predicate.get(predicate, ()))

    def preconditions(self, primitive: Primitive) -> list[dict]:
        return [dict(c) for c in primitive.preconditions]

    def missing(self, primitive: Primitive, facts: Iterable[Fact]) -> list[dict]:
        """该原语当前还缺哪些前置（返回未满足的条款）。"""
        facts = list(facts)
        return [c for c in primitive.preconditions
                if not any(matches(f, c) for f in facts)]

    def applicable(self, facts: Iterable[Fact]) -> list[Primitive]:
        """当前事实下**所有前置都满足**的原语。"""
        facts = list(facts)
        return [p for p in self.primitives if not self.missing(p, facts)]

    def apply(self, primitive: Primitive, facts: list[Fact]) -> list[Fact]:
        """执行原语后新增的事实（变量用已匹配事实里的真实值填充）。"""
        out: list[Fact] = []
        for effect in primitive.effects:
            bindings: dict[str, str] = {}
            for clause in primitive.preconditions:
                for fact in facts:
                    if matches(fact, clause):
                        bindings.update(bind(fact, clause))
            args = {}
            for name, value in (effect.get("args") or {}).items():
                if _is_var(value):
                    resolved = bindings.get(value[1:], "*")
                    args[name] = resolved
                else:
                    args[name] = value
            out.append(Fact.of(effect["predicate"], **args))
        return out


def clause_satisfied(clause: dict, facts: Iterable[Fact]) -> bool:
    return any(matches(f, clause) for f in facts)


def gadget_as_primitive(gadget: Gadget) -> Primitive:
    """把 Gadget 转成图里的节点（ADR-003：gadget 是"带版本的原语"）。

    这样"反序列化入口 + 可用链"就能被搜索用上，而不是只躺在目录里。
    """
    return Primitive(
        id=gadget.id,
        name=gadget.name,
        domain=gadget.ecosystem,
        risk="critical",
        preconditions=gadget.preconditions,
        effects=gadget.effects,
        required_tools=(),
        signal=gadget.verification.get("signal", ""),
        control_required=bool(gadget.verification.get("control_required", True)),
        cost_requests=1,
        failure_modes=gadget.failure_reasons,
        retry_space=("gadget_variant",),
        source=gadget.source,
        version=gadget.version,
    )


def build_graph(primitives: Iterable[Primitive] | None = None,
                *, with_gadgets: bool = True) -> Graph:
    nodes = list(primitives) if primitives is not None else list(PRIMITIVES)
    if with_gadgets:
        nodes += [gadget_as_primitive(g) for g in GADGETS]
    return Graph(tuple(nodes))


_DEFAULT: Graph | None = None


def default_graph() -> Graph:
    """进程内单例（目录是常量，重建无收益）。"""
    global _DEFAULT
    if _DEFAULT is None:
        _DEFAULT = build_graph()
    return _DEFAULT
