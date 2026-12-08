# P5 执行约束 + 报告/PoC 验收文档

- 依赖：P4 finding/evidence/tree
- 契约：docs/contracts/v8/06-REPORT-POC.md
- 当前状态：未开始。P2 已有 incomplete report + TaskReportWriter；P2/P3/P4 + AUTH 已收口（见 P2-P3-P4-ACCEPTANCE-REPORT-2026-12-08.md），P5 在此基线上做 final 报告/PoC

## 1. 范围

```text
RunPolicy
ProgressLedger
ReportFinalizer
PocStore
final / incomplete 报告
five_lens
证据门禁
```

## 2. 数据模型

建议新增：

```text
task_report（已有，扩展）
  report_id / task_id / kind / markdown / five_lens / created_at

poc
  id / task_id / finding_id / title / target
  precondition / request / response
  reproduce_steps / expected_result
  evidence_ids / confidence / created_at
```

约束：

```text
task_report.task_id UNIQUE
poc.finding_id 必须属于 task
verified finding 必须有 PoC
无 evidence 的 finding 不进入 confirmed
```

## 3. 报告规则

```text
final:
  证据链完整
  verified finding 有 PoC
  无未处理关键 gap

incomplete:
  用户停止
  异常
  预算耗尽
```

报告结构按契约 06，不允许把 thinking 当 final。

## 4. 生成流程

```text
1. 读 task/tree/evidence/findings
2. 证据门禁
3. five_lens
4. PoC 提取
5. 可选的 LLM 叙述
6. 写 report
7. 发 report 事件
```

## 5. 幂等/失败

```text
finalize 只允许一次
重复 finalize 返回已有报告
report 失败重试
重试失败 → failed + 错误日志
```

## 6. 验收矩阵

```text
[ ] stop 后 5～10 秒内有 report（本地可放宽）
[ ] final 报告包含九段结构
[ ] verified finding 必有 PoC
[ ] 无 evidence finding 不出现
[ ] thinking 不出现在正文
[ ] 重复 finalize 不产生第二份
[ ] 报告 API 返回 report_id/kind/markdown/five_lens
[ ] PocStore 可由 finding 查询
[ ] P11 E2E 可验证 stop/restart 后报告仍在
```

## 7. 不做什么

```text
不让 LLM 编造请求/响应
不把未验证假设写成 confirmed
不把 events 拼成报告证据
```

## 8. 当前可复用

```text
TaskReportWriter
TaskReportView
task_report V19
TaskFindingRecord / task_finding V21
task_evidence V21
```
