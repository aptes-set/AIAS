"""多轮澄清：缺什么就问什么，**最多 3 个**（规格书 §2.1 / P1 Step 7）。

设计原则：
1. **按"卡住执行的严重度"排序**，只问前 3 个——问 10 个问题等于让用户填表单；
2. 能推断的不问（例如目标已给、已声明只读）；
3. 每个问题都带 `why`（为什么问），用户可以跳过并用默认假设；
4. 结论可编辑：`assumption` 字段说明"不问的话我按什么做"。

这里只做**规则**排序，不调 LLM：澄清问题必须在毫秒级给出，且可复现。
"""
from __future__ import annotations

from typing import Any

MAX_QUESTIONS = 3

# (优先级, id, 问题, 为什么问, 不问的默认假设)
_CANDIDATES: tuple[tuple[int, str, str, str, str], ...] = (
    (100, "target", "这次要测的目标是什么？（URL / APP / API / 网段 / 源码仓库）",
     "没有目标就无法开始任何侦察", "无法开始"),
    (95, "authorization", "是否已获得书面授权？授权编号或客户联系人是什么？",
     "授权是硬门槛，报告需要引用它", "按未授权处理，只做只读侦察"),
    (90, "exclusions", "有哪些明确不能碰的资产或功能？（例如生产支付、真实用户数据）",
     "避免误伤生产，排除项会进内核范围强制", "不设置排除项"),
    (70, "success", "怎么算成功？（拿 flag / 证明漏洞 / 拿数据 / 出报告 / 验证修复）",
     "决定后续走验证链还是只出报告", "按'证明漏洞 + 出报告'处理"),
    (60, "constraints", "有没有只读、不爆破、限速、维护窗口这类约束？",
     "约束会改变可用工具与节奏", "按标准节奏（限速 5rps、不爆破）"),
    (50, "credentials", "需要登录才能测吗？账号/Token 怎么提供？",
     "认证面往往才是真正能打穿的地方", "不假设有账号，只测未认证面"),
    (40, "window", "允许的时间窗口是什么？",
     "窗口外执行会违反约定", "立即开始，不限窗口"),
)

# 判定"已经有答案"的线索
_AUTH_HINTS = ("授权", "authorized", "授权书", "合同", "委托")
_EXCLUSION_HINTS = ("排除", "不要碰", "别碰", "exclude", "除", "不允许")
_CONSTRAINT_HINTS = ("只读", "不爆破", "限速", "不要改", "no_dos", "readonly", "read_only")
_CRED_HINTS = ("账号", "密码", "token", "cookie", "登录", "credential", "apikey", "api key")
# 注意：不要用 "auth" 这种泛词——授权编号 "AUTH-1" 会误命中，导致无谓追问凭据
_AUTH_TASK_HINTS = ("idor", "越权", "oauth", "jwt", "后台", "admin", "登录态", "账号体系",
                    "认证", "bola", "权限提升")


def _text_of(profile: dict, extra_text: str) -> str:
    parts = [extra_text or ""]
    summary = profile.get("summary") or {}
    if isinstance(summary, dict):
        parts.extend(str(v) for v in summary.values())
    else:
        parts.append(str(summary))
    parts.append(" ".join(str(x) for x in (profile.get("goals") or [])))
    parts.append(" ".join(str(x) for x in (profile.get("focus") or [])))
    return "\n".join(parts).lower()


def _has(haystack: str, needles: tuple[str, ...]) -> bool:
    return any(n.lower() in haystack for n in needles)


def build_clarifications(
    profile: dict[str, Any],
    *,
    text: str = "",
    max_questions: int = MAX_QUESTIONS,
) -> list[dict]:
    """返回最多 ``max_questions`` 个澄清问题（已排序、已去重）。"""
    profile = profile or {}
    haystack = _text_of(profile, text)
    targets = profile.get("targets") or []
    constraints = profile.get("constraints") or {}
    credentials = profile.get("credentials") or []
    goals = profile.get("goals") or []

    missing: set[str] = set()

    if not targets:
        missing.add("target")
    if not _has(haystack, _AUTH_HINTS):
        missing.add("authorization")
    if not _has(haystack, _EXCLUSION_HINTS):
        missing.add("exclusions")
    if not goals:
        missing.add("success")
    if not constraints or not any(
        _has(haystack, _CONSTRAINT_HINTS) for _ in (0,)
    ):
        if not _has(haystack, _CONSTRAINT_HINTS):
            missing.add("constraints")
    # 只有"确实可能要登录"的任务才问凭据，避免无谓打扰
    needs_auth = _has(haystack, _AUTH_TASK_HINTS)
    if needs_auth and not credentials and not _has(haystack, _CRED_HINTS):
        missing.add("credentials")
    if not _has(haystack, ("窗口", "window", "时间", "小时", "today", "明天")):
        missing.add("window")

    picked = [c for c in sorted(_CANDIDATES, key=lambda x: -x[0]) if c[1] in missing][
        : max(0, int(max_questions))
    ]
    return [
        {
            "id": cid,
            "question": question,
            "why": why,
            "priority": priority,
            "assumption": assumption,
            "skippable": True,
        }
        for priority, cid, question, why, assumption in picked
    ]


def merge_answers(clarifications: list[dict], answers: dict[str, str]) -> list[dict]:
    """把用户回答并回澄清列表（供前端回显与审计）。"""
    out = []
    for item in clarifications or []:
        row = dict(item)
        answer = (answers or {}).get(item.get("id", ""))
        if answer is not None:
            row["answer"] = answer
            row["answered"] = True
        else:
            row["answered"] = False
        out.append(row)
    return out
