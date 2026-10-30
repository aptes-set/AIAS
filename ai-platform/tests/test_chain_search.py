"""链搜索测试（P3）：三条预定义链 + grounding + 失败可解释。

三条基准链（规格书 §14 P3 验收）：
1. 文件读 → 配置 → 凭据 → 后台
2. 上传 → 写文件 → 反序列化 → 命令执行
3. SSRF → 元数据 → 云凭据
"""
from __future__ import annotations

from app.planner import Fact, default_graph, ground_observations, plan_next
from app.planner.grounding import facts_from_dicts


# ---------------------------------------------------------------- 图

def test_graph_applicable_requires_all_preconditions():
    g = default_graph()
    facts = [Fact.of("can_control_input", where="u", kind="path_or_param")]
    applicable = {p.id for p in g.applicable(facts)}
    assert "http.read_file" in applicable
    assert "cmd.exec" not in applicable  # 缺少 kind=cmd


def test_graph_producers_is_reverse_lookup():
    g = default_graph()
    assert {p.id for p in g.producers("can_exec_cmd")} >= {"cmd.exec", "ssti.eval"}
    assert g.producers("no_such_predicate") == []


def test_graph_missing_explains_gap():
    g = default_graph()
    prim = next(p for p in g.primitives if p.id == "cmd.exec")
    missing = g.missing(prim, [])
    assert missing and missing[0]["predicate"] == "can_control_input"


# ---------------------------------------------------------------- 三条链

def test_chain_1_file_read_to_admin_session():
    """读配置 → 拿到 JWT 密钥 → 伪造会话拿后台。"""
    facts = [
        Fact.of("can_control_input", where="/download", kind="path_or_param"),
        Fact.of("can_read_file", path="/var/www/.env"),
        Fact.of("has_secret", kind="jwt_secret"),
    ]
    goal = {"predicate": "has_session", "args": {"role": "admin"}}
    result = plan_next(facts, goal)

    assert result.found is True
    assert [s.primitive for s in result.path] == ["auth.session_forge"]
    assert result.next_action()["primitive"] == "auth.session_forge"
    assert result.path[0].verification["signal"] == "session_diff"


def test_chain_2_upload_to_command_exec():
    """上传 → 写文件 → PHP 反序列化 → 命令执行。

    建模说明：``http.write_file`` 需要"可上传的目标目录" + "可控的写入路径"，
    所以事实里给了两个入口（file 与 path）。真实目标上这通常是同一个上传表单的
    两个字段（filename + 内容），属合理抽象。
    """
    facts = [
        Fact.of("can_control_input", where="/upload", kind="file"),
        Fact.of("can_control_input", where="/upload?name=", kind="path"),
        Fact.of("can_upload", dir="/uploads"),
        Fact.of("can_deserialize", ecosystem="php"),
    ]
    goal = {"predicate": "can_exec_cmd", "args": {"user": "*"}}
    result = plan_next(facts, goal)

    assert result.found is True
    path = [s.primitive for s in result.path]
    assert path[0] == "http.write_file"
    assert "deser.php" in path
    assert path[-1] in ("cmd.exec", "deser.php")


def test_chain_3_ssrf_to_cloud_credential():
    """SSRF → 元数据 → 云凭据。"""
    facts = [
        Fact.of("can_control_input", where="/fetch", kind="url"),
        Fact.of("can_ssrf", host_port="169.254.169.254"),
    ]
    goal = {"predicate": "has_credential", "args": {"principal": "*", "kind": "cloud"}}
    result = plan_next(facts, goal)

    assert result.found is True
    assert [s.primitive for s in result.path] == ["cloud.metadata"]
    assert result.path[0].risk == "critical"


# ---------------------------------------------------------------- 失败可解释

def test_no_path_returns_missing_preconditions():
    facts = [Fact.of("can_control_input", where="/x", kind="file")]
    goal = {"predicate": "can_exec_cmd", "args": {"user": "*"}}
    result = plan_next(facts, goal)

    assert result.found is False
    assert result.blocked
    # 必须明确说出"缺什么"，而不是只说失败
    assert any(b.get("missing") for b in result.blocked)


def test_goal_already_satisfied_returns_empty_path():
    facts = [Fact.of("can_read_file", path="/flag")]
    goal = {"predicate": "can_read_file", "args": {"path": "/flag"}}
    result = plan_next(facts, goal)
    assert result.found is True and result.path == []


def test_goal_argument_wildcard_matching():
    """目标带通配（*）时，任意具体路径都算满足。"""
    facts = [Fact.of("can_exec_cmd", user="www-data")]
    result = plan_next(facts, {"predicate": "can_exec_cmd", "args": {"user": "*"}})
    assert result.found is True


def test_depth_limit_is_respected():
    facts = [Fact.of("can_control_input", where="/x", kind="url")]
    goal = {"predicate": "has_credential", "args": {"principal": "*", "kind": "cloud"}}
    # 深度 1 时走不到（需要 ssrf.fetch → cloud.metadata）
    assert plan_next(facts, goal, max_depth=1).found is False


# ---------------------------------------------------------------- grounding

def test_grounding_passwd_read():
    obs = [{"url": "http://t/download", "status": 200,
            "body": "root:x:0:0:root:/root:/bin/bash\ndaemon:x:1:1:..."}]
    grounded = ground_observations(obs)
    assert any(g.fact.predicate == "can_read_file" for g in grounded)
    assert all(g.evidence for g in grounded)


def test_grounding_command_exec():
    obs = [{"url": "http://t/cmd", "status": 200,
            "body": "uid=33(www-data) gid=33(www-data) groups=33(www-data)"}]
    grounded = ground_observations(obs)
    cmd = [g for g in grounded if g.fact.predicate == "can_exec_cmd"]
    assert cmd and cmd[0].fact.arg("user") == "www-data"


def test_grounding_cloud_metadata():
    obs = [{"url": "http://t/ssrf?u=169.254.169.254", "status": 200,
            "body": '{"instance-id":"i-123","security-credentials":{"role":"x"}}'}]
    grounded = ground_observations(obs)
    assert any(g.fact.predicate == "can_cloud_metadata" for g in grounded)


def test_grounding_ignores_noise():
    obs = [{"url": "http://t/", "status": 200, "body": "<html>hello</html>"}]
    assert ground_observations(obs) == []


def test_facts_from_dicts_builds_facts():
    facts = facts_from_dicts([
        {"predicate": "can_read_file", "args": {"path": "/etc/passwd"}},
        {"predicate": "", "args": {}},
    ])
    assert len(facts) == 1
    assert facts[0].arg("path") == "/etc/passwd"
