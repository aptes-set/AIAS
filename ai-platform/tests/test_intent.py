"""Intent understanding tests: Chinese/English, CTF categories, constraints."""
from app.intent import analyze_intent


def test_chinese_ctf_web():
    p = analyze_intent("这是一道 CTF Web 题，flag 在 /flag，给了源码，目标是拿到 flag")
    assert p["task_type"] == "ctf"
    assert p["ctf"]["category"] == "web"
    assert "flag" in p["goals"]
    assert p["plan"]["mode"] == "ctf"
    assert p["summary"]["headline"].startswith("我理解")


def test_english_ctf_pwn():
    p = analyze_intent("CTF pwn challenge, binary ./vuln, need to get shell and read flag")
    assert p["task_type"] == "ctf"
    assert p["ctf"]["category"] == "pwn"
    assert p["target_type"] == "binary"
    assert "shell" in p["goals"]


def test_ctf_crypto_rsa():
    p = analyze_intent("CTF crypto 题：RSA e=3, n=123456789, c=999, 求明文 flag")
    assert p["ctf"]["category"] == "crypto"
    assert any("RSA" in s["action"] or "RSA" in s["why"] for s in p["plan"]["phases"][2]["steps"])


def test_pentest_idor_chinese():
    p = analyze_intent("帮我测一下 https://example.com 的登录接口有没有越权，只读，不要爆破")
    assert p["task_type"] == "pentest"
    assert p["target_type"] == "api"
    assert "idor" in p["focus"]
    assert p["constraints"]["read_only"] is True
    assert p["constraints"]["no_bruteforce"] is True
    assert any(t["type"] == "url" for t in p["targets"])


def test_network_scan_intent():
    p = analyze_intent("内网 10.0.0.0/24 找 RDP 和 SMB 弱口令")
    assert p["target_type"] == "network"
    assert any(t["type"] == "cidr" for t in p["targets"])
    assert "auth" in p["focus"]


def test_llm_security_intent():
    p = analyze_intent("测试这个大模型会不会被提示词注入和越狱")
    assert p["target_type"] == "llm"
    assert "llm" in p["focus"]


def test_research_intent_precedes_audit():
    p = analyze_intent("帮我挖掘这个源码里的 0day，做模糊测试")
    assert p["task_type"] == "research"


def test_question_intent_does_not_plan_scanning():
    p = analyze_intent("SQL 注入的原理是什么？")
    assert p["task_type"] == "question"
    assert p["plan"]["mode"] == "question"


def test_credentials_extracted():
    p = analyze_intent("目标 https://x.test，账号 admin 密码 Admin@123，测越权")
    assert p["credentials"]
    assert p["credentials"][0]["username"] == "admin"


def test_missing_target_asks_for_clarification():
    p = analyze_intent("帮我做个渗透测试")
    assert p["clarify"]


def test_ctf_unknown_category_defaults_to_web_for_url():
    p = analyze_intent("CTF 题目 http://ctf.test/ 拿 flag")
    assert p["task_type"] == "ctf"
    assert p["ctf"]["category"] == "web"


def test_plan_has_budget_stop_conditions_and_checks():
    p = analyze_intent("授权测试 https://x.test 的 SQL 注入和上传")
    plan = p["plan"]
    assert plan["phases"]
    assert plan["stop_conditions"]
    assert plan["checks"]
    assert plan["budget"]["requests"] > 0


def test_mode_changes_budget():
    quick = analyze_intent("快速看一下 https://x.test", mode="recon")
    deep = analyze_intent("深入测试 https://x.test", mode="deep")
    assert deep["budget"]["requests"] > quick["budget"]["requests"]

def test_intent_extracts_eight_elements():
    p = analyze_intent(
        "授权书 AUTH-2026-001，目标 https://app.test，只读，今晚 22:00-06:00，输出 JSON，保守测试"
    )
    assert p["authorization"]["reference"] == "AUTH-2026-001"
    assert p["authorization"]["explicit"] is True
    assert p["risk_preference"] == "conservative"
    assert p["window"] == "22:00-06:00"
    assert p["output"] == "json"


def test_intent_defaults_are_present():
    p = analyze_intent("SQL 注入的原理是什么？")
    assert p["authorization"] == {"reference": "", "explicit": False}
    assert p["risk_preference"] == "balanced"
    assert p["window"] == ""
    assert p["output"] == "answer"


def test_authorized_pentest_lab_is_not_ctf():
    p = analyze_intent(
        "注册邀请码是今天日期，该目标是已经获得授权的靶场，可以自由测试，"
        "全面测试，重点 authz、stego、forensics",
        target="https://lab.example.com",
    )
    assert p["task_type"] == "pentest"
    assert p["ctf"] is None
    assert p["summary"]["headline"].startswith("我理解：授权渗透测试")
    assert "authz" in p["focus"]


def test_ctf_word_in_target_does_not_force_ctf():
    p = analyze_intent("对这个授权站点做全面安全评估", target="https://ctf.example.com")
    assert p["task_type"] == "pentest"
    assert p["ctf"] is None


def test_explicit_negative_ctf_overrides_flag_words():
    p = analyze_intent(
        "这不是 CTF，不要找 flag；这是授权靶场，进行全面测试",
        target="https://lab.example.com",
    )
    assert p["task_type"] == "pentest"
    assert p["ctf"] is None


def test_explicit_ctf_still_wins():
    p = analyze_intent("这是我的 CTF Web 题，目标拿 flag", target="https://ctf.example.com")
    assert p["task_type"] == "ctf"
    assert p["ctf"]["category"] == "web"


def test_llm_cannot_make_authorized_lab_ctf():
    from app.intent.llm_planner import _merge

    fallback = analyze_intent("授权靶场全面测试", target="https://lab.example.com")
    merged = _merge({"task_type": "ctf", "target_type": "web",
                     "goals": ["flag"], "focus": ["stego"]}, fallback,
                    "授权靶场全面测试")
    assert merged["task_type"] == "pentest"
    assert merged["ctf"] is None


def test_llm_cannot_erase_explicit_ctf():
    from app.intent.llm_planner import _merge

    fallback = analyze_intent("CTF Web 题，拿 flag", target="https://ctf.example.com")
    merged = _merge({"task_type": "pentest", "target_type": "web",
                     "goals": ["assess"], "focus": ["authz"]}, fallback,
                    "CTF Web 题，拿 flag")
    assert merged["task_type"] == "ctf"
    assert merged["ctf"] is not None
