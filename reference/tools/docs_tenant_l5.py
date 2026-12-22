"""One-shot: TENANT reaches L5 -> product-stage L5 = 5 (P8/P12A/P12B/P12C/TENANT)."""
from __future__ import annotations

import pathlib

FINAL = pathlib.Path("docs/REPORT-2026-12-10-FINAL.md")
STATE = pathlib.Path("docs/STATE-MASTER.md")

FINAL_ADD = """### 四之补 2 · TENANT 也到 L5（第 5 个产品阶段），根因是三个自举 bug

TENANT 之前 0/4，逐层剥开是三个独立 bug（都不是"隔离逻辑坏了"）：

```text
① verify_tenant.py 直接 sql_one("SELECT id FROM user_account WHERE username=%s")[0]
   新库（down -v 后）没有 e2e_runner 这个专用账号 -> TypeError: 'NoneType' not subscriptable
② 补了"按需注册"后仍然失败：注册用的是相对 URL（client.get("/api/captcha")），
   而 client 没有 base_url -> 异常被 except Exception 吞掉 -> 静默失败
③ 改成绝对 URL（{BACKEND_BASE}/...）后仍查不到行：pymysql 默认 REPEATABLE READ，
   第一次 SELECT 已经开了事务快照，后端刚插入的行在这个连接里看不见 -> 必须 conn.commit() 再看
```

修完后（新库、账号已被我手动删掉的状态下）自举成功：

```text
docker exec aias-ai python scripts/e2e/verify_tenant.py --only T-01
TOTAL=5 PASS=5 FAIL=0
```

四关（一次 down -v 后连跑）：

```text
python scripts/e2e/l5_gate.py --stages TENANT
[PASS] clean_env method=down_-v
[run1] 4 passed 8.5s  [run2] 4 passed 7.3s  negative PASS
level=L5  signoff=docs/evidence/signoff/TENANT-l5-20261210_190124.json
```

产品阶段 L5 更新为 **5 个**：P8 / P12A / P12B / P12C / TENANT（P7 仍 BELOW-L5）。

"""


def main() -> int:
    text = FINAL.read_text(encoding="utf-8")
    if "四之补 2" in text:
        print("already present")
        return 0
    anchor = "## 五、已知限制与缺陷全表"
    text = text.replace(anchor, FINAL_ADD + anchor, 1)
    FINAL.write_text(text, encoding="utf-8")

    state = STATE.read_text(encoding="utf-8")
    old = "- **产品阶段**（任务书 §6.1 的 15 个）：P8 / P12A / P12B / P12C 已到 L5；P7 在 `down -v` 后"
    new = ("- **产品阶段**（任务书 §6.1 的 15 个）：**P8 / P12A / P12B / P12C / TENANT** 已到 L5\n"
           "  （TENANT 的四关 signoff：`TENANT-l5-20261210_190124.json`，修了三个自举 bug：e2e 账号缺失、\n"
           "  相对 URL 注册、pymysql 快照看不见新行）；P7 在 `down -v` 后")
    if old in state:
        state = state.replace(old, new, 1)
        STATE.write_text(state, encoding="utf-8")
        print("state updated")
    else:
        print("state anchor missing (left as is)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
