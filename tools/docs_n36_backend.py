"""One-shot: N-36 后半的进展（后端接口 + 前端 API client；UI 选择器仍未做）。"""
from __future__ import annotations

import pathlib

LIMITS = pathlib.Path("docs/00-LIMITS-AND-EXCLUSIONS.md")
FINAL = pathlib.Path("docs/REPORT-2026-12-10-FINAL.md")
STATE = pathlib.Path("docs/STATE-MASTER.md")

FINAL_SECTION = """### 四之补 12 · N-36 后半：后端接口做完，UI 选择器仍是缺口（不写成 PASS）

N-36 原文说"跨任务枚举上次的 label 需要后端 `GET /login-handoff/screens`"。这轮把接口做了：

```text
backend/.../controller/LoginHandoffScreensController.java   GET /api/v1/login-handoff/screens?limit=N
- 只按 SecurityContext 的当前用户查（不接受调用方传 user_id）
- 返回 [{id, task_id, label, role_tag, created_at, expires_at, revoked, usable}]
- 不含 cookies / headers / 密文字段；limit 缺省 50，上限 200（防一次拉全库）
frontend/src/api/tasks.js                                  fetchLoginHandoffScreens({limit})
backend/src/test/.../LoginHandoffScreensTest.java           2 条单测（含负向：不许回显密文；limit 被夹到 200）
```

实测：

```text
cd backend && .\\mvnw.cmd -Dtest=LoginHandoffScreensTest test
[INFO] Tests run: 2, Failures: 0, Errors: 0, Skipped: 0
[INFO] BUILD SUCCESS

powershell -File scripts\\acceptance.ps1 -Stage GLOBAL   -> 9/9（G-02 后端全量含这两条）
```

**仍然是 PARTIAL 的部分（明说）**：前端 `AuthPanel.vue` 里的"从其它任务挑一个 label 复用 /
删除别的任务的 label"这个**选择器 UI 没做** —— 只加了 API client。理由：AuthPanel 是 1300+ 行、
带多会话状态机（`sessions` / `reconcileServerLabels` / `useScreen`），在没有页面级回归的情况下
硬塞一个跨任务下拉风险大于收益。所以 N-36 记 **部分关闭**，写清楚差的是哪一块。

"""


def main() -> int:
    text = FINAL.read_text(encoding="utf-8")
    if "四之补 12" not in text:
        anchor = "## 五、已知限制与缺陷全表"
        text = text.replace(anchor, FINAL_SECTION + anchor, 1)
        FINAL.write_text(text, encoding="utf-8")
        print("final updated")

    limits = LIMITS.read_text(encoding="utf-8")
    old = "N-36  【批 2A 登记】"
    if old in limits:
        start = limits.find(old)
        end = limits.find("\n\n", start)
        new_block = (
            "N-36  【批 2A 登记，2026-12-10 部分关闭】`/login-handoff/*` 的 label 已透传到前端；\n"
            "      **跨任务枚举的后端接口已补**：`GET /api/v1/login-handoff/screens`\n"
            "      （按当前用户汇总 task_id + label + usable，不含任何 cookie 明文；limit 上限 200），\n"
            "      单测 2 条 + GLOBAL 9/9。**仍未做**：前端 `AuthPanel.vue` 的\"跨任务挑 label / 删 label\"选择器 UI\n"
            "      （只加了 `fetchLoginHandoffScreens()` API client）。\n"
            "      同 label 的\"重复打开页面\"是幂等复用，只有 `create=true` 才判重复 label（409）。"
        )
        limits = limits[:start] + new_block + limits[end:]
        LIMITS.write_text(limits, encoding="utf-8")
        print("limits updated")

    state = STATE.read_text(encoding="utf-8")
    if "N-36 后端接口已补" not in state:
        state += ("\n## N-36（部分关闭，2026-12-10 22:33）\n\n"
                  "- 已补：`GET /api/v1/login-handoff/screens`（跨任务枚举 label，无明文；limit ≤ 200）+\n"
                  "  前端 `fetchLoginHandoffScreens()`；单测 2 条、GLOBAL 9/9。\n"
                  "- 未做：`AuthPanel.vue` 的跨任务 label 选择器 UI（只差这一块）。\n")
        STATE.write_text(state, encoding="utf-8")
        print("state updated")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
