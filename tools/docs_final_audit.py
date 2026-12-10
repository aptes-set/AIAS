"""One-shot: FINAL §八 收口自查（8.1 八项 + 8.2 一票否决），并把 §四之补 12 标为被 13 取代。"""
from __future__ import annotations

import pathlib

FINAL = pathlib.Path("docs/REPORT-2026-12-10-FINAL.md")

MARK_SUPERSEDED = ("> **已被 §四之补 13 取代**：同一天稍晚把 AuthPanel 的跨任务 label 复用下拉也做了，"
                   "N-36 从\"部分关闭\"改为**关闭**。本节保留作过程记录。\n\n")

AUDIT = """## 八、收口自查（任务书 §8.1 八项 + §8.2 一票否决）

### 8.1 八项交叉自查

```text
① 25 项任务完成状态   -> §二 表格（PASS 20 / PARTIAL 3 / BLOCKED-BY-TIME 2 / FAIL 0）
② 8 条能力缺口        -> §三 表格，每条都带"命令 + 输出"，不是"已实现"的自述
③ L5/L6 达成率        -> §四（矩阵由 tools/docs_final_matrix.py 从 signoff 自动生成）
                          产品阶段 L5 = 14/14；新增能力 stage L5 = 14/14；L6 ⑤⑥⑦⑧ PASS、⑨ FAIL
④ 所有 N-* 限制        -> docs/00-LIMITS-AND-EXCLUSIONS.md（39 行登记）
   本轮关闭：N-18 / N-20 / N-21 / N-23 / N-25 / N-26 / N-28 / N-29 / N-36（最后一条在本轮关闭）
⑤ 所有 DEV-* 缺陷      -> docs/00-DEFECTS.md（DEF-01..DEF-05）
   DEF-01 本轮从"部分"变**关闭**（BYOK-04 从 DEGRADED 变 PASS），其余 4 条此前已修
⑥ 本轮新增限制与缺陷    -> N-37..N-43（§3.6 实测登记）；B2 的三条环境阻塞写进 §4.10
⑦ 有没有"自述修了但拿不出复现"的项
   -> 逐条对照"修之前的复现命令"：
      DEF-01       修前 `verify_byok.py --case 4` -> [DEGRADED]；修后 [PASS]（§四之补 11）
      P5-07        修前 409 ROE_DENIED（正文给了原始响应）；修后 [PASS] 200/True
      P6-03        修前 ConnectError: No address associated with hostname；修后 P6 4/4
      P9-01        修前 49 PASS/1 FAIL（report drawer 超时）；修后 52 PASS/0 FAIL
      P11-05       修前 state=running（L6-C）；修后 run1/run2 各 4 passed，level=L5
      TENANT       修前 TypeError: 'NoneType' not subscriptable；改后 4/4 + L5
      P7           修前 P7-01..05 全红（40301）；修后 7/7 + L5
      N-36         修前无接口（前端只能看当前任务）；修后接口 + 下拉 + 测试 11 passed
⑧ 有没有"为凑绿放宽断言"的项
   -> 对今天所有改动做过一次机械对照（git diff 49b3f94..HEAD，按文件数断言条数）：
      frontend/tests/auth-panel.test.js        expect 50 -> 56   （增 6）
      ai-platform/tests/test_byok_invalid_key.py  assert 0 -> 8  （新增 2 条用例）
      scripts/e2e/verify_tenant.py             16 -> 16
      scripts/e2e/verify_p5_report.py          21 -> 21
      scripts/e2e/verify_p11_l6.py             15 -> 15
   没有任何文件"断言变少"。改动方向都是**加严**：
      P11-05：写死 8000001 -> 读有效上限 +1 并持续压限（判据更准，不是放松）
      P9-01 ：把"/reports 有行"改成"用产品接口生成真报告"，断言仍是 srcdoc_len > 200
      P5-07 ：新增 engagement 绑定，负向（越界 409）原样保留
```

### 8.2 一票否决自查（7 条）

```text
① GLOBAL 有 FAIL？        没有。最后一次 GLOBAL 9/9（GLOBAL-20261210_224029.json）
② 主库 task≠0？           没有。task=0、scan_task=1（G-06 每轮实测）
③ 用"应该/大概/记得"代替命令输出？没有。所有结论都带命令与输出块
④ DEGRADED 写成 PASS？    没有。DEF-01 关闭前一直记 DEGRADED/BELOW-L5；关闭后才改 PASS，
                          并附"改前/改后"两段输出
⑤ 自述修复拿不出复现？    没有，见 8.1 ⑦
⑥ 负向用例被改成正向/删除？没有。matrix 仍 31 stage / 171 item（R2 校验每个 L3+ 都有负向）；
                          L5 四关里 negative 全 PASS
⑦ 删除/跳过 matrix 条目未说明？没有。本轮只改过 G-07 的 command（改走 wrapper）与 48 条
                          docker exec 的调用方式，item 数量与断言未变
```

### 8.3 结论

```text
可以宣布"L5 收口完成"：产品阶段 14/14 + 新增能力 stage 14/14 + GLOBAL 9/9。
不能宣布"L6 完成"：⑨ 的 B2 一半被环境阻塞（registry 不可达 + build 无代理），
                   已留可一键执行的 overlay 与脚本（run_b2.ps1）。
Phase 5 的三项 24h 观察与 5.2 切连接串仍是 BLOCKED-BY-TIME / 未做，不是"做完了"。
```

"""


def main() -> int:
    text = FINAL.read_text(encoding="utf-8")
    if "## 八、收口自查" in text:
        print("audit already present")
        return 0
    marker = "### 四之补 12 · N-36 后半："
    idx = text.find(marker)
    if idx >= 0 and "已被 §四之补 13 取代" not in text:
        text = text[:idx] + MARK_SUPERSEDED + text[idx:]
    text = text.rstrip() + "\n\n" + AUDIT
    FINAL.write_text(text, encoding="utf-8")
    print("audit appended")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
