"""ReflectionAgent（CP-4 · 4.5）：验证失败后的"复盘 → 下一轮假设 → 经验沉淀"。

触发时机：一次 intent 的分支验证结束后，只要 verdict 不是 confirmed（rejected /
needs_human）就跑一次复盘。默认**不额外调用 LLM**：
- 先用确定性规则解释失败原因（鉴权拒绝 / 对象不存在 / 缺 expect / 超时 / 无证据）；
- 有 LLM 且允许时才补一轮"换参数/换角色/换接口"的建议，严格 JSON、解析失败即丢弃；
- 复盘结果不进 Finding，只回写经验库与 verificationPlan.reflection，供下一轮规划参考。

设计原则（与验证器一致）：复盘只产出"建议"，不直接改判定；任何异常都不阻塞主流程。
"""
from __future__ import annotations

import json
import logging
import re
from typing import Any, Optional

logger = logging.getLogger(__name__)

REFLECTION_SYSTEM = (
    "You are a security testing AI assistant. Always respond with valid JSON only, "
    "no markdown fences, no explanation."
)

REFLECTION_PROMPT = """你在复盘一次失败的漏洞验证。下面是 intent 与各验证分支的结果：

intent: {intent}
verdict: {verdict}
rationale: {rationale}
branches: {branches_json}

请只输出严格 JSON：
{{
  "false_positive_risk": "low | medium | high",
  "lessons": ["一句话可复用的经验"],
  "next_actions": [
    {{
      "type": "retry | switch_identity | enumerate_object | relax_expect | stop",
      "reason": "为什么",
      "branch_type": "authz | injection | other",
      "args_patch": {{}}
    }}
  ]
}}
不要编造未出现过的域名/路径/参数。next_actions 最多 3 条。"""


def _resp_status(branch: dict[str, Any]) -> int:
    try:
        return int(branch.get("_status") or 0)
    except (TypeError, ValueError):
        return 0


def _note(branch: dict[str, Any]) -> str:
    return str(branch.get("notes") or "")


def deterministic_reflection(
    intent: dict[str, Any],
    branches: list[dict[str, Any]],
    *,
    verdict: str,
    rationale: Optional[list[str]] = None,
) -> dict[str, Any]:
    """无 LLM 的复盘：把失败模式映射成可执行的下一步建议。"""
    rationale = rationale or []
    lessons: list[str] = []
    actions: list[dict[str, Any]] = []
    risk = "low"

    if verdict == "confirmed":
        return {"false_positive_risk": "low", "lessons": [], "next_actions": [],
                "source": "deterministic"}

    if not branches:
        lessons.append("没有可执行分支：先补充带 URL 与参数的可复现观测再验证")
        actions.append({"type": "stop", "reason": "缺少可执行观测", "branch_type": "other",
                        "args_patch": {}})
        risk = "medium"

    statuses = [_resp_status(b) for b in branches]
    notes = " ".join(_note(b) for b in branches).lower()
    # Branch 序列化后不带响应状态，judge note 里会写 "(401)" / "status=403"，
    # 这里补充从文本里识别状态码，避免复盘对"被拒"失明。
    notes_codes = [int(c) for c in re.findall(r"\b([45]\d\d)\b", notes)]
    statuses.extend(notes_codes)

    if any(s in (401, 403) for s in statuses):
        risk = "medium"
        lessons.append("401/403 说明对象级鉴权生效，应改用第二账号或低权限角色对照")
        actions.append({
            "type": "switch_identity",
            "reason": "当前凭据被拒，换受害者账号/低权限账号做对照",
            "branch_type": "authz",
            "args_patch": {"sessionId": "victim"},
        })

    if any(s == 404 for s in statuses):
        lessons.append("404 多为对象不可见或标识不存在，优先用列表/搜索接口枚举真实对象 id")
        actions.append({
            "type": "enumerate_object",
            "reason": "对象标识无效，先从列表接口取有效 id 再替换",
            "branch_type": "authz",
            "args_patch": {},
        })

    if "expect" in notes or "缺少可判定期望" in notes:
        lessons.append("分支缺少 expect，判定无法机械化；补 status/contains 后再跑")
        actions.append({
            "type": "relax_expect",
            "reason": "补全可机械判定的期望条件",
            "branch_type": "other",
            "args_patch": {"expect": {"status_in": [200, 201, 204]}},
        })

    if "timeout" in notes or "超时" in notes or "执行失败" in notes:
        lessons.append("执行超时/失败会污染判定，先降并发或延长超时再复测")
        actions.append({
            "type": "retry",
            "reason": "排除网络抖动后重试同一分支",
            "branch_type": "other",
            "args_patch": {"timeout": 60},
        })

    if any("evidence" in str(x).lower() for x in rationale) or "证据" in " ".join(rationale):
        lessons.append("成功但缺 evidence_ref 会被 fail-closed 降级，需保留 exchange_id")

    if not lessons:
        lessons.append("响应差异不足以判定，需扩大对照维度（多角色/多接口/多参数）")

    if len(actions) > 3:
        actions = actions[:3]
    return {
        "false_positive_risk": risk,
        "lessons": lessons,
        "next_actions": actions,
        "source": "deterministic",
    }


def _extract_json(text: Any) -> dict:
    if isinstance(text, dict):
        return text
    if not isinstance(text, str):
        return {}
    text = text.strip()
    for candidate in (text, *re.findall(r"```json\s*(.*?)```", text, re.S),
                      *re.findall(r"\{.*\}", text, re.S)):
        try:
            v = json.loads(candidate)
            if isinstance(v, dict):
                return v
        except Exception:  # noqa: BLE001
            continue
    return {}


class ReflectionAgent:
    """把一次验证结果复盘成"下一轮建议 + 经验"。

    llm: 可选，需实现 `async chat_json(system, user) -> dict|str`；
    enabled: False 时完全不调用 LLM（默认，测试与离线场景）。
    """

    def __init__(self, llm: Any = None, *, enabled: bool = False, max_actions: int = 3) -> None:
        self.llm = llm
        self.enabled = enabled
        self.max_actions = max(1, int(max_actions))

    async def reflect(
        self,
        intent: dict[str, Any],
        branches: list[dict[str, Any]],
        *,
        verdict: str,
        rationale: Optional[list[str]] = None,
        vuln_type: str = "unknown",
    ) -> dict[str, Any]:
        base = deterministic_reflection(intent, branches, verdict=verdict, rationale=rationale)
        base["vuln_type"] = vuln_type
        base["verdict"] = verdict

        if not (self.enabled and self.llm is not None and verdict != "confirmed"):
            return base

        try:
            raw = await self.llm.chat_json(
                REFLECTION_SYSTEM,
                REFLECTION_PROMPT.format(
                    intent=(intent.get("content") or "")[:1500],
                    verdict=verdict,
                    rationale=json.dumps(rationale or [], ensure_ascii=False),
                    branches_json=json.dumps(
                        [{k: v for k, v in b.items() if k != "args"} for b in branches],
                        ensure_ascii=False,
                    )[:4000],
                ),
            )
        except Exception:  # noqa: BLE001
            logger.exception("Reflection LLM 调用失败，保留确定性复盘")
            return base

        parsed = _extract_json(raw)
        if not parsed:
            return base

        llm_actions = parsed.get("next_actions")
        if isinstance(llm_actions, list):
            cleaned = [a for a in llm_actions if isinstance(a, dict) and a.get("type")]
            # 确定性建议优先，LLM 建议补充到上限
            seen = {(a.get("type"), a.get("branch_type")) for a in base["next_actions"]}
            for a in cleaned:
                key = (a.get("type"), a.get("branch_type"))
                if key in seen or not isinstance(a.get("args_patch", {}), dict):
                    continue
                seen.add(key)
                base["next_actions"].append(a)
                if len(base["next_actions"]) >= self.max_actions:
                    break

        llm_lessons = parsed.get("lessons")
        if isinstance(llm_lessons, list):
            for item in llm_lessons[:3]:
                if isinstance(item, str) and item.strip() and item.strip() not in base["lessons"]:
                    base["lessons"].append(item.strip()[:300])

        risk = str(parsed.get("false_positive_risk") or "").lower()
        if risk in ("low", "medium", "high"):
            base["false_positive_risk"] = risk
        base["source"] = "llm+deterministic"
        return base


def reflection_experience_payload(
    reflection: dict[str, Any], *, pattern_id: Optional[str], elapsed_ms: int = 0,
) -> dict[str, Any]:
    """把复盘结果转成 attack_experience 回写载荷（供经验库召回）。"""
    result = "partial" if reflection.get("verdict") == "needs_human" else "failed"
    return {
        "attackPatternId": pattern_id or "authz-reflection",
        "result": result,
        "attemptPlan": {
            "reflection": {
                "verdict": reflection.get("verdict"),
                "risk": reflection.get("false_positive_risk"),
            }
        },
        "effectivePayloads": [
            a.get("args_patch", {}) for a in reflection.get("next_actions", [])
            if a.get("args_patch")
        ],
        "failureReason": "；".join(reflection.get("lessons") or [])[:500],
        "elapsedMs": int(elapsed_ms),
    }
