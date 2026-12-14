"""``app.company.scope`` 的单测：归一化、kind 判定、护栏。

**这一层的测试必须断言语义而不是"跑通不报错"**：解析器的全部价值在于「``京ICP备
1234号-1`` 和 ``京icp备1234号-1`` 是同一个键」「``999.1.1.1`` 必须报错而不是悄悄
变成关键词」。所以每条用例都咬着具体返回值，不只看 ``ok`` 为真。

几个刻意的断言，改代码前先看理由：

* ``normalize_icp`` **不许**剥掉「京ICP备」或「-1」——断言不同省份不同后缀不相等，
  这条一破，两省同号的两家公司会串成一家；
* ``looks_like_ip("999.1.1.1") is True``：宽松分支存在的唯一目的是让它在
  ``parse_auto_scope_line`` 里**报错**，而不是被存成永远匹配不上的关键词；
* ``"icp.v1.2"`` 判成 ``domain``：带点的文本不按 ICP 存（ARTEX 同规则）。
"""

from __future__ import annotations

import pytest

from app.company.models import ScopeInput
from app.company.scope import (
    MAX_INPUTS_PER_CALL,
    MAX_LABEL_LEN,
    MAX_VALUE_LEN,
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


# --------------------------------------------------------------------- 归一化


def test_normalize_icp_only_folds_case_and_whitespace():
    """ICP 只折叠大小写/空白：数字串、行政前缀、"号-1" 后缀一个字符都不许动。"""
    assert normalize_icp(" 京ICP备 12345678 号-1 ") == "京icp备12345678号-1"
    # 全角空格同样是空白
    assert normalize_icp("京\u3000ICP备1号") == "京icp备1号"
    # 前缀与后缀都还在（没有被"聪明"地剥掉）
    normalized = normalize_icp("京ICP备12345678号-1")
    assert normalized.startswith("京icp备")
    assert normalized.endswith("号-1")
    # 同号不同写法必须相等；不同省份/不同后缀必须不等
    assert normalize_icp("京 ICP 备 1234 号-1") == normalize_icp("京icp备1234号-1")
    assert normalize_icp("京ICP备1234号-1") != normalize_icp("粤ICP备1234号-1")
    assert normalize_icp("京ICP备1234号-1") != normalize_icp("京ICP备1234号-2")
    assert normalize_icp("") == ""


def test_normalize_keyword_collapses_whitespace_but_keeps_words():
    """关键词里的空格是语义（``Acme 科技``），只折叠不删除——和 ICP 相反。"""
    assert normalize_keyword("  Acme   Tech ") == "acme tech"
    assert normalize_keyword("Acme 科技") == "acme 科技"
    assert normalize_keyword("   ") == ""


# --------------------------------------------------------------------- 形状判定


def test_looks_like_ip_covers_v4_v6_cidr_and_broken_forms():
    assert looks_like_ip("1.2.3.4") is True
    assert looks_like_ip("1.2.3.0/24") is True
    assert looks_like_ip("2001:db8::1") is True
    assert looks_like_ip("fe80::/32") is True
    # 宽松分支：形似但越界，必须为 True 才能在下游报「无效 IP」
    assert looks_like_ip("999.1.1.1") is True
    assert looks_like_ip("2001:db8::zz") is True
    # 不是地址的东西
    assert looks_like_ip("a.com") is False
    assert looks_like_ip("acme") is False
    assert looks_like_ip("http://1.2.3.4") is False
    assert looks_like_ip("1.2.3.4:443") is False  # 主机:端口不是地址
    assert looks_like_ip("") is False


def test_classify_input_heuristics():
    assert classify_input("1.2.3.0/24") == "cidr"
    assert classify_input("10.0.0.0/33") == "cidr"  # 像网段但越界，仍归 cidr（下游报错）
    assert classify_input("1.2.3.4") == "ip"
    assert classify_input("999.1.1.1") == "ip"
    assert classify_input("2001:db8::1") == "ip"
    assert classify_input("a.com") == "domain"
    assert classify_input("*.a.com") == "domain"
    assert classify_input("https://a.com/x?y=1") == "domain"
    assert classify_input("acme") == "keyword"
    assert classify_input("Acme 科技") == "keyword"
    # ICP 是语义形状，classify_input 只报 keyword（ICP 判定在 parse_auto_scope_line）
    assert classify_input("京ICP备1234号-1") == "keyword"
    assert classify_input("") == "keyword"


def test_scope_hostname_normalizations():
    assert scope_hostname("*.a.com") == "a.com"          # 通配前缀丢
    assert scope_hostname("a.com:443") == "a.com"        # 端口丢
    assert scope_hostname("https://A.COM:8443/x?y=1") == "a.com"
    assert scope_hostname("HTTP://a.com.") == "a.com"    # 尾点丢
    assert scope_hostname("[::1]") == "::1"
    assert scope_hostname("") == ""


# --------------------------------------------------------------------- 严格解析


def test_parse_scope_line_accepts_kind_prefix_and_bare_values():
    domain = parse_scope_line("domain:Example.COM.")
    assert (domain.ok, domain.kind, domain.domain) == (True, "domain", "example.com")

    bare_domain = parse_scope_line("https://a.com/x")
    assert (bare_domain.ok, bare_domain.kind, bare_domain.domain) == (True, "domain", "a.com")

    with_port = parse_scope_line("a.com:443")
    assert (with_port.ok, with_port.kind, with_port.domain) == (True, "domain", "a.com")

    single = parse_scope_line("1.2.3.4")
    assert (single.ok, single.kind, single.net) == (True, "ip", "1.2.3.4/32")
    assert single.payload() == ("net", "1.2.3.4/32")

    net = parse_scope_line("1.2.3.0/24")
    assert (net.ok, net.kind, net.net) == (True, "cidr", "1.2.3.0/24")

    # IPv6 自身带冒号，不能被当成 "前缀:值" 切开
    v6 = parse_scope_line("2001:db8::1")
    assert (v6.ok, v6.kind, v6.net) == (True, "ip", "2001:db8::1/128")


def test_parse_scope_line_rejects_mismatched_kind():
    """声明 ``ip:`` 却给域名：意图与事实冲突，报错而不是猜。"""
    rule = parse_scope_line("ip:a.com")
    assert rule.ok is False
    assert "不是有效的 ip" in rule.error
    assert parse_scope_line("cidr:1.2.3.4").ok is False
    assert parse_scope_line("domain:1.2.3.4").ok is False


def test_parse_scope_line_rejects_oversized_networks_and_junk():
    too_wide_v4 = parse_scope_line("10.0.0.0/8")
    assert too_wide_v4.ok is False and "/16" in too_wide_v4.error
    assert parse_scope_line("0.0.0.0/0").ok is False
    too_wide_v6 = parse_scope_line("2001:db8::/16")
    assert too_wide_v6.ok is False and "/32" in too_wide_v6.error
    # 裸 TLD / 单标签：唯一的"公共后缀"护栏（无 publicsuffix 依赖）
    assert parse_scope_line("com").ok is False
    # 非法标签字符
    assert parse_scope_line("a_b.com").ok is False
    assert parse_scope_line("-a.com").ok is False
    # 区间写法：教用户改成 CIDR
    ranged = parse_scope_line("1.2.3.4-1.2.3.9")
    assert ranged.ok is False and "CIDR" in ranged.error
    assert parse_scope_line("").ok is False


# --------------------------------------------------------------------- 自动判定


def test_parse_auto_scope_line_classifies_icp_keyword_domain():
    icp_prefix = parse_auto_scope_line("icp: 京ICP备 1234 号-1")
    assert (icp_prefix.ok, icp_prefix.kind, icp_prefix.value) == (
        True, "icp", "京icp备1234号-1")

    icp_by_word = parse_auto_scope_line("京ICP备12345678号-1")
    assert (icp_by_word.ok, icp_by_word.kind) == (True, "icp")
    assert icp_by_word.value == "京icp备12345678号-1"

    keyword = parse_auto_scope_line("Acme 科技")
    assert (keyword.ok, keyword.kind, keyword.value) == (True, "keyword", "acme 科技")

    domain = parse_auto_scope_line("example.com")
    assert (domain.ok, domain.kind, domain.domain) == (True, "domain", "example.com")


def test_parse_auto_scope_line_keeps_dotted_text_out_of_icp():
    """带点的文本即使含 icp 字样也归 domain：ICP 归属是精确相等，死规则最难查。"""
    rule = parse_auto_scope_line("icp.v1.2")
    assert rule.ok is True
    assert rule.kind == "domain"
    assert rule.domain == "icp.v1.2"


def test_parse_auto_scope_line_errors_on_broken_addresses():
    bad_ip = parse_auto_scope_line("999.1.1.1")
    assert bad_ip.ok is False and "无效 IP" in bad_ip.error
    bad_cidr = parse_auto_scope_line("10.0.0.0/33")
    assert bad_cidr.ok is False and "无效 CIDR" in bad_cidr.error
    empty = parse_auto_scope_line("   ")
    assert empty.ok is False and "空行" in empty.error


def test_parse_scope_input_honours_declared_kind():
    auto = parse_scope_input(ScopeInput(kind="", value="a.com"))
    assert (auto.ok, auto.kind, auto.domain) == (True, "domain", "a.com")

    icp = parse_scope_input(ScopeInput(kind="ICP", value=" 京 ICP 备 1 号 "))
    assert (icp.ok, icp.kind, icp.value) == (True, "icp", "京icp备1号")

    assert parse_scope_input(ScopeInput(kind="keyword", value="   ")).ok is False

    unknown = parse_scope_input(ScopeInput(kind="asn", value="12345"))
    assert unknown.ok is False and "不支持的范围类型" in unknown.error


# --------------------------------------------------------------------- 护栏


def test_validate_input_bounds_accepts_limit_and_rejects_overflow():
    ok_batch = [ScopeInput("", f"h{i}.example.com") for i in range(MAX_INPUTS_PER_CALL)]
    validate_input_bounds(ok_batch)  # 不抛即通过

    too_many = [ScopeInput("", f"h{i}.example.com")
                for i in range(MAX_INPUTS_PER_CALL + 1)]
    with pytest.raises(ScopeError) as excinfo:
        validate_input_bounds(too_many)
    assert str(MAX_INPUTS_PER_CALL) in str(excinfo.value)


def test_validate_input_bounds_rejects_long_value_and_label():
    with pytest.raises(ScopeError) as value_error:
        validate_input_bounds([ScopeInput("", "a" * (MAX_VALUE_LEN + 1))])
    assert str(MAX_VALUE_LEN) in str(value_error.value)

    long_label = "a" * (MAX_LABEL_LEN + 1) + ".com"
    with pytest.raises(ScopeError) as label_error:
        validate_input_bounds([ScopeInput("", long_label)])
    assert str(MAX_LABEL_LEN) in str(label_error.value)


# --------------------------------------------------------------------- 载荷列


def test_parsed_scope_payload_column_is_unique_per_kind():
    """DDL 的五选一 CHECK 要求「恰好一列」，payload() 必须给出唯一答案。"""
    assert ParsedScope(kind="domain", domain="a.com").payload() == ("domain", "a.com")
    assert ParsedScope(kind="ip", net="1.2.3.4/32").payload() == ("net", "1.2.3.4/32")
    assert ParsedScope(kind="cidr", net="1.2.3.0/24").payload() == ("net", "1.2.3.0/24")
    assert ParsedScope(kind="icp", value="京icp备1号").payload() == ("value", "京icp备1号")
    assert ParsedScope(kind="keyword", value="acme").payload() == ("value", "acme")
    assert ParsedScope(kind="asn", value="4200000000").payload() == ("", "")
