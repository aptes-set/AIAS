"""真实 LLM 回归测试脚本（P0 验收：配置 DeepSeek/通义等真实 Key 后执行）。

对全部 AI 接口发起真实调用，逐项校验：
1. 结构化契约：返回 JSON 包含全部必填字段且类型/枚举合法；
2. 内容质量启发式：中文说明长度、专业关键词命中（按场景配置）；
3. 性能：记录耗时（P0 报告用），并汇总 LLM 模式占比（fallback=False 比例）。

用法（在 ai-platform 目录，AI 服务已启动且配置了真实 Key）：
    python scripts/llm_regression.py --url http://127.0.0.1:8100

退出码：存在 fail 项时为 1。凭据仅在 AI 服务侧配置，本脚本不接触 API Key。
"""
from __future__ import annotations

import argparse
import json
import sys
import time

import httpx

IDOR_SNIPPET = (
    "async function loadOrder(orderId) {"
    " const res = await fetch(`/api/v1/orders/${orderId}`);"
    " return res.json(); }"
)
CRYPTO_SNIPPET = (
    "const key = CryptoJS.enc.Utf8.parse('0123456789abcdef');"
    "const iv = CryptoJS.enc.Hex.parse('00112233445566778899aabbccddeeff');"
    "CryptoJS.AES.encrypt(data, key, { iv: iv, mode: CryptoJS.mode.CBC });"
)

# 每个用例：名称 / 接口 / 载荷 / 必填字段校验器 / 专业关键词（命中任意一个即通过）


def _has(obj, *keys):
    return all(k in obj and obj[k] not in (None, "") for k in keys)


CASES = [
    ("analyze-js 业务逻辑分析", "/api/v1/analyze-js",
     {"code_snippet": IDOR_SNIPPET, "file_path": "src/order.js", "line_number": 42, "context": "订单详情页"},
     lambda r: r.get("risk_type") in ("idor", "privilege_escalation", "hidden_api", "logic_bypass", "insecure_crypto", "other")
     and isinstance(r.get("confidence"), (int, float)) and 0 <= r["confidence"] <= 1
     and _has(r, "explanation", "fix_suggestion"),
     ["越权", "IDOR", "归属", "授权"]),

    ("analyze-crypto 密码学审计", "/api/v1/analyze-crypto",
     {"code_snippet": CRYPTO_SNIPPET, "file_path": "src/crypto.js"},
     lambda r: r.get("risk_level") in ("high", "medium", "low")
     and isinstance(r.get("key_hardcoded"), bool) and isinstance(r.get("iv_fixed"), bool)
     and _has(r, "algorithm", "explanation", "fix_suggestion"),
     ["密钥", "硬编码", "IV", "AES"]),

    ("analyze-vuln 漏洞深度分析", "/api/v1/analyze-vuln",
     {"vuln_name": "订单查询接口 SQL 注入", "vuln_type": "SQL注入",
      "description": "订单列表查询接口存在字符型注入，可布尔盲注", "asset_context": "Java Spring Boot 订单中台，生产环境公网可访问",
      "evidence_summary": "注入点返回报错信息，布尔条件差异明显"},
     lambda r: r.get("risk_level") in ("严重", "高危", "中危", "低危", "信息")
     and isinstance(r.get("risk_score"), int) and 1 <= r["risk_score"] <= 10
     and _has(r, "principle", "trigger_condition", "attack_path", "impact_scope", "fix_plan", "code_fix_suggestion", "cwe_ref"),
     ["注入", "参数化", "预编译", "CWE"]),

    ("generate-rule 规则生成", "/api/v1/generate-rule",
     {"vuln_description": "检测未授权访问 Redis 服务，无需密码即可执行命令", "target_type": "response"},
     lambda r: r.get("rule_type") in ("regex", "ast", "semantic") and _has(r, "rule_name", "rule_content", "explanation"),
     ["Redis", "未授权", "响应"]),

    ("chat RAG 问答", "/api/v1/chat",
     {"question": "什么是 SQL 注入？应当如何防御？"},
     lambda r: _has(r, "answer") and isinstance(r.get("sources"), list) and len(r["sources"]) >= 1,
     ["注入", "参数", "SQL"]),

    ("assess-authz 越权研判", "/api/v1/assess-authz",
     {"url": "https://target.example.com/api/orders/1001", "method": "GET",
      "authz_response": {"status_code": 200, "body": json.dumps({"orderId": 1001, "amount": 99.5, "owner": "userA"})},
      "anon_response": {"status_code": 200, "body": json.dumps({"orderId": 1001, "amount": 99.5, "owner": "userA"})}},
     lambda r: r.get("risk_type") in ("idor", "privilege_escalation", "unauthorized_access", "none")
     and isinstance(r.get("confidence"), (int, float)) and 0 <= r["confidence"] <= 1 and _has(r, "explanation"),
     ["未授权", "越权", "匿名"]),

    ("fuse-evidence 证据融合", "/api/v1/fuse-evidence",
     {"evidence_list": [
         {"type": "response", "data": "响应包含他人订单数据", "confidence": 0.9},
         {"type": "js_analysis", "data": "JS 中订单 ID 路径拼接", "confidence": 0.7},
         {"type": "authz_compare", "data": "匿名会话可访问同一资源", "confidence": 0.85}]},
     lambda r: isinstance(r.get("fused_score"), (int, float)) and 0 <= r["fused_score"] <= 1
     and r.get("risk_level") in ("high", "medium", "low", "info") and _has(r, "reasoning"),
     ["证据", "一致", "印证", "置信"]),

    ("summarize-scan 扫描归纳", "/api/v1/summarize-scan",
     {"scan_task_id": "regression-1",
      "vulnerabilities": [
          {"vuln_name": "订单接口 SQL 注入", "level": "严重", "description": "字符型注入可拖库"},
          {"vuln_name": "用户列表 IDOR", "level": "高危", "description": "遍历 ID 可读取他人资料"},
          {"vuln_name": "存储型 XSS", "level": "中危", "description": "评论框未过滤"}]},
     lambda r: _has(r, "summary") and isinstance(r.get("risk_distribution"), dict)
     and isinstance(r.get("key_findings"), list) and isinstance(r.get("recommendations"), list),
     ["注入", "越权", "优先"]),

    ("search 知识库检索", "/api/v1/search",
     {"query": "SSRF 防御方案", "top_k": 3},
     lambda r: isinstance(r.get("results"), list) and len(r["results"]) >= 1,
     []),
]


def run(base_url: str) -> int:
    failed = []
    print(f"目标服务：{base_url}\n{'=' * 72}")
    with httpx.Client(timeout=httpx.Timeout(connect=5.0, read=120.0, write=10.0, pool=5.0)) as client:
        for name, path, payload, checker, keywords in CASES:
            started = time.perf_counter()
            try:
                resp = client.post(f"{base_url}{path}", json=payload)
                elapsed = time.perf_counter() - started
                if resp.status_code != 200:
                    failed.append((name, f"HTTP {resp.status_code}"))
                    print(f"[FAIL] {name:<28} HTTP {resp.status_code}（{elapsed:.1f}s）")
                    continue
                body = resp.json()
                llm_mode = (body.get("fallback") is False) if isinstance(body.get("fallback"), bool) else None
                schema_ok = checker(body)
                text = json.dumps(body, ensure_ascii=False)
                keyword_hit = any(k in text for k in keywords) if keywords else True
                status = "PASS" if schema_ok and keyword_hit else "FAIL"
                if status == "FAIL":
                    failed.append((name, "schema" if not schema_ok else "keyword"))
                mode = f"LLM" if llm_mode else ("规则降级" if llm_mode is False else "N/A")
                print(f"[{status}] {name:<28} 耗时 {elapsed:5.1f}s | 模式: {mode} | 结构: {'✓' if schema_ok else '✗'} | 关键词: {'✓' if keyword_hit else '✗'}")
                # 输出核心内容摘要供人工审阅（P0 报告附件）
                if path == "/api/v1/analyze-vuln":
                    print(f"       └ risk_score={body.get('risk_score')} cwe={body.get('cwe_ref')} attack_path={str(body.get('attack_path'))[:60]}…")
                if path == "/api/v1/generate-rule":
                    print(f"       └ rule={body.get('rule_name')} regex_valid={body.get('regex_valid')}")
                if path == "/api/v1/chat":
                    print(f"       └ answer={str(body.get('answer'))[:60]}… | sources={len(body.get('sources', []))}")
            except Exception as exc:
                failed.append((name, type(exc).__name__))
                print(f"[FAIL] {name:<28} 异常：{type(exc).__name__}: {exc}")

    print("=" * 72)
    if failed:
        print(f"回归结果：{len(CASES) - len(failed)}/{len(CASES)} 通过，失败项：{failed}")
        return 1
    print(f"回归结果：{len(CASES)}/{len(CASES)} 全部通过（结构化契约与内容质量检查通过）")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="真实 LLM 回归测试（需 AI 服务已配置真实 Key）")
    parser.add_argument("--url", default="http://127.0.0.1:8100", help="AI 服务地址")
    args = parser.parse_args()
    return run(args.url)


if __name__ == "__main__":
    sys.exit(main())
