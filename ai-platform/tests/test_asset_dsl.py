"""S5-01c 资产查询 DSL 单测：字段表 / 词法 / 语法 / 参数化 / 注入 / 计数 / 任务隔离。

验收口径（对照 ARTEX ``db/asset_dsl.go``）：
  ① 15+ 字符串字段，别名 title/tech/status 归一到规范列名；
  ② and 比 or 紧、括号可改优先级；``~`` 模糊（大小写不敏感）、``contains`` 走数组成员；
  ③ SQL 里只有白名单列名 + ``%s``，用户输入全在 params —— 断言"值不在 SQL 里"；
  ④ 未闭合引号 / 未知字段 / ``;`` / 注释符等危险输入必须抛 DslError，不许静默清洗；
  ⑤ count_dsl 的子句/算子/字段计数正确；
  ⑥ query_dsl_in_scope 把 scope 参数化注入 WHERE，空 scope 必须抛 ScopeRequiredError，
     且用户写的 ``a or b`` 不能借优先级逃出 scope。

红线：本文件只测 ``app.runtime.asset_dsl``，不碰 asset_graph（本模块也不 import 它）。
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.runtime import asset_dsl as dsl  # noqa: E402


# =====================================================================
# 1. 字段白名单
# =====================================================================
def test_string_fields_cover_asset_schema():
    """16+ 字符串字段，键/值都是小写标识符，覆盖资产表的主要文本列。"""
    assert len(dsl.STRING_FIELDS) >= 16
    for key, column in dsl.STRING_FIELDS.items():
        assert key == key.lower() and key.replace("_", "").isalnum(), key
        assert column == column.lower(), column
    required = {
        "domain", "root_domain", "ip", "url", "page_title", "service_name",
        "service_type", "bundle_id", "app_name", "category", "icp", "company_id",
        "record_type", "record_value", "favicon_mmh3", "method",
    }
    assert required <= set(dsl.STRING_FIELDS)


def test_numeric_and_array_field_tables():
    """数值字段只做整数比较，数组字段只有 technologies；全文检索列是文本列子集。"""
    assert dsl.NUMERIC_FIELDS == {"port", "status_code", "content_length"}
    assert dsl.ARRAY_FIELDS == {"technologies"}
    assert dsl.FULLTEXT_COLUMNS and "domain" in dsl.FULLTEXT_COLUMNS
    for column in dsl.FULLTEXT_COLUMNS:
        assert column in dsl.STRING_FIELDS.values(), column


def test_field_kind_classification():
    """field_kind 把每个字段归到唯一类别，未知字段抛 unknown_field。"""
    assert dsl.field_kind("domain") == "string"
    assert dsl.field_kind("port") == "numeric"
    assert dsl.field_kind("company_id") == "numeric_id"
    assert dsl.field_kind("technologies") == "array"
    assert dsl.field_kind("task_id") == "json_id"
    with pytest.raises(dsl.UnknownFieldError) as exc:
        dsl.field_kind("no_such_field")
    assert exc.value.code == "unknown_field"


# =====================================================================
# 2. 三别名归一
# =====================================================================
def test_alias_triplet_maps_to_canonical_columns():
    """title/tech/status 三个别名必须在 ALIASES 里，且不污染规范字段表。"""
    assert dsl.ALIASES["title"] == "page_title"
    assert dsl.ALIASES["tech"] == "technologies"
    assert dsl.ALIASES["status"] == "status_code"
    assert "title" not in dsl.STRING_FIELDS
    assert "tech" not in dsl.STRING_FIELDS
    assert "status" not in dsl.NUMERIC_FIELDS


def test_alias_normalises_in_ast_sql_and_validation():
    """别名在 AST 里已换成规范列名，SQL 用规范列，validate 记得用户写过的别名。"""
    node = dsl.parse("title ~ admin")
    assert node.field == "page_title"
    assert node.alias == "title"
    assert node.fields_used() == ["page_title"]
    assert node.aliases_used() == ["title"]

    info = dsl.query_dsl("status = 200")
    assert "status_code = %s" in info["sql"]
    assert "status " not in info["sql"]

    report = dsl.validate_dsl("tech contains nginx")
    assert report["fields_used"] == ["technologies"]
    assert report["aliases_used"] == ["tech"]
    assert report["ok"] is True


# =====================================================================
# 3. 词法
# =====================================================================
def test_tokenize_kinds_positions_and_quotes():
    """tokenizer 输出 kind/text/pos，引号值去引号，末尾必有 EOF。"""
    tokens = dsl.tokenize('title ~ "Admin Panel" and port >= 443')
    kinds = [t.kind for t in tokens]
    assert kinds == [
        dsl.K_WORD, dsl.K_OP, dsl.K_STRING, dsl.K_WORD,
        dsl.K_WORD, dsl.K_OP, dsl.K_WORD, dsl.K_EOF,
    ]
    assert tokens[2].value == "Admin Panel"
    assert tokens[2].text == '"Admin Panel"'
    assert [t.pos for t in tokens] == sorted(t.pos for t in tokens)
    assert tokens[3].is_keyword("AND") is True
    assert tokens[0].is_keyword("and") is False


def test_tokenize_parens_and_single_char_operators():
    """括号独立成 token；单字符算子与两字符算子都识别。"""
    kinds = [t.kind for t in dsl.tokenize("(ip = 1.1.1.1)")]
    assert kinds == [dsl.K_LPAREN, dsl.K_WORD, dsl.K_OP, dsl.K_WORD,
                     dsl.K_RPAREN, dsl.K_EOF]
    assert [t.text for t in dsl.tokenize("port<>80")] == ["port", "<>", "80", ""]


# =====================================================================
# 4. 语法：优先级与括号
# =====================================================================
def test_and_binds_tighter_than_or():
    """``a and b or c`` 的根是 or，左子树是 and —— AND 优先级更高。"""
    node = dsl.parse("domain = a and ip = b or url = c")
    assert node.kind == "or"
    assert [child.kind for child in node.children] == ["and", "leaf"]
    assert [leaf.field for leaf in node.children[0].children] == ["domain", "ip"]


def test_parentheses_override_precedence():
    """``(a or b) and c`` 的根是 and，括号把 or 关进了左子树。"""
    node = dsl.parse("(domain = a or ip = b) and url = c")
    assert node.kind == "and"
    assert [child.kind for child in node.children] == ["or", "leaf"]
    info = dsl.query_dsl("(domain = a or ip = b) and url = c")
    assert info["sql"].startswith("((")
    assert " AND " in info["sql"]


def test_node_walk_fields_and_aliases():
    """walk 先序覆盖全部节点，fields_used 去重排序，aliases_used 按出现顺序。"""
    node = dsl.parse("title ~ x and tech contains y or ip = 1.1.1.1")
    assert [n.kind for n in node.walk()] == ["or", "and", "leaf", "leaf", "leaf"]
    assert len([n for n in node.walk() if n.is_leaf()]) == 3
    assert node.fields_used() == ["ip", "page_title", "technologies"]
    assert node.aliases_used() == ["title", "tech"]


# =====================================================================
# 5. 算子语义
# =====================================================================
def test_fuzzy_operator_is_case_insensitive_like():
    """``~`` 生成 LOWER(col) LIKE %s，参数是小写化后的模糊串。"""
    info = dsl.query_dsl("page_title ~ ADMIN")
    assert "LOWER(page_title) LIKE %s" in info["sql"]
    assert info["params"] == ["%admin%"]
    assert "ADMIN" not in info["sql"]


def test_contains_targets_json_array_membership():
    """``contains`` 只对数组字段生成 JSON_CONTAINS，参数是 JSON 标量文本。"""
    info = dsl.query_dsl("tech contains nginx")
    assert "JSON_CONTAINS(technologies, %s)" in info["sql"]
    assert info["params"] == ['"nginx"']

    negated = dsl.query_dsl("tech != nginx")
    assert "technologies IS NULL OR NOT JSON_CONTAINS(technologies, %s)" in negated["sql"]

    fuzzy = dsl.query_dsl("tech ~ NGINX")
    assert "LOWER(CAST(technologies AS CHAR)) LIKE %s" in fuzzy["sql"]
    assert fuzzy["params"] == ["%nginx%"]


def test_contains_is_rejected_on_scalar_columns():
    """contains 用在文本/数值列上必须报错，而不是悄悄换成 LIKE。"""
    for text in ("page_title contains x", "port contains 80", "company_id contains 1"):
        with pytest.raises(dsl.DslError) as exc:
            dsl.parse(text)
        assert exc.value.code == "operator_not_allowed", text


def test_operator_normalisation_equals_and_not_equals():
    """``==``→``=``、``<>``→``!=``，SQL 里不出现原始写法。"""
    same = dsl.query_dsl("domain == example.com")
    assert same["sql"] == "domain = %s"
    assert same["params"] == ["example.com"]

    ne = dsl.query_dsl("domain <> example.com")
    assert "domain <> %s" in ne["sql"]
    assert "(domain IS NULL OR domain <> %s)" == ne["sql"]


def test_like_wildcards_are_escaped():
    """用户输入里的 % 和 _ 必须转义成字面量，不能当通配符。"""
    param = dsl.query_dsl("domain ~ 100%_x")["params"][0]
    assert param == "%100\\%\\_x%"
    # 带引号的反斜杠是数据：转义后原样保留，不被二次破坏
    assert dsl.query_dsl(r'domain = "a\\b"')["params"] == [r"a\b"]


def test_numeric_fields_are_typed_and_compared():
    """数值列参数是 int（不是字符串），且支持比较算子。"""
    info = dsl.query_dsl("port = 443 and status_code >= 200")
    assert info["params"] == [443, 200]
    assert all(isinstance(value, int) for value in info["params"])
    bigger = dsl.query_dsl("content_length > 1000")
    assert "content_length > %s" in bigger["sql"]
    assert bigger["params"] == [1000]
    with pytest.raises(dsl.DslError) as exc:
        dsl.query_dsl("port = abc")
    assert exc.value.code == "value_type"


def test_task_id_and_company_id_special_columns():
    """task_id 走 task_ids 的 JSON 成员判定，company_id 走整数列。"""
    task = dsl.query_dsl("task_id = 7")
    assert task["sql"] == "JSON_CONTAINS(task_ids, %s)"
    assert task["params"] == ["7"]

    company = dsl.query_dsl("company_id = 42")
    assert company["sql"] == "company_id = %s"
    assert company["params"] == [42]


def test_bare_text_searches_all_text_columns():
    """裸文本对每个全文列 + technologies 生成 LIKE，值只有一份模式串。"""
    info = dsl.query_dsl("nginx")
    assert info["fields"] == []
    assert len(info["params"]) == len(dsl.FULLTEXT_COLUMNS) + 1
    assert set(info["params"]) == {"%nginx%"}
    assert "LOWER(CAST(technologies AS CHAR)) LIKE %s" in info["sql"]
    assert dsl.count_dsl("nginx and port = 80")["bare"] == 1


def test_quoted_value_keeps_spaces():
    """带引号的值原样进参数，空格不被 token 切碎（裸文本会展开成全文检索）。"""
    bare = dsl.query_dsl('"admin panel"')["params"]
    assert set(bare) == {"%admin panel%"}
    assert len(bare) == len(dsl.FULLTEXT_COLUMNS) + 1
    assert dsl.query_dsl('page_title = "a b c"')["params"] == ["a b c"]


# =====================================================================
# 6. 参数化：值不进 SQL
# =====================================================================
@pytest.mark.parametrize("text, marker", [
    ("page_title ~ Zq7Admin", "Zq7Admin"),
    ('url = "http://h/Zq7Path?x=1"', "Zq7Path"),
    ("ip = 10.9.9.9", "10.9.9.9"),
    ("port = 8383", "8383"),
    ("tech contains Zq7Tech", "Zq7Tech"),
    ("domain ~ a and ip ~ b or url ~ c", "%a%"),
])
def test_user_values_never_reach_sql_text(text, marker):
    """SQL 里不能出现用户值；占位符个数必须等于参数个数。"""
    info = dsl.query_dsl(text)
    assert marker not in info["sql"], info["sql"]
    assert info["sql"].count("%s") == len(info["params"])
    rendered = [str(value) for value in info["params"]]
    assert any(marker.lower() in value.lower() for value in rendered), rendered


def test_sql_only_contains_allowlisted_columns():
    """拼进 SQL 的标识符只能是白名单列名（外加表名与函数名）。"""
    info = dsl.query_dsl("title ~ a and port > 1 or tech contains b")
    allowed = set(dsl.STRING_FIELDS.values()) | set(dsl.NUMERIC_FIELDS)
    allowed |= set(dsl.ARRAY_FIELDS) | {"task_ids"}
    tokens = info["sql"].replace("(", " ").replace(")", " ")
    for word in (token.strip(",") for token in tokens.split()):
        if word == "%s":
            continue
        if word in ("AND", "OR", "LIKE", "IS", "NULL", "NOT", "<>", "=", ">",
                    ">=", "<", "<="):
            continue
        if word in ("LOWER", "CAST", "JSON_CONTAINS", "AS", "CHAR"):
            continue
        assert word in allowed, word


def test_to_where_accepts_node_or_text():
    """to_where 既吃 Node 也吃 DSL 文本，结果一致。"""
    node = dsl.parse("domain ~ x and port = 80")
    from_node = dsl.to_where(node)
    from_text = dsl.to_where("domain ~ x and port = 80")
    assert from_node == from_text
    with pytest.raises(dsl.DslError) as exc:
        dsl.to_where(123)
    assert exc.value.code == "bad_node"


# =====================================================================
# 7. 危险输入必须抛错（不许静默清洗）
# =====================================================================
@pytest.mark.parametrize("text, code", [
    ("domain = a; DROP TABLE assets", "unsafe_input"),
    ("domain = a -- comment", "unsafe_input"),
    ("domain = a /* block */ and ip = b", "unsafe_input"),
    ("domain = a # mysql comment", "unsafe_input"),
    ("domain = `a`", "unsafe_input"),
    ("domain = a'", "unsafe_input"),
    ("domain = a\\", "unsafe_input"),
    ('domain = "unclosed', "unterminated_string"),
    ("domain = 'unclosed", "unterminated_string"),
])
def test_dangerous_input_raises(text, code):
    """分号、注释符、裸引号、裸反斜杠、未闭合引号 —— 全部 DslError，绝不静默清洗。"""
    with pytest.raises(dsl.DslError) as exc:
        dsl.query_dsl(text)
    assert isinstance(exc.value, dsl.DslError)
    assert exc.value.code == code, text
    assert ";" not in dsl.query_dsl("domain = a")["sql"]


def test_unknown_field_is_rejected():
    """未知字段报 unknown_field，而不是当裸文本放过去。"""
    for text in ("secret_field = 1", "nope contains x", "task_ids = [1]"):
        with pytest.raises(dsl.DslError) as exc:
            dsl.parse(text)
        assert exc.value.code in ("unknown_field", "unsafe_input"), text


def test_structural_errors_raise_syntax_error():
    """空表达式、缺值、缺右括号、缺 and/or 都是 syntax_error。"""
    for text in ("", "   ", "(", "domain =", "domain = a ip = b", "and domain = a"):
        with pytest.raises(dsl.DslError) as exc:
            dsl.parse(text)
        assert isinstance(exc.value, dsl.DslSyntaxError), text


def test_nesting_depth_is_bounded():
    """超深括号抛 too_deep，避免递归炸弹。"""
    text = "(" * 40 + "domain = a" + ")" * 40
    with pytest.raises(dsl.DslError) as exc:
        dsl.parse(text)
    assert exc.value.code == "too_deep"


# =====================================================================
# 8. validate_dsl / count_dsl / query_dsl
# =====================================================================
def test_validate_dsl_reports_fields_aliases_and_errors():
    """validate 把错误变成数据：好输入 ok=True，坏输入 ok=False 且带 code。"""
    good = dsl.validate_dsl("title ~ admin and port = 443")
    assert good["ok"] is True and good["errors"] == []
    assert good["fields_used"] == ["page_title", "port"]
    assert good["aliases_used"] == ["title"]
    assert good["params"] == ["%admin%", 443]

    bad = dsl.validate_dsl("nope = 1")
    assert bad["ok"] is False
    assert bad["errors"][0]["code"] == "unknown_field"
    assert bad["sql"] == "" and bad["params"] == []

    unsafe = dsl.validate_dsl("domain = a; drop")
    assert unsafe["ok"] is False and unsafe["errors"][0]["code"] == "unsafe_input"

    # validate_dsl 是唯一不抛错的入口
    for text in ("", "(", "port ~ 80", "domain = a -- x"):
        assert dsl.validate_dsl(text)["ok"] is False


def test_count_dsl_counts_clauses_operators_and_fields():
    """子句 / and / or / 分组 / 深度 / 算子 / 字段计数都要对得上。"""
    text = "domain = a and (ip = 1.1.1.1 or (port >= 8000 and status = 200))"
    info = dsl.count_dsl(text)
    assert info["clauses"] == 4
    assert info["leaves"] == 4
    assert info["and_nodes"] == 2
    assert info["or_nodes"] == 1
    assert info["groups"] == 3
    assert info["max_depth"] == 3
    assert info["operators"] == {"=": 3, ">=": 1}
    assert info["fields"] == {"domain": 1, "ip": 1, "port": 1, "status_code": 1}
    assert info["aliases_used"] == ["status"]
    assert info["param_count"] == 4
    assert info["bare"] == 0


def test_query_dsl_shape_and_statements():
    """query_dsl 至少给 sql/params/fields，并附可直接执行的完整语句。"""
    info = dsl.query_dsl("page_title ~ a")
    assert {"sql", "params", "fields"} <= set(info)
    assert info["statement"] == f"SELECT * FROM {dsl.ASSET_TABLE} WHERE {info['sql']}"
    assert info["count_statement"].startswith("SELECT COUNT(*) FROM assets WHERE ")
    assert info["table"] == "assets"
    assert info["where"] == info["sql"]


# =====================================================================
# 9. 任务隔离
# =====================================================================
def test_scope_clause_is_injected_as_parameters():
    """scope 的条件全部参数化注入，参数顺序 = 占位符顺序。"""
    info = dsl.query_dsl_in_scope(
        "domain ~ x",
        {"asset_ids": [101, 102], "task_ids": [7], "root_domains": ["Example.COM"]},
    )
    assert info["sql"].startswith("(LOWER(domain) LIKE %s) AND (")
    assert "id IN (%s, %s)" in info["scope_sql"]
    assert "JSON_CONTAINS(task_ids, %s)" in info["scope_sql"]
    assert "root_domain = %s OR domain = %s OR domain LIKE %s" in info["scope_sql"]
    assert info["scope_params"] == [
        101, 102, "7", "example.com", "example.com", "%.example.com",
    ]
    assert info["params"] == ["%x%"] + info["scope_params"]
    assert info["sql"].count("%s") == len(info["params"])
    assert info["scope"]["root_domains"] == ["example.com"]


def test_scope_required_when_empty():
    """scope 缺失 / 空 / 只有空列表 → ScopeRequiredError，绝不退化成全库查询。"""
    for scope in (None, {}, {"task_ids": []}, {"task_ids": [None, ""]},
                  {"asset_ids": [], "root_domains": []}):
        with pytest.raises(dsl.ScopeRequiredError) as exc:
            dsl.query_dsl_in_scope("domain ~ x", scope)
        assert exc.value.code == "scope_required"


def test_scope_aliases_normalise_and_unknown_keys_reject():
    """scope 支持同义键；未知键必须报错，否则写错键名就等于隔离静默失效。"""
    info = dsl.query_dsl_in_scope(
        "port = 80", {"ids": [5], "domains": ["a.com"], "allowed_task_ids": [3]})
    assert info["scope"]["asset_ids"] == [5]
    assert info["scope"]["task_ids"] == [3]
    assert info["scope"]["root_domains"] == ["a.com"]

    with pytest.raises(dsl.DslError) as exc:
        dsl.query_dsl_in_scope("port = 80", {"weird_key": [1]})
    assert exc.value.code == "scope_key_unknown"

    with pytest.raises(dsl.DslError) as exc:
        dsl.query_dsl_in_scope("port = 80", {"root_domains": ["bad domain"]})
    assert exc.value.code == "scope_value"


def test_scope_cannot_be_escaped_by_or_precedence():
    """用户写 ``a or b`` 时整体被括号包住，or 无法把 scope 条件短路掉。"""
    info = dsl.query_dsl_in_scope(
        "domain ~ a or url ~ b", {"task_ids": [5]})
    assert info["sql"].startswith("((")
    assert info["sql"].count(") AND (") == 1
    assert info["sql"].endswith("))")
    assert info["scope_sql"] in info["sql"]
    assert info["params"][-1] == "5"
    # 用户表达式先出现，scope 条件后出现 —— AND 关系不可被 or 提前短路
    assert info["sql"].index("LOWER(domain)") < info["sql"].index("JSON_CONTAINS")


def test_scope_still_parameterises_task_ids():
    """scope 的 task_ids 也是参数，不拼进 SQL（防止 scope 自身被注入）。"""
    info = dsl.query_dsl_in_scope("domain ~ x", {"task_ids": [1, 2, 3]})
    assert "JSON_CONTAINS(task_ids, %s) OR JSON_CONTAINS(task_ids, %s)" in info["sql"]
    assert info["params"] == ["%x%", "1", "2", "3"]
    assert "task_ids, 1" not in info["sql"]
