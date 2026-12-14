"""B1 company 子块：公司主体 + 范围规则 + 归属推导。

四层，依赖方向单向（下层不 import 上层）：

    models   —— dataclass 行结构与结果对象，零依赖
    scope    —— 文本 → 结构化规则（kind 判定 / 归一化 / 批量护栏），只依赖 models
    store    —— sqlite 读写与归属重算，依赖 models + scope + ``app.db.conn``
    service  —— 用例编排 + 资产图写后同步（图按鸭子类型调用，不 import 资产图）

``app/routers/company_api.py`` 只 import service；``app/main.py`` 只
``include_router``。把这三句话当契约：任何反向依赖（比如 store import router）
都会让包一导入就成环，而环上的 ImportError 只在生产启动时炸。
"""

from app.company.models import (
    AttributionReport,
    Company,
    CompanyWithScope,
    ScopeInput,
    ScopeResult,
    ScopeRule,
)
from app.company.scope import (
    ParsedScope,
    ScopeError,
    classify_input,
    looks_like_ip,
    normalize_icp,
    normalize_keyword,
    parse_auto_scope_line,
    parse_scope_input,
    parse_scope_line,
    scope_hostname,
    validate_input_bounds,
)
from app.company.store import (
    CompanyNameConflict,
    CompanyNotFound,
    CompanyStore,
    company_nkey,
)
from app.company.service import CompanyService

__all__ = [
    "AttributionReport",
    "Company",
    "CompanyNameConflict",
    "CompanyNotFound",
    "CompanyService",
    "CompanyStore",
    "CompanyWithScope",
    "ParsedScope",
    "ScopeError",
    "ScopeInput",
    "ScopeResult",
    "ScopeRule",
    "classify_input",
    "company_nkey",
    "looks_like_ip",
    "normalize_icp",
    "normalize_keyword",
    "parse_auto_scope_line",
    "parse_scope_input",
    "parse_scope_line",
    "scope_hostname",
    "validate_input_bounds",
]
