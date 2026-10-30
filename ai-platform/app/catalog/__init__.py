"""攻击目录：谓词与原语（ADR-002 / ADR-003）。

**代码侧镜像**，运行时真值在库表：
- 谓词：``predicate_registry``
- 原语/Gadget：``attack_catalog``

单一真值源：``produced_by`` / ``consumed_by`` 由原语的 pre/effects 推导
（``PRODUCERS`` / ``CONSUMERS``），不在两处手写。

防漂移：``tests/test_catalog.py`` 解析 ``migration/V9__*.sql`` 的种子与这里逐条对齐；
种子本身由 ``scripts/gen_catalog_seed.py`` 生成，不手改。
"""
from __future__ import annotations

from app.catalog.gadgets import GADGETS, GADGET_IDS, Gadget, gadgets_for, get_gadget
from app.catalog.primitives import (
    CONSUMERS,
    PRIMITIVES,
    PRIMITIVE_ARGS,
    PRIMITIVE_IDS,
    PRODUCERS,
    Primitive,
    consumers_of,
    get_primitive,
    producers_of,
    tools_of,
)
from app.catalog.predicates import (
    ARG_TYPES,
    GOAL_PRESETS,
    ORIGINS,
    PREDICATE_ARGS,
    PREDICATE_IDS,
    PREDICATES,
    Predicate,
    is_known_predicate,
)

__all__ = [
    "PREDICATES",
    "PREDICATE_IDS",
    "PREDICATE_ARGS",
    "Predicate",
    "Primitive",
    "is_known_predicate",
    "GOAL_PRESETS",
    "ARG_TYPES",
    "ORIGINS",
    "PRIMITIVES",
    "PRIMITIVE_IDS",
    "PRIMITIVE_ARGS",
    "PRODUCERS",
    "CONSUMERS",
    "producers_of",
    "consumers_of",
    "GADGETS",
    "GADGET_IDS",
    "Gadget",
    "get_gadget",
    "gadgets_for",
    "get_primitive",
    "tools_of",
]
