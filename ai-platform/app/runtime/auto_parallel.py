"""Deterministic default parallel crew for broad investigation tasks.

The main AgentSession remains the supervisor and final decision maker.  This
module only decides whether a task is broad enough to pre-spawn a small,
fixed set of independent read-only recon workers.  Specialist follow-up is
still driven by the supervisor model through spawn_agent.
"""
from __future__ import annotations

from typing import Any

NARROW_MARKERS = (
    "不要派子 agent", "不要派子agent", "不要使用子 agent", "不要使用子agent",
    "不要子 agent", "不要子agent", "不用子 agent", "不用子agent",
    "无需并行", "不用并行", "不要并行", "单步", "one-shot",
    "只调用一次", "不要做其他探测", "不要做其他", "只做一次",
)

EXPLICIT_AGENT_MARKERS = ("spawn_agent", "子 agent", "子agent", "subagent", "sub-agent")


def should_auto_parallel(hint: str | None) -> bool:
    """Whether the task should receive the default 3-worker recon crew."""
    text = (hint or "").strip().lower()
    if any(marker in text for marker in NARROW_MARKERS):
        return False
    # If the user explicitly prescribes a sub-agent choreography, let the
    # supervisor model handle it rather than double-spawning a default crew.
    if any(marker in text for marker in EXPLICIT_AGENT_MARKERS):
        return False
    return True


def default_roles(target: str, hint: str | None = None) -> list[dict[str, Any]]:
    """Fixed independent recon lanes. They only observe; no destructive actions."""
    scope = (hint or "").strip()[:800]
    common = (
        "只做授权范围内的只读/低噪声探测；不要登录、不要暴力破解、不要写入或修改目标。"
        "最多执行 10 轮工具调用，之后必须停止扩展并直接返回简短结论。"
        "每个结论必须给真实请求/响应摘要作为依据；停止工具调用后，直接返回 JSON 文本："
        "{summary, findings:[{title,severity,evidence_ids,detail}], next_steps:[...], limitations:[...]}。"
    )
    return [
        {
            "name": "recon",
            "role": "recon",
            "brief": (
                f"目标 {target} 的入口与页面侦察。请求根路径和可见链接、响应头/标题/技术指纹，"
                f"记录表单、JS 文件、接口线索和认证入口。任务补充：{scope or '无'}。{common}"
            ),
            "max_rounds": 14,
        },
        {
            "name": "surface",
            "role": "surface",
            "brief": (
                f"目标 {target} 的未授权暴露面排查。只读检查 robots.txt、sitemap、常见安全/配置文件、"
                f"备份与目录线索、错误页和公开接口，控制请求频率避免破坏。任务补充：{scope or '无'}。{common}"
            ),
            "max_rounds": 14,
        },
        {
            "name": "api",
            "role": "api",
            "brief": (
                f"目标 {target} 的前端 JS/API 面分析。从页面和 JS 提取 API 路由与参数线索，"
                f"检查 CORS/安全响应头/未授权只读数据访问；不做有副作用请求。任务补充：{scope or '无'}。{common}"
            ),
            "max_rounds": 14,
        },
    ]
