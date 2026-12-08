# 验收体系（Acceptance）— 规则与用法

- 目的：让“完成”由**证据**决定，不由任何人（包括模型）自述决定
- 适用：P4.5–P13；本文与 `matrix.json` 是唯一机器口径
- 等级：**L3 = 初版最小闭环**；**L5 = 阶段收口（干净环境独立复现）**；**L6 = 版本发布（对抗验收）**

## 1. 证据等级

| 等级 | 含义 | 典型证据 |
|---|---|---|
| L0 | 编译/类型/迁移可重复 | `mvn compile`、`npm run build`、Flyway 重复启动 |
| L1 | 单元/契约（含负向） | pytest/mvn 单测，负向用例必须“正确失败” |
| L2 | 集成（真 DB/容器/runner） | aias_test 集成、sandbox 真 runner |
| L3 | **真栈 E2E：最小闭环跑通** | `verify_stack.py`、`verify-fresh-deploy.ps1`、真栈 curl |
| L4 | 未知/变体靶场（防背答案） | L1–L4 靶场首杀率/复现率 |
| L5 | **独立复现**：verifier 在干净环境按文档一条命令复现（含负向） | `acceptance.ps1 -Stage X -Clean` + verifier 复核表 |
| L6 | **对抗验收**：红队盲测 + 破坏性（杀 worker/越界/token 耗尽/断电恢复）+ 稳定性（3 次一致 ≥90%）+ 成本与可解释性 + 跨环境 | 发布验收报告 |

## 2. 每阶段四件套

```text
① 矩阵：docs/acceptance/matrix.json（id/stage/level/kind/command/expect）
② 执行：scripts/acceptance.ps1 -Stage P5
③ 证据：docs/evidence/acceptance/<stage>-<ts>.json（命令 + 原始输出 + PASS/FAIL）
④ 复核：verifier 子代理只读核对证据 → 复核表；主代理复跑全局门禁
```

## 3. 判定规则（防幻觉）

```text
算完成 = 该阶段所有非 manual 条目 PASS
       + 负向条目“正确失败”（FAIL 就是 PASS 的语义在矩阵里用 expect.fail=true 表达）
       + manual 条目记 PENDING-HUMAN（不计入 PASS，也不阻塞开发，但阻塞“发布”）
       + 全局门禁（G-*）通过
       + 证据落盘，可由第三条命令复跑

不算完成（任一条命中即打回）：
  × 只跑单测没跑真栈；× 用 mock 冒充真栈
  × 数字手写/粘贴旧结果；× 验收项没有证据路径
  × 子代理自述完成、主代理未复跑
  × 把 L3 通过宣布成“阶段完成”（L3 只是最小闭环）
```

## 4. 已知红（known-red）

`docs/acceptance/known-red.json` 列出“预期失败”的旧路由测试（27 条，归 P10）。
全局门禁只允许这些失败；出现**新增失败**即 FAIL。

## 5. 运行方式

```powershell
cd D:\projects\AIAS
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\acceptance.ps1 -Stage P4.5
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\acceptance.ps1 -Stage all -AllowManual
```

退出码：0 = 全 PASS（可含 PENDING-HUMAN 且使用 -AllowManual）；1 = 有 FAIL/BLOCKED。
