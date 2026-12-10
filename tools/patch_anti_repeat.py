"""方案②：reasoner 反重复（最近 N 个动作入 prompt + 回落时轮换工具族），带开关默认关。"""
from __future__ import annotations

import pathlib

PATH = pathlib.Path("ai-platform/app/runtime/reasoner.py")

HELPERS = '''
# ---------------------------------------------------------------- L6 ⑦ 方案②：反重复（默认关）

# 运行时"换动作"的粒度：换**工具族**而不是换 URL —— 换 URL 只是同一类请求多打一次，
# 换族才会换到不同机制（例如从 recon.http 换到 authz.idor），才可能产生新证据。
ANTI_REPEAT_FAMILIES = ("recon.http", "authz.idor", "web.sqli", "web.xss", "web.upload", "web.ssrf")


def anti_repeat_enabled() -> bool:
    """REASONER_ANTI_REPEAT=1 时启用（默认关：不改产品既有行为）。"""
    import os

    return (os.getenv("REASONER_ANTI_REPEAT", "0") or "").strip().lower() in ("1", "true", "on", "yes")


def anti_repeat_note(context) -> str:
    """把"已经试过的动作"整段塞进 prompt，并明确要求换族。"""
    recent = [
        normalize_action(item.get("next_action"))
        for item in (context.recent_decisions or [])[-5:]
    ]
    recent = [item for item in recent if item]
    if not recent:
        return ""
    tried = " | ".join(recent)
    return (
        "\\nANTI-REPEAT: the following actions were already tried and MUST NOT be repeated: "
        f"{tried}\\nPick a DIFFERENT tool family (not merely a different URL or a variant suffix)."
    )


def anti_repeat_family(context) -> str:
    """回落时按 recent_decisions 条数轮换工具族。"""
    index = len(context.recent_decisions or []) % len(ANTI_REPEAT_FAMILIES)
    return ANTI_REPEAT_FAMILIES[index]


'''


def main() -> int:
    text = PATH.read_text(encoding="utf-8")
    if "def anti_repeat_enabled" in text:
        print("already patched")
        return 0
    anchor = "class Reasoner"
    if anchor not in text:
        print("Reasoner class not found")
        return 1
    text = text.replace(anchor, HELPERS.strip("\n") + "\n\n\n" + anchor, 1)

    # 1) _from_provider：把 anti-repeat 提示拼进 note
    old_call = "raw = await self.llm.chat_json(SYSTEM_PROMPT + guard_note(context) + note, payload)"
    new_call = ("extra = anti_repeat_note(context) if anti_repeat_enabled() else \"\"\n"
                "            raw = await self.llm.chat_json(\n"
                "                SYSTEM_PROMPT + guard_note(context) + note + extra, payload)")
    if old_call not in text:
        print("chat_json call not found")
        return 1
    text = text.replace(old_call, new_call, 1)

    # 2) _fallback：启用时轮换工具族
    old_cap = "        capability = self._infer_capability(context)"
    new_cap = ("        capability = (anti_repeat_family(context) if anti_repeat_enabled()\n"
               "                      else self._infer_capability(context))")
    if old_cap not in text:
        print("capability line not found")
        return 1
    text = text.replace(old_cap, new_cap, 1)
    PATH.write_text(text, encoding="utf-8")
    print("anti-repeat wired")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
