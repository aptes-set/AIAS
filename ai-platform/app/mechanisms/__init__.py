"""机制库（mechanism library）：把“攻击机制”做成可治理、可检索、可组合的数据。

与 P8 的知识治理同源：每条机制都带 trust_level / ttl / acl / version / conflict_group，
检索时四条规则同样生效（低 trust 不覆盖高 trust、过期不返回、ACL 不匹配不返回、冲突显式标记）。
"""
from __future__ import annotations

from .catalog import (  # noqa: F401
    Mechanism,
    MechanismError,
    load_catalog,
    normalize_mechanism,
    select_mechanisms,
)
