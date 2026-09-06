"""检索质量评估（生产化验收）：对一组基准查询断言 top-1 命中预期文档。

覆盖全部知识主题的代表性查询；使用本地哈希嵌入 + 进程内语料（离线可重复），
用于量化"切换真实 Embeddings + Qdrant 前后"的检索质量基线。
"""
import pytest

from app.config import settings
from app.kb.embeddings import LocalHashingEmbeddingProvider
from app.kb.loader import load_corpus
from app.kb.retriever import HybridRetriever
from app.kb.vector_store import InMemoryStore

# 基准：查询 → 期望命中文档（top-1）
BENCHMARK = [
    ("SQL 注入漏洞如何防御", "sql-injection.md"),
    ("XSS 跨站脚本攻击", "xss.md"),
    ("订单接口越权 IDOR", "idor.md"),
    ("前端校验绕过修改价格", "frontend-validation-bypass.md"),
    ("硬编码 api key 泄露", "hardcoded-secrets.md"),
    ("权限提升 admin 角色", "privilege-escalation.md"),
    ("隐藏接口未鉴权调试端点", "hidden-api.md"),
    ("命令执行 RCE 危险函数", "command-injection.md"),
    ("SSRF 服务端请求伪造内网", "ssrf.md"),
    ("路径穿越任意文件读取", "path-traversal.md"),
    ("接口未授权访问", "unauthorized-access.md"),
    ("业务逻辑缺陷竞态", "business-logic-flaws.md"),
    ("加密失败弱算法 ECB", "crypto-misuse.md"),
    ("不安全设计威胁建模", "insecure-design.md"),
    ("生产环境调试模式开启配置错误", "security-misconfig.md"),
    ("含漏洞的过时依赖组件", "vulnerable-components.md"),
    ("日志审计缺失监控告警", "insufficient-logging.md"),
    ("Java 反序列化漏洞", "deserialization.md"),
    ("npm 恶意依赖供应链", "supply-chain.md"),
    ("登录爆破弱口令策略", "auth-failures.md"),
    ("会话固定注销未失效", "session-management.md"),
    ("JWT 算法混淆弱密钥", "jwt-pitfalls.md"),
    ("批量赋值提交多余字段", "mass-assignment.md"),
    ("并发请求重复领取优惠券", "race-condition.md"),
    ("短信轰炸频控绕过", "rate-limit-bypass.md"),
    ("验证码可枚举重放", "captcha-bypass.md"),
    ("MD5 口令哈希弱密码", "weak-password-policy.md"),
    ("接口返回手机号身份证明文", "info-leak.md"),
    ("堆栈信息报错回显", "error-handling-leak.md"),
    ("TLS 弱套件证书过期", "tls-misconfig.md"),
    ("Cookie 缺少 HttpOnly", "cookie-security.md"),
    ("缺少 CSP 安全响应头", "header-security.md"),
    ("模板注入 SSTI", "ssti.md"),
    ("XXE 外部实体读取文件", "xxe.md"),
    ("CSRF 跨站请求伪造", "csrf.md"),
    ("开放重定向钓鱼跳转", "open-redirect.md"),
    ("CORS 反射任意来源", "cors-misconfig.md"),
    ("文件上传 webshell", "file-upload.md"),
    ("目录列举 Index of", "directory-listing.md"),
    ("JSONP 回调劫持", "jsonp-hijacking.md"),
    ("CRLF 响应头注入", "crlf-injection.md"),
    ("iframe 嵌套点击劫持", "clickjacking.md"),
    ("支付回调金额篡改", "payment-logic.md"),
    ("重放请求幂等键", "idempotency.md"),
    ("LDAP 过滤器注入", "ldap-injection.md"),
    ("MongoDB 操作符注入", "nosql-injection.md"),
    ("GraphQL 内省越权", "graphql-security.md"),
    ("WebSocket 跨站劫持", "websocket-security.md"),
    ("API 对象级授权 BOLA", "api-security.md"),
    ("OAuth redirect_uri 校验", "oauth-pitfalls.md"),
    ("localStorage 存储 token", "sensitive-storage.md"),
    ("sourcemap 源码泄露 git 目录", "debug-artifacts.md"),
    ("JNDI 注入 log4j", "jndi-injection.md"),
    ("文件包含 LFI 伪协议", "file-inclusion.md"),
    ("Host 头注入密码重置", "host-header-injection.md"),
    ("Web 缓存投毒 unkeyed", "cache-poisoning.md"),
    ("账户接管攻击链", "account-takeover.md"),
]


@pytest.fixture(scope="module")
def retriever() -> HybridRetriever:
    corpus = load_corpus(settings.knowledge_dir)
    return HybridRetriever(
        provider=LocalHashingEmbeddingProvider(),
        store=InMemoryStore(),
        corpus=corpus,
    )


def test_knowledge_base_scale():
    """知识库规模验收：至少 50 篇文档、不少于 150 个分块。"""
    corpus = load_corpus(settings.knowledge_dir)
    sources = {c.source for c in corpus}
    assert len(sources) >= 50, f"知识文档仅 {len(sources)} 篇，需 ≥50"
    assert len(corpus) >= 150, f"分块仅 {len(corpus)} 个，需 ≥150"


def test_retrieval_quality_top1(retriever):
    """检索质量验收：基准查询 top-1 命中率 ≥ 85%。"""
    hits_total = 0
    misses = []
    for query, expected in BENCHMARK:
        hits = retriever.search_sync(query, top_k=1)
        hits_total += 1
        if not hits or hits[0].metadata["source"] != expected:
            misses.append((query, expected, hits[0].metadata["source"] if hits else None))
    accuracy = (hits_total - len(misses)) / hits_total
    assert accuracy >= 0.85, f"top-1 命中率仅 {accuracy:.2%}，未命中样例：{misses[:8]}"


def test_retrieval_quality_top3_contains_expected(retriever):
    """top-3 召回率验收：期望文档出现在前三的比例 ≥ 95%。"""
    misses = []
    for query, expected in BENCHMARK:
        hits = retriever.search_sync(query, top_k=3)
        sources = {h.metadata["source"] for h in hits}
        if expected not in sources:
            misses.append((query, expected, sources))
    recall = (len(BENCHMARK) - len(misses)) / len(BENCHMARK)
    assert recall >= 0.95, f"top-3 召回率仅 {recall:.2%}，未命中样例：{misses[:8]}"
