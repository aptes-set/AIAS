"""S3-01 单测：冷节点压缩的纯算法（``app.runtime.coldgraph``）。

断言的是语义，不是实现细节：

1. **冷/热边界**：时间阈值两侧（``>=`` 算冷）、命中次数两侧、活意图永不冷；
2. **结构保守**：活假设的祖先与直系子节点留热，已结算且静默的支线才可折；
3. **分组不串味**：同族归一组，不同族/不同阶段/不同父假设不混；
4. **压缩是真的变小**：热节点原样全在，冷节点进块，``ratio`` 与 ``dropped`` 与字符账对得上；
5. **极值不炸**：空图、单节点、全冷、全热都返回诚实结果（而不是抛异常或假装压缩）；
6. **确定性**：同输入两次调用逐字段相等；不读墙钟、不改输入；
7. **非法入参**：负预算 / 非数值 ``now_ts`` / 负阈值 → ``pytest.raises``。
"""
from __future__ import annotations

import copy
import json

import pytest

from app.runtime import coldgraph as cg

NOW = 1_000_000.0
COLD_AFTER = cg.DEFAULT_COLD_AFTER_S      # 900s
MIN_HITS = cg.DEFAULT_MIN_HITS             # 2


# --------------------------------------------------------------------------- #
# 夹具
# --------------------------------------------------------------------------- #
def _node(**overrides) -> dict:
    """一个默认"已结算 + 静默 5000s + 命中 3 次"的可折叠节点。"""
    base = {
        "id": "N1",
        "kind": "fact",
        "state": "verified",
        "tool": "",
        "hits": 3,
        "last_active_ts": NOW - 5000,
        "text": "观察",
    }
    base.update(overrides)
    return base


def _tree() -> dict:
    """热主干（H1 还活着 + 它的直系子节点 A1）+ 两条已结算支线。

    · H2 已排除，2 次尝试 → 冷；A2/A3 是它的两个已死事实 → 冷（同族 input）；
    · H3 已排除但只碰过 1 次 → 命中不足，留在热区；
    · A4 是 H3 的唯一子节点（authz 族），冷且单独成组（K=2 挡掉单点）。
    """
    long_text = "id 参数加单引号返回 500，堆栈指向 mysql 驱动；疑似注入点但被 WAF 拦了。" * 5
    return {
        "hypotheses": [
            {"id": "H1", "parent_id": "", "claim": "先建业务模型，再打最可能的逻辑假设",
             "dimension": "business", "status": "open", "attempts": ["A1"],
             "created_at": NOW - 60},
            {"id": "H2", "parent_id": "H1", "claim": "订单接口的 id 参数可注入",
             "dimension": "injection", "status": "exhausted", "attempts": ["A2", "A3"],
             "created_at": NOW - 5000, "updated_at": NOW - 5000},
            {"id": "H3", "parent_id": "H1", "claim": "报告接口可能缺失越权校验",
             "dimension": "authz", "status": "exhausted", "attempts": ["A4"],
             "created_at": NOW - 5000, "updated_at": NOW - 5000},
        ],
        "attempts": [
            {"id": "A1", "tool": "recon_fingerprint", "hypothesis_id": "H1",
             "status": "success", "failure_count": 2, "created_at": NOW - 5000,
             "text": "nginx/1.24 + php/8.1"},
            {"id": "A2", "tool": "sqlmap_scan", "hypothesis_id": "H2",
             "status": "failed", "failure_count": 1, "created_at": NOW - 5000,
             "text": long_text},
            {"id": "A3", "tool": "sql_probe", "hypothesis_id": "H2",
             "status": "failed", "failure_count": 2, "created_at": NOW - 5000,
             "text": long_text},
            {"id": "A4", "tool": "authz_compare", "hypothesis_id": "H3",
             "status": "failed", "failure_count": 1, "created_at": NOW - 5000,
             "text": "两次请求都是 403，说明这条越权路径不存在"},
        ],
        "stats": {"total": 3, "open": 1, "verifying": 0, "verified": 0, "exhausted": 2},
        "digest": {"frontier": 1, "open": 1, "verifying": 0, "exhausted": 2},
    }


# --------------------------------------------------------------------------- #
# 1. 冷/热判定边界
# --------------------------------------------------------------------------- #
def test_is_cold_time_boundary_both_sides():
    """恰好静默 cold_after_s 算冷；少 1 秒不算（阈值是闭区间，与 Go 侧一致）。"""
    assert cg.is_cold(_node(last_active_ts=NOW - COLD_AFTER), NOW) is True
    assert cg.is_cold(_node(last_active_ts=NOW - COLD_AFTER + 1), NOW) is False
    assert cg.is_cold(_node(last_active_ts=NOW - 60), NOW, cold_after_s=60) is True
    assert cg.is_cold(_node(last_active_ts=NOW - 59), NOW, cold_after_s=60) is False


def test_is_cold_hits_boundary():
    """命中次数恰好等于 min_hits 算够；少 1 次就留在热区；阈值 0 时不看命中。"""
    assert cg.is_cold(_node(hits=MIN_HITS), NOW) is True
    assert cg.is_cold(_node(hits=MIN_HITS - 1), NOW) is False
    assert cg.is_cold(_node(hits=0), NOW, min_hits=0) is True
    assert cg.is_cold(_node(hits=0), NOW) is False


@pytest.mark.parametrize("state", cg.LIVE_STATES)
def test_is_cold_live_states_never_cold(state):
    """open/verifying/running/paused 都算"还可能继续"，永远不折。"""
    assert cg.is_cold(_node(state=state), NOW) is False


def test_is_cold_honest_about_unknowns():
    """判不了就当热的：没有 state、没有活跃时间戳、类型不可折，一律不算冷。"""
    assert cg.is_cold(_node(state=""), NOW) is False
    assert cg.is_cold(_node(last_active_ts=None), NOW) is False
    assert cg.is_cold(_node(kind="finding"), NOW) is False
    # 时间戳在未来（时钟回拨）也不该被判冷
    assert cg.is_cold(_node(last_active_ts=NOW + 5000), NOW) is False


# --------------------------------------------------------------------------- #
# 2. 结构保守 + 冷节点挑选
# --------------------------------------------------------------------------- #
def test_cold_nodes_keeps_live_chain_hot_and_picks_settled_branches():
    """活假设 H1 与它的直系子节点 A1 留热；H2/A2/A3/A4 冷；H3 命中不足留热。"""
    cold = cg.cold_nodes(_tree(), now_ts=NOW)
    assert [node["id"] for node in cold] == ["A2", "A3", "A4", "H2"]
    for node in cold:
        assert node["reason"] == "idle+hits"
        assert node["idle_s"] >= COLD_AFTER
        assert node["hits"] >= MIN_HITS


def test_cold_scan_reports_why_a_node_is_held():
    """held 里逐条给原因：活假设=live，活假设的直系子节点=hot，碰得太少=few_hits。"""
    scan = cg.cold_scan(_tree(), now_ts=NOW)
    reasons = {node["id"]: node["reason"] for node in scan["held"]}
    assert reasons["H1"] == "live"
    assert reasons["A1"] == "hot"
    assert reasons["H3"] == "few_hits"
    assert scan["hot"] == ["A1", "H1"]
    assert set(scan["structure"]) == {"A2", "A3", "A4", "H2", "H3"}


def test_digest_and_stats_hints_never_change_the_verdict():
    """digest/stats 只是提示：删掉它们、或给一份陈旧的"0 前沿"，结论都不变。"""
    base = [node["id"] for node in cg.cold_nodes(_tree(), now_ts=NOW)]
    assert base == ["A2", "A3", "A4", "H2"]

    stripped = copy.deepcopy(_tree())
    stripped.pop("digest")
    stripped.pop("stats")
    assert [node["id"] for node in cg.cold_nodes(stripped, now_ts=NOW)] == base

    stale = copy.deepcopy(_tree())
    stale["digest"] = {"frontier": 0}
    stale["stats"] = {"total": 3, "open": 0, "verifying": 0, "exhausted": 3}
    assert [node["id"] for node in cg.cold_nodes(stale, now_ts=NOW)] == base
    # 真实状态优先：陈旧计数说"没有前沿"，open 的 H1 依然不折
    assert "H1" not in base


def test_connected_components_follows_edges_and_rescues_siblings():
    """§3① 真实边连通；§3② 同一父下的兄弟单点被救援成同一分量。"""
    linked = {
        "nodes": [_node(id="P1", kind="hypothesis", state="open", parent=""),
                  _node(id="N1", parent="P1"), _node(id="N2", parent="P1"),
                  _node(id="P2", kind="hypothesis", state="exhausted", parent=""),
                  _node(id="N3", parent="P2"), _node(id="N4", parent="P2")],
        "edges": [["N1", "spawns", "N3"]],
    }
    comps = cg.connected_components(linked, ["N1", "N2", "N3", "N4"])
    assert sorted(comps.values()) == [["N1", "N3"], ["N2"], ["N4"]]

    siblings = {"nodes": [_node(id="P1", kind="hypothesis", state="exhausted", parent=""),
                          _node(id="N1", parent="P1"), _node(id="N2", parent="P1")]}
    assert list(cg.connected_components(siblings, ["N1", "N2"]).values()) == [["N1", "N2"]]


def test_stamp_ops_stamps_once_and_clears_revived_nodes():
    """§2.3 记账：首次变冷打卡，已打过的戳不重打，复活（不再冷）就清卡。"""
    ops = cg.stamp_ops({"H2": {}, "A2": {}}, {"H2": 10.0, "A9": 5.0}, NOW)
    assert ops == [{"id": "A2", "set": True, "since": NOW},
                   {"id": "A9", "set": False, "since": None}]


# --------------------------------------------------------------------------- #
# 3. 分组
# --------------------------------------------------------------------------- #
def test_group_by_family_keeps_families_apart():
    """同族归一组，不同族不混；桶与桶内成员都是确定序。"""
    nodes = [
        {"id": "A1", "tool": "sqlmap_scan", "text": "注入"},
        {"id": "A2", "tool": "sql_probe", "text": "注入"},
        {"id": "A3", "tool": "authz_compare", "text": "越权"},
        {"id": "A4", "tool": "recon_fingerprint", "text": "指纹"},
    ]
    groups = cg.group(nodes, key="family")
    assert list(groups) == ["authz", "input", "recon"]
    assert [node["id"] for node in groups["input"]] == ["A1", "A2"]
    assert [node["id"] for node in groups["authz"]] == ["A3"]
    assert [node["id"] for node in groups["recon"]] == ["A4"]


def test_group_by_stage_and_parent_partitions_differently():
    """同一批节点按"攻击面阶段"和按"父假设"分，得到不同划分且都不串桶。"""
    nodes = [
        {"id": "H1", "kind": "hypothesis", "state": "exhausted"},
        {"id": "H2", "kind": "hypothesis", "state": "exhausted", "parent_id": "H1"},
        {"id": "A1", "kind": "attempt", "state": "failed", "parent_id": "H2",
         "tool": "sqlmap_scan"},
    ]
    by_stage = cg.group(nodes, key="stage")
    assert list(by_stage) == ["exploit", "plan"]
    assert [node["id"] for node in by_stage["plan"]] == ["H1", "H2"]
    assert [node["id"] for node in by_stage["exploit"]] == ["A1"]

    by_parent = cg.group(nodes, key="parent")
    assert sorted(by_parent) == ["H1", "H2", "root"]
    assert [node["id"] for node in by_parent["root"]] == ["H1"]
    assert [node["id"] for node in by_parent["H2"]] == ["A1"]


def test_group_accepts_callable_and_plain_field_names():
    """语义键可以是 callable（如按连通分量），也可以直接给字段名。"""
    cold = cg.cold_nodes(_tree(), now_ts=NOW)
    by_component = cg.group(cold, key=lambda node: node["component"])
    assert sorted(by_component) == ["A2", "A4"]
    assert [node["id"] for node in by_component["A2"]] == ["A2", "A3", "H2"]  # 死枝是一整块
    assert list(cg.group(cold, key="dimension")) == ["injection", "other"]
    assert list(cg.group(cold, key="kind")) == ["attempt", "hypothesis"]
    assert cg.group([], key="family") == {}


# --------------------------------------------------------------------------- #
# 4. 成块与压缩
# --------------------------------------------------------------------------- #
def test_build_blocks_has_id_members_summary_and_token_estimate():
    """每块必须有 id / members / 摘要文本 / token 估算，并且真的比成员原样更短。"""
    members = [_node(id="A1", text="注入点被 WAF 拦：单引号返回 500，" * 8),
               _node(id="A2", text="换编码后仍是 500，响应头没有报错，" * 8)]
    block = cg.build_blocks({"input": members})[0]
    assert block["id"] == "B1"
    assert block["key"] == "input"
    assert block["members"] == ["A1", "A2"]
    assert block["member_count"] == 2
    assert block["summary"].startswith("[B1] input 组：2 个冷节点")
    assert "A1" in block["summary"] and "A2" in block["summary"]
    assert block["est_tokens"] == cg.estimate_tokens(block["summary"])
    assert block["est_tokens"] > 0
    assert block["member_chars"] > block["chars"]
    assert block["saved_chars"] == block["member_chars"] - block["chars"]
    assert block["blockable"] is True
    assert block["truncated"] is False
    assert len(block["signature"]) == 64
    assert cg.build_blocks({}) == []


def test_build_blocks_respects_char_limit_and_marks_truncation():
    """超长组按字符预算截断，并明确标出还有多少成员被折叠进去。"""
    members = [_node(id=f"A{i}", text="很长的观察文本，重复很多遍" * 30) for i in range(1, 9)]
    block = cg.build_blocks({"input": members}, max_block_chars=200)[0]
    assert block["truncated"] is True
    assert block["chars"] <= 200 + 40          # 尾部省略提示允许小幅超出
    assert "已折叠进本块" in block["summary"]
    assert block["members"] == [f"A{i}" for i in range(1, 9)]   # 成员名单完整，没丢节点


def test_block_signature_is_order_insensitive_and_version_sensitive():
    """§5.3 变更检测键：成员顺序不影响，成员/锚点版本一变就换签名。"""
    base = cg.block_signature(["A1", "A2"], ["H2"], {"A1": 1, "A2": 2, "H2": 3})
    assert base == cg.block_signature(["A2", "A1"], ["H2"], {"A1": 1, "A2": 2, "H2": 3})
    assert base != cg.block_signature(["A1", "A2"], ["H2"], {"A1": 9, "A2": 2, "H2": 3})
    assert base != cg.block_signature(["A1", "A2"], ["H3"], {"A1": 1, "A2": 2, "H2": 3})
    # 没给的版本按 0 记账（与 Go 侧 %d 的零值一致），且与"版本真的变了"区分开
    zero = cg.block_signature(["A1", "A2"], ["H2"])
    assert zero == cg.block_signature(["A1", "A2"], ["H2"], {"A1": 0, "A2": 0, "H2": 0})
    assert zero != base


def test_compress_keeps_every_hot_node_and_folds_cold_ones():
    """压缩后热节点一个不少（原样），冷节点离开热区并进块。"""
    result = cg.compress(_tree(), now_ts=NOW)
    hot_ids = [node["id"] for node in result["view"]["hot"]]
    assert hot_ids == ["A1", "H1", "H3"]            # H3 命中不足 → 也在热区
    assert [node["id"] for node in result["view"]["kept"]] == ["A4", "H2"]
    assert result["dropped"] == 2
    assert [block["key"] for block in result["blocks"]] == ["input"]
    block = result["blocks"][0]
    assert block["members"] == ["A2", "A3"]
    assert "A2" in block["summary"] and "A3" in block["summary"]
    # 热节点的完整内容确实还在（不是只剩 id）
    assert "nginx/1.24" in result["view"]["hot"][0]["text"]


def test_compress_ratio_and_dropped_match_the_char_ledger():
    """ratio / dropped 与字符账自洽，并且压缩是真的变小（B-8：不许空壳）。"""
    result = cg.compress(_tree(), now_ts=NOW)
    assert result["dropped"] == sum(block["member_count"] for block in result["blocks"])
    assert result["ratio"] == round(result["chars_after"] / result["chars_before"], 4)
    assert result["chars_after"] < result["chars_before"]
    assert result["est_tokens_after"] < result["est_tokens_before"]
    assert result["budget"]["chars_after"] == result["chars_after"]
    assert result["budget"]["fit"] is True
    ledger = (result["budget"]["hot_chars"] + result["budget"]["kept_chars"]
              + result["budget"]["block_chars"])
    assert ledger == result["chars_after"]


def test_compress_budget_shrinks_blocks_but_never_hot_nodes():
    """预算不够时只压块摘要，热节点与已保留的冷单点不动。"""
    full = cg.compress(_tree(), now_ts=NOW)
    hot_ids = {node["id"] for node in full["view"]["hot"]}
    kept_ids = {node["id"] for node in full["view"]["kept"]}
    budget = int(full["budget"]["hot_chars"] + full["budget"]["kept_chars"] + 120)
    tight = cg.compress(_tree(), now_ts=NOW, budget_chars=budget)
    assert {node["id"] for node in tight["view"]["hot"]} == hot_ids
    assert {node["id"] for node in tight["view"]["kept"]} == kept_ids
    assert tight["budget"]["fit"] is True
    assert tight["chars_after"] <= full["chars_after"]
    assert tight["blocks"][0]["chars"] <= 140


# --------------------------------------------------------------------------- #
# 5. 极值
# --------------------------------------------------------------------------- #
def test_compress_empty_graph_is_neutral():
    """空图不炸、不假装压缩：0 冷 0 块，ratio 恰好 1.0。"""
    for empty in ({}, None, {"nodes": [], "edges": []}, {"hypotheses": []}):
        result = cg.compress(empty, now_ts=NOW)
        assert result["view"]["hot"] == []
        assert result["blocks"] == []
        assert result["dropped"] == 0
        assert result["ratio"] == 1.0
    assert cg.cold_nodes({}, now_ts=NOW) == []


def test_compress_single_node_is_kept_verbatim():
    """单节点：不够成块（K=2），原样留在 kept，不做任何假压缩。"""
    result = cg.compress({"nodes": [_node(id="N1")]}, now_ts=NOW)
    assert result["view"]["hot"] == []
    assert [node["id"] for node in result["view"]["kept"]] == ["N1"]
    assert result["dropped"] == 0
    assert result["ratio"] == 1.0


def test_compress_all_hot_is_identity():
    """全热：没有任何东西可折，ratio=1.0，热节点全在。"""
    nodes = [_node(id=f"H{i}", kind="hypothesis", state="open") for i in range(1, 4)]
    result = cg.compress({"nodes": nodes}, now_ts=NOW)
    assert result["dropped"] == 0
    assert result["ratio"] == 1.0
    assert [node["id"] for node in result["view"]["hot"]] == ["H1", "H2", "H3"]


def test_compress_all_cold_folds_everything_into_one_block():
    """全冷：同一个族、都够久够命中 → 折进一块，热区为空，ratio < 1。"""
    nodes = [_node(id=f"A{i}", text="同一条死路重复观察，结论一致，没有新证据" * 8)
             for i in range(1, 5)]
    result = cg.compress({"nodes": nodes}, now_ts=NOW)
    assert result["dropped"] == 4
    assert result["view"]["hot"] == []
    assert len(result["blocks"]) == 1
    assert result["blocks"][0]["members"] == ["A1", "A2", "A3", "A4"]
    assert result["ratio"] < 1.0


def test_compress_refuses_to_fold_when_the_block_would_be_bigger():
    """明确反例（B-8 反面）：成员文本比块摘要还短时，折叠只会越折越大 —— 不折。

    两个只有几个字的冷节点压成块反而更长，所以它们原样留在 kept，``dropped=0``、
    ``ratio=1.0``：压缩宁可不生效，也不许假装生效。
    """
    nodes = [_node(id="A1", text="无响应"), _node(id="A2", text="无响应")]
    result = cg.compress({"nodes": nodes}, now_ts=NOW)
    assert result["dropped"] == 0
    assert result["blocks"] == []
    assert [node["id"] for node in result["view"]["kept"]] == ["A1", "A2"]
    assert result["chars_after"] == result["chars_before"]
    assert result["ratio"] == 1.0


# --------------------------------------------------------------------------- #
# 6. 确定性与无副作用
# --------------------------------------------------------------------------- #
def test_two_runs_are_field_by_field_equal():
    """没有随机、没有时钟：同输入两次输出逐字段相等（含块签名与 ratio）。"""
    first = cg.compress(_tree(), now_ts=NOW)
    second = cg.compress(_tree(), now_ts=NOW)
    assert json.dumps(first, ensure_ascii=False, sort_keys=True) == \
        json.dumps(second, ensure_ascii=False, sort_keys=True)
    assert first["blocks"] == second["blocks"]
    assert first["ratio"] == second["ratio"]
    assert cg.cold_nodes(_tree(), now_ts=NOW) == cg.cold_nodes(_tree(), now_ts=NOW)


def test_compress_does_not_mutate_its_input():
    """压缩只读输入：调用前后任务树逐字段相等。"""
    tree = _tree()
    snapshot = copy.deepcopy(tree)
    cg.compress(tree, now_ts=NOW)
    cg.cold_nodes(tree, now_ts=NOW)
    assert tree == snapshot


def test_tool_family_uses_longest_prefix_and_tokens_are_stable():
    """工具族按最长前缀归类（authz 不会被 auth 吃掉），token 估算确定且有界。"""
    assert cg.tool_family("sqlmap_scan") == "input"
    assert cg.tool_family("authz_compare") == "authz"
    assert cg.tool_family("recon_fingerprint") == "recon"
    assert cg.tool_family("") == "tool"
    assert cg.estimate_tokens("") == 0
    assert cg.estimate_tokens("abcd") == 1
    assert cg.estimate_tokens("冷节点") == 3
    assert cg.estimate_tokens("冷节点abcdef") == 5


# --------------------------------------------------------------------------- #
# 7. 非法入参与明确反例
# --------------------------------------------------------------------------- #
def test_illegal_arguments_raise():
    """负预算 / 零预算 / 非数值 now_ts / NaN / 负阈值都当场报错，不静默兜底。"""
    with pytest.raises(ValueError):
        cg.compress(_tree(), now_ts=NOW, budget_chars=-1)
    with pytest.raises(ValueError):
        cg.compress(_tree(), now_ts=NOW, budget_chars=0)
    with pytest.raises(TypeError):
        cg.is_cold(_node(), "now")
    with pytest.raises(ValueError):
        cg.is_cold(_node(), float("nan"))
    with pytest.raises(ValueError):
        cg.cold_nodes(_tree(), now_ts=NOW, min_hits=-2)
    with pytest.raises(ValueError):
        cg.ColdParams(cold_after_s=-1.0)
    with pytest.raises(ValueError):
        cg.build_blocks({"input": [_node()]}, max_block_chars=0)


def test_counterexample_live_child_is_never_folded_however_old():
    """明确反例：一个已结算、静默很久、命中很多的节点，只要它还是活假设的直系
    子节点，就**不能**折——否则下一步推进要用的事实在块里，模型只能重跑一遍。"""
    fresh_fact = _node(id="A9", kind="attempt", state="success", hits=9,
                       last_active_ts=NOW - 99999, parent="H1")
    tree = {
        "hypotheses": [{"id": "H1", "status": "open", "attempts": ["A9"],
                        "claim": "还在推进", "created_at": NOW - 10}],
        "attempts": [{"id": "A9", "tool": "sql_probe", "hypothesis_id": "H1",
                      "status": "success", "failure_count": 8,
                      "created_at": NOW - 99999, "text": "关键事实"}],
        "stats": {"open": 1},
    }
    assert [node["id"] for node in cg.cold_nodes(tree, now_ts=NOW)] == []
    result = cg.compress(tree, now_ts=NOW)
    assert result["dropped"] == 0
    assert result["ratio"] == 1.0
    assert {node["id"] for node in result["view"]["hot"]} == {"A9", "H1"}
    assert fresh_fact["hits"] == 9
