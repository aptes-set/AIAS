# P3-04 duplicate-rate baseline

生成时间：2026-12-08T20:52:24+08:00

固定 5 个任务场景，同一份 plan 跑两遍：

- **A**：不接 fingerprint history（重复动作会被再次执行）
- **B**：接 fingerprint history（重复动作在执行前被拒绝并记为 duplicate attempt）

指标定义：

- `attempts`：进入 attempt ledger 的计划动作数
- `executed`：真实执行了工具的调用数
- `redundant_executions`：指纹已经执行过却仍然再执行（浪费的算力/流量）
- `recorded_duplicates`：被判定为 duplicate、没有执行的 attempt 数
- `duplicate_rate` = redundant_executions / attempts（浪费率，B 的核心收益）
- `recorded_duplicate_rate` = recorded_duplicates / attempts（审计覆盖，B 才有）

## 汇总

| 配置 | attempts | executed | success | redundant_executions | recorded_duplicates | duplicate_rate | recorded_duplicate_rate |
| --- | --- | --- | --- | --- | --- | --- | --- |
| A 无 history | 45 | 45 | 45 | 22 | 0 | 0.4889 | 0.0000 |
| B 有 history | 45 | 23 | 23 | 0 | 22 | 0.0000 | 0.4889 |

结论：duplicate_rate 从 0.4889 降到 0.0000，执行次数从 45 降到 23；B 记录 22 条 duplicate attempt，A 为 0（无从审计）。

## 分场景

### 配置 A

| 场景 | attempts | executed | success | redundant_executions | recorded_duplicates | duplicate_rate |
| --- | --- | --- | --- | --- | --- | --- |
| S1 recon baseline | 10 | 10 | 10 | 5 | 0 | 0.5000 |
| S2 login/auth | 8 | 8 | 8 | 4 | 0 | 0.5000 |
| S3 idor | 9 | 9 | 9 | 4 | 0 | 0.4444 |
| S4 sqli | 9 | 9 | 9 | 4 | 0 | 0.4444 |
| S5 js/report | 9 | 9 | 9 | 5 | 0 | 0.5556 |

### 配置 B

| 场景 | attempts | executed | success | redundant_executions | recorded_duplicates | duplicate_rate |
| --- | --- | --- | --- | --- | --- | --- |
| S1 recon baseline | 10 | 5 | 5 | 0 | 5 | 0.0000 |
| S2 login/auth | 8 | 4 | 4 | 0 | 4 | 0.0000 |
| S3 idor | 9 | 5 | 5 | 0 | 4 | 0.0000 |
| S4 sqli | 9 | 5 | 5 | 0 | 4 | 0.0000 |
| S5 js/report | 9 | 4 | 4 | 0 | 5 | 0.0000 |

## 说明

- 场景与指纹算法（sha256(tool/args/target)）来自 `app/runtime/service.py` 的同一实现语义，脚本内保留一份等价实现以便脱库运行。
- A 之所以仍有重复：模型会用不同的 next_action 措辞指向完全相同的 tool+args，只有 tool 级 fingerprint 才能识别。
- 复现：`python scripts/bench_duplicate_rate.py`（写回本文件），机读：`python scripts/bench_duplicate_rate.py --json`。
