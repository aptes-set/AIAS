"""One-shot: N-36 完全关闭（UI 选择器也做了），更新 LIMITS / FINAL / STATE。"""
from __future__ import annotations

import pathlib

LIMITS = pathlib.Path("docs/00-LIMITS-AND-EXCLUSIONS.md")
FINAL = pathlib.Path("docs/REPORT-2026-12-10-FINAL.md")
STATE = pathlib.Path("docs/STATE-MASTER.md")

FINAL_UPD = """### 四之补 13 · N-36 **完全关闭**（UI 选择器补上了）

上一轮只做到"后端接口 + API client"，这一轮把 `AuthPanel.vue` 的复用入口补上：

```text
AuthPanel.vue
- import fetchLoginHandoffScreens；onMounted 里 loadRemoteLabels()（best-effort，接口挂了整块隐藏，不弹错）
- 会话面板底部出现「其它任务用过：[下拉]」，选项来自 /login-handoff/screens（过滤掉已在列表里的、
  已失效的 label，按 label 去重）；选中 -> adoptRemoteLabel() -> addSession(label) 多出一个登录位
- data-test 标记：session-remote / session-remote-select（便于回归）

tests/auth-panel.test.js
- mock 补 fetchLoginHandoffScreens，beforeEach 默认返回空（避免干扰既有 10 条）
- 新增 1 条：「跨任务 label 出现在会话面板并可被复用」—— 断言调用参数是 {limit: 50}、
  面板出现 session-remote、触发 change 后 session-row 数量 +1
- 实测：npx vitest run tests/auth-panel.test.js -> 11 passed（原 10 + 新 1）
```

GLOBAL 9/9（G-05a 前端单测 + G-05b 构建都过）。N-36 从"部分关闭"改为**关闭**。

"""


def main() -> int:
    text = FINAL.read_text(encoding="utf-8")
    if "四之补 13" not in text:
        anchor = "## 五、已知限制与缺陷全表"
        text = text.replace(anchor, FINAL_UPD + anchor, 1)
        FINAL.write_text(text, encoding="utf-8")
        print("final updated")

    limits = LIMITS.read_text(encoding="utf-8")
    old = "N-36  【批 2A 登记，2026-12-10 部分关闭】"
    if old in limits:
        start = limits.find(old)
        end = limits.find("\n\n", start)
        new_block = (
            "N-36  【批 2A 登记，2026-12-10 **关闭**】`/login-handoff/*` 的 label 已透传到前端；\n"
            "      跨任务枚举：后端 `GET /api/v1/login-handoff/screens`（按当前用户汇总 task_id + label + usable，\n"
            "      不含 cookie 明文；limit 上限 200），前端 `AuthPanel` 底部「其它任务用过」下拉可复用 label，\n"
            "      选中即 `addSession(label)` 多一个登录位。单测：后端 2 条 + 前端 1 条（vitest 11 passed），\n"
            "      GLOBAL 9/9。同 label 的\"重复打开页面\"是幂等复用，只有 `create=true` 才判重复 label（409）。"
        )
        limits = limits[:start] + new_block + limits[end:]
        LIMITS.write_text(limits, encoding="utf-8")
        print("limits updated")

    state = STATE.read_text(encoding="utf-8")
    if "N-36 已关闭" not in state:
        state = state.replace(
            "## N-36（部分关闭，2026-12-10 22:33）",
            "## N-36（已关闭，2026-12-10 22:40）", 1)
        state += ("\n- 2026-12-10 22:40 追记：`AuthPanel.vue` 的跨任务 label 复用下拉已补（session-remote），\n"
                  "  前端单测 11 passed（含新增 1 条），GLOBAL 9/9 -> N-36 关闭。\n")
        STATE.write_text(state, encoding="utf-8")
        print("state updated")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
