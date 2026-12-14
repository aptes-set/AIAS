"""AIAS 资产查询 DSL —— 词法 + 递归下降语法树 + 参数化 WHERE + 任务隔离。

S5-01c，语义锚点 ARTEX ``db/asset_dsl.go``（637 行，冻结），落到 MySQL 方言：
``%s`` 占位符、``LIKE`` 模糊、``JSON_CONTAINS`` 数组。硬边界是 SQL 里只出现白名单
列名与 ``%s``——值 100% 进参数列表，本模块没有拼字符串的分支。

语法：``or_expr := and_expr ("or" and_expr)*``、``and_expr := atom ("and" atom)*``、
``atom := "(" or_expr ")" | IDENT OP value | bare_text``。``and`` 比 ``or`` 紧，``~`` 是
大小写不敏感模糊匹配，``contains`` 只给数组字段，裸文本走全文检索（算子见
``OPERATORS``）。危险输入——未闭合引号 / 未知字段 / ``;`` / ``--`` / ``/* */`` /
``#`` / 裸反斜杠——一律抛 :class:`DslError`，不做"清洗后继续"。

任务隔离见 :func:`query_dsl_in_scope`：scope 条件参数化 AND 进 WHERE，用户表达式
整体加括号，空 scope 抛 :class:`ScopeRequiredError`；本模块不 import ``asset_graph``。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field as dc_field
from typing import Any, Iterator, Mapping

__all__ = [
    "DslError", "DslSyntaxError", "UnknownFieldError", "UnsafeInputError",
    "ScopeRequiredError", "Token", "Node", "ASSET_TABLE", "STRING_FIELDS",
    "NUMERIC_FIELDS", "ARRAY_FIELDS", "ALIASES", "FULLTEXT_COLUMNS",
    "OPERATORS", "tokenize", "parse", "to_where", "validate_dsl",
    "count_dsl", "query_dsl", "query_dsl_in_scope",
]

ASSET_TABLE = "assets"       # SQL 里只以常量出现，DSL 无法改写它
MAX_PAREN_DEPTH = 32         # 括号嵌套上限：挡递归炸弹
MAX_NODE_DEPTH = 64

# --------------------------------------------------------------- 错误类型
class DslError(Exception):
    """DSL 统一错误基类：语法错 / 未知字段 / 危险输入 / scope 缺失都是子类。

    ``code`` 给调用方分支（HTTP error code、日志归类），``pos`` 是字符偏移。
    """

    default_code = "dsl_error"

    def __init__(self, message: str, *, code: str | None = None,
                 pos: int = -1, field: str = "") -> None:
        super().__init__(message)
        self.message, self.code = message, code or self.default_code
        self.pos, self.field = pos, field

    def as_dict(self) -> dict[str, Any]:
        """给 ``validate_dsl`` / 审计日志用的结构化视图。"""
        return {"code": self.code, "message": self.message,
                "pos": self.pos, "field": self.field}


class DslSyntaxError(DslError):   # 括号不配对、算子缺值、空表达式、残留 token
    default_code = "syntax_error"

class UnknownFieldError(DslError):   # 不在白名单：拼错，或就是注入尝试
    default_code = "unknown_field"

class UnsafeInputError(DslError):   # 命中分号 / 注释符 / 裸引号 / 裸反斜杠
    default_code = "unsafe_input"

class ScopeRequiredError(DslError):   # 任务内查询缺 scope，或 scope 无有效约束
    default_code = "scope_required"

# --------------------------------------------------------------- 字段白名单
# DSL 字段名 → assets 表列名。键必须小写标识符：门禁按 "field": 形式数个数。
# company_id 是 BIGINT，列在这里因为它属于"允许被查询的字段"集合，真正的比较
# 走 _emit_leaf 的整数分支（field_kind 返回 numeric_id）。
STRING_FIELDS: dict[str, str] = {
    "domain": "domain", "root_domain": "root_domain", "ip": "ip", "url": "url",
    "page_title": "page_title", "service_name": "service_name",
    "service_type": "service_type", "bundle_id": "bundle_id",
    "app_name": "app_name", "category": "category",
    "app_description": "app_description", "icp": "icp", "app_icp": "app_icp",
    "record_type": "record_type", "record_value": "record_value",
    "favicon_mmh3": "favicon_mmh3", "method": "method", "c_segment": "c_segment",
    "task_source": "task_source", "last_seen": "last_seen",
    "company_id": "company_id",
}

NUMERIC_FIELDS = {"port", "status_code", "content_length"}   # 只做整数比较
ARRAY_FIELDS = {"technologies"}                              # MySQL JSON 数组
ALIASES = {"title": "page_title", "tech": "technologies",    # 别名 → 规范名
           "status": "status_code"}
# 裸文本全文检索扫的列。刻意不含 app_description：大段 HTML，LIKE 噪声太大。
FULLTEXT_COLUMNS = (
    "domain", "root_domain", "ip", "url", "page_title", "service_name",
    "app_name", "icp", "record_value", "favicon_mmh3", "method",
)
# 合法算子：``<>``≡``!=``、``==``≡``=``，解析后立刻归一。
OPERATORS = frozenset({"=", "==", "!=", "<>", "~", "contains",
                       ">", ">=", "<", "<="})
JSON_ID_FIELDS = {"task_id": "task_ids"}   # task_id 是数组列 task_ids 的成员判定
# scope 允许的键及同义写法：未知键报错，避免"写错键名 = 隔离静默失效"。
SCOPE_KEY_ALIASES: dict[str, str] = {
    "task_id": "task_ids", "task_ids": "task_ids",
    "allowed_task_ids": "task_ids", "asset_id": "asset_ids",
    "asset_ids": "asset_ids", "ids": "asset_ids",
    "allowed_asset_ids": "asset_ids", "root_domain": "root_domains",
    "root_domains": "root_domains", "domains": "root_domains",
    "allowed_domains": "root_domains", "company_id": "company_ids",
    "company_ids": "company_ids",
}
# scope 容器顺序固定，保证 SQL / 参数顺序可复现（测试可直接断言）。
SCOPE_ORDER = ("asset_ids", "company_ids", "task_ids", "root_domains")

_OP_CANON = {"==": "=", "<>": "!="}
_OP_BY_KIND = {                    # 每类字段允许的算子（归一后）
    "string": frozenset({"=", "!=", "~"}),
    "numeric": frozenset({"=", "!=", ">", ">=", "<", "<="}),
    "numeric_id": frozenset({"=", "!=", ">", ">=", "<", "<="}),
    "array": frozenset({"=", "!=", "~", "contains"}),
    "json_id": frozenset({"=", "!="}),
}
_INT_RE = re.compile(r"[+-]?\d+\Z")
_DOMAIN_RE = re.compile(r"[a-z0-9._-]+\Z")
# --------------------------------------------------------------- 字段解析
def _canonical_field(name: str, *, pos: int = -1) -> str:
    """别名归一成规范字段名；不在白名单里抛 :class:`UnknownFieldError`。"""
    key = (name or "").strip().lower()
    if not key:
        raise UnknownFieldError("字段名为空", pos=pos)
    if key in ALIASES:
        return ALIASES[key]
    if key in STRING_FIELDS or key in NUMERIC_FIELDS or key in ARRAY_FIELDS:
        return key
    if key in JSON_ID_FIELDS:
        return key
    raise UnknownFieldError(f"未知字段: {key}", pos=pos, field=key)


def field_kind(name: str) -> str:
    """规范字段名 → 类别：string / numeric / numeric_id / array / json_id。"""
    canonical = _canonical_field(name)
    if canonical in JSON_ID_FIELDS:
        return "json_id"
    if canonical in ARRAY_FIELDS:
        return "array"
    if canonical in NUMERIC_FIELDS:
        return "numeric"
    return "numeric_id" if canonical == "company_id" else "string"


def _canonical_op(op: str) -> str:
    """算子归一：``==``→``=``、``<>``→``!=``，其余小写透传。"""
    lowered = (op or "").strip().lower()
    if lowered in _OP_CANON:
        return _OP_CANON[lowered]
    if lowered in OPERATORS:
        return lowered
    raise DslError(f"未知操作符: {op!r}", code="unknown_operator")


def _check_op(field_name: str, op: str) -> str:
    """校验「字段类别 × 算子」，返回归一后的算子。"""
    canonical = _canonical_field(field_name)
    canon_op = _canonical_op(op)
    allowed = _OP_BY_KIND[field_kind(canonical)]
    if canon_op not in allowed:
        raise DslError(f"字段 {canonical} 不支持操作符 {op!r}（可用: {sorted(allowed)}）",
                       code="operator_not_allowed", field=canonical)
    return canon_op
# --------------------------------------------------------------- 词法
K_WORD, K_STRING, K_OP, K_LPAREN, K_RPAREN, K_EOF = (
    "WORD", "STRING", "OP", "LPAREN", "RPAREN", "EOF")
_WS, _OP_CHARS = " \t\r\n", "=!~<>"
# 裸词里出现这些片段一律视为注入：报错，而不是清洗。
_FORBIDDEN_IN_BARE = (";", "#", "--", "/*", "*/", "\\", "'", '"', "`")


@dataclass(frozen=True)
class Token:
    """一个词法单元：``kind`` + 原文 ``text`` + 偏移 ``pos``；带引号的值在 ``value``。"""

    kind: str
    text: str
    pos: int
    value: str = ""

    def is_keyword(self, word: str) -> bool:
        """裸词大小写不敏感地等于某关键字（and / or / contains）。"""
        return self.kind == K_WORD and self.text.lower() == word.lower()


def _read_quoted(text: str, start: int) -> tuple[Token, int]:
    """读带引号的值；不闭合立刻抛错（绝不当裸词吞下去）。"""
    quote, i, buf = text[start], start + 1, []
    while i < len(text):
        ch = text[i]
        if ch == "\\":
            if i + 1 >= len(text):
                raise DslSyntaxError("引号内的反斜杠没有跟随字符", pos=i,
                                     code="unterminated_string")
            buf.append(text[i + 1])
            i += 2
        elif ch == quote:
            return Token(K_STRING, text[start:i + 1], start, "".join(buf)), i + 1
        else:
            buf.append(ch)
            i += 1
    raise DslSyntaxError(f"未闭合的引号（从第 {start} 个字符开始）", pos=start,
                         code="unterminated_string")


def _read_operator(text: str, start: int) -> tuple[Token, int]:
    """读比较算子：先试两字符（!= >= <= == <>），再试单字符。"""
    two = text[start:start + 2]
    if two in ("!=", ">=", "<=", "==", "<>"):
        return Token(K_OP, two, start), start + 2
    if text[start] in "=~<>":
        return Token(K_OP, text[start], start), start + 1
    raise DslSyntaxError(f"非法操作符字符 {text[start]!r}", pos=start)


def _read_bare(text: str, start: int) -> tuple[Token, int]:
    """读裸词直到空白/括号/算子字符；顺带做注入字符体检。"""
    i = start
    while i < len(text) and text[i] not in _WS and text[i] not in "()" \
            and text[i] not in _OP_CHARS:
        i += 1
    if i == start:
        raise UnsafeInputError(f"无法识别的字符 {text[start]!r}", pos=start)
    word = text[start:i]
    for bad in _FORBIDDEN_IN_BARE:
        if bad in word:
            raise UnsafeInputError(f"输入含有危险的 SQL 片段 {bad!r}"
                                   f"（位置 {start}），拒绝解析",
                                   pos=start + word.index(bad))
    return Token(K_WORD, word, start, word), i


def tokenize(text: str) -> list[Token]:
    """把 DSL 文本切成 token 列表（末尾必有 EOF）；危险输入在这里就死掉。"""
    if not isinstance(text, str):
        raise DslError(f"DSL 必须是字符串，收到 {type(text).__name__}", code="bad_input")
    tokens: list[Token] = []
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if ch in _WS:
            i += 1
        elif ord(ch) < 32:
            raise UnsafeInputError(f"输入含有控制字符 U+{ord(ch):04X}", pos=i)
        elif ch in "()":
            tokens.append(Token(K_LPAREN if ch == "(" else K_RPAREN, ch, i))
            i += 1
        elif ch in "\"'":
            tok, i = _read_quoted(text, i)
            tokens.append(tok)
        elif ch in _OP_CHARS:
            tok, i = _read_operator(text, i)
            tokens.append(tok)
        else:
            tok, i = _read_bare(text, i)
            tokens.append(tok)
    tokens.append(Token(K_EOF, "", n))
    return tokens


# --------------------------------------------------------------- 语法树
@dataclass
class Node:
    """AST 节点：``leaf`` 叶子 / ``and`` / ``or`` 组合。叶子用 ``field``（空 = 裸
    文本全文检索）、``op``、``value``；组合节点只用 ``children``。"""

    kind: str = "leaf"
    children: list["Node"] = dc_field(default_factory=list)
    field: str = ""
    op: str = ""
    value: str = ""
    pos: int = -1
    alias: str = ""      # 用户写的是别名时记下原文（title / tech / status）

    @classmethod
    def leaf(cls, field_name: str, op: str, value: str, pos: int = -1,
             alias: str = "") -> "Node":
        return cls(kind="leaf", field=field_name, op=op, value=value,
                   pos=pos, alias=alias)

    @classmethod
    def and_(cls, children: list["Node"]) -> "Node":
        return cls(kind="and", children=list(children))

    @classmethod
    def or_(cls, children: list["Node"]) -> "Node":
        return cls(kind="or", children=list(children))

    def is_leaf(self) -> bool:
        return self.kind == "leaf"

    def walk(self) -> Iterator["Node"]:
        """先序迭代（显式栈，不吃递归深度）。"""
        stack: list[Node] = [self]
        while stack:
            node = stack.pop()
            yield node
            stack.extend(reversed(node.children))

    def fields_used(self) -> list[str]:
        """用到的规范字段名（去重排序）；裸文本叶子不算字段。"""
        return sorted({_canonical_field(n.field) for n in self.walk()
                       if n.is_leaf() and n.field})

    def aliases_used(self) -> list[str]:
        """用到的别名（title / tech / status），按出现顺序去重。"""
        seen: list[str] = []
        for leaf in self.walk():
            if not leaf.is_leaf():
                continue
            raw = (leaf.alias or leaf.field or "").lower()
            if raw in ALIASES and raw not in seen:
                seen.append(raw)
        return seen


def _node_depth(node: Node, depth: int) -> int:
    if depth > MAX_NODE_DEPTH:
        raise DslError("表达式嵌套过深", code="too_deep")
    if node.is_leaf():
        return depth
    return max((_node_depth(c, depth + 1) for c in node.children), default=depth)

# --------------------------------------------------------------- 递归下降
class _Parser:
    """递归下降：or → and → atom → leaf。AND 比 OR 紧，所以 or 调 and、and 调 atom。"""

    def __init__(self, tokens: list[Token]) -> None:
        self.tokens, self.pos, self.depth = tokens, 0, 0

    def peek(self, offset: int = 0) -> Token:
        idx = self.pos + offset
        return self.tokens[-1] if idx >= len(self.tokens) else self.tokens[idx]

    def advance(self) -> Token:
        tok = self.peek()
        if tok.kind != K_EOF:
            self.pos += 1
        return tok

    def parse(self) -> Node:
        if self.peek().kind == K_EOF:
            raise DslSyntaxError("DSL 为空：至少给一个条件", pos=0)
        node = self.parse_or()
        tail = self.peek()
        if tail.kind != K_EOF:
            raise DslSyntaxError(f"表达式在 {tail.text!r} 处出现意外的残留内容"
                                 f"（缺少 and/or？）", pos=tail.pos)
        return node

    def _chain(self, keyword: str, ctor: Any, sub: Any) -> Node:
        """``sub (keyword sub)*``：``or`` 与 ``and`` 共用这一层循环。"""
        children = [sub()]
        while self.peek().is_keyword(keyword):
            self.advance()
            children.append(sub())
        return children[0] if len(children) == 1 else ctor(children)

    def parse_or(self) -> Node:
        return self._chain("or", Node.or_, self.parse_and)

    def parse_and(self) -> Node:
        return self._chain("and", Node.and_, self.parse_atom)

    def parse_atom(self) -> Node:
        tok = self.peek()
        if tok.kind == K_LPAREN:
            return self._parse_group(tok)
        if tok.kind == K_STRING:
            self.advance()
            if not tok.value.strip():
                raise DslSyntaxError("裸文本不能为空", pos=tok.pos)
            return Node.leaf("", "~", tok.value, tok.pos)
        if tok.kind == K_WORD:
            if tok.text.lower() in ("and", "or", "contains"):
                raise DslSyntaxError(f"关键字 {tok.text!r} 出现在条件位置，"
                                     f"前面缺一个条件", pos=tok.pos)
            if self._starts_field_expr(1):
                return self.parse_leaf()
            self.advance()
            return Node.leaf("", "~", tok.text, tok.pos)
        if tok.kind == K_EOF:
            raise DslSyntaxError("表达式不完整：缺一个条件", pos=tok.pos)
        raise DslSyntaxError(f"条件位置出现意外的 {tok.text!r}", pos=tok.pos)

    def _parse_group(self, tok: Token) -> Node:
        self.depth += 1
        if self.depth > MAX_PAREN_DEPTH:
            raise DslSyntaxError("括号嵌套过深", code="too_deep", pos=tok.pos)
        self.advance()
        inner = self.parse_or()
        closing = self.peek()
        if closing.kind != K_RPAREN:
            raise DslSyntaxError(f"缺少右括号（第 {tok.pos} 个字符的 '(' 没有闭合）",
                                 pos=closing.pos)
        self.advance()
        self.depth -= 1
        return inner

    def _starts_field_expr(self, offset: int) -> bool:
        """当前 token 后面跟算子 → 字段表达式；否则 → 裸文本。"""
        nxt = self.peek(offset)
        if nxt.kind == K_OP:
            return True
        return nxt.kind == K_WORD and nxt.text.lower() == "contains"

    def parse_leaf(self) -> Node:
        field_tok = self.advance()
        canonical = _canonical_field(field_tok.text, pos=field_tok.pos)
        op = _check_op(canonical, self.advance().text)
        value_tok = self.peek()
        if value_tok.kind not in (K_WORD, K_STRING):
            raise DslSyntaxError(f"字段 {canonical} 的 {op} 后面缺少值",
                                 pos=value_tok.pos)
        self.advance()
        value = value_tok.value if value_tok.kind == K_STRING else value_tok.text
        if value == "":
            raise DslSyntaxError(f"字段 {canonical} 的值不能为空", pos=value_tok.pos)
        raw_field = field_tok.text.strip().lower()
        alias = raw_field if raw_field in ALIASES else ""
        return Node.leaf(canonical, op, value, field_tok.pos, alias=alias)


def parse(text: str) -> Node:
    """解析 DSL 文本，返回 AST 根节点（``parse("title ~ admin and port = 443")``）。"""
    return _Parser(tokenize(text)).parse()

# --------------------------------------------------------------- 参数化 WHERE
def _like_escape(raw: str) -> str:
    """转义 LIKE 通配符，让用户输入的 % / _ 只当普通字符。"""
    return raw.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _as_int(value: Any, field_name: str) -> int:
    if isinstance(value, bool):
        raise DslError(f"字段 {field_name} 需要整数值，收到布尔值",
                       code="value_type", field=field_name)
    if isinstance(value, int):
        return value
    text = str(value).strip()
    if not _INT_RE.match(text):
        raise DslError(f"字段 {field_name} 需要整数值: {text!r}",
                       code="value_type", field=field_name)
    return int(text)


def _emit_leaf(node: Node, params: list[Any]) -> str:
    """把一个叶子编译成 SQL 片段；所有值 append 进 params。"""
    field_name = (node.field or "").strip().lower()
    if not field_name:                       # 裸文本：全文检索
        raw = str(node.value).strip()
        if not raw:
            raise DslSyntaxError("裸文本不能为空", pos=node.pos)
        pattern = "%" + _like_escape(raw.lower()) + "%"
        parts = [f"{col} LIKE %s" for col in FULLTEXT_COLUMNS]
        params.extend([pattern] * len(parts))
        parts.append("LOWER(CAST(technologies AS CHAR)) LIKE %s")
        params.append(pattern)
        return "(" + " OR ".join(parts) + ")"

    canonical = _canonical_field(field_name, pos=node.pos)
    op = _check_op(canonical, node.op)
    kind = field_kind(canonical)

    if kind == "json_id":                    # task_id → task_ids 的 JSON 成员
        column = JSON_ID_FIELDS[canonical]
        params.append(json.dumps(_as_int(node.value, canonical)))
        if op == "=":
            return f"JSON_CONTAINS({column}, %s)"
        return f"({column} IS NULL OR NOT JSON_CONTAINS({column}, %s))"

    if kind in ("numeric", "numeric_id"):    # company_id 是 BIGINT，同走整数
        column = STRING_FIELDS[canonical] if kind == "numeric_id" else canonical
        params.append(_as_int(node.value, canonical))
        if op == "=":
            return f"{column} = %s"
        if op == "!=":
            return f"({column} IS NULL OR {column} <> %s)"
        return f"{column} {op} %s"

    if kind == "array":                      # MySQL JSON 数组
        if op != "~":
            params.append(json.dumps(str(node.value), ensure_ascii=False))
            if op == "!=":
                return f"({canonical} IS NULL OR NOT JSON_CONTAINS({canonical}, %s))"
            return f"JSON_CONTAINS({canonical}, %s)"
        params.append("%" + _like_escape(str(node.value).lower()) + "%")
        return f"LOWER(CAST({canonical} AS CHAR)) LIKE %s"

    column = STRING_FIELDS[canonical]        # 文本列
    if op == "=":
        params.append(str(node.value))
        return f"{column} = %s"
    if op == "!=":
        params.append(str(node.value))
        return f"({column} IS NULL OR {column} <> %s)"
    params.append("%" + _like_escape(str(node.value).strip().lower()) + "%")
    return f"LOWER({column}) LIKE %s"


def _emit(node: Node, params: list[Any], depth: int = 0) -> str:
    if depth > MAX_NODE_DEPTH:
        raise DslError("表达式嵌套过深", code="too_deep")
    if node.is_leaf():
        return _emit_leaf(node, params)
    if node.kind not in ("and", "or"):
        raise DslError(f"未知节点类型: {node.kind}", code="bad_node")
    if not node.children:
        raise DslError("组合节点没有子条件", code="bad_node")
    joiner = " AND " if node.kind == "and" else " OR "
    inner = joiner.join(_emit(child, params, depth + 1) for child in node.children)
    return "(" + inner + ")"


def to_where(node: Node | str) -> tuple[str, list[Any]]:
    """把 AST（或 DSL 文本）编译成 ``(WHERE 片段, 参数列表)``：SQL 只含白名单列名
    与 ``%s``，值全在参数列表里，顺序即 ``%s`` 出现顺序。"""
    if isinstance(node, str):
        node = parse(node)
    if not isinstance(node, Node):
        raise DslError(f"to_where 需要 Node 或 DSL 文本，收到 {type(node).__name__}",
                       code="bad_node")
    params: list[Any] = []
    return _emit(node, params), params

# --------------------------------------------------------------- 统计/校验
def _stats(node: Node) -> dict[str, Any]:
    """收集计数：子句 / 组合节点 / 字段 / 算子 / 最大深度。"""
    leaves = groups_and = groups_or = bare = 0
    fields: dict[str, int] = {}
    operators: dict[str, int] = {}
    for item in node.walk():
        if item.is_leaf():
            leaves += 1
            op = _canonical_op(item.op)
            operators[op] = operators.get(op, 0) + 1
            if not item.field:
                bare += 1
            else:
                canonical = _canonical_field(item.field)
                fields[canonical] = fields.get(canonical, 0) + 1
        elif item.kind == "and":
            groups_and += 1
        elif item.kind == "or":
            groups_or += 1
        else:
            raise DslError(f"未知节点类型: {item.kind}", code="bad_node")
    return {"clauses": leaves, "leaves": leaves, "and_nodes": groups_and,
            "or_nodes": groups_or, "groups": groups_and + groups_or, "bare": bare,
            "max_depth": _node_depth(node, 0),
            "fields": dict(sorted(fields.items())),
            "operators": dict(sorted(operators.items())),
            "fields_used": node.fields_used(), "aliases_used": node.aliases_used()}


def _compile(text: str) -> tuple[Node, str, list[Any], dict[str, Any]]:
    """解析 → 编译 WHERE → 统计（validate / count / query 共用）。"""
    node = parse(text)
    sql, params = to_where(node)
    return node, sql, params, _stats(node)


def validate_dsl(node_or_text: Node | str) -> dict[str, Any]:
    """解析 + 编译一遍但不碰数据库：HTTP 层用它区分语法错与查询失败，返回
    ``{"ok","errors",...}``；这是本模块唯一不向上抛 :class:`DslError` 的入口。"""
    try:
        node = parse(node_or_text) if isinstance(node_or_text, str) else node_or_text
        if not isinstance(node, Node):
            raise DslError("validate_dsl 收到不支持的输入类型"
                           f" {type(node_or_text).__name__}", code="bad_input")
        sql, params = to_where(node)
        stats = _stats(node)
    except DslError as exc:
        return {"ok": False, "errors": [exc.as_dict()], "fields_used": [],
                "aliases_used": [], "clauses": 0, "operators": {},
                "sql": "", "params": []}
    return {"ok": True, "errors": [],
            "fields_used": stats["fields_used"], "aliases_used": stats["aliases_used"],
            "fields": stats["fields"], "operators": stats["operators"],
            "clauses": stats["clauses"], "and_nodes": stats["and_nodes"],
            "or_nodes": stats["or_nodes"], "max_depth": stats["max_depth"],
            "sql": sql, "params": params}


def count_dsl(text: str) -> dict[str, Any]:
    """解析后返回字段 / 算子 / 子句计数；非法输入直接抛 :class:`DslError`。"""
    _node, sql, params, stats = _compile(text)
    return {"ok": True, "clauses": stats["clauses"], "leaves": stats["leaves"],
            "and_nodes": stats["and_nodes"], "or_nodes": stats["or_nodes"],
            "groups": stats["groups"], "bare": stats["bare"],
            "max_depth": stats["max_depth"], "fields": stats["fields"],
            "operators": stats["operators"], "fields_used": stats["fields_used"],
            "aliases_used": stats["aliases_used"],
            "param_count": len(params), "sql": sql}


def query_dsl(text: str) -> dict[str, Any]:
    """DSL 文本 → ``{"sql","params","fields",...}``；``sql`` 是 WHERE 片段，
    ``statement`` / ``count_statement`` 是拼好的完整语句，可直接执行或 EXPLAIN。"""
    _node, sql, params, stats = _compile(text)
    return {"sql": sql, "where": sql, "params": params,
            "fields": stats["fields_used"], "aliases_used": stats["aliases_used"],
            "clauses": stats["clauses"], "operators": stats["operators"],
            "max_depth": stats["max_depth"], "table": ASSET_TABLE,
            "statement": f"SELECT * FROM {ASSET_TABLE} WHERE {sql}",
            "count_statement": f"SELECT COUNT(*) FROM {ASSET_TABLE} WHERE {sql}"}

# --------------------------------------------------------------- 任务隔离
def _normalize_scope(scope: Mapping[str, Any] | None) -> dict[str, list[Any]]:
    """校验并归一 scope：未知键报错，空 scope 抛 :class:`ScopeRequiredError`。"""
    if scope is None or not isinstance(scope, Mapping):
        raise ScopeRequiredError("任务内资产查询必须显式提供 scope"
                                 "（task_ids / asset_ids / root_domains / company_ids）")
    if not scope:
        raise ScopeRequiredError("scope 为空字典：没有可用的隔离条件，拒绝全库查询")

    buckets: dict[str, list[Any]] = {key: [] for key in SCOPE_ORDER}
    for raw_key, raw_value in scope.items():
        target = SCOPE_KEY_ALIASES.get(str(raw_key).strip().lower())
        if target is None:
            raise DslError(f"scope 含未知键 {raw_key!r}"
                           f"（可用: {sorted(SCOPE_KEY_ALIASES)}）",
                           code="scope_key_unknown")
        bucket = buckets[target]
        items = (raw_value if isinstance(raw_value, (list, tuple, set, frozenset))
                 else [raw_value])
        for item in items:
            if item is None or (isinstance(item, str) and not item.strip()):
                continue
            is_id = target in ("task_ids", "asset_ids", "company_ids")
            value: Any = _as_int(item, target) if is_id else _scope_domain(item)
            if value not in bucket:
                bucket.append(value)

    if not any(buckets[key] for key in SCOPE_ORDER):
        raise ScopeRequiredError("scope 里没有任何有效的资产/task 约束：拒绝退化成全库查询")
    return buckets


def _scope_domain(item: Any) -> str:
    """scope 域名归一（小写、去尾点）并校验字符集；非法直接抛错。"""
    domain = str(item).strip().lower().rstrip(".")
    if not _DOMAIN_RE.match(domain):
        raise DslError(f"scope 的域名 {item!r} 不合法（只允许字母数字点横线）",
                       code="scope_value")
    return domain


def _build_scope_clause(buckets: dict[str, list[Any]]) -> tuple[str, list[Any]]:
    """把归一后的 scope 编译成参数化条件（与用户表达式是 AND 关系）。"""
    parts: list[str] = []
    params: list[Any] = []

    def in_list(column: str, values: list[Any]) -> str:
        params.extend(values)
        return f"{column} IN (" + ", ".join(["%s"] * len(values)) + ")"

    if buckets["asset_ids"]:
        parts.append(in_list("id", buckets["asset_ids"]))
    if buckets["company_ids"]:
        parts.append(in_list("company_id", buckets["company_ids"]))
    if buckets["task_ids"]:                          # JSON 数组成员判定
        marks = " OR ".join(["JSON_CONTAINS(task_ids, %s)"] * len(buckets["task_ids"]))
        parts.append(f"({marks})")
        params.extend(json.dumps(tid) for tid in buckets["task_ids"])
    if buckets["root_domains"]:                      # 归属，而非字面值
        subs = ["(root_domain = %s OR domain = %s OR domain LIKE %s)"] * \
            len(buckets["root_domains"])
        parts.append("(" + " OR ".join(subs) + ")")
        for domain in buckets["root_domains"]:
            params.extend([domain, domain, "%." + _like_escape(domain)])
    if not parts:
        raise ScopeRequiredError("scope 没有生成任何隔离条件")
    return " AND ".join(parts), params


def query_dsl_in_scope(text: str, scope: Mapping[str, Any] | None) -> dict[str, Any]:
    """带任务隔离的 DSL 查询：scope 以参数化 AND 注入，用户表达式整体加括号。

    scope 支持 ``task_ids`` / ``asset_ids`` / ``company_ids`` / ``root_domains``
    （含同义键，见 ``SCOPE_KEY_ALIASES``）。空 scope 或无有效约束抛
    :class:`ScopeRequiredError`；用户表达式先加括号再 AND，优先级逃不出 scope。
    """
    _node, dsl_where, dsl_params, stats = _compile(text)
    buckets = _normalize_scope(scope)
    scope_where, scope_params = _build_scope_clause(buckets)
    sql = f"({dsl_where}) AND ({scope_where})"
    return {"sql": sql, "where": sql,
            "params": list(dsl_params) + list(scope_params),
            "fields": stats["fields_used"], "aliases_used": stats["aliases_used"],
            "clauses": stats["clauses"], "operators": stats["operators"],
            "table": ASSET_TABLE,
            "scope": {key: list(buckets[key]) for key in SCOPE_ORDER if buckets[key]},
            "scope_sql": scope_where, "scope_params": scope_params,
            "statement": f"SELECT * FROM {ASSET_TABLE} WHERE {sql}",
            "count_statement": f"SELECT COUNT(*) FROM {ASSET_TABLE} WHERE {sql}"}
