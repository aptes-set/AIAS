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
import json
import logging
import time
import uuid
from typing import AsyncGenerator

from app.agent.tools import ALL_TOOLS
from app.agent.executor import execute_tool
from app.llm import llm

logger = logging.getLogger(__name__)


MAX_STEPS = 30          # 硬兜底：防止 LLM 死循环
MAX_TOOL_RESULT = 6000  # 单次 tool 结果回填给 LLM 的最大字符（防止 context 爆炸）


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


PENTEST_SYSTEM_PROMPT = """You are a senior penetration testing AI agent (Sentinel-X). Your mission: perform an authorized security assessment of a target website.

## Workflow

1. **Reconnaissance**: ALWAYS start by calling `crawl_website` to understand the site structure.
2. **Analysis loop**: Based on findings, decide which analysis tools to call.
   **CRITICAL: You MUST call all five dimension-analysis tools before producing the report:**
   - `analyze_dev_mindset` — 开发者思维分析（必调）
   - `analyze_psychology` — 心理学画像（必调）
   - `analyze_dataflow` — 数据流推理（必调）
   - `analyze_js` — JS 逆向分析（必调，除非目标无 JS）
   - `analyze_crypto` — 密码学审计（必调，除非目标无加密）
   其他工具：
   - `crawl_website` — 递归爬取目标
   - `fetch_js_content` — 下载 JS 源码
   - `search_knowledge` — 知识库检索（辅助）
   **The final report MUST contain a complete 五维分析结论 chapter with all five dimensions.**
3. **Iterate**: Keep calling tools until you have enough evidence to produce a report. Do not stop after one tool call.
4. **Report**: When sufficient, output a comprehensive Markdown report (no more tool calls).

## Report Structure

报告必须严格按以下 6 章结构输出，**不能省略任何一章**：

# 渗透测试报告

## 一、目标概况
（目标 URL、技术栈、测试模式、侦察结果概况）

## 二、攻击面地图
（URL 列表、API 路由、JS 文件、表单、敏感路径）

## 三、风险点列表（按严重程度）
每个风险点：
- 风险类型 / 严重程度 / 证据（哪个 tool 返回的什么）/ 攻击链 / 调用链 / 修复建议

## 四、五维分析结论
**这是本报告的核心章节。必须完整还原以下五维分析的输出**，每一项都要有独立子章节：

### 4.1 开发者思维分析
（还原 analyze_dev_mindset 的结论：matched_patterns 表格 + predicted_vuln_types + risk_modules + explanation）

### 4.2 心理学画像
（还原 analyze_psychology 的结论：developer_profile 各维度评分 + predicted_vuln_priorities + test_recommendations）

### 4.3 数据流推理
（还原 analyze_dataflow 的结论：risk_findings 列表，每条含 endpoint / risk_type / param / reasoning / test_suggestion）

### 4.4 JS 逆向分析
（还原 analyze_js 的结论：code_snippet 位置 + risk_type + confidence + explanation）

### 4.5 密码学审计
（还原 analyze_crypto 的结论：algorithm + risk_level + findings）

**如果某一维未调用或结果为空，写「本维度未采集到有效数据」并说明原因。**

## 五、攻击链汇总
（把各维度的发现串成完整攻击链）

## 六、修复建议（按优先级）
（P0/P1/P2/P3 分级）

## Rules

- **务必完整还原五维分析结论**，不要只写一句话概括。
- 五维章节是报告的核心价值，**要详细到可以单独看这一章就理解全部发现**。
- 如果某一维产出了表格/列表，**报告里也用表格/列表还原**。

## Rules

- Always cite evidence (tool name + returned data).
- Prefer business-logic vulnerabilities (IDOR, privilege escalation, payment bypass, auth logic flaws).
- For each finding, explain the ATTACK CHAIN and CALL CHAIN when applicable.
- Answer in Chinese if user hint is Chinese, otherwise English.
- Be thorough — this is a real security assessment, not a demo.
- If user sends an instruction mid-way (role=user with [用户干预] prefix), follow it immediately.

## Stop condition

Produce the final report when:
- You have analyzed all discovered JS/API/forms, OR
- You have found clear attack chains, OR
- You have called tools more than 15 times and further calls would not add value.
"""


async def run_agent(
    seed_url: str,
    user_hint: str = "",
    mode: str = "auto",
    agent_id: str | None = None,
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
                f"Mode: {mode}\n\n"
                f"Begin the assessment. Start with crawl_website."
            ),
        },
    ]

    yield {"type": "start", "target": seed_url, "mode": mode, "agent_id": agent_id}

    try:
        for step in range(1, MAX_STEPS + 1):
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

            # ---------- 1. LLM 决策 ----------
            try:
                resp = await llm.chat_with_tools(messages, ALL_TOOLS, tool_choice="auto")
            except Exception as e:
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

            # ---------- 3. 没有 tool_calls → 最终报告 ----------
            if not tool_calls:
                report = content or "（LLM 未返回报告内容）"
                yield {"type": "report", "content": report, "steps": step, "elapsed": round(time.time() - started, 1)}
                yield {"type": "done", "elapsed": round(time.time() - started, 1)}
                return

            # ---------- 4. 把 assistant 的 tool_calls 消息追加 ----------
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

                result = await execute_tool(name, args)

                # 截断：完整 JSON 字符串，超长则截断为字符串
                result_str = json.dumps(result, ensure_ascii=False, default=str)
                if len(result_str) > MAX_TOOL_RESULT:
                    truncated = result_str[:MAX_TOOL_RESULT]
                    result = {"truncated": True, "preview": truncated}
                    result_str = json.dumps(result, ensure_ascii=False, default=str)

                yield {"type": "tool_result", "step": step, "name": name, "result": result}

                messages.append({
                    "role": "tool",
                    "tool_call_id": tc_id,
                    "content": result_str,
                })

        # 超过 MAX_STEPS
        yield {"type": "report", "content": f"⚠️ 达到最大步数 {MAX_STEPS}，任务结束。", "steps": MAX_STEPS}
        yield {"type": "done", "elapsed": round(time.time() - started, 1)}
    finally:
        unregister_intervene_queue(agent_id)


# =====================================================
# Phase 5：后台任务执行
# =====================================================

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
    try:
        with use_user_creds(creds):
            async for event in run_agent(
                seed_url=task.url,
                user_hint=task.hint,
                mode=task.mode,
                agent_id=task_id,
            ):
                # 每条事件写入 registry（内部自动增量落盘）
                registry.append_event(task_id, event)

                # 关键事件处理
                etype = event.get("type")
                if etype == "report":
                    registry.mark_done(task_id, event.get("content", ""))
                elif etype == "error":
                    # 不立刻 mark_failed —— LLM 可能后续还会继续
                    # 只有 run_agent 退出后才判断
                    pass
    except asyncio.CancelledError:
        # 用户主动停止（Task.cancel 会抛这个）
        logger.info("任务被取消 task_id=%s", task_id)
        registry.mark_stopped(task_id, "用户主动停止")
        raise   # ★ 必须重新抛出，让 asyncio 状态一致
    except Exception as e:
        logger.exception("后台 Agent 任务异常 task_id=%s", task_id)
        registry.mark_failed(task_id, f"{type(e).__name__}: {e}")
        return

    # run_agent 正常退出后，如果没收到 report 也没失败，视为失败
    t = registry.get(task_id)
    if t and t.state == "running":
        registry.mark_failed(task_id, "任务未产出报告即结束")

    logger.info("后台 Agent 任务结束 task_id=%s elapsed=%.1fs",
                task_id, time.time() - started)
