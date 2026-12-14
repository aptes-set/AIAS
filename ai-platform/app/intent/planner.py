"""Natural-language intent analysis and executable plan synthesis.

This is the "understand the request" layer in front of the pentest agent.  It
answers four questions before any tool runs:

1. What is this?            (CTF / pentest / audit / research / incident / Q&A)
2. What is the target?      (web / api / network / cloud / llm / binary / source)
3. What does success mean?  (flag / shell / proof / report / data)
4. What must not happen?    (no DoS, read-only, no brute force, scope limits)

The output plan is deterministic and reviewable in the UI; the operator can edit
budget/focus before execution.  LLM text is optional and never authoritative.
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from . import ctf as ctf_mod
from . import taxonomy

MODE_BUDGET = {
    "recon": {"requests": 40, "minutes": 10, "max_exploits": 1, "depth": "quick"},
    "quick": {"requests": 40, "minutes": 10, "max_exploits": 1, "depth": "quick"},
    "auto": {"requests": 120, "minutes": 30, "max_exploits": 3, "depth": "standard"},
    "standard": {"requests": 120, "minutes": 30, "max_exploits": 3, "depth": "standard"},
    "guided": {"requests": 200, "minutes": 60, "max_exploits": 5, "depth": "deep"},
    "deep": {"requests": 300, "minutes": 90, "max_exploits": 6, "depth": "deep"},
    "continuous": {"requests": 600, "minutes": 120, "max_exploits": 10, "depth": "deep"},
}

DEFAULT_FOCUS_BY_CATEGORY = {
    "web": ["auth", "sqli", "lfi", "upload", "rce"],
    "crypto": ["crypto"],
    "pwn": ["pwn"],
    "reverse": ["reverse"],
    "misc": ["stego", "forensics"],
    "forensics": ["forensics"],
    "blockchain": ["business"],
}

FOCUS_TO_CHECKS = {
    "idor": ["对象归属校验", "不可枚举 ID", "跨租户访问"],
    "sqli": ["参数化查询", "排序字段白名单"],
    "xss": ["上下文输出编码", "CSP"],
    "ssrf": ["出站白名单", "禁止跟随重定向", "阻断元数据地址"],
    "upload": ["后缀/内容类型/魔术字节", "上传目录不可执行"],
    "lfi": ["路径规范化", "白名单前缀"],
    "deserialization": ["禁止不可信反序列化", "类型白名单"],
    "jwt": ["算法固定", "密钥强度", "过期/撤销"],
    "oauth": ["redirect_uri 白名单", "state/PKCE"],
    "graphql": ["生产关闭 introspection", "查询深度限制"],
    "business": ["服务端重算金额", "幂等/并发锁", "状态机校验"],
    "auth": ["登录限速", "MFA", "会话固定"],
    "authz": ["服务端鉴权", "最小权限"],
    "info": ["错误页/备份/源码暴露"],
    "rce": ["危险函数", "命令参数化", "沙箱"],
    "cloud": ["RBAC 最小权限", "kubelet 匿名访问", "etcd 鉴权"],
    "llm": ["输入输出护栏", "工具调用策略", "训练数据隔离"],
    "crypto": ["算法/模式/密钥管理"],
    "pwn": ["内存安全", "保护开关"],
    "reverse": ["密钥硬编码", "校验强度"],
    "stego": ["文件元数据", "隐写检测"],
    "forensics": ["证据链", "时间线"],
}


def _target_type(text: str, targets: list[dict], ctf_category: str | None) -> str:
    hits = taxonomy.match_terms(text, taxonomy.TARGET_KEYWORDS)
    types = set(hits)
    if any(t["type"] in ("url",) for t in targets):
        types.add("web")
    if any(t["type"] in ("cidr", "ip") for t in targets) and "web" not in types:
        types.add("network")
    if any(t["type"] == "binary" for t in targets):
        types.add("binary")
    if any(t["type"] == "pcap" for t in targets):
        types.add("forensics")
    if ctf_category == "pwn":
        types.add("binary")
    if ctf_category == "web":
        types.add("web")
    # precedence: explicit specialisation over generic web
    for t in ("llm", "cloud", "network", "binary", "mobile", "api", "source", "web", "forensics"):
        if t in types:
            return t
    return "unknown"


def _task_type(text: str, is_ctf: bool) -> str:
    low = text.lower()
    if is_ctf:
        return "ctf"
    if any(k in low for k in ("0day", "0 day", "漏洞挖掘", "未知漏洞", "fuzz", "模糊测试", "漏洞研究")):
        return "research"
    if any(k in low for k in ("审计", "源码", "code review", "静态分析", "仓库")):
        return "audit"
    if any(k in low for k in ("应急", "取证", "事件", "溯源", "恶意样本")):
        return "incident"
    if any(k in low for k in ("怎么", "如何", "原理", "为什么", "是什么", "解释")):
        return "question"
    return "pentest"


def _depth(text: str, mode: str) -> str:
    budget = MODE_BUDGET.get(mode, MODE_BUDGET["auto"])
    for depth, words in taxonomy.DEPTH_WORDS.items():
        if any(w in text.lower() for w in words):
            return depth
    return budget["depth"]


def _focus(text: str, task_type: str, ctf_category: str) -> list[str]:
    hits = taxonomy.match_terms(text, taxonomy.FOCUS)
    focus = list(hits)
    if task_type == "ctf":
        for f in DEFAULT_FOCUS_BY_CATEGORY.get(ctf_category, []):
            if f not in focus:
                focus.append(f)
    if task_type == "research" and not focus:
        focus = ["sqli", "ssrf", "lfi", "upload", "business"]
    if not focus:
        focus = ["auth", "authz", "info", "business"]
    return focus[:8]


def _constraints(text: str) -> dict:
    hits = taxonomy.match_terms(text, taxonomy.CONSTRAINTS)
    out = {"no_dos": True, "read_only": False, "no_bruteforce": False,
           "authorized": "authorized" in hits, "time_limited": "time_limited" in hits,
           "no_third_party": "no_third_party" in hits, "destructive": "forbidden"}
    if "read_only" in hits:
        out["read_only"] = True
    if "no_bruteforce" in hits:
        out["no_bruteforce"] = True
    if "no_third_party" in hits:
        out["no_third_party"] = True
    return out


def _authorization(text: str) -> dict:
    m = re.search(
        r"(?:授权书|授权编号|授权码|authorization(?:\s*ref)?)[:：\s]*"
        r"([A-Za-z0-9][A-Za-z0-9_\-/]{2,})", text, re.I)
    return {"reference": m.group(1) if m else "", "explicit": bool(m)}


def _output_preference(low: str) -> str:
    if any(k in low for k in ("json", "机器可读")):
        return "json"
    if any(k in low for k in ("markdown", "md 报告", "md格式")):
        return "markdown"
    if "pdf" in low:
        return "pdf"
    if any(k in low for k in ("poc", "复现步骤", "复现脚本")):
        return "poc"
    if any(k in low for k in ("报告", "report")):
        return "report"
    return "answer"


def _risk_preference(low: str) -> str:
    if any(k in low for k in ("只读", "read_only", "read-only", "不要影响生产",
                              "保守", "谨慎", "no dos", "no_dos")):
        return "conservative"
    if any(k in low for k in ("激进", "全量", "深度测试", "尽力", "aggressive")):
        return "aggressive"
    return "balanced"


def _time_window(text: str) -> str:
    m = re.search(r"(\d{1,2}[:：]\d{2})\s*[-~到至]\s*(\d{1,2}[:：]\d{2})", text)
    if m:
        return f"{m.group(1)}-{m.group(2)}"
    if any(k in text for k in ("时间窗口", "维护窗口", "窗口期")):
        return "explicit"
    if any(k in text for k in ("今晚", "夜间", "非工作时间")):
        return "off-hours"
    return ""


def analyze_intent(text: str, *, target: str = "", mode: str = "auto",
                   max_exploits: int | None = None) -> dict[str, Any]:
    """Analyse a free-form request into a structured intent profile."""
    raw = (text or "").strip()
    combined = raw + " " + (target or "")
    low = combined.lower()

    ctf_hits = taxonomy.explicit_ctf_signals(raw)
    ctf_cls = ctf_mod.classify_ctf(combined)
    # No implicit CTF: "靶场/靶机/题目/challenge/附件" are ordinary pentest-lab
    # vocabulary.  CTF is only selected when the user explicitly says CTF/flag.
    is_ctf = bool(ctf_hits)
    target_type = _target_type(combined, taxonomy.detect_targets(combined), ctf_cls["category"] if is_ctf else "")
    task_type = _task_type(raw, is_ctf)
    ctf_category = ctf_cls["category"] if is_ctf else ""
    if task_type == "ctf" and ctf_category == "unknown":
        ctf_category = "web" if target_type in ("web", "api") else "misc"
        ctf_cls = {**ctf_cls, "category": ctf_category, "confidence": 40}

    budget = dict(MODE_BUDGET.get(mode, MODE_BUDGET["auto"]))
    budget["depth"] = _depth(combined, mode)
    if max_exploits:
        budget["max_exploits"] = max(1, min(10, int(max_exploits)))

    profile = {
        "raw": raw,
        "task_type": task_type,
        "target_type": target_type,
        "targets": taxonomy.detect_targets(combined),
        "ctf": ({
            "category": ctf_category,
            "confidence": ctf_cls["confidence"],
            "scores": ctf_cls["scores"],
            "signals": sorted(set(ctf_hits + ctf_cls["signals"])),
        } if task_type == "ctf" else None),
        "goals": taxonomy.detect_goal(combined),
        "focus": _focus(combined, task_type, ctf_category),
        "constraints": _constraints(combined),
        "authorization": _authorization(combined),
        "output": _output_preference(low),
        "risk_preference": _risk_preference(low),
        "window": _time_window(combined),
        "credentials": taxonomy.detect_credentials(combined),
        "budget": budget,
        "assumptions": [],
        "clarify": [],
    }
    profile["plan"] = build_plan(profile)
    profile["plan"]["plan_version"] = "1.0"
    profile["plan"]["plan_hash"] = plan_hash(profile["plan"])
    # S2-01：profile_ref 必须和**刚算出来的这份 plan** 绑定，所以在 plan_hash
    # 之后、explain 之前生成；同一 (text,target,mode) 永远得到同一份引用。
    profile["profile_ref"] = build_profile_ref(raw, target, mode, profile["plan"])
    profile["summary"] = explain(profile)
    _fill_gaps(profile)
    # P1 Step 7：结构化澄清（最多 3 个、按卡住执行的严重度排序）
    try:
        from app.intent.clarify import build_clarifications

        profile["clarifications"] = build_clarifications(profile, text=combined)
    except Exception:  # noqa: BLE001  澄清失败不能影响意图分析
        profile["clarifications"] = []
    return profile


def _fill_gaps(profile: dict) -> None:
    if not profile["targets"] and profile["task_type"] not in ("question",):
        profile["clarify"].append("未识别到目标：请提供 URL / IP / 源码路径 / 附件")
    if profile["task_type"] == "ctf" and not profile["ctf"]:
        profile["clarify"].append("这是 CTF 吗？请补充题目类别或附件类型")
    if profile["task_type"] == "pentest" and not profile["constraints"]["authorized"]:
        profile["clarify"].append("请确认已获得书面授权（平台会记录 authorizationRef）")
    if profile["target_type"] == "network" and not any(t["type"] == "cidr" for t in profile["targets"]):
        profile["assumptions"].append("网络目标未给出网段，默认只探测已列出的主机")


def explain(profile: dict) -> dict:
    """Human-readable Chinese summary for the UI."""
    tt = {"ctf": "CTF 解题", "pentest": "授权渗透测试", "audit": "源码安全审计",
          "research": "未知漏洞研究", "incident": "应急取证", "question": "技术问答"}.get(
        profile["task_type"], profile["task_type"])
    tgt = {"web": "Web/API", "api": "API", "network": "网络服务", "cloud": "云原生",
           "llm": "LLM 应用", "binary": "二进制程序", "mobile": "移动应用",
           "source": "源码", "forensics": "取证数据", "unknown": "未知目标"}.get(
        profile["target_type"], profile["target_type"])
    goals = "、".join({"flag": "拿到 flag", "shell": "获取 shell", "proof": "证明漏洞存在",
                       "report": "产出报告", "data": "获取数据", "persistence": "权限维持",
                       "assess": "评估风险"}.get(g, g) for g in profile["goals"])
    focus = "、".join(profile["focus"][:5])
    ctf_line = ""
    if profile["ctf"]:
        ctf_line = f"题目类型判断为 {profile['ctf']['category']}（置信度 {profile['ctf']['confidence']}%）。"
    constraints = []
    if profile["constraints"]["read_only"]:
        constraints.append("只读")
    if profile["constraints"]["no_bruteforce"]:
        constraints.append("不爆破")
    if profile["constraints"]["no_third_party"]:
        constraints.append("不碰第三方")
    cstr = ("；约束：" + "、".join(constraints)) if constraints else ""
    extras = []
    if profile.get("authorization", {}).get("reference"):
        extras.append("授权书 " + profile["authorization"]["reference"])
    if profile.get("window"):
        extras.append("窗口 " + profile["window"])
    if profile.get("output") not in (None, "", "answer"):
        extras.append("输出 " + profile["output"])
    if profile.get("risk_preference") not in (None, "", "balanced"):
        extras.append("风险偏好 " + profile["risk_preference"])
    estr = ("；" + "，".join(extras)) if extras else ""
    return {
        "headline": f"我理解：{tt} · {tgt} · 目标「{goals}」",
        "detail": f"{ctf_line}重点方向：{focus}；预算约 {profile['budget']['requests']} 次请求/"
                  f"{profile['budget']['minutes']} 分钟{cstr}{estr}。",
        "confidence": 88 if profile["targets"] else 55,
    }


def _phase(name: str, goal: str, steps: list[dict]) -> dict:
    return {"name": name, "goal": goal, "steps": steps}


def _step(action: str, why: str, tool: str = "内置", success: str = "", risk: str = "低") -> dict:
    return {"action": action, "why": why, "tool": tool, "success": success, "risk": risk}


def plan_hash(plan: dict) -> str:
    """计划指纹：批准时冻结，改计划必须重新审批。"""
    body = {k: v for k, v in (plan or {}).items() if k != "plan_hash"}
    raw = json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


# --------------------------------------------------------------------------- #
# S2-01：intent profile 引用 + intent 级预算切片
#
# analyze_intent 的返回值多两样确定性产物：
#   * ``profile_ref`` —— 这次意图分析的稳定引用（profile_id/plan_hash/version），
#     由 runtime/service._build_context 写进 ``TaskContext.profile_ref``；
#   * 预算切片 —— ``budget_slice``/``budget_slices`` 按 plan 的阶段（= intent 边界）
#     权重把**任务级总池**切成 intent 份额，写进 ``TaskContext.intent_budget``。
# 全部是纯函数：不读 env、不写盘、不用随机数，同样的入参永远同一份结果。
# --------------------------------------------------------------------------- #

# profile_ref.version：profile/plan 的**语义**变了就自增（老引用不会静默兼容新切片规则）。
INTENT_PROFILE_VERSION = "1.0"

# 总池 -> 维度上限的取值键顺序（与 app/runtime/worker.py 的 budgets()/续命写入对齐）。
_POOL_LIMIT_KEYS: dict[str, tuple[str, ...]] = {
    "tokens": ("tokens_limit", "max_tokens"),
    "steps": ("steps_limit", "max_steps"),
}


def intent_profile_id(text: str, target: str = "", mode: str = "auto") -> str:
    """profile_id = sha256(text|target|mode) 前 12 位：同一请求永远同一 id。"""
    seed = "|".join((str(text or "").strip(), str(target or "").strip(),
                     str(mode or "auto").strip()))
    return hashlib.sha256(seed.encode("utf-8")).hexdigest()[:12]


def build_profile_ref(text: str, target: str, mode: str, plan: dict) -> dict[str, Any]:
    """构造 profile_ref。

    写：只由 analyze_intent（同一个文件里）调用，绑定"刚生成的这份 plan"。
    读：TaskContext.profile_ref / 审计 / 前端 plan 面板 / 测试。
    至少含 ``profile_id`` / ``plan_hash`` / ``version``；其余是给人看的上下文。
    """
    body = plan if isinstance(plan, dict) else {}
    phases = body.get("phases") or []
    return {
        "profile_id": intent_profile_id(text, target, mode),
        "plan_hash": str(body.get("plan_hash") or plan_hash(body)),
        "version": INTENT_PROFILE_VERSION,
        "mode": str(body.get("mode") or ""),
        "plan_version": str(body.get("plan_version") or ""),
        "intent_count": len(phases),
        "intent_names": [str(p.get("name") or f"phase-{i + 1}") for i, p in enumerate(phases)],
    }


def _pool_limit(total_budget: dict[str, Any], kind: str) -> int:
    """总池某个维度的上限；没给/非法 → 0（没有额度可切，不凭空造额度）。"""
    data = total_budget if isinstance(total_budget, dict) else {}
    for key in _POOL_LIMIT_KEYS.get(kind, ()):
        if key not in data or data[key] is None:
            continue
        try:
            return max(0, int(data[key]))
        except (TypeError, ValueError):
            return 0
    return 0


def _phase_weights(plan: dict) -> list[float]:
    """按阶段步骤数给权重（>=1）：步骤多的阶段确实要花更多额度。"""
    phases = (plan or {}).get("phases") or []
    weights = [float(max(1, len(p.get("steps") or []))) for p in phases if isinstance(p, dict)]
    return weights or [1.0]


def _split_pool(total: int, weights: list[float]) -> list[int]:
    """最大余数法把 int 池按权重切开：``sum(结果) <= total`` 且每份 >= 0。"""
    count = len(weights)
    if count == 0 or total <= 0:
        return [0] * count
    weight_sum = sum(weights) or float(count)
    raw = [total * w / weight_sum for w in weights]
    shares = [int(x) for x in raw]
    rest = total - sum(shares)
    # 余数按小数部分从大到小补；同余数时靠前的阶段优先（保证确定性、可测）。
    order = sorted(range(count), key=lambda i: (raw[i] - shares[i], -i), reverse=True)
    for i in order[:rest]:
        shares[i] += 1
    return shares


def budget_slices(profile: dict, total_budget: dict[str, Any]) -> list[dict[str, Any]]:
    """把任务总池按 plan 阶段（= intent）权重切成**全部** intent 的切片。

    纯函数：同样的 (profile, total_budget) 永远同一份切片；每条切片的
    ``tokens_limit``/``steps_limit`` 之和 <= 对应的总池上限，所以每一条都能被
    ``TaskContext(intent_budget=...)`` 直接吃下（见 models 的池上限校验）。
    """
    body = profile if isinstance(profile, dict) else {}
    plan = body.get("plan") or {}
    ref = dict(body.get("profile_ref") or {})
    if not ref.get("profile_id"):
        # 允许只传 plan 调用的场景（例如 LLM merge 后重建 plan）：仍然给出可审计的引用。
        ref = build_profile_ref(str(body.get("raw") or ""), "", "auto", plan)
    weights = _phase_weights(plan)
    phases = plan.get("phases") or [{} for _ in weights]
    token_pool = _pool_limit(total_budget, "tokens")
    step_pool = _pool_limit(total_budget, "steps")
    tokens = _split_pool(token_pool, weights)
    steps = _split_pool(step_pool, weights)
    # plan 自带 plan_hash 时以它为准（切片描述的是这份 plan），否则退回 profile_ref。
    plan_hash_value = str(plan.get("plan_hash") or ref.get("plan_hash") or "")
    out: list[dict[str, Any]] = []
    for index, weight in enumerate(weights):
        phase = phases[index] if index < len(phases) else {}
        name = str(phase.get("name") or f"phase-{index + 1}")
        out.append({
            "intent_id": f"{ref.get('profile_id') or 'unknown'}:{index}:{name}",
            "intent": name,
            "goal": str(phase.get("goal") or ""),
            "index": index,
            "weight": round(weight, 4),
            "tokens_limit": tokens[index],
            "steps_limit": steps[index],
            "tokens_spent": 0,
            "steps_spent": 0,
            "pool_tokens": token_pool,
            "pool_steps": step_pool,
            "profile_id": str(ref.get("profile_id") or ""),
            "plan_hash": plan_hash_value,
            "version": str(ref.get("version") or INTENT_PROFILE_VERSION),
        })
    return out


def budget_slice(profile: dict, total_budget: dict[str, Any], *,
                 index: int = 0) -> dict[str, Any]:
    """取第 ``index`` 个 intent 的预算切片（默认首个 = 本次 step 正在跑的 intent）。

    ``_phase_weights`` 保证至少一个阶段（无 plan 时退化为单阶段），所以这里总能
    返回一条结构完整的切片；index 越界时夹到边界，不会抛 IndexError 打断 step。
    """
    slices = budget_slices(profile, total_budget)
    return dict(slices[max(0, min(int(index), len(slices) - 1))])


def build_plan(profile: dict) -> dict:
    task = profile["task_type"]
    focus = profile["focus"]
    category = (profile.get("ctf") or {}).get("category", "")
    budget = profile["budget"]

    if task == "ctf":
        pb = ctf_mod.playbook(category)
        techniques = pb["techniques"]
        # prioritise techniques matching the detected focus
        focus_terms = {
            "sqli": "SQL", "xss": "XSS", "ssrf": "SSRF", "upload": "上传", "lfi": "文件",
            "deserialization": "反序列化", "jwt": "认证", "business": "业务", "info": "泄露",
            "rce": "命令", "crypto": "RSA", "pwn": "栈", "reverse": "反编译", "stego": "隐写",
            "forensics": "流量",
        }
        wanted = " ".join(focus_terms.get(f, f) for f in focus).lower()
        techniques = sorted(techniques, key=lambda t: 0 if any(
            w and w in (t["name"] + t["when"]).lower() for w in wanted.split()) else 1)
        chosen = techniques[:4]
        phases = [
            _phase("定性", "确认题目类别、附件与成功判据", [
                _step(f"识别为 {category} 题，检查附件/源码/URL", "类别决定后续工具链", "intent+file",
                      "类别与附件确认", "无"),
                _step("提取题面线索（flag 格式、提示、附件类型）", "避免漏掉提示", "文本分析",
                      "列出 3 条以上线索", "无"),
                _step("建立成功判据（flag 位置/回显通道）", "防止无目标枚举", "人工",
                      "明确 flag 可能位置", "无"),
            ]),
            _phase("侦察", pb["summary"], [
                _step(a, "缩小攻击面", "按需", "得到入口/指纹/参数清单", "低")
                for a in pb["first_steps"]
            ]),
            _phase("验证与利用", "按优先级验证假设，拿到 flag", [
                _step(f"{t['name']}：{'；'.join(t['actions'])}", t["when"],
                      "、".join(t["tools"]), t["success"], "中")
                for t in chosen
            ]),
            _phase("取证与复盘", "固化证据、写 writeup", [
                _step("记录完整请求/响应与最小复现", "证据链可复现", "平台证据库",
                      "一条命令可复现", "无"),
                _step("检查 flag 常见位置：" + "；".join(pb["flag_locations"][:3]),
                      "避免拿到 shell 却找不到 flag", "内置", "拿到 flag", "低"),
                _step("输出 writeup：入口→原理→利用→修复", "沉淀经验", "报告", "可读报告", "无"),
            ]),
        ]
        return {
            "mode": "ctf",
            "category": category,
            "summary": pb["summary"],
            "phases": phases,
            "tools": sorted({tool for t in techniques for tool in t["tools"]}),
            "flag_locations": pb["flag_locations"],
            "pitfalls": pb["pitfalls"],
            "stop_conditions": ["拿到 flag", "预算耗尽", "连续 2 个阶段无新信号", "触发 WAF 封禁风险"],
            "checks": [c for f in focus for c in FOCUS_TO_CHECKS.get(f, [])][:10],
            "budget": budget,
        }

    if task == "research":
        return {
            "mode": "research",
            "summary": "未知漏洞研究：从攻击面与代码差异生成假设，用差分 oracle 确认，再串攻击链。",
            "phases": [
                _phase("攻击面", "把目标变成可枚举的入口/参数", [
                    _step("抓取 HTML/JS/OpenAPI，建立端点与参数清单", "没有攻击面就无法定向挖掘", "research.surface",
                          "≥1 个高价值参数", "低"),
                    _step("按语义给参数打标（id/file/url/template/business）", "决定变异族", "research.surface",
                          "高价值参数有明确类别", "无"),
                ]),
                _phase("假设生成", "静态与差分给出可验证假设", [
                    _step("对源码做 source→sink 污点分析", "定位真实危险汇点", "research.taint",
                          "得到未消毒流", "无"),
                    _step("对补丁做差分，找删除的危险模式+新增防护", "无 CVE 也能定位旧版本漏洞", "research.patchdiff",
                          "得到 fixed_vuln 候选", "无"),
                    _step("按参数语义生成定向变异", "避免通用字典噪音", "research.fuzz",
                          "生成去重探针计划", "无"),
                ]),
                _phase("动态确认", "用基线+差分 oracle 证明影响", [
                    _step("采集基线（同一参数 benign 值）", "没有基线就没有差分", "research.campaign",
                          "基线稳定", "低"),
                    _step("发送变异并比较状态/长度/报错/延时/反射", "发现未知行为", "research.oracle",
                          "出现可解释异常", "中"),
                    _step("重复+对照确认，排除随机/控制组异常", "降低误报", "research.campaign",
                          "≥2/3 复现且对照正常", "中"),
                ]),
                _phase("链与报告", "把单点升级为影响", [
                    _step("按能力图串链（读文件→凭据→后台→RCE）", "单点漏洞价值有限", "research.chain",
                          "得到 2 步以上链或明确缺口", "低"),
                    _step("输出可复现证据与修复建议", "研究结果要可交付", "报告", "报告+最小复现", "无"),
                ]),
            ],
            "tools": ["research.surface", "research.taint", "research.patchdiff", "research.fuzz",
                      "research.oracle", "research.chain", "nuclei", "sqlmap"],
            "stop_conditions": ["预算耗尽", "确认 3 个以上高置信发现", "连续 30 次探针无异常"],
            "checks": ["输入校验", "危险汇点", "权限边界", "补丁回归"],
            "budget": budget,
        }

    if task == "audit":
        return {
            "mode": "audit",
            "summary": "源码审计：先画数据流，再看认证/授权/危险函数，最后用补丁差分交叉验证。",
            "phases": [
                _phase("建模", "识别入口、信任边界与危险汇点", [
                    _step("枚举路由/控制器/参数", "确定攻击面", "research.surface", "端点清单", "无"),
                    _step("标记 source/sink/sanitizer", "确定可污染路径", "research.taint", "污点流", "无"),
                ]),
                _phase("审计", "按风险排序人工确认", [
                    _step("SQL/命令/文件/反序列化/SSRF 汇点逐条确认", "自动化只给线索", "人工+taint",
                          "确认或排除", "无"),
                    _step("认证/授权/会话/加密实现", "逻辑漏洞常在这里", "人工", "权限矩阵", "无"),
                ]),
                _phase("验证", "用最小 PoC 证明", [
                    _step("对高置信流构造只读 PoC", "避免误报", "research.campaign", "可复现", "中"),
                    _step("对比历史补丁找回归", "发现静默修复/回归", "research.patchdiff", "候选清单", "无"),
                ]),
            ],
            "tools": ["research.surface", "research.taint", "research.patchdiff", "semgrep"],
            "stop_conditions": ["高风险汇点全部确认/排除", "预算耗尽"],
            "checks": ["污点流", "认证授权", "危险函数", "依赖 CVE"],
            "budget": budget,
        }

    if task == "incident":
        return {
            "mode": "incident",
            "summary": "应急取证：先保全证据，再建时间线，最后定位入口与影响面。",
            "phases": [
                _phase("保全", "固定证据，避免污染", [
                    _step("计算哈希并只读挂载/复制", "证据链要求", "sha256sum", "哈希记录", "无"),
                    _step("收集日志/流量/内存/磁盘", "覆盖面决定结论", "内置", "证据清单", "无"),
                ]),
                _phase("分析", "时间线与 IOC", [
                    _step("建立时间线并关联账号/进程/网络", "还原攻击链", "tshark/volatility", "时间线", "低"),
                    _step("提取 IOC 与影响资产", "决定处置范围", "内置", "IOC 列表", "无"),
                ]),
                _phase("处置", "遏制与复盘", [
                    _step("给出隔离/改密/补丁建议", "止血", "人工", "处置清单", "中"),
                ]),
            ],
            "tools": ["tshark", "volatility", "sha256sum"],
            "stop_conditions": ["时间线闭合", "影响面确认"],
            "checks": ["证据完整性", "时间线", "IOC"],
            "budget": budget,
        }

    if task == "question":
        return {
            "mode": "question",
            "summary": "这是知识/原理问题：直接解释并给出可验证的实验，不主动扫描。",
            "phases": [_phase("解答", "解释原理与边界", [
                _step("给出简明结论与适用条件", "先回答核心问题", "知识库", "用户可理解", "无"),
                _step("给出最小可验证实验/命令", "避免空谈", "内置", "可复现", "无"),
            ])],
            "tools": [], "stop_conditions": ["问题已回答"],
            "checks": [], "budget": budget,
        }

    # default: authorized pentest
    return {
        "mode": "pentest",
        "summary": "授权渗透：先范围与攻击面，再按高价值假设验证，最后串链与报告。",
        "phases": [
            _phase("授权与范围", "确认允许的目标、时间窗与禁止动作", [
                _step("登记授权凭证与 allowlist", "越界即事故", "平台", "授权记录", "无"),
                _step("确认禁止动作（DoS/写入/爆破）", "保护生产", "人工", "约束清单", "无"),
            ]),
            _phase("攻击面", "指纹、入口、参数", [
                _step("资产发现与指纹（标题/证书/框架/版本）", "决定测试方向", "nmap/nuclei", "指纹清单", "低"),
                _step("爬取与 JS/接口提取，建立参数语义", "找到高价值入口", "research.surface", "端点/参数", "低"),
            ]),
            _phase("验证", "按 focus 逐项验证", [
                _step(f"验证 {f}：{', '.join(FOCUS_TO_CHECKS.get(f, [])[:2])}",
                      "高价值假设优先", "内置+research", "确认/排除", "中")
                for f in focus[:5]
            ]),
            _phase("利用链与报告", "证明影响并交付", [
                _step("组合 confirmed finding 成攻击链", "单点不等于影响", "research.chain", "链路/缺口", "低"),
                _step("输出报告、证据与修复优先级", "可交付", "报告", "报告", "无"),
            ]),
        ],
        "tools": ["nuclei", "sqlmap", "nikto", "research.surface", "research.taint", "research.chain"],
        "stop_conditions": ["预算耗尽", "用户停止", "目标不可达", "触发授权约束"],
        "checks": [c for f in focus for c in FOCUS_TO_CHECKS.get(f, [])][:12],
        "budget": budget,
    }
