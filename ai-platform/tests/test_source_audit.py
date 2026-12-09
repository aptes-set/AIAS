"""SRC 单测：源码审计引擎（规则命中 + 行号 + 误报控制）。

用 labs/source/ 下的真实 fixture 文件，不 mock：审计引擎的价值全在"行号准不准"。
"""
from __future__ import annotations

import json
import pathlib

import pytest

from app.services.source_audit import (
    Hit,
    audit_file,
    audit_project,
    audit_text,
    detect_language,
    load_expected,
    match_expected,
)

def _repo_root() -> pathlib.Path:
    """仓库根：优先找带 labs/ 的那一层（容器只挂 app/tests/data，看不到 labs）。"""
    for parent in pathlib.Path(__file__).resolve().parents:
        if (parent / "labs").is_dir():
            return parent
    return pathlib.Path(__file__).resolve().parents[2]


ROOT = _repo_root()
SOURCE = ROOT / "labs" / "source"


requires_labs = pytest.mark.skipif(
    not (SOURCE / "php" / "index.php").is_file(),
    reason="labs/source fixtures are not mounted here (host-only tree)",
)


def _hits(project: str) -> list[dict]:
    return audit_project(SOURCE / project)["hits"]


def _locations(hits: list[dict]) -> list[str]:
    return [f"{hit['file']}:{hit['line']}:{hit['type']}" for hit in hits]


# ---------------------------------------------------------------------------
# 命中率（3 个项目 4 类漏洞）
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("project", ["java", "php", "node", "negative"])
@requires_labs
def test_expected_json_is_fully_matched(project):
    root = SOURCE / project
    result = audit_project(root)
    expected = load_expected(root)["expected"]
    match = match_expected(result["hits"], expected)
    assert match["ok"], match["missing"]


@requires_labs
def test_java_sqli_and_deserialization():
    locations = _locations(_hits("java"))
    assert "src/main/java/com/example/demo/UserController.java:17:sql_injection" in locations
    assert "src/main/java/com/example/demo/UserController.java:18:sql_injection" in locations
    assert (
        "src/main/java/com/example/demo/SessionRestore.java:12:insecure_deserialization"
        in locations
    )
    assert (
        "src/main/java/com/example/demo/SessionRestore.java:13:insecure_deserialization"
        in locations
    )


@requires_labs
def test_php_lfi_and_cmdi():
    locations = _locations(_hits("php"))
    assert "index.php:9:file_inclusion" in locations
    assert "index.php:13:command_injection" in locations


@requires_labs
def test_node_prototype_pollution():
    locations = _locations(_hits("node"))
    assert "app.js:23:prototype_pollution" in locations


@requires_labs
def test_negative_sample_has_zero_false_positives():
    hits = _hits("negative")
    assert hits == [], _locations(hits)


@requires_labs
def test_severity_and_evidence_are_present():
    hits = _hits("java") + _hits("php") + _hits("node")
    assert hits
    for hit in hits:
        assert hit["severity"] in {"low", "medium", "high", "critical"}
        assert hit["evidence"]
        assert hit["rule"]
        assert hit["language"] in {"java", "php", "node"}


@requires_labs
def test_evidence_is_the_real_source_line():
    for hit in _hits("php"):
        path = SOURCE / "php" / hit["file"]
        lines = path.read_text("utf-8").splitlines()
        source_line = lines[hit["line"] - 1].strip()
        assert source_line.startswith(hit["evidence"].strip()[:20])


# ---------------------------------------------------------------------------
# 规则细节（合成片段，锁住防误报的边界）
# ---------------------------------------------------------------------------
def test_comments_are_stripped_before_matching():
    text = (
        "class A {\n"
        "  // String sql = \"SELECT * FROM users WHERE id = \" + id;\n"
        "  /* statement.executeQuery(sql); */\n"
        "}\n"
    )
    assert audit_text(text, "java", filename="A.java") == []


def test_quoted_url_is_not_treated_as_a_comment():
    text = (
        "<?php\n"
        "$u = $_GET['u'];\n"
        "shell_exec('curl http://example.com/?x=' . $u);\n"
    )
    hits = audit_text(text, "php", filename="x.php")
    assert [hit.line for hit in hits] == [3]


def test_parameterized_query_is_not_flagged():
    text = (
        "String sql = \"SELECT id FROM users WHERE name = ?\";\n"
        "PreparedStatement ps = connection.prepareStatement(sql);\n"
        "ps.setString(1, name);\n"
    )
    assert audit_text(text, "java", filename="Safe.java") == []


def test_sanitized_php_shell_arg_is_not_flagged():
    text = (
        "<?php\n"
        "$host = escapeshellarg($_GET['host']);\n"
        "shell_exec('ping -c 1 ' . $host);\n"
    )
    assert audit_text(text, "php", filename="safe.php") == []


def test_whitelist_subscript_breaks_the_taint_chain():
    text = (
        "<?php\n"
        "$map = ['a' => 'a.php'];\n"
        "$key = $_GET['p'];\n"
        "$template = $map[$key];\n"
        "include $template;\n"
    )
    assert audit_text(text, "php", filename="safe2.php") == []


def test_taint_propagates_through_a_plain_assignment():
    text = (
        "<?php\n"
        "$page = $_GET['page'];\n"
        "$copy = $page;\n"
        "include $copy . '.php';\n"
    )
    hits = audit_text(text, "php", filename="taint.php")
    assert [(hit.line, hit.type) for hit in hits] == [(4, "file_inclusion")]


def test_node_object_assign_without_user_input_is_not_flagged():
    text = "'use strict';\nconst merged = Object.assign({}, DEFAULTS, overrides);\n"
    assert audit_text(text, "node", filename="safe.js") == []


def test_node_merge_with_req_body_is_flagged():
    text = "function f(req){ const cfg = {}; merge(cfg, req.body); }\n"
    hits = audit_text(text, "node", filename="v.js")
    assert [(hit.line, hit.type) for hit in hits] == [(1, "prototype_pollution")]


@requires_labs
def test_language_detection_and_hit_shape():
    assert detect_language("A.java") == "java"
    assert detect_language("a.php") == "php"
    assert detect_language("a.ts") == "node"
    assert detect_language("a.txt") is None
    hits = audit_file(SOURCE / "php" / "index.php", root=SOURCE / "php")
    assert all(isinstance(hit, Hit) for hit in hits)
    assert hits[0].location().count(":") == 2
    assert json.loads(json.dumps(hits[0].as_dict()))["file"] == "index.php"
