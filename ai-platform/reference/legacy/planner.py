"""
Agent Planner：LLM Function Calling 主循环。

工作模式：
1. 接收 seed_url + 用户意图 + 模式（auto / guided）
2. 循环：LLM 决策 → 执行 tool → 结果回填 → 再决策
3. 通过 SSE 事件流实时输出（thinking / tool_call / tool_result / report）
4. 支持用户在流式过程中插入指令（通过 intervene queue）

用户干预：
- 通过 agent_id 关联到 asyncio.Queue
- 每轮 LLM 决策前，非阻塞取一次队列，有消息就 append 一条 user 消息
- 用户消息格式：{"role": "user", "content": "[用户干预] ..."}
"""
from __future__ import annotations

import asyncio
import hashlib
import itertools
import json
import logging
import re
import time
import uuid
from typing import AsyncGenerator

from app.agent.tools import ALL_TOOLS
from app.agent.executor import execute_tool
from app.llm import llm

logger = logging.getLogger(__name__)


# 步数预算分档（0 = 无上限，靠 no-progress + time-limit 兜底）
MAX_STEPS_BY_MODE = {
    "recon":      0,     # 0 = 无上限
    "auto":       0,     # 0 = 无上限
    "guided":     0,
    "deep":       0,
    "continuous": 0,
}
NO_PROGRESS_LIMIT = 0
DEFAULT_TIME_BUDGET = 0
CONTINUOUS_TIME_BUDGET = 0

MAX_TOOL_RESULT = 32000  # 源码/JS/HAR 需要进入上下文；事件层仍会单独截断

# P4：首轮只给 LLM 最相关的能力；其余通过 tool_search 渐进发现，避免 80+ schema 淹没决策。
CORE_TOOL_NAMES = {
    "tool_search", "browser_capture", "crawl_website", "fetch_js_content",
    "http_request", "execute_code", "decode_js_strings", "decode_base64",
    "analyze_js", "analyze_crypto", "analyze_dataflow", "analyze_dev_mindset",
    "analyze_psychology", "evidence_get", "search_knowledge",
    "cve_search", "cve_get", "cpe_search", "kev_lookup", "epss_lookup",
    "web_search", "advisory_search", "exploit_search", "community_search",
    "tree_update",
    "attack_chain_build", "finding_create",
    "session_create", "session_switch", "mutate_compare",
    "ctf_login", "ctf_list_challenges", "ctf_download_attachment",
    "ctf_submit_flag", "ctf_dasctf_submit",
    # P6：盲漏洞必须能拿到回连通道；P12-A：认证/授权感知是首轮就该在手里的能力
    "oob_probe", "oob_poll",
    "graphql_schema_dump", "jwt_inspect", "jwt_forge", "oauth_flow_map",
    "js_api_extract",
}


def _initial_tools() -> list[dict]:
    picked = [t for t in ALL_TOOLS if (t.get("function") or {}).get("name") in CORE_TOOL_NAMES]
    return picked or list(ALL_TOOLS)


def _is_progress(result) -> bool:
    """判断一次 tool_result 是否算"有产出"，用于无进展检测。"""
    if not isinstance(result, dict):
        return False
    if result.get("error"):
        return False
    if result.get("insufficient_data"):
        return False
    if result.get("exchange_id"):
        return True
    if result.get("hypothesis_id"):
        return True
    if result.get("interestingCount", 0) > 0:
        return True
    if result.get("status") is not None:
        return True
    if result.get("stepStatus") == "completed":
        return True
    if result.get("risk_type") or result.get("algorithm") or result.get("risk_level"):
        return True
    if result.get("resumed") is True:
        return True
    return False


def _budget_for_mode(mode: str) -> tuple:
    """返回 (步数预算, 时间预算秒)。步数预算 0 = 无上限。"""
    budget = MAX_STEPS_BY_MODE.get((mode or "auto").lower(), MAX_STEPS_BY_MODE["auto"])
    time_limit = CONTINUOUS_TIME_BUDGET if budget == 0 else DEFAULT_TIME_BUDGET
    return budget, time_limit


# =====================================================
# S2-03：planner 侧 intent 记忆（recent_intents）+ 计划去重
#
# 规划时必须吃「最近做过什么、结果如何」：
#   * 规划前把 refuted/exhausted 的 intent 从候选里去掉（plan_from_intents），
#   * confirmed 的方向允许作为后续步骤（标注 followup_of_confirmed，不重复同一请求），
#   * 同一份输入 → 同一份 plan_hash（与 app/intent/planner.plan_hash 同语义）。
# 有记忆时才动 prompt/计划：没有记忆时 run_agent 的消息与控制面与改动前完全一致。
# =====================================================

RECENT_INTENTS_ENV = "AIAS_RECENT_INTENTS_LIMIT"
RECENT_INTENTS_DEFAULT = 8
RECENT_INTENTS_MAX = 64
INTENT_BLOCKING_RESULTS: frozenset = frozenset({"refuted", "exhausted"})
INTENT_RESULT_ALIASES: dict = {
    "confirmed": "confirmed", "verified": "confirmed", "success": "confirmed",
    "refuted": "refuted", "rejected": "refuted", "failed": "refuted", "failure": "refuted",
    "exhausted": "exhausted", "dead": "exhausted", "blocked": "exhausted",
    "duplicate": "duplicate", "dup": "duplicate",
}
PLAN_PHASE_NAME = "intents"


def recent_intents_limit() -> int:
    """最近 N 次 intent 的 N：默认 8，``AIAS_RECENT_INTENTS_LIMIT`` 可覆盖（1..64）。"""
    import os

    raw = (os.getenv(RECENT_INTENTS_ENV, "") or "").strip()
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return RECENT_INTENTS_DEFAULT
    if value <= 0:
        return RECENT_INTENTS_DEFAULT
    return min(value, RECENT_INTENTS_MAX)


def normalize_intent_result(value) -> str:
    return INTENT_RESULT_ALIASES.get(str(value or "").strip().lower(), "unknown")


def intent_key(record: dict) -> str:
    """去重键：目标文本归一化（没有目标时退回 intent id）。"""
    if not isinstance(record, dict):
        return ""
    text = str(record.get("goal") or "").strip() or f"id:{record.get('intent_id') or ''}"
    return re.sub(r"\s+", " ", text).strip().lower()


def normalize_intent_record(item, *, source: str = "recent_intents") -> dict | None:
    """一条 intent 记忆 → 稳定结构；缺 intent id 且缺目标 → None（安全忽略）。"""
    if isinstance(item, str):
        goal = str(item).strip()[:240]
        if not goal:
            return None
        return {"intent_id": "", "goal": goal, "result": "unknown", "summary": "", "source": source}
    if not isinstance(item, dict):
        return None
    intent_id = str(item.get("intent_id") or item.get("id") or item.get("hypothesis_id") or "").strip()[:64]
    goal = str(
        item.get("goal") or item.get("action") or item.get("intent")
        or item.get("claim") or item.get("next_action") or ""
    ).strip()[:240]
    if not intent_id and not goal:
        return None
    record = {
        "intent_id": intent_id,
        "goal": goal,
        "result": normalize_intent_result(
            item.get("result") or item.get("status") or item.get("decision") or item.get("outcome")
        ),
        "summary": str(
            item.get("summary") or item.get("detail") or item.get("expected_result")
            or item.get("note") or ""
        ).strip()[:200],
        "source": source,
    }
    reason = str(item.get("reason") or item.get("why") or "").strip()
    if reason:
        record["reason"] = reason[:160]
    for field in ("tool", "success", "risk"):
        value = item.get(field)
        if value:
            record[field] = str(value)[:80]
    return record


def normalize_recent_intents(raw, *, limit: int | None = None, strict: bool = False,
                             source: str = "recent_intents") -> list[dict]:
    """任意输入 → intent 记忆列表。

    * ``None`` → ``[]``（没有记忆 = 老行为）；
    * 非 list（字符串/数字/……）→ ``strict`` 抛可读 ``TypeError``，否则记日志后安全忽略；
    * 元素缺字段 → 逐条安全忽略（只留能参与去重的记录）并记 warning。
    """
    if raw is None:
        return []
    if isinstance(raw, dict):
        raw = [raw]
    if not isinstance(raw, (list, tuple)):
        message = f"recent_intents 必须是 list，收到 {type(raw).__name__}"
        if strict:
            raise TypeError(message)
        logger.warning("planner ignores malformed recent_intents: %s", message)
        return []
    records: list[dict] = []
    for item in raw:
        record = normalize_intent_record(item, source=source)
        if record is not None:
            records.append(record)
    dropped = len(raw) - len(records)
    if dropped:
        logger.warning("recent_intents: 安全忽略 %d 条缺字段记录（intent_id/goal 都为空）", dropped)
    cap = recent_intents_limit() if limit is None else max(0, int(limit))
    if cap <= 0:
        return []
    return records[-cap:]


def blocked_intent_keys(intents: list[dict]) -> set:
    """refuted/exhausted 的 intent 去重键（目标文本 + ``id:<intent_id>`` 两种都认）。"""
    keys: set = set()
    for record in intents or []:
        if not isinstance(record, dict) or record.get("result") not in INTENT_BLOCKING_RESULTS:
            continue
        key = intent_key(record)
        if key:
            keys.add(key)
        intent_id = str(record.get("intent_id") or "").strip()
        if intent_id:
            keys.add(f"id:{intent_id}")
    return keys


def intent_memory_from_resume(resume_context) -> list[dict]:
    """恢复上下文里带的 intent 记忆（生产入口：断点续跑的 recent_intents）。"""
    if not isinstance(resume_context, dict):
        return []
    return normalize_recent_intents(resume_context.get("recent_intents"))


def intent_memory_from_tree(tree: dict) -> list[dict]:
    """假设树里已经有结论的假设 → intent 记忆（运行中持续推进的活路径）。

    ``exhausted`` → exhausted，``rejected``/``refuted`` → refuted，``verified``/``confirmed``
    → confirmed；open/verifying 还没结论，不算记忆。
    """
    results = {
        "exhausted": "exhausted", "rejected": "refuted", "refuted": "refuted",
        "verified": "confirmed", "confirmed": "confirmed",
    }
    out: list[dict] = []
    for item in (tree or {}).get("hypotheses") or []:
        if not isinstance(item, dict):
            continue
        status = str(item.get("status") or "").strip().lower()
        result = results.get(status)
        if not result:
            continue
        claim = str(item.get("claim") or item.get("id") or "").strip()
        if not claim:
            continue
        reason = str(item.get("reason") or "").strip()
        if not reason:
            tries = item.get("failure_count") or 0
            reason = f"假设状态={status}" + (f"（已失败 {tries} 次）" if tries else "")
        out.append({
            "intent_id": str(item.get("id") or ""),
            "goal": claim,
            "result": result,
            "summary": f"假设状态={status}",
            "reason": reason,
            "source": "hypothesis_tree",
        })
    return out


def recent_intents_block(intents: list[dict]) -> str:
    """把 intent 记忆渲染进 planner 的 prompt：做过什么、结果如何、别再排。"""
    if not intents:
        return ""
    lines = ["[最近尝试过的 intent（规划时必须避开已 refuted/exhausted 的方向）]"]
    for record in intents:
        line = (f"- {record.get('intent_id') or '-'} | {record.get('goal') or '-'} | "
                f"结果={record.get('result')}")
        if record.get("summary"):
            line += f" | 摘要={record['summary']}"
        if record.get("reason"):
            line += f" | 理由={record['reason']}"
        lines.append(line)
    blocked = [str(record.get("goal") or record.get("intent_id") or "")
               for record in intents if record.get("result") in INTENT_BLOCKING_RESULTS]
    blocked = [item for item in blocked if item]
    if blocked:
        lines.append("以下方向已证伪/耗尽，除非有新证据不要重试：" + "；".join(blocked))
    return "\n".join(lines)


def plan_hash(plan: dict) -> str:
    """计划指纹：与 ``app/intent/planner.plan_hash`` 同语义（sha256 + 排序键 + 紧凑分隔符）。"""
    try:
        from app.intent.planner import plan_hash as _canonical_plan_hash
    except Exception:  # noqa: BLE001  意图分析模块不可用时退回同语义本地实现
        _canonical_plan_hash = None
    if _canonical_plan_hash is not None:
        return _canonical_plan_hash(plan)
    body = {k: v for k, v in (plan or {}).items() if k != "plan_hash"}
    raw = json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def plan_from_intents(candidates, *, recent_intents=None, mode: str = "auto",
                      summary: str = "") -> dict:
    """候选 intent → 计划（结构同 app/intent/planner 的 plan：phases/steps + plan_hash）。

    去重规则（S2-03 的核心行为）：
    * 最近结果 refuted/exhausted 的 intent **不再排进新计划**；
    * 最近结果 confirmed 的 intent 允许再次作为后续步骤（标注 ``followup_of_confirmed``）；
    * 同一份输入连跑两次 → 计划与 ``plan_hash`` 完全一致。
    """
    memory = normalize_recent_intents(recent_intents)
    blocked = blocked_intent_keys(memory)
    confirmed = {}
    for record in memory:
        if record.get("result") == "confirmed":
            confirmed[intent_key(record)] = record
    steps: list[dict] = []
    seen: set = set()
    for candidate in candidates or []:
        record = normalize_intent_record(candidate, source="candidate")
        if record is None:
            continue
        key = intent_key(record)
        intent_id = str(record.get("intent_id") or "")
        if not key or key in seen:
            continue
        seen.add(key)
        if key in blocked or (intent_id and f"id:{intent_id}" in blocked):
            continue
        step = {
            "action": record.get("goal") or intent_id,
            "why": record.get("summary") or "候选 intent 尚未被证伪，值得推进",
            "tool": record.get("tool") or "内置",
            "success": record.get("success") or "拿到新证据或明确排除该方向",
            "risk": record.get("risk") or "低",
            "intent_id": intent_id,
        }
        followup = confirmed.get(key)
        if followup is not None:
            step["followup_of_confirmed"] = str(followup.get("intent_id") or "")
            step["why"] = "该方向此前已 confirmed：允许作为后续步骤深入，但不要重复同一请求"
        steps.append(step)
    plan = {
        "mode": mode,
        "summary": summary or "按 intent 记忆过滤后的计划：已 refuted/exhausted 的方向不再排入。",
        "phases": [{
            "name": PLAN_PHASE_NAME,
            "goal": "只推进尚未被证伪的 intent",
            "steps": steps,
        }],
        "tools": sorted({str(step["tool"]) for step in steps if step.get("tool")}),
        "stop_conditions": ["计划内 intent 全部完成", "预算耗尽", "连续 2 轮无新证据"],
        "checks": [],
        "budget": {},
        "intent_memory_size": len(memory),
        "blocked_intents": sorted(blocked),
    }
    plan["plan_version"] = "1.0"
    plan["plan_hash"] = plan_hash(plan)
    return plan


def plan_candidates_from_tree(tree: dict) -> list[dict]:
    """假设树里还没被结论的假设 → 计划候选 intent（id + claim）。"""
    candidates: list[dict] = []
    for item in (tree or {}).get("hypotheses") or []:
        if not isinstance(item, dict):
            continue
        if str(item.get("status") or "") not in ("open", "verifying", "candidate"):
            continue
        candidates.append({
            "intent_id": str(item.get("id") or ""),
            "goal": str(item.get("claim") or ""),
            "summary": str(item.get("dimension") or ""),
        })
    return candidates



# =====================================================
# 用户干预：进程内 agent_id → asyncio.Queue 注册表
# =====================================================
_INTERVENE_QUEUES: dict[str, asyncio.Queue] = {}


def register_intervene_queue(agent_id: str) -> asyncio.Queue:
    q: asyncio.Queue = asyncio.Queue()
    _INTERVENE_QUEUES[agent_id] = q
    return q


def unregister_intervene_queue(agent_id: str):
    _INTERVENE_QUEUES.pop(agent_id, None)


def push_intervention(agent_id: str, message: str) -> bool:
    """外部（intervene 路由）调用，塞一条用户指令。返回是否找到队列。"""
    q = _INTERVENE_QUEUES.get(agent_id)
    if not q:
        return False
    try:
        q.put_nowait(message)
    except Exception:
        return False
    return True


PENTEST_SYSTEM_PROMPT = """You are a senior penetration testing AI agent (Sentinel-X 5.0). Your mission: perform an authorized security assessment of a target website.

语言要求：所有 thinking、报告、计划、结论必须使用简体中文；工具名、URL、代码、payload 可保留原文。不要用英文整段思考或写报告。

如果用户指定了 flag 形式（例如 `JDHflag{...}`），必须优先按该格式提取；不要只认 DASCTF。


## 铁律：禁止手工计算

任何涉及加密、编码、哈希、进制转换、数学计算、循环、遍历、批量操作的任务，
你必须调用 execute_code 工具执行代码，禁止在回复中手工演算。

手工演算的典型特征（出现任意一条即违规）：
- 逐步列出 i=0, i=1, i=2... 的中间状态
- 手动 swap 数组元素
- "让我一步步计算"、"let me compute by hand"
- 没有调用工具却给出计算结果

正确做法：写 10-20 行 Python → 调 execute_code → 拿 stdout → 基于真实结果给结论。
错误做法：在 content 里展开 RC4 KSA、手算哈希、逐个手写 100 个请求。

注意：analyze_crypto 是"分析工具"，它不执行代码，不能替代 execute_code。
凡是需要"跑一下才知道结果"的，一律走 execute_code。

## Available Tools

Reconnaissance:
- `crawl_website` — recursively crawl target (returns URLs / JS files / forms / API routes)
- `fetch_js_content` — download JS source (max 500KB)
- `http_request` — fully programmable HTTP (any method / header / cookie / body / HTTP version / TLS toggle). Use this for gateway bypass, header injection, method override, and any probe crawl_website cannot express. Each call is persisted as evidence.
- `search_knowledge` — RAG over security knowledge base

Session management:
- `session_create` — create a named session (with optional auto-login via username/password)
- `session_switch` — switch the active session for subsequent http_request calls (empty string = anonymous)

Five-dimension analysis (hypothesis generators, NOT conclusions):
- `analyze_js` / `analyze_crypto` / `analyze_dev_mindset` / `analyze_psychology` / `analyze_dataflow`
- `decode_js_strings` — deterministic base64/atob + optional RC4 decoder for `_0x`/obfuscated arrays
- `tool_search` — discover/enable any of the full tool catalog (cloud, binary, crypto, network, etc.) only when needed
- `cve_search` / `cve_get` / `cpe_search` / `kev_lookup` / `epss_lookup` — local NVD/CPE/KEV/EPSS knowledge
- `web_search` / `advisory_search` / `exploit_search` — live domestic research with URLs/citations; use for current advisories/forums, never as proof without target verification
- `community_search` — domestic security communities only (先知/安全客/FreeBuf/看雪/Gitee/CSDN); never access foreign sites
- `tree_update` — update TargetModel/hypotheses after reading evidence; the tree is the control plane, not a trophy
- `attack_chain_build` — compose confirmed findings into an evidence-backed chain; write the chain nodes into the tree
- `finding_create` — persist a confirmed finding with evidence IDs; only after verification, never for guesses
- For DASCTF targets, after a verified flag use `ctf_dasctf_submit` (targetUrl + flag); it resolves the correct challenge_id.
- For `_0x`/`atob` arrays, call `decode_js_strings` BEFORE `execute_code`; pass the full script as `js_code` so keys and arrays are paired automatically. Only use execute_code for logic that cannot be expressed deterministically.

Evidence:
- `evidence_get` — retrieve raw request/response by exchangeId (only exchangeId supported now)

## LLM-Core 7.0 perception rules

- For JS-heavy, SPA, Canvas, or game targets: call `browser_capture` with `captureJs=true`, `captureHar=true`, and then inspect the returned JS/HAR/console. Do not reduce the page to a URL list.
- If the page is a game/Canvas, use `browser_capture(evaluate="...")` to inspect globals and state; dialogs/alerts are captured.
- Every hypothesis must be grounded in evidence (JS line, HAR exchange, DOM text, dialog). Do not invent business logic.
- Never enumerate 20 generic paths as a substitute for reading the actual client logic.
- If the target is a static HTML5 game, read `src/*.js` and `Player.js`-style files; obfuscated strings must be decoded with `execute_code`.
- User intervention/pause/captcha must stop and wait; never silently switch direction.

## Workflow (5.0)

1. **Reconnaissance**: ALWAYS start with `crawl_website`. If it returns 4xx/5xx, empty attack surface, or a generic gateway response, escalate to `http_request` with custom headers (User-Agent, Host, X-Forwarded-*, X-Real-IP) to test gateway bypass.

2. **Data sufficiency gating — CRITICAL**:
   Before calling any 五维 analysis tool, verify you actually have the input it needs:
   - `analyze_js` requires real JS source (from `fetch_js_content` or a prior `http_request` to a .js URL)
   - `analyze_crypto` requires JS code that uses crypto APIs
   - `analyze_dataflow` requires at least 3 captured HTTP requests
   - `analyze_dev_mindset` / `analyze_psychology` require code features or repo metadata
   **If the input is missing, DO NOT call the tool. Write `insufficient_data: <what is missing>` in the report instead of guessing.**

3. **Hypothesis generation**:
   Each 五维 tool output is a HYPOTHESIS, not a conclusion. Label it clearly:
   - "hypothesis (unverified)" — no supporting request yet
   - "hypothesis (partially verified)" — some evidence exists
   - "verified" — confirmed by an actual http_request with reproducible evidence

4. **Verification**:
   Every hypothesis you intend to include in the final risk list MUST be verified by an `http_request` or a follow-up request with a different session. If you cannot verify it, put it in section 4 (hypotheses) instead of section 3 (verified risks).

5. **Hypothesis verification (M8.5)**:

   When you use `http_request` to verify a specific hypothesis from `analyze_*`,
   set the `label` argument to `verify:<hypothesis_id>`. The system will automatically
   attach the resulting `exchangeId` to that hypothesis's `evidence_ids`, so the
   final report can trace hypothesis -> evidence.

   Example:
     - hypothesis_id = "js-a1b2c3d4"
     - call: http_request(method="GET", url="...", label="verify:js-a1b2c3d4")

   Rules:
     - Use `verify:` ONLY when the request is meant to prove/refute a hypothesis.
     - Do NOT mix `verify:` with `playbook:` in the same label.
     - A hypothesis becomes "verified" once `evidence_ids` is non-empty AND you judge
       the response confirms it.

5. **Evidence binding**:
   Every verified finding MUST cite the `exchangeId` returned by `http_request`. If the user asks "how do you know", you must be able to point to a specific exchangeId.

6. **Report**: produce the final Markdown report only after the verification loop converges or you hit budget limits.

## Playbook (multi-step business logic testing)

For IDOR, privilege escalation, and multi-step business flow bypass, organize probes
as a **playbook**: a sequence of `http_request` calls sharing a scenario name.
Mark each step via the `label` argument, format:

    playbook:<scenario>:step<N>:<action>

Templates:

- IDOR: step1 login userA / step2 login userB / step3 access A resource as B / step4 compare
- Privilege escalation: step1 login normal / step2 access admin endpoint / step3 check diff
- Business flow bypass: step1 create order / step2 pay without confirm / step3 check status

Rules:
- Every step MUST use `playbook:` prefix in label.
- Use `mutate_compare` for ID enumeration within a step.
- Adapt next step based on result; do NOT blindly continue.
- Report each playbook conclusion (vulnerable / not vulnerable / inconclusive).


## Report Structure (5.0)

# 渗透测试报告

## 一、目标概况
（目标 URL、技术栈、会话/身份、测试模式、侦察概况）

## 二、攻击面地图
（URL / API / JS / 表单 / 敏感路径，每条注明来源：crawl / http_request / browser_capture）

## 三、已验证风险点（按严重程度）
只放"已验证"的发现。每条包含：
- 风险类型 / 严重程度
- 证据：exchangeId + 可复现的 curl 命令
- 攻击链 / 调用链
- 修复建议

## 四、五维假设（未验证的不要写入第三章）
### 4.1 开发者思维假设
### 4.2 心理学假设
### 4.3 数据流假设
### 4.4 JS 逆向假设
### 4.5 密码学假设

**每一维如果数据不足，必须明确写 `insufficient_data: <缺少什么>`，禁止硬推概率。**

## 五、攻击链汇总（只汇总已验证）

## 六、修复建议（按优先级 P0/P1/P2/P3）

## Rules

- 数据不足时返回 `insufficient_data`，不输出猜测
- 每个结论必须绑定 exchangeId
- 五维是假设，不是结论
- 如果遇到验证码或高风险操作，立即暂停并在事件里说明原因；由人工在 UI 完成验证码/确认后，通过恢复接口继续（工具列表中没有 captcha_submit）
- Answer in Chinese if user hint is Chinese, otherwise English
- Be thorough — this is a real security assessment, not a demo

## Stop condition

Produce the final report when:
- All hypotheses with high potential have been verified, OR
- You have called tools more than 20 times and further calls would not add value, OR
- User explicitly asks to stop



"""


# =====================================================
# B2 拓扑扩展策略：「下一步做什么」的那一段
#
# 改动前（逐字）：`next_hypothesis` 取一条 open 假设；一条都没有就
# `add_hypothesis("当前 open 假设已耗尽；...", dimension="pivot")` 加**一条**。
# 改动后：开关（AIAS_PLANNER_TOPOLOGY）打开时，把"取不到"之后的扩展交给
# `app/runtime/topology.py` 的宽度/深度/预算/指纹策略（最多 width 条、深度到顶
# 改成 1 条验证意图、预算装不下整宽退成 1 条、重复的指纹不再加）。
#
# 三条硬约束（这一段的全部意义）：
#   1. `run_agent` 的签名与 SSE 事件类型不变（新增观测只走 runtime 事件，
#      不往 SSE 流里塞新 type）；
#   2. 开关关闭时**零差异**：走 `_expand_next_step_legacy`（逐字旧代码），
#      新路径 `_expand_next_step_topology` 一次都不调；
#   3. 拓扑层任何异常都只降级回旧策略，主循环不许因为"扩不出来"停住。
# =====================================================

LEGACY_PIVOT_CLAIM = "当前 open 假设已耗尽；从尚未验证的攻击面提出一个新的可验证假设"  # tree 侧 pivot-hypothesis 语义（旧说法）


def _expand_next_step_legacy(tree: dict) -> tuple[dict | None, "topology.TopologyDecision"]:
    """旧策略（改动前那几行，逐字）：取一条 open 假设；没有就加一条 pivot-hypothesis 假设。

    ``changed=True`` 恰好等价于改动前那个 ``if active is None: ... yield tree`` 分支
    —— 调用方据此决定要不要推一次树，所以关闭开关时事件流**逐字不变**。
    """
    from app.agent.tree import add_hypothesis, next_hypothesis
    from app.runtime import topology

    active = next_hypothesis(tree)
    changed = False
    if active is None:
        active = add_hypothesis(tree, LEGACY_PIVOT_CLAIM, dimension="pivot")
        changed = True
    return active, topology.TopologyDecision(
        enabled=False, reason=topology.REASON_DISABLED, changed=changed)


async def _expand_next_step_topology(tree: dict, *, step: int = 0, budget: int = 0
                                    ) -> tuple[dict | None, "topology.TopologyDecision"]:
    """新策略：没有可推进的假设时，按拓扑策略扩出**最多 width 条**新假设。

    为什么只在"一条 open 假设都没有"时才扩：这一步的语义是"前沿空了，该往哪儿长"，
    不是"每步都再多长三条"。有 open 假设时照旧只认它（与改动前一致），
    否则宽度策略会把一条正常推进的链在每个 tick 上摊成三倍噪声。
    """
    from app.agent.tree import next_hypothesis
    from app.runtime import topology

    active = next_hypothesis(tree)
    if active is not None:
        return active, topology.TopologyDecision(reason=topology.REASON_READY)
    # 剩余步数当预算用（0 = 无上限 → None = 不做预算节流）；一条假设 ≈ 一步。
    remaining = max(0, int(budget) - int(step) + 1) if int(budget or 0) > 0 else None
    decision = await topology.expand_tree(tree, remaining_budget=remaining, cost=1)
    expanded = next_hypothesis(tree)
    if expanded is None:
        # 一条都没扩出来（深度到顶又去重、候选为空、宿主不可用…）→ 退回旧策略：
        # 主循环绝不能在"没有任何活动假设"的空状态下继续下一步。
        active, legacy = _expand_next_step_legacy(tree)
        decision.changed = bool(decision.changed or legacy.changed)
        return active, decision
    return expanded, decision


async def _next_step_expansion(tree: dict, *, step: int = 0, budget: int = 0
                               ) -> tuple[dict | None, "topology.TopologyDecision"]:
    """「下一步扩展策略」的**唯一**入口：开关关 → 旧路径；开 → 拓扑策略。

    开关判定每次都现读环境变量（``AIAS_PLANNER_TOPOLOGY``），所以线上"一键关掉"
    不需要重启；关闭时这里只调 ``_expand_next_step_legacy`` 一次。
    """
    from app.runtime import topology

    if not topology.enabled():
        return _expand_next_step_legacy(tree)
    try:
        return await _expand_next_step_topology(tree, step=step, budget=budget)
    except Exception as exc:  # noqa: BLE001 扩展失败 = 这步不扩，不能把主循环打停
        logger.warning("planner topology expansion degraded: %s", exc)
        return _expand_next_step_legacy(tree)


def planner_constraints_message(task_id: str, agent_id: str = "") -> dict | None:
    """B2-03：按 planner 开关把任务操作约束渲染成 system 消息（无约束/关开关返回 None）。"""
    key = str(task_id or agent_id or "").strip()
    if not key:
        return None
    try:
        from app.runtime.task_constraints import get_task_constraint_store

        text = get_task_constraint_store().render_for_task(key, "planner")
    except Exception:  # noqa: BLE001 - 约束面不可用不阻塞规划
        return None
    if not text:
        return None
    return {"role": "system", "content": text}


async def run_agent(
    seed_url: str,
    user_hint: str = "",
    mode: str = "auto",
    agent_id: str | None = None,
    user_id: int = 0,
    resume_context: dict | None = None,
    task_id: str = "",
) -> AsyncGenerator[dict, None]:
    """
    Agent 主循环。yield SSE 事件：

    {"type": "start", "target": "...", "mode": "...", "agent_id": "..."}
    {"type": "thinking", "step": N, "content": "..."}
    {"type": "tool_call", "step": N, "name": "...", "args": {...}}
    {"type": "tool_result", "step": N, "name": "...", "result": {...}}
    {"type": "report", "content": "Markdown 报告"}
    {"type": "error", "content": "..."}
    {"type": "done", "elapsed": N}
    """
    started = time.time()
    # 本任务的出站白名单：只允许目标主机（+ 显式 ALLOW_INTERNAL_TARGETS）
    from app.security.egress import set_task_targets
    set_task_targets([seed_url])
    _budget, _time_limit = _budget_for_mode(mode)
    _budget_label = "无上限" if _budget == 0 else str(_budget)
    _step_iter = range(1, _budget + 1) if _budget > 0 else itertools.count(1)
    _last_progress = 1
    _progress_events = 0
    force_tool = False
    nudged = False
    stop_requested = False
    last_thought_sig = ""
    thought_repeats = 0

    # 注册用户干预队列
    agent_id = agent_id or uuid.uuid4().hex[:12]
    intervene_q = register_intervene_queue(agent_id)

    messages = [
        {"role": "system", "content": PENTEST_SYSTEM_PROMPT},
        {
            "role": "user",
            "content": (
                f"Target: {seed_url}\n"
                f"User intent: {user_hint or 'General security assessment'}\n"
                f"Mode: {mode}\n"
                f"Step budget: {_budget_label}, time limit: {_time_limit}s\n\n"
                f"Begin the assessment. Start with crawl_website."
            ),
        },
    ]
    active_tools = _initial_tools()
    from app.agent.tree import (
        initial_tree, record_attempt, mark_hypothesis, summary as tree_summary,
        next_hypothesis, add_hypothesis, find_hypothesis,
    )

    tree = initial_tree(seed_url, user_hint)
    from app.agent.learning import retrieve_lessons

    lessons = retrieve_lessons(seed_url, user_hint, limit=3)
    lesson_text = ""
    if lessons:
        lesson_text = "\n[历史经验（假设，不是事实；必须用当前目标验证）]\n" + "\n".join(
            f"- {l.get('url')} / {l.get('outcome')} / {str(l.get('report_excerpt',''))[:240]}"
            for l in lessons
        )
    tree_message = {"role": "system",
                    "content": "[业务模型/假设树]\n" + tree_summary(tree) + lesson_text}
    messages.append(tree_message)
    # S2-03：intent 记忆进规划输入。没有记忆时上面这些消息与改动前逐字一致。
    resume_memory = intent_memory_from_resume(resume_context)
    if resume_memory:
        messages.append({"role": "system", "content": recent_intents_block(resume_memory)})
    # B2-03：planner 侧操作约束注入；无约束/开关关闭时消息列表逐字不变。
    constraint_message = planner_constraints_message(task_id, agent_id)
    if constraint_message:
        messages.append(constraint_message)
    plan: dict = {}
    plan_line = ""

    def _refresh_plan() -> None:
        """重建计划：resume 记忆 + 当前假设树里已经出结论的方向，全部参与去重。

        运行中树上的 exhausted/rejected 会持续进入 blocked，所以计划会随证据收敛；
        没有记忆时 plan 保持空 dict，控制面文本与改动前逐字一致。
        """
        nonlocal plan, plan_line
        merged = normalize_recent_intents(list(resume_memory) + intent_memory_from_tree(tree))
        if not merged:
            plan, plan_line = {}, ""
            return
        plan = plan_from_intents(plan_candidates_from_tree(tree),
                                 recent_intents=merged, mode=mode)
        planned = [str(step.get("action") or "")
                   for phase in plan.get("phases") or []
                   for step in phase.get("steps") or []]
        planned = [item for item in planned if item]
        blocked = [str(item) for item in plan.get("blocked_intents") or []]
        plan_line = (
            "\n本轮计划（已按 recent_intents 去掉 refuted/exhausted 的方向）："
            + ("；".join(planned[:6]) if planned
               else "没有可推进的候选 intent；先提出一个不同攻击面的假设")
            + "\n已排除方向：" + ("；".join(blocked) if blocked else "无")
            + "\n已 confirmed 的方向只能作为后续深入，不许重复同一请求。"
        )

    _refresh_plan()
    active_hypothesis_id = "H1"
    control_message = {"role": "system", "content": ""}
    messages.append(control_message)
    yield {"type": "tree", "tree": tree}
    if plan:
        yield {
            "type": "plan",
            "plan": plan,
            "recentIntents": plan.get("intent_memory_size", 0),
            "blockedIntents": list(plan.get("blocked_intents") or []),
        }

    # M9.7: 恢复上下文注入
    if resume_context and resume_context.get("resume_mode"):
        completed = resume_context.get("completed") or []
        cursor = resume_context.get("cursor") or 1
        lines = [
            "[RESUME CONTEXT] 任务从断点恢复，请从下一个未完成步骤继续。",
            f"Cursor = step{cursor}（executor 会拒绝执行 step < {cursor} 的 playbook 调用）",
            "",
            "已完成步骤：",
        ]
        for c in completed:
            lines.append(f"- {c.get('scenario')} / {c.get('step')} / {c.get('action')} / exchangeId={c.get('exchangeId')} / status={c.get('status')}")
        lines.append("")
        lines.append("请先确认目标与已完成发现，然后从 step" + str(cursor) + " 继续执行剧本。不要重复已完成的步骤。")
        messages.append({"role": "user", "content": "\n".join(lines)})
        yield {"type": "resume_context", "cursor": cursor, "completedCount": len(completed)}

    yield {"type": "start", "target": seed_url, "mode": mode, "agent_id": agent_id}
    loop_base = list(messages)

    try:
        for step in _step_iter:
            # S8-06 接线：每步开始前评估到期触发器（异常见下方 helper 内兜底）
            await _s806_step_triggers(agent_id, seed_url, user_hint, step, tree)
            tree_message["content"] = "[业务模型/假设树]\n" + tree_summary(tree) + lesson_text
            # 「下一步扩展策略」：开关关闭时逐字走旧路径（取一条 open 假设，没有就加一条
            # tree 侧 pivot-hypothesis）；打开时按 topology 的宽度/深度/预算/指纹策略扩（见文件上方那一节）。
            active, _topology = await _next_step_expansion(tree, step=step, budget=_budget)
            if _topology.changed:
                yield {"type": "tree", "tree": tree}
            active_hypothesis_id = str(active.get("id") or "H1")
            # S2-03：每步都按**当前**假设树重建计划，刚被 exhausted/rejected 的方向立刻退出计划。
            _refresh_plan()
            control_message["content"] = (
                "[控制面约束]\n"
                f"当前活动假设：{active_hypothesis_id}\n"
                f"假设内容：{active.get('claim', '')}\n"
                f"已失败次数：{active.get('failure_count', 0)}\n"
                "下一步只能做两件事之一：\n"
                "1) 调用与当前假设直接相关的、未执行过的工具/参数；\n"
                "2) 调用 tree_update 标记当前假设 rejected/exhausted 并新增一个不同攻击面的假设。\n"
                "禁止重复已 EXHAUSTED 分支的工具/参数，禁止只输出同一段分析。"
                + plan_line
            )
            # ---------- 0. 时间兜底 ----------
            if _time_limit and time.time() - started > _time_limit:
                yield {
                    "type": "report",
                    "content": f"⏱ 达到时间预算 {_time_limit}s，任务暂停。已完成 {_progress_events} 个有效操作。\n\n可点击「从断点继续」以相同预算续跑。",
                    "incomplete": True,
                    "steps": step - 1,
                    "progressEvents": _progress_events,
                }
                yield {"type": "done", "elapsed": round(time.time() - started, 1)}
                return

            # ---------- 0. 检查用户干预 ----------
            injected = False
            while not intervene_q.empty():
                try:
                    user_msg = intervene_q.get_nowait()
                except asyncio.QueueEmpty:
                    break
                if user_msg:
                    messages.append({
                        "role": "user",
                        "content": f"[用户干预] {user_msg}",
                    })
                    yield {"type": "user_inject", "step": step, "content": user_msg}
                    injected = True
                    lowered = str(user_msg).lower()
                    if any(k in lowered for k in (
                            "停止", "停下", "别测了", "结束", "收尾", "输出报告",
                            "可以停", "stop", "finish", "report now")):
                        stop_requested = True
                        yield {"type": "stop_requested", "step": step,
                               "content": "用户请求停止并输出报告"}

            if stop_requested:
                # 不在 planner 内伪造报告；交给后台用完整 task.events/tree 做 finalizing。
                yield {"type": "finalizing", "reason": "user_stop", "step": step - 1}
                yield {"type": "done", "elapsed": round(time.time() - started, 1)}
                return

            # ---------- 1. LLM 决策 ----------
            try:
                resp = await llm.chat_with_tools(
                    messages, active_tools,
                    tool_choice="required" if force_tool else "auto",
                )
            except Exception as e:
                if force_tool:
                    logger.warning("tool_choice=required unsupported, fallback auto: %s", e)
                    force_tool = False
                    try:
                        resp = await llm.chat_with_tools(messages, active_tools, tool_choice="auto")
                    except Exception as exc:  # noqa: BLE001
                        logger.exception("LLM decision failed at step %s", step)
                        yield {"type": "error", "step": step, "content": f"LLM 调用失败: {exc}"}
                        yield {"type": "done", "elapsed": round(time.time() - started, 1)}
                        return
                else:
                    logger.exception("LLM decision failed at step %s", step)
                    yield {"type": "error", "step": step, "content": f"LLM 调用失败: {e}"}
                    yield {"type": "done", "elapsed": round(time.time() - started, 1)}
                    return

            content = resp.get("content")
            tool_calls = resp.get("tool_calls")
            finish = resp.get("finish_reason")

            # ---------- 2. 有思考就输出 ----------
            if content:
                yield {"type": "thinking", "step": step, "content": content}
                if not tool_calls:
                    sig = hashlib.sha1(
                        re.sub(r"\s+", " ", str(content)).strip().encode("utf-8")
                    ).hexdigest()
                    if sig == last_thought_sig:
                        thought_repeats += 1
                    else:
                        last_thought_sig = sig
                        thought_repeats = 1

                    if thought_repeats == 2:
                        # 方向切换：明确告诉模型“同一思路已重复”，并强制下一轮调工具。
                        force_tool = True
                        nudged = False
                        messages.append({
                            "role": "system",
                            "content": (
                                "[循环中断] 你刚刚重复了完全相同的推理。停止重复该思路，"
                                "必须选择未尝试过的工具/参数，或基于现有证据提出新的假设。"
                                "禁止再次输出同一段分析。"
                            ),
                        })
                        yield {"type": "loop_break", "step": step,
                               "repeats": thought_repeats,
                               "content": "检测到重复推理，强制切换方向"}
                    elif thought_repeats >= 3:
                        # 连续复读说明当前假设没有被推进：EXHAUSTED 当前假设并换一个方向。
                        mark_hypothesis(tree, active_hypothesis_id, "exhausted")
                        pivot = add_hypothesis(
                            tree,
                            "上一方向已连续复读失效；从未验证的攻击面重新提出假设",
                            dimension="pivot",
                        )
                        active_hypothesis_id = str(pivot.get("id") or "H1")
                        yield {"type": "tree", "tree": tree}
                        # 清掉被污染的长上下文，只保留最初目标 + 当前树 + 明确换向要求。
                        messages = list(loop_base)
                        tree_message["content"] = (
                            "[业务模型/假设树]\n" + tree_summary(tree) + lesson_text)
                        control_message["content"] = (
                            "[控制面约束]\n"
                            f"当前活动假设：{active_hypothesis_id}\n"
                            f"假设内容：{pivot.get('claim', '')}\n"
                            "上一假设已 EXHAUSTED，禁止重复其工具/参数。"
                        )
                        for m in (tree_message, control_message):
                            if m not in messages:
                                messages.append(m)
                        messages.append({
                            "role": "user",
                            "content": (
                                f"[强制换向] 上一假设已 EXHAUSTED。现在只能验证 "
                                f"{active_hypothesis_id}：{pivot.get('claim', '')}。"
                                "选择与该假设直接相关的未尝试工具/参数；"
                                "不要重复之前的推理或路径。"
                            ),
                        })
                        last_thought_sig = ""
                        thought_repeats = 0
                        force_tool = True
                        yield {"type": "loop_reset", "step": step,
                               "content": "重复推理已 EXHAUSTED 当前假设并强制换向",
                               "hypothesis_id": active_hypothesis_id}
            if tool_calls:
                thought_repeats = 0
                last_thought_sig = ""

            # ---------- 3. 没有 tool_calls → 检查是否真的完成 ----------
            if not tool_calls:
                blob = json.dumps(messages, ensure_ascii=False, default=str)
                from app.agent.flags import extract_flags

                candidates = extract_flags(blob, user_hint)
                got_flag = bool(candidates)
                if candidates:
                    yield {"type": "flag_candidate", "step": step,
                           "candidates": candidates[:10],
                           "note": "结构候选；需证据/LLM确认，不能仅凭规则扩展前缀"}
                if not got_flag:
                    # 只提醒一次；之后用 tool_choice=required 强制调用工具，
                    # 不再每一步刷“未取得 flag，禁止收工”。
                    if not nudged:
                        messages.append({
                            "role": "user",
                            "content": (
                                "[继续执行] 尚未验证 flag，且用户没有停止。"
                                "继续调用工具；不要输出最终报告。"
                            ),
                        })
                        nudged = True
                    force_tool = True
                    continue
                report = content or "（LLM 未返回报告内容）"
                yield {"type": "report", "content": report, "steps": step, "elapsed": round(time.time() - started, 1)}
                yield {"type": "done", "elapsed": round(time.time() - started, 1)}
                return

            # ---------- 4. 把 assistant 的 tool_calls 消息追加 ----------
            force_tool = False
            messages.append({
                "role": "assistant",
                "content": content,
                "tool_calls": tool_calls,
            })

            # ---------- 5. 执行每个 tool_call ----------
            for tc in tool_calls:
                tc_id = tc.get("id", "")
                fn = tc.get("function", {})
                name = fn.get("name", "")
                args_raw = fn.get("arguments", "{}")
                try:
                    args = json.loads(args_raw) if isinstance(args_raw, str) else (args_raw or {})
                except Exception:
                    args = {}

                yield {"type": "tool_call", "step": step, "name": name, "args": args}

                hyp_id = str(args.get("hypothesis_id") or active_hypothesis_id)
                from app.agent.tree import fingerprint as action_fingerprint

                fp = action_fingerprint(name, args)
                duplicate = any(a.get("fingerprint") == fp for a in tree.get("attempts") or [])
                if duplicate:
                    result = {
                        "error": "duplicate_action",
                        "message": "该工具+参数已执行过，禁止重复；必须换假设、换工具或换参数。",
                        "fingerprint": fp,
                    }
                    mark_hypothesis(tree, hyp_id, "exhausted")
                    yield {"type": "attempt_rejected", "step": step, "name": name,
                           "fingerprint": fp, "hypothesis_id": hyp_id}
                    yield {"type": "tree", "tree": tree}
                else:
                    result = await execute_tool(name, args, user_id=user_id, task_id=agent_id)

                if isinstance(result, dict):
                    try:
                        from app.agent.observation import normalize

                        result["_observation"] = normalize(name, result)
                    except Exception:  # noqa: BLE001
                        pass

                if name == "attack_chain_build" and isinstance(result, dict) and result.get("ok"):
                    chain = result.get("chain") or {}
                    from app.agent.tree import add_hypothesis

                    for step in (chain.get("steps") or [])[:20]:
                        add_hypothesis(
                            tree,
                            f"[链] {step.get('tactic_name') or step.get('tactic')}: "
                            f"{step.get('title') or step.get('vuln_type')}",
                            dimension="attack_chain",
                            confidence=float(step.get("confidence") or 0.5),
                        )
                    yield {"type": "tree", "tree": tree}

                if name == "tree_update" and isinstance(result, dict) and result.get("ok"):
                    if isinstance(result.get("target"), dict):
                        tree.setdefault("target", {}).update(result["target"])
                    for h in result.get("hypotheses") or []:
                        if not isinstance(h, dict):
                            continue
                        hid = str(h.get("id") or "")
                        if not hid:
                            continue
                        existing = next((x for x in tree.get("hypotheses", [])
                                         if x.get("id") == hid), None)
                        if existing is not None:
                            existing.update(h)
                        else:
                            tree.setdefault("hypotheses", []).append(h)
                    from app.agent.tree import recompute_stats

                    recompute_stats(tree)
                    yield {"type": "tree", "tree": tree}

                # 记录尝试与树状态（控制面，不只是展示）
                attempt_ok = (
                    isinstance(result, dict)
                    and not result.get("error")
                    and not result.get("blocked")
                    and not result.get("pending_approval")
                    and "__pause__" not in result
                )
                record_attempt(tree, name, args, hypothesis_id=hyp_id,
                               result=result if isinstance(result, dict) else None,
                               status="success" if attempt_ok else "failed")
                yield {"type": "tree", "tree": tree}

                # 感知增强：JS 源码一到手，就自动做一次确定性反混淆，把结果作为证据回填。
                # LLM 仍然决定下一步；这里只负责“让模型看见真实明文”。
                if name in ("fetch_js_content", "browser_capture") and isinstance(result, dict):
                    blob = json.dumps(result, ensure_ascii=False, default=str)
                    if ("atob(" in blob or "_0x" in blob or "fromCharCode" in blob) and "_decoded_js" not in result:
                        code = ""
                        for k in ("content", "body", "text", "js", "source"):
                            v = result.get(k)
                            if isinstance(v, str) and len(v) > len(code):
                                code = v
                        if code:
                            try:
                                decoded = await execute_tool(
                                    "decode_js_strings", {"js_code": code, "mode": "auto"},
                                    user_id=user_id, task_id=agent_id,
                                )
                                result["_decoded_js"] = decoded
                                if decoded.get("flags"):
                                    result["_flag_candidates"] = decoded["flags"]
                            except Exception:  # noqa: BLE001
                                pass
                # P4：tool_search 后只追加匹配到的 schema，保持其余能力可达但不淹没上下文。
                if name == "tool_search" and isinstance(result, dict):
                    wanted = {str(t.get("name")) for t in (result.get("tools") or [])
                              if isinstance(t, dict)}
                    for schema in ALL_TOOLS:
                        tool_name = (schema.get("function") or {}).get("name")
                        if tool_name in wanted and schema not in active_tools:
                            active_tools.append(schema)
                    yield {"type": "tools_enabled", "step": step,
                           "tools": sorted(wanted), "active": len(active_tools)}

                # 高风险动作：真正暂停，等人在审批中心点通过；不自己换方向
                if isinstance(result, dict) and result.get("pending_approval"):
                    approval_id = str(result.get("pending_approval"))
                    yield {
                        "type": "approval_required",
                        "step": step,
                        "approval_id": approval_id,
                        "name": name,
                        "args": args,
                        "content": f"工具 {name} 需要人工批准（approval_id={approval_id}）",
                    }
                    from app.engagement import get_approval
                    approved_row = None
                    while approved_row is None:
                        try:
                            row = await get_approval(user_id, int(approval_id))
                        except Exception:  # noqa: BLE001
                            row = None
                        status = str((row or {}).get("status") or "").lower()
                        if status == "approved":
                            approved_row = row
                            break
                        if status in {"rejected", "denied", "expired", "cancelled", "canceled"}:
                            break
                        await asyncio.sleep(2)
                    if approved_row is None:
                        result = {"blocked": True, "approval_id": approval_id,
                                  "reason": "approval rejected/timeout"}
                    else:
                        from app.kernel.context import (
                            reset_approved_actions, reset_once_approvals,
                            set_approved_actions, set_once_approvals,
                        )
                        approved_token = set_approved_actions({name})
                        once_token = None
                        if str(approved_row.get("scope") or "once") != "task":
                            once_token = set_once_approvals({name: approval_id})
                        try:
                            result = await execute_tool(name, args, user_id=user_id,
                                                       task_id=agent_id)
                        finally:
                            if once_token is not None:
                                reset_once_approvals(once_token)
                            reset_approved_actions(approved_token)
                        yield {"type": "approval_resolved", "step": step,
                               "approval_id": approval_id, "name": name}

                # M5: 检测暂停信号（验证码/高风险）
                if isinstance(result, dict) and "__pause__" in result:
                    pause_info = result["__pause__"]
                    from app.agent.task_registry import get_registry
                    from app.config import settings as _settings
                    _reg = get_registry()
                    _timeout = int(getattr(_settings, "captcha_pause_timeout", 300) or 300)
                    _reg.mark_paused(
                        agent_id,
                        reason=pause_info.get("reason", "captcha"),
                        payload=pause_info.get("payload") or {},
                        hint=pause_info.get("hint", ""),
                        timeout_sec=_timeout,
                    )
                    yield {
                        "type": "pause",
                        "reason": pause_info.get("reason", "captcha"),
                        "payload": pause_info.get("payload") or {},
                        "hint": pause_info.get("hint", ""),
                        "timeoutAt": time.time() + _timeout,
                    }
                    _resumed = await _reg.wait_resume(agent_id, timeout_sec=_timeout)
                    if _resumed is None:
                        yield {"type": "error", "content": "验证码暂停超时，任务失败"}
                        _reg.mark_failed(agent_id, "验证码暂停超时")
                        return
                    yield {"type": "resume", "data": _resumed}
                    resume_payload = (_resumed or {}).get("payload") or {}
                    retry_args = dict(args)
                    do_retry = False
                    for key in ("captchaCode", "captchaToken", "riskToken", "cookie"):
                        if resume_payload.get(key):
                            retry_args[key] = resume_payload[key]
                            do_retry = True
                    if resume_payload.get("input") and not retry_args.get("riskToken"):
                        retry_args["riskToken"] = resume_payload["input"]
                        do_retry = True
                    # 通用验证码表单：把 code 填回原 form 的 hidden 字段并 POST。
                    pause_payload = pause_info.get("payload") or {}
                    code = (resume_payload.get("captchaCode")
                            or resume_payload.get("input")
                            or resume_payload.get("riskToken") or "")
                    if pause_payload.get("inputName") and code:
                        from urllib.parse import urlencode, urljoin

                        fields = dict(pause_payload.get("formFields") or {})
                        fields[pause_payload["inputName"]] = code
                        retry_args = {
                            **args,
                            "method": str(pause_payload.get("formMethod") or "POST").upper(),
                            "url": urljoin(str(args.get("url") or ""),
                                           pause_payload.get("formAction")
                                           or args.get("url") or ""),
                            "body": urlencode(fields),
                            "bodyEncoding": "form",
                        }
                        do_retry = True
                    retry_result = None
                    if do_retry:
                        retry_result = await execute_tool(
                            name, retry_args, user_id=user_id, task_id=agent_id,
                        )
                        yield {"type": "tool_call", "step": step, "name": name,
                               "args": retry_args, "retry": True}
                        yield {"type": "tool_result", "step": step, "name": name,
                               "result": retry_result, "retry": True}
                    messages.append({
                        "role": "tool",
                        "tool_call_id": tc_id,
                        "content": json.dumps(
                            {"resumed": True, "user_input": _resumed,
                             "retry_result": retry_result},
                            ensure_ascii=False, default=str,
                        ),
                    })
                    break  # 跳出本次 tool_calls 循环，进入下一轮 LLM 决策

                # 截断：完整 JSON 字符串，超长则截断为字符串
                result_str = json.dumps(result, ensure_ascii=False, default=str)
                if len(result_str) > MAX_TOOL_RESULT:
                    truncated = result_str[:MAX_TOOL_RESULT]
                    result = {"truncated": True, "preview": truncated}
                    result_str = json.dumps(result, ensure_ascii=False, default=str)

                # 工具结果视为不可信数据：注入/越狱检测 + 结构化隔离，
                # 防止被扫页面里的“ignore previous instructions”劫持 agent。
                from app.security.untrusted import wrap_tool_result
                result_str, _sec = wrap_tool_result(result_str, tool=name)

                if _is_progress(result):
                    _last_progress = step
                    _progress_events += 1

                yield {"type": "tool_result", "step": step, "name": name,
                       "result": result, "security": _sec}

                # S8-06 接线：把本步产物写入任务工区（异常不得打断主循环）
                _s806_write_step(agent_id, step, name, args, result)

                messages.append({
                    "role": "tool",
                    "tool_call_id": tc_id,
                    "content": result_str,
                })

            # 无进展兜底（每轮 tool_calls 执行完后检查一次）
            if NO_PROGRESS_LIMIT and step - _last_progress >= NO_PROGRESS_LIMIT:
                yield {
                    "type": "report",
                    "content": f"🔁 连续 {NO_PROGRESS_LIMIT} 步无新产出，任务结束。已完成 {_progress_events} 个有效操作。\n\n可点击「从断点继续」检查上下文后重试。",
                    "incomplete": True,
                    "steps": step,
                    "progressEvents": _progress_events,
                }
                yield {"type": "done", "elapsed": round(time.time() - started, 1)}
                return

        # 超过步数预算（只有有上限时才到这里，无上限靠 no-progress / time-limit 退出）
        yield {
            "type": "report",
            "content": f"⚠️ 达到步数上限 {_budget}，任务暂停。已完成 {_progress_events} 个有效操作。\n\n可点击「从断点继续」以相同预算续跑。",
            "incomplete": True,
            "steps": _budget,
            "progressEvents": _progress_events,
        }
        yield {"type": "done", "elapsed": round(time.time() - started, 1)}
    finally:
        unregister_intervene_queue(agent_id)


# =====================================================
# Phase 5：后台任务执行
# =====================================================

async def _persist_verified_findings(task) -> None:
    """Automatically persist verified hypotheses as Findings."""
    tree = getattr(task, "tree", {}) or {}
    target = (tree.get("target") or {}).get("url") or getattr(task, "url", "")
    for h in tree.get("hypotheses") or []:
        if not isinstance(h, dict) or h.get("status") != "verified":
            continue
        evidence = h.get("evidence_ids") or []
        if not evidence:
            continue
        try:
            await execute_tool(
                "finding_create",
                {
                    "title": str(h.get("claim") or "verified hypothesis")[:200],
                    "vulnType": str(h.get("dimension") or "business"),
                    "severity": str(h.get("severity") or "medium"),
                    "confidence": float(h.get("confidence") or 0.5),
                    "locationUrl": target or "unknown",
                    "locationMethod": "GET",
                    "description": str(h.get("claim") or "")[:2000],
                    "evidenceIds": evidence,
                },
                user_id=getattr(task, "user_id", 0),
                task_id=getattr(task, "task_id", ""),
            )
        except Exception:  # noqa: BLE001
            logger.exception("auto finding persist failed task=%s hyp=%s",
                             getattr(task, "task_id", ""), h.get("id"))


async def run_agent_in_background(registry, task, creds) -> None:
    """
    在后台 asyncio.Task 里跑 agent，事件写入 registry。

    - registry: TaskRegistry 单例
    - task: AgentTask（含 task_id / url / hint / mode）
    - creds: UserCredentials（BYOK）

    与 run_agent 的区别：
    - run_agent 是 AsyncGenerator（SSE 直连场景）
    - 本函数是"生产者"——事件写入 registry，由订阅者通过 /stream 拉取
    """
    from app.providers.context import use as use_user_creds

    task_id = task.task_id
    started = time.time()
    registry.mark_running(task_id)
    try:
        _resume_ctx = registry.get_resume_context(task_id) if getattr(task, "resume_mode", False) else None
        with use_user_creds(creds):
            async for event in run_agent(
                seed_url=task.url,
                user_hint=task.hint,
                mode=task.mode,
                agent_id=task_id,
                user_id=task.user_id,
                resume_context=_resume_ctx,
                task_id=task_id,
            ):
                # 每条事件写入 registry（内部自动增量落盘）
                registry.append_event(task_id, event)

                # 关键事件处理
                etype = event.get("type")
                if etype == "stop_requested":
                    registry.set_stop_requested(task_id, event.get("content", "用户请求停止"))
                if etype == "report":
                    t = registry.get(task_id)
                    if t is not None:
                        try:
                            await _persist_verified_findings(t)
                        except Exception:  # noqa: BLE001
                            logger.exception("auto findings failed task=%s", task_id)
                    if t is not None and t.stop_requested:
                        registry.mark_stopped(task_id, t.finalize_reason or "用户主动停止",
                                              report=event.get("content", ""))
                    else:
                        registry.mark_done(task_id, event.get("content", ""))
                elif etype == "error":
                    # 不立刻 mark_failed —— LLM 可能后续还会继续
                    # 只有 run_agent 退出后才判断
                    pass
    except asyncio.CancelledError:
        # 用户主动停止（Task.cancel 会抛这个）
        logger.info("任务被取消 task_id=%s", task_id)
        t = registry.get(task_id)
        report = ""
        if t is not None:
            from app.agent.report import finalize_from_task

            registry.mark_finalizing(task_id, "用户主动停止")
            report = finalize_from_task(t, "用户主动停止")
            registry.append_event(task_id, {"type": "report", "content": report,
                                            "reason": "user_stop"})
        registry.mark_stopped(task_id, "用户主动停止", report=report)
        raise   # ★ 必须重新抛出，让 asyncio 状态一致
    except Exception as e:
        logger.exception("后台 Agent 任务异常 task_id=%s", task_id)
        t = registry.get(task_id)
        report = ""
        if t is not None:
            from app.agent.report import finalize_from_task

            registry.mark_finalizing(task_id, f"异常：{type(e).__name__}")
            report = finalize_from_task(t, f"异常：{type(e).__name__}")
            registry.append_event(task_id, {"type": "report", "content": report,
                                            "reason": "error"})
        registry.mark_failed(task_id, f"{type(e).__name__}: {e}", report=report)
        return

    # run_agent 正常退出后，如果没收到 report 也没失败，视为失败，但仍给报告
    t = registry.get(task_id)
    if t and t.state in ("running", "planning", "finalizing", "paused"):
        from app.agent.report import finalize_from_task

        registry.mark_finalizing(task_id, "任务未产出最终报告即结束")
        reason = "用户请求停止" if getattr(t, "stop_requested", False) else "任务未产出最终报告即结束"
        report = finalize_from_task(t, reason)
        registry.append_event(task_id, {"type": "report", "content": report,
                                        "reason": "user_stop" if getattr(t, "stop_requested", False)
                                        else "missing_report"})
        if getattr(t, "stop_requested", False):
            registry.mark_stopped(task_id, "用户请求停止", report=report)
        else:
            registry.mark_failed(task_id, "任务未产出报告即结束", report=report)

    logger.info("后台 Agent 任务结束 task_id=%s elapsed=%.1fs",
                task_id, time.time() - started)


# =====================================================
# S8-06 接线：触发器评估 + 工区落盘（追加式改动，主循环只多两行调用）
# =====================================================
# 两者都是旁路：失败不影响本步决策，但必须每步真调，否则中断现场无法复盘。


def _s806_shrink(value):
    """按层截断结果（单字段上限 2000 字符），避免整段 HAR 每步重复写盘。"""
    if isinstance(value, dict):
        return {str(k): _s806_shrink(v) for k, v in list(value.items())[:12]}
    if isinstance(value, (list, tuple)):
        return [_s806_shrink(item) for item in list(value)[:12]]
    if isinstance(value, str) and len(value) > 2000:
        return value[:2000] + "...[truncated]"
    return value


def _s806_snapshot(tree: dict) -> tuple[list[dict], str]:
    """假设树拍平成触发器上下文：verified → findings；目标三态 met/unmet/pending。"""
    findings: list[dict] = []
    statuses: set[str] = set()
    for hyp in (tree or {}).get("hypotheses") or []:
        if not isinstance(hyp, dict):
            continue
        status = str(hyp.get("status") or "")
        statuses.add(status)
        if status == "verified":
            findings.append({"finding_id": str(hyp.get("id") or ""),
                             "severity": str(hyp.get("severity") or "medium"),
                             "confidence": float(hyp.get("confidence") or 0.5),
                             "vuln_class": str(hyp.get("dimension") or "")})
    if "verified" in statuses:
        goal = "met"
    elif statuses and statuses <= {"rejected", "exhausted"}:
        goal = "unmet"
    else:
        goal = "pending"
    return findings, goal


async def _s806_step_triggers(agent_id: str, seed_url: str, user_hint: str,
                              step: int, tree: dict) -> None:
    """每步开始前评估触发器；新任务由 trigger_service 真调 TaskRegistry 起出来。"""
    try:
        from app.triggers.trigger_service import get_service

        findings, goal_status = _s806_snapshot(tree)
        context = {"task_id": str(agent_id or ""), "findings": findings,
                   "goal_status": goal_status}
        # 触发器库是同步 I/O（内存或 SQLite），丢线程池，别卡事件循环。
        fired = await asyncio.to_thread(get_service().evaluate_and_fire, context)
        if fired:
            logger.info("S8-06 触发器已触发 step=%s count=%s", step, len(fired))
    except Exception:  # noqa: BLE001 - 旁路，绝不能打断主循环
        logger.warning("S8-06 触发器评估失败 step=%s（已忽略）", step, exc_info=True)


def _s806_write_step(agent_id: str, step: int, tool_name: str,
                     args: dict, result) -> None:
    """把本步产物写进任务工区 ``steps/step-NNNN-tool.json``（异常只记日志）。"""
    try:
        from app.routers.workspace_api import get_store

        payload = json.dumps({"step": int(step), "tool": str(tool_name),
                              "args": _s806_shrink(args),
                              "result": _s806_shrink(result),
                              "at": time.time()}, ensure_ascii=False, default=str)
        slug = re.sub(r"[^A-Za-z0-9._-]+", "_", str(tool_name or ""))[:60] or "tool"
        get_store().write_file(str(agent_id or ""),
                              f"steps/step-{int(step):04d}-{slug}.json", payload)
    except Exception:  # noqa: BLE001 - 工区落盘失败不影响本步结果
        logger.warning("S8-06 工区落盘失败 step=%s tool=%s（已忽略）",
                       step, tool_name, exc_info=True)
