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

## 1.1 硬约束（2026-12-09 复核后加，违反即不许收口）

> 这三条是被真实事故逼出来的，不是流程洁癖：
> 夜跑出现过"`docker exec java -version` 通过 → 宣称沙箱多语言可用"，实际 `execute_code` 只认 python/bash；
> 也出现过"单测挂 L3"和"核心工具成功却被判 schema 不合法"没人发现。

```text
H1  L3/L4 条目必须是**产品路径**证据：走工具/走 API/走真栈脚本，
    禁止用 `docker exec <bin> --version`、`printenv`、`ls`、`cat` 这类"东西在不在"的检查冒充能力验证。
    机器校验：scripts/check-matrix-rules.py（G-08）。确属部署态配置断言的，改成服务进程内断言脚本。

H2  每个 L3+ 阶段至少一条**负向用例**（该拒的必须拒：越权/跨任务/过期/无证据 confirmed/越界 replay…）。
    只验"能过"的阶段不算收口。

H3  每个阶段收口必须跑**代码自检**（G-07：scripts/e2e/audit_code_selfcheck.py）：
    占位/stub、core 工具输出 schema、注册表一致性、公网硬编码、沙箱语言、OOB 隔离。
    **自检 FAIL 只能修，不许记 BLOCKED 跳过**（代码问题带病收口 = 把 bug 交给下一阶段）。
```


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
       + 全局门禁（G-*）通过，其中 G-07（代码自检）与 G-08（矩阵规则）**必须**在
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

## 6. matrix 命令的写法约束（踩过的坑）

```text
执行器把 command 交给 `powershell -NoProfile -Command <command>`，因此：

1) 不要在 command 里嵌套双引号（docker exec ... -e "SELECT ..." 这种会被二次解析吃掉，
   表现是"命令 exit 0 但没有期望输出"或"exit 1 却看不出错"）。
   需要复杂命令时，写成 scripts/e2e/*.ps1 或 scripts/e2e/*.py，matrix 只调这个文件。
2) expect.contains 只用 ASCII 片段（[PASS] P5-08、FAIL=0、kill_rate=4/4、task_rows=0）。
   Windows PowerShell 5.1 控制台按 GBK 解码 Python 的 UTF-8 输出，中文 check 名会变 mojibake，
   拿中文去 -notmatch 必然失败。
3) 每个自动项都要能"单跑"（--only / -Part / -What），因为阶段收口失败时只看单项更快。
4) 需要造数据的项（建任务、建 PoC）自己负责清理：G-06 要求主库 task=0。
```
