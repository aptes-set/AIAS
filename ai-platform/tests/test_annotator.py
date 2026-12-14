"""P4-03 验收：precondition 五维标注器（推断 / 双标注者 / 一致率 / 覆盖率）。

断言的都是**真行为**，不是「名字出现过」：

* 五维取值域与 ``payload_dict.CONTEXT_KEYS`` 对齐、别名表逐项相同、三态词表与
  ``lab_verifier.LabState`` 逐值相同 —— 三张表任意一张漂了都要红；
* ``infer_precondition`` 对真实样本给出正确结论：编码/转义/注释/空白/大小写痕迹
  各归各位，文本无痕时只记 ``chunked`` 并标 ``untested``（不拿猜测冒充证据）；
* 两套标注者在**干净样本**上一致率高、在**歧义样本**上必然不一致 —— 证明它们真是
  两套算法，而不是同一个函数写了两遍；
* ``agreement`` 的 rate / kappa / 总一致率用 4 条小样本**手算**校验（po、pe、
  (po-pe)/(1-pe) 都写在测试里）；
* ``coverage`` 把 ``bypass_hint`` 当独立一维算，``waf="unknown"`` 算填了、
  ``bypass_hint=[]`` 不算；
* 非法 dimension、空条目、未知标注者、条目集合不一致都要抛 ``AnnotatorError``。

跑法：``cd ai-platform && python -m pytest tests/test_annotator.py -q``
"""
from __future__ import annotations

import copy
import sys
from pathlib import Path

import pytest

_AI_PLATFORM = Path(__file__).resolve().parents[1]
if str(_AI_PLATFORM) not in sys.path:
    sys.path.insert(0, str(_AI_PLATFORM))

from app.labs.lab_verifier import LabState  # noqa: E402
from app.payload import annotator as an  # noqa: E402
from app.payload import payload_dict as pd  # noqa: E402

FIVE_DIMENSIONS = ("sink", "quote", "error_visible", "waf", "bypass_hint")


# --------------------------------------------------------------------- 构造工具
def _item(**overrides):
    """一条完整语料条目（默认是 sqli 单引号拼接点）。"""
    item = {
        "id": "t-0001",
        "class": "sqli",
        "payload": "' OR 4=4-- -",
        "context": {
            "sink": "sql",
            "quote": "single",
            "error_visible": True,
            "waf": "aws_waf",
            "bypass_hint": "comment",
        },
        "precondition": {
            "sink": "sql",
            "quote": "single",
            "error_visible": True,
            "waf": "aws_waf",
            "bypass_hint": ["comment", "whitespace"],
        },
    }
    item.update(overrides)
    return item


def _record(rid: str, **dims):
    """一条标注记录（agreement 的输入形态）；只覆盖要动的维。"""
    precondition = {
        "sink": "sql",
        "quote": "single",
        "error_visible": True,
        "waf": "aws_waf",
        "bypass_hint": ["comment"],
    }
    precondition.update(dims)
    return {"id": rid, "class": "sqli", "precondition": precondition}


# --------------------------------------------------------------- 表与词表对齐
def test_five_dimensions_and_vocab_are_frozen():
    assert an.FIVE_DIMENSIONS == FIVE_DIMENSIONS == pd.CONTEXT_KEYS
    assert set(an.HINT_VOCAB) == {
        "comment", "case", "encoding", "chunked", "hpp", "whitespace", "unicode",
    }
    assert set(an.QUOTE_VALUES) == {"none", "single", "double", "escaped"}
    assert set(an.SINK_VALUES) <= set(an.CLASS_TO_SINK.values()) | {"unset"}
    # 17 个冻结类别每个都有 sink 映射，映射值不越界
    assert set(pd.PAYLOAD_CLASSES) <= set(an.CLASS_TO_SINK)
    assert all(value in an.SINK_VALUES for value in an.CLASS_TO_SINK.values())


def test_class_alias_table_matches_payload_dict():
    """别名最小副本不许和 payload_dict 漂开（漂了 mapping 就会两套口径）。"""
    assert an.CLASS_ALIASES == pd.PAYLOAD_CLASS_ALIASES
    for alias, frozen in pd.PAYLOAD_CLASS_ALIASES.items():
        assert an._resolve_class(alias) == frozen


def test_label_states_reuse_lab_verifier_vocabulary():
    """三态词表复用 P4-04 的 LabState，值必须逐字相同。"""
    assert set(an.LABEL_STATES.values()) == {state.value for state in LabState}
    assert an.label_state("payload") == LabState.SUCCESS.value
    assert an.label_state("context+payload") == LabState.SUCCESS.value
    assert an.label_state("prior") == LabState.UNTESTED.value
    assert an.label_state("conflict") == LabState.NEGATIVE.value
    # conflict 压过一切：有冲突就不许静默取一个值
    assert an.label_state("payload+conflict") == LabState.NEGATIVE.value


# ------------------------------------------------------------------- 标记探测
def test_detect_markers_reads_real_mutations():
    def hints(payload):
        return {hit["hint"] for hit in an.detect_markers(payload)}

    assert "encoding" in hints("%3Cscript%3Ealert%281%29%3C%2Fscript%3E")
    assert "unicode" in hints("\\u0027 OR 8=8-- -")
    assert "comment" in hints("'/**/OR 4=4-- -")
    assert "whitespace" in hints(";nslookup${IFS}a.example")
    assert "hpp" in hints("a=1&a=2&b=3")
    # 纯字面载荷没有变形痕迹：不许凭空造方向
    assert an.detect_markers("hello") == []


def test_detect_markers_does_not_call_escape_letters_case_evidence():
    """``\\u0027 OR 8=8`` 里的小写 ``u`` 不是「载荷自带小写」，不能判成 case。"""
    hints = {hit["hint"] for hit in an.detect_markers("\\u0027 OR 8=8-- -")}
    assert "case" not in hints
    # 真的大小写反差（大写关键词 + 载荷里还有小写文本）才算
    assert "case" in {hit["hint"] for hit in an.detect_markers("<SCRIPT>alert(1)</script>")}


# ------------------------------------------------------------------- 单维推断
def test_infer_precondition_on_sqli_sample():
    pre = an.infer_precondition(_item())
    assert pre["sink"] == "sql"
    assert pre["quote"] == "single"
    assert pre["error_visible"] is True
    assert pre["waf"] == "aws_waf"
    assert set(pre["bypass_hint"]) == {"comment"}
    assert set(pre["bypass_hint"]) <= set(an.HINT_VOCAB)


def test_infer_precondition_encoding_and_unicode_samples():
    encoded = an.infer_precondition(_item(payload="%3Cscript%3Ealert%281%29%3C%2Fscript%3E", **{
        "class": "xss",
        "context": {"sink": "html", "quote": "none", "error_visible": True,
                    "waf": "unknown", "bypass_hint": "encoding"},
    }))
    assert encoded["sink"] == "html"
    assert encoded["quote"] == "none"
    assert "encoding" in encoded["bypass_hint"]

    escaped = an.infer_precondition(_item(payload="\\u0027 OR 8=8-- -"))
    assert escaped["quote"] == "single"  # 解码后才看得见那个单引号
    assert {"unicode", "comment"} <= set(escaped["bypass_hint"])


def test_infer_precondition_without_text_evidence_falls_back_and_marks_untested():
    """文本无痕：只允许最小假设 ``chunked``，且该维依据是 untested。"""
    item = _item(payload="plain-token", context={})
    pre = an.infer_precondition(item)
    assert pre["bypass_hint"] == ["chunked"]
    record = an.annotate([item], annotator="rule:v1")[0]
    assert record["basis"]["bypass_hint"] == "prior"
    assert record["states"]["bypass_hint"] == LabState.UNTESTED.value
    # 观测维缺失时不许编：waf 落 unknown、error_visible 落类别先验(basis prior)
    assert pre["waf"] == "unknown"
    assert record["basis"]["waf"] == "prior"


def test_quote_respects_syntax_classes_and_conflicts():
    xxe = an.infer_precondition(_item(
        **{"class": "xxe",
           "payload": '<?xml version="1.0"?><!DOCTYPE r [<!ENTITY x SYSTEM "file:///etc/passwd">]>',
           "context": {"sink": "xml", "quote": "none", "error_visible": True, "waf": "unknown"}}
    ))
    assert xxe["quote"] == "none"   # 引号是语法自带，不是注入语境
    assert xxe["sink"] == "xml"

    escaped = an.infer_precondition(_item(payload="\\' OR 1=1", context={}))
    assert escaped["quote"] == "escaped"

    # 文本说 single、观测说 double：两人取值相反，且两边都记「已证伪」
    conflict = _item(context={"quote": "double", "error_visible": True, "waf": "f5"})
    rule = an.annotate([conflict], annotator="rule:v1")[0]
    lexicon = an.annotate([conflict], annotator="lexicon:v2")[0]
    assert rule["precondition"]["quote"] == "single"
    assert lexicon["precondition"]["quote"] == "double"
    assert rule["states"]["quote"] == lexicon["states"]["quote"] == LabState.NEGATIVE.value
    assert lexicon["precondition"]["waf"] == "f5_asm"  # v2 归一到语料写法


# --------------------------------------------------------------- 两套标注者
def _clean_items():
    return [
        _item(id="clean-1", payload="%27 OR 1=1-- -",
              context={"quote": "single", "error_visible": True, "waf": "aws_waf",
                       "bypass_hint": "encoding"}),
        _item(id="clean-2", **{"class": "xss", "payload": "<SCRIPT>alert(1)</script>",
              "context": {"sink": "html", "quote": "none", "error_visible": True,
                          "waf": "cloudflare", "bypass_hint": "case"}}),
        _item(id="clean-3", **{"class": "cmdi", "payload": ";nslookup${IFS}a.example",
              "context": {"sink": "exec", "quote": "none", "error_visible": True,
                          "waf": "modsecurity", "bypass_hint": "whitespace"}}),
        _item(id="clean-4", **{"class": "xxe",
              "payload": '\\u003c?xml version="1.0"?><!DOCTYPE r [<!ENTITY x SYSTEM "file:///etc/passwd">]>',
              "context": {"sink": "xml", "quote": "none", "error_visible": False,
                          "waf": "unknown", "bypass_hint": "unicode"}}),
    ]


def _ambiguous_items():
    return [
        # 文本无分块痕迹，但观测说 chunked：盲标看不见
        _item(id="amb-1", payload="' OR 3=3-- -",
              context={"quote": "single", "error_visible": True, "waf": "unknown",
                       "bypass_hint": "chunked"}),
        # 观测说 hpp，文本里只有注释/空白痕迹
        _item(id="amb-2", payload="'/**/OR 1=1#",
              context={"quote": "single", "error_visible": True, "waf": "unknown",
                       "bypass_hint": "hpp"}),
        # 完全无痕迹 + 观测说 hpp：盲标只能记最小假设
        _item(id="amb-3", **{"class": "lfi", "payload": "../../etc/passwd",
              "context": {"sink": "path", "quote": "none", "error_visible": True,
                          "waf": "unknown", "bypass_hint": "hpp"}}),
        # 混写关键词：v1 阈值 2.0 看不见 case，v2 分维阈值 1.5 看得见
        _item(id="amb-4", payload="SeLeCt 1-- -",
              context={"quote": "none", "error_visible": True, "waf": "unknown",
                       "bypass_hint": "case"}),
    ]


def test_two_annotators_agree_on_clean_samples():
    """文本痕迹与观测一致时，两人结论必须完全一致（否则说明规则互相打架）。"""
    items = _clean_items()
    left = an.annotate(items, annotator="rule:v1")
    right = an.annotate(items, annotator="lexicon:v2")
    report = an.agreement(left, right)
    assert report["overall_rate"] == 1.0
    assert report["per_dimension"]["bypass_hint"]["rate"] == 1.0
    assert report["pass"] is True


def test_two_annotators_disagree_on_ambiguous_samples():
    """歧义样本上必然分歧：这是两套算法不同的证据，也是人工复核清单的来源。"""
    items = _ambiguous_items()
    left = an.annotate(items, annotator="rule:v1")
    right = an.annotate(items, annotator="lexicon:v2")
    report = an.agreement(left, right)
    assert report["per_dimension"]["bypass_hint"]["rate"] < 0.5
    sample = an.disagreements(left, right, limit=10)
    assert sample, "歧义样本必须产出分歧条目"
    assert {row["id"] for row in sample} == {"amb-1", "amb-2", "amb-3", "amb-4"}
    assert all(row["dimension"] == "bypass_hint" for row in sample)
    # 分歧不是「随便不同」：盲标那侧确实少了观测到的方向
    amb1 = next(row for row in sample if row["id"] == "amb-1")
    assert amb1["a"] == ["comment"]
    assert amb1["b"] == ["chunked", "comment"]


# --------------------------------------------------------- 一致率手算校验
def test_agreement_hand_computed_rate_and_kappa():
    """4 条小样本手算：po=0.75、pe=0.3125、kappa=0.4/0.6875=0.6364、总率=19/20。"""
    left = [
        _record("t1", sink="sql"),
        _record("t2", sink="sql"),
        _record("t3", sink="html"),
        _record("t4", sink="exec"),
    ]
    right = [
        _record("t1", sink="sql"),    # 一致
        _record("t2", sink="html"),   # 不一致
        _record("t3", sink="html"),   # 一致
        _record("t4", sink="exec"),   # 一致
    ]
    report = an.agreement(left, right)
    sink = report["per_dimension"]["sink"]
    assert (sink["agree"], sink["total"]) == (3, 4)
    assert sink["rate"] == pytest.approx(0.75)
    # 手算 kappa：po=3/4；pe=0.5*0.25 + 0.25*0.5 + 0.25*0.25 = 0.3125
    po, pe = 0.75, 0.3125
    assert sink["kappa"] == pytest.approx((po - pe) / (1 - pe), abs=1e-4)
    assert sink["kappa"] == pytest.approx(0.6364, abs=1e-4)
    # 其余四维全一致：总一致率 (3+4+4+4+4)/(4*5) = 19/20
    assert (report["overall_agree"], report["overall_total"]) == (19, 20)
    assert report["overall_rate"] == pytest.approx(0.95)
    assert report["kappa_mean"] == pytest.approx((0.6363636363636364 + 4) / 5, abs=1e-4)
    # 只算一维时，总一致率就是该维的 rate
    only_sink = an.agreement(left, right, dimensions="sink")
    assert only_sink["overall_rate"] == pytest.approx(0.75)
    assert list(only_sink["per_dimension"]) == ["sink"]


def test_agreement_bypass_hint_is_set_equality_not_jaccard():
    """``bypass_hint`` 的 rate 用集合完全相等；jaccard 只作诊断，不许冒充 rate。"""
    left = [
        _record("b1", bypass_hint=["comment", "whitespace"]),
        _record("b2", bypass_hint=["comment"]),
    ]
    right = [
        _record("b1", bypass_hint=["whitespace", "comment"]),  # 顺序不同，集合相同 → 一致
        _record("b2", bypass_hint=["comment", "case"]),        # 集合不同 → 不一致
    ]
    report = an.agreement(left, right, dimensions="bypass_hint")
    entry = report["per_dimension"]["bypass_hint"]
    assert (entry["agree"], entry["total"]) == (1, 2)
    assert entry["rate"] == pytest.approx(0.5)
    assert entry["mean_jaccard"] == pytest.approx((1.0 + 0.5) / 2, abs=1e-4)


def test_agreement_rejects_illegal_dimension_empty_input_and_mismatch():
    with pytest.raises(an.AnnotatorError):
        an.agreement([_record("x")], [_record("x")], dimensions=["sinkq"])
    with pytest.raises(an.AnnotatorError):
        an.agreement([], [])
    with pytest.raises(an.AnnotatorError):
        an.agreement([_record("x")], [_record("y")])
    with pytest.raises(an.AnnotatorError):
        an.disagreements([_record("x")], [_record("x")], limit=0)


# ------------------------------------------------------------------- 标注入口
def test_annotate_rejects_unknown_annotator_and_empty_items():
    with pytest.raises(an.AnnotatorError):
        an.annotate([], annotator="rule:v1")
    with pytest.raises(an.AnnotatorError):
        an.annotate([_item()], annotator="rule:v9")
    with pytest.raises(an.AnnotatorError):
        an.annotate([_item()], annotator=123)  # 非字符串同样不认


def test_annotate_is_deterministic_and_does_not_mutate_items():
    items = _clean_items()
    snapshot = copy.deepcopy(items)
    first = an.annotate(items, annotator="rule:v1")
    second = an.annotate(items, annotator="rule:v1")
    assert first == second
    assert items == snapshot, "标注不许改语料条目"
    assert [row["id"] for row in first] == [item["id"] for item in items]
    assert all(set(row["precondition"]) == set(FIVE_DIMENSIONS) for row in first)
    # 输出是副本：改标注结果不许反作用到下一次
    first[0]["precondition"]["bypass_hint"].append("hpp")
    assert an.annotate(items, annotator="rule:v1")[0]["precondition"]["bypass_hint"] != \
        first[0]["precondition"]["bypass_hint"]


# --------------------------------------------------------------------- 覆盖率
def test_coverage_counts_bypass_hint_as_its_own_dimension():
    items = [_item(id=f"c-{index}") for index in range(4)]
    broken = _item(id="c-4")
    broken["precondition"] = {
        "sink": "sql", "quote": "single", "error_visible": True, "waf": "unknown",
        "bypass_hint": [],   # 空列表不算填了
    }
    items.append(broken)
    cov = an.coverage(items)
    assert cov["items"] == 5
    assert list(cov["dimensions"]) == list(FIVE_DIMENSIONS)
    assert cov["dimensions"]["bypass_hint"]["rate"] == pytest.approx(0.8)
    assert cov["dimensions"]["sink"]["rate"] == 1.0
    assert cov["all_five_rate"] == pytest.approx(0.8)
    # waf="unknown" 是合法取值：算填了
    assert cov["dimensions"]["waf"]["rate"] == 1.0
    assert cov["pass"] is True
    with pytest.raises(an.AnnotatorError):
        an.coverage([])


def test_disagreements_respects_limit_and_reports_shape():
    items = _ambiguous_items()
    left = an.annotate(items, annotator="rule:v1")
    right = an.annotate(items, annotator="lexicon:v2")
    rows = an.disagreements(left, right, limit=2)
    assert len(rows) == 2
    assert set(rows[0]) == {"id", "class", "dimension", "a", "b", "payload"}
    assert an.disagreements(left, right, limit=100) == an.disagreements(left, right, limit=100)
