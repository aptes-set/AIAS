"""Intent taxonomy: targets, goals, vulnerability focus and constraints.

Kept as data so it is easy to extend and to unit-test.  Chinese and English
terms coexist because operators mix them ("这个接口有没有 IDOR").
"""
from __future__ import annotations

import re

# ---------------------------------------------------------------------------
# Targets
# ---------------------------------------------------------------------------
URL_RE = re.compile(r"https?://[^\s，。；;、'\"<>]+", re.I)
CIDR_RE = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}/\d{1,2}\b")
IP_RE = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
DOMAIN_RE = re.compile(r"\b(?:[a-z0-9-]+\.)+(?:com|cn|net|org|io|dev|local|internal|test)\b", re.I)
REPO_RE = re.compile(r"(?:[A-Za-z]:\\|\./|/)[\w\-./\\]+|[\w\-]+\.(?:zip|tar\.gz|tgz|git)\b", re.I)
BINARY_RE = re.compile(r"[\w\-]+\.(?:exe|elf|so|dll|apk|pyc|class|jar|bin|out)\b", re.I)
PCAP_RE = re.compile(r"[\w\-]+\.(?:pcap|pcapng|cap)\b", re.I)
IMAGE_RE = re.compile(r"[\w\-]+\.(?:png|jpg|jpeg|gif|bmp|wav|mp3|zip|rar|7z)\b", re.I)

TARGET_KEYWORDS = {
    "web": ["网站", "web", "网页", "登录页", "前端", "后台", "http", "域名", "url", "接口", "api"],
    "api": ["api", "接口", "rest", "graphql", "openapi", "swagger", "json"],
    "network": ["内网", "网段", "主机", "端口", "rdp", "smb", "winrm", "mssql", "ssh", "服务", "局域网", "cidr"],
    "cloud": ["k8s", "kubernetes", "容器", "云", "docker", "集群", "rbac", "kubelet", "etcd", "云原生"],
    "llm": ["大模型", "llm", "提示词", "prompt", "越狱", "jailbreak", "ai 安全", "模型", "agent"],
    "binary": ["二进制", "pwn", "栈溢出", "堆", "rop", "shellcode", "elf", "exe", "漏洞利用"],
    "mobile": ["apk", "安卓", "android", "ios", "app", "移动端"],
    "source": ["源码", "代码审计", "仓库", "repo", "code review", "静态分析"],
}

# ---------------------------------------------------------------------------
# Vulnerability focus
# ---------------------------------------------------------------------------
FOCUS = {
    "idor": ["越权", "idor", "水平越权", "垂直越权", "对象引用", "遍历 id", "别人的订单"],
    "sqli": ["sql 注入", "sql注入", "sqli", "注入点", "数据库注入"],
    "xss": ["xss", "跨站", "脚本注入"],
    "ssrf": ["ssrf", "服务端请求", "内网探测", "url 参数"],
    "upload": ["上传", "webshell", "文件上传"],
    "lfi": ["lfi", "文件包含", "路径穿越", "任意文件读取", "目录穿越", "traversal"],
    "deserialization": ["反序列化", "deserial", "pickle", "ysoserial"],
    "jwt": ["jwt", "令牌", "token 伪造", "alg=none"],
    "oauth": ["oauth", "授权码", "redirect_uri", "openid"],
    "graphql": ["graphql", "introspection", "内省"],
    "business": ["业务逻辑", "逻辑漏洞", "支付", "优惠券", "金额", "并发", "竞态", "race", "状态机"],
    "auth": ["认证", "登录", "爆破", "弱口令", "密码", "mfa", "验证码"],
    "authz": ["授权", "权限", "rbac", "未授权", "管理员", "authz"],
    "info": ["信息泄露", "敏感信息", "源码泄露", "备份", ".git", "swagger"],
    "rce": ["rce", "命令执行", "代码执行", "getshell", "拿 shell", "shell"],
    "cloud": ["容器逃逸", "k8s", "rbac", "kubelet", "etcd", "云凭证", "metadata"],
    "llm": ["提示词注入", "越狱", "jailbreak", "prompt injection", "训练数据", "护栏"],
    "crypto": ["rsa", "aes", "xor", "密码学", "加密", "签名", "hash", "维吉尼亚", "base64"],
    "pwn": ["栈溢出", "格式化字符串", "uaf", "堆溢出", "ret2libc", "rop"],
    "reverse": ["逆向", "反编译", "脱壳", "混淆", "jadx", "ida"],
    "stego": ["隐写", "stego", "图片", "音频", "盲水印", "lsb"],
    "forensics": ["取证", "流量分析", "pcap", "内存镜像", "磁盘", "日志分析", "forensics"],
}

# ---------------------------------------------------------------------------
# CTF categories
# ---------------------------------------------------------------------------
CTF_KEYWORDS = {
    "web": ["web", "网站", "sql", "xss", "ssrf", "上传", "反序列化", "jwt", "php", "flask",
            "spring", "node", "登录", "后台", "接口", "源码", "rce", "lfi", "ssti"],
    "pwn": ["pwn", "栈", "堆", "rop", "shellcode", "溢出", "格式化字符串", "uaf", "libc",
            "canary", "nx", "pie", "elf"],
    "crypto": ["crypto", "rsa", "aes", "des", "xor", "ecc", "格", "lattice", "哈希", "签名",
               "维吉尼亚", "凯撒", "base64", "摩斯", "密码"],
    "reverse": ["reverse", "逆向", "反编译", "ida", "ghidra", "jadx", "apk", "pyc", "混淆",
                "脱壳", "keygen", "crackme"],
    "misc": ["misc", "杂项", "隐写", "stego", "图片", "音频", "压缩包", "zip", "流量",
             "pcap", "取证", "签到", "编码"],
    "forensics": ["forensics", "取证", "内存", "磁盘", "日志", "事件响应", "ioc"],
    "blockchain": ["区块链", "solidity", "合约", "以太坊", "reentrancy", "web3"],
}

CTF_SIGNALS = ["ctf", "capture the flag", "flag", "夺旗", "解题", "writeup",
               "签到题", "awd"]

# Explicit negations win over any keyword above.  A normal authorized assessment
# often mentions a "靶场/靶机/题目/附件"; those words alone must NOT make it CTF.
CTF_NEGATIONS = (
    "不是ctf", "不是 ctf", "并非ctf", "并非 ctf", "不算ctf", "不算 ctf",
    "非ctf", "非 ctf", "not ctf", "not a ctf",
    "不是夺旗", "非夺旗", "不做ctf", "不做 ctf",
)


def explicit_ctf_signals(text: str) -> list[str]:
    """Return CTF keywords only when the user explicitly asked for CTF.

    Deliberately excludes 靶场/靶机/题目/挑战/附件/比赛: these are commonly
    used by authorized pentest labs and were the source of false CTF routing.
    """
    low = (text or "").lower()
    if any(neg in low for neg in CTF_NEGATIONS):
        return []
    return [signal for signal in CTF_SIGNALS if signal in low]


GOAL_PATTERNS = [
    ("flag", ["flag", "拿 flag", "拿flag", "夺旗", "get flag", "找 flag"]),
    ("shell", ["getshell", "拿 shell", "get shell", "反弹 shell", "命令执行", "rce"]),
    ("proof", ["证明", "验证", "复现", "poc", "证据", "确认是否存在"]),
    ("report", ["报告", "writeup", "文档", "汇报", "交付"]),
    ("data", ["数据", "导出", "拖库", "读取", "泄露"]),
    ("persistence", ["权限维持", "持久化", "后门"]),
]

CONSTRAINTS = {
    "no_dos": ["不要 dos", "禁止 dos", "不要压测", "避免破坏", "不破坏", "不要破坏", "非破坏"],
    "read_only": ["只读", "不要写入", "不要修改", "只检测", "仅检测", "不落地"],
    "no_bruteforce": ["不要爆破", "禁止爆破", "不爆破", "避免锁定"],
    "authorized": ["已授权", "有授权", "授权测试", "授权的"],
    "time_limited": ["30 分钟", "一小时", "1 小时", "快速", "尽快", "时间有限"],
    "no_third_party": ["不要打第三方", "仅目标", "只测目标", "不要横向"],
}

CRED_RE = re.compile(
    r"(?:账号|用户名|user(?:name)?|账号名)\s*[:：=]?\s*([\w.@-]{2,64})"
    r"[\s,，/]+(?:密码|口令|pass(?:word)?)\s*[:：=]?\s*([^\s,，。;；]{3,128})", re.I)
CRED_PAIR_RE = re.compile(r"\b([\w.@-]{2,64})\s*[/:：]\s*([^\s,，。;；]{4,128})\b")

DEPTH_WORDS = {
    "quick": ["快速", "简单看看", "初筛", "quick", "30 分钟", "半小时"],
    "deep": ["深入", "彻底", "完整", "全面", "深度", "deep", "穷尽", "2 小时"],
}


def match_terms(text: str, table: dict[str, list[str]]) -> dict[str, list[str]]:
    low = text.lower()
    hits: dict[str, list[str]] = {}
    for key, terms in table.items():
        found = [t for t in terms if t.lower() in low]
        if found:
            hits[key] = found
    return hits


def detect_targets(text: str) -> list[dict]:
    out: list[dict] = []
    seen: set[str] = set()
    for m in URL_RE.finditer(text):
        v = m.group(0).rstrip(".,;)")
        if v not in seen:
            seen.add(v)
            out.append({"value": v, "type": "url"})
    for m in CIDR_RE.finditer(text):
        if m.group(0) not in seen:
            seen.add(m.group(0))
            out.append({"value": m.group(0), "type": "cidr"})
    for m in IP_RE.finditer(text):
        if m.group(0) not in seen and not CIDR_RE.search(m.group(0)):
            seen.add(m.group(0))
            out.append({"value": m.group(0), "type": "ip"})
    for m in DOMAIN_RE.finditer(text):
        if m.group(0) not in seen and not URL_RE.search(m.group(0)):
            seen.add(m.group(0))
            out.append({"value": m.group(0), "type": "domain"})
    for m in BINARY_RE.finditer(text):
        if m.group(0) not in seen:
            seen.add(m.group(0))
            out.append({"value": m.group(0), "type": "binary"})
    for m in PCAP_RE.finditer(text):
        if m.group(0) not in seen:
            seen.add(m.group(0))
            out.append({"value": m.group(0), "type": "pcap"})
    return out[:12]


def detect_credentials(text: str) -> list[dict]:
    out: list[dict] = []
    for m in CRED_RE.finditer(text):
        out.append({"username": m.group(1), "password": m.group(2)})
    if not out:
        for m in CRED_PAIR_RE.finditer(text):
            u, p = m.group(1), m.group(2)
            if u.lower() in ("http", "https", "cve", "cwe"):
                continue
            if len(p) >= 4 and not p.isdigit():
                out.append({"username": u, "password": p})
                break
    return out[:5]


def detect_goal(text: str) -> list[str]:
    low = text.lower()
    goals = [name for name, terms in GOAL_PATTERNS if any(t in low for t in terms)]
    return goals or ["assess"]


# ---------------------------------------------------------------------------
# S1-02: attack-surface stages (capability -> stage -> ROE action family)
#
# 三层结构，每层只回答一个问题：
#
#   34 个 capability  ——"模型能做的最小动作单位是什么"（tool_router.CAPABILITY_RULES）
#   10 个阶段 stage   ——"这一步落在攻击面的哪一段"（本文件的 CAPABILITY_FAMILY_STAGES）
#    3 个 ROE 动作族  ——"这个动作在交战规则里算不算动手、动的是谁"（roe_gate）
#
# 34→10 的字典（tool_router.CAPABILITY_FAMILY）放在 runtime 侧，因为门禁脚本用
# ast.literal_eval 从那个文件读它；这里放"顺序表 + 查询函数"，调用方（路由审计、
# ROE 前置判定、证据覆盖统计）只需要阶段，不需要知道 34 键字典长什么样。
# 反向 import 用函数内延迟导入：app.intent 与 app.runtime 在 import 期互不拉扯。
# ---------------------------------------------------------------------------
CAPABILITY_FAMILY_STAGES: tuple[str, ...] = (
    # 顺序 = 攻击面推进顺序，不是字母序；不要按字母重排。
    "recon",     # 侦察
    "auth",      # 认证
    "authz",     # 授权
    "input",     # 输入面
    "state",     # 状态面（业务逻辑/并发）
    "infra",     # 基础设施面（网络/AD/云/工控/端点）
    "oob",       # 带外回连通道
    "analysis",  # 分析面（密码学/二进制/取证/链上/CTF/隐私）
    "tool",      # 工具化兜底（找工具/写脚本）
    "report",    # 报告（PoC 固化）
)

#: 阶段 → ROE 动作族。取值是 app.engagement.roe_gate 的三个常量
#: (FAMILY_CONSTRUCT / FAMILY_LOGIC / FAMILY_AUTHZ)。这里写字符串而不 import 那个
#: 模块，是为了让 taxonomy 保持"只有标准库依赖"；一致性由
#: tests/test_capability_family.py 直接拿 roe_gate.FAMILY_* 对比，漂移会被钉住。
STAGE_ROE_FAMILY: dict[str, str] = {
    # 构造请求/构造状态的动作，在 ROE 里都是 construct
    "recon": "construct",     # 探测=发请求
    "auth": "construct",      # 登录/拿 token 造的是会话（session_create 在 roe 也是 construct）
    "input": "construct",     # 注入=造 payload 发出去
    "infra": "construct",     # 横向/协议探测=造请求
    "oob": "construct",       # 起带外通道=造请求
    "analysis": "construct",  # 分析面经 execute_code 跑本地工具
    "tool": "construct",      # 找工具/写脚本同样经 execute_code
    "report": "construct",    # PoC 复现=再发一次请求
    # 另外两族是"动到别人身份/状态"的专门语义
    "authz": "authz",         # 换身份、比权限：ROE 的 authz 族
    "state": "logic",         # 业务状态机与参数变异：ROE 的 logic 族
}

#: FOCUS 键 → 承载它的 capability（一对多）。可达性不是装饰：FOCUS 命中了却没有任何
#: capability 能承载，路由层就永远拿不到该意图的先验，只能靠语义分瞎猜。
#: 没有独立 capability 的 FOCUS 键（目前只有 stego）走 tool_router.FOCUS_EXEMPT，
#: 两个集合必须互斥且并集等于 FOCUS 的键集。
FOCUS_CAPABILITY: dict[str, tuple[str, ...]] = {
    "idor": ("authz.idor",),
    "sqli": ("web.sqli",),
    "xss": ("web.xss",),
    "ssrf": ("web.ssrf",),          # ssrf 是输入面：请求被送进目标解析器
    "upload": ("web.upload",),
    "lfi": ("web.lfi",),
    "deserialization": ("web.deserialization",),
    "jwt": ("auth.jwt",),
    "oauth": ("auth.oauth",),
    # graphql 无独立 capability：主要发现面是对象级授权遍历（authz.idor），
    # 次要面是从 schema/内省里抠接口（recon.js 的 endpoint/extract 规则）。
    "graphql": ("authz.idor", "recon.js"),
    "business": ("business.logic", "business.race"),
    "auth": ("auth.login",),
    "authz": ("authz.bfla", "authz.idor"),
    # 信息泄露：源码/bundle/接口（recon.js）+ 敏感数据暴露（privacy.scan）
    "info": ("recon.js", "privacy.scan"),
    "rce": ("web.command_injection",),
    "cloud": ("cloud.aws", "cloud.k8s"),
    # 提示词注入无独立 capability：与命令注入同属"输入注入 → 指令执行"路径
    "llm": ("web.command_injection",),
    "crypto": ("crypto.attack",),
    "pwn": ("binary.exploit",),
    # 逆向服务于二进制分析与样本取证
    "reverse": ("binary.exploit", "forensics.evidence"),
    "forensics": ("forensics.evidence",),
}

#: tool_router.CAPABILITY_FAMILY 的进程内缓存（延迟导入，避免 import 环）。
_FAMILY_CACHE: dict[str, str] | None = None


def _capability_family() -> dict[str, str]:
    """拿到 34 键的 capability → 阶段字典（唯一真相在 runtime.tool_router）。"""
    global _FAMILY_CACHE
    if _FAMILY_CACHE is None:
        from ..runtime.tool_router import CAPABILITY_FAMILY

        _FAMILY_CACHE = dict(CAPABILITY_FAMILY)
    return _FAMILY_CACHE


def family_of(capability: str) -> str:
    """capability → 攻击面阶段；未登记的能力返回空串（不猜阶段）。

    反例边界：``family_of("web.not_a_capability") == ""``；
    ``family_of("input") == ""``——阶段名不是能力名，两个命名空间不混用。
    """
    return _capability_family().get(str(capability or "").strip(), "")


def require_stage(stage: str) -> str:
    """校验阶段名：合法原样返回，非法抛 ValueError。

    为什么不静默返回空串：写错族名会悄悄把一批能力从统计里漏掉，报错更安全。
    """
    name = str(stage or "").strip()
    if name not in CAPABILITY_FAMILY_STAGES:
        raise ValueError(f"unknown capability family stage: {stage!r}")
    return name


def roe_family(capability: str) -> str:
    """capability 或阶段 → ROE 动作族（construct/logic/authz）；未知返回空串。

    接受两种入参是有意的：路由层手上有 capability，证据/授权层手上有阶段，
    两边都要能直接问"这动作在 ROE 里算哪族"，不必在调用点各写一遍转换。

        roe_family("web.sqli") == "construct"    # 能力名 → 阶段 input → construct
        roe_family("state") == "logic"           # 阶段名直接用
        roe_family("bogus") == ""                # 未知：空串，不兜底
    """
    name = str(capability or "").strip()
    stage = name if name in CAPABILITY_FAMILY_STAGES else family_of(name)
    if not stage:
        return ""
    return STAGE_ROE_FAMILY.get(stage, "")

