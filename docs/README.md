# AIAS 文档索引

> 只看 4 个文件就能掌握项目：**规则 → 计划 → 状态 → 缺陷**。
> 其他目录是契约、设计、历史归档；`archive/` 里的内容不作为现状依据。

## 1. 必读（现行口径）

| 文档 | 说明 |
|---|---|
| [00-RULES.md](00-RULES.md) | **项目硬规则**：P 系列唯一主线、禁止双控制面、禁止旧残留、收口四项检查 |
| [00-PLAN.md](00-PLAN.md) | **唯一现行计划**：P5–P13（已融合 CP 能力拆解），阶段目标/业务价值/验收/工作量 |
| [00-CURRENT-STATE.md](00-CURRENT-STATE.md) | 项目当前是什么、已落地什么、质量基线、还缺什么 |
| [00-DEFECTS.md](00-DEFECTS.md) | 当前缺陷台账（P0/P1/P2 分级）与处置状态 |

## 2. 契约与决策（现行）

| 目录 | 说明 |
|---|---|
| [contracts/v8/](contracts/v8/) | 8.0 契约：推理/路由、API、DB、状态机、树、报告/PoC、OOB、测试基线 |
| [adr/](adr/) | 架构决策记录（ADR-001 ~ ADR-007） |

## 3. 设计与环境

| 文档/目录 | 说明 |
|---|---|
| [FRONTEND-APPLE-REDESIGN.md](FRONTEND-APPLE-REDESIGN.md) | 前端 Apple Design 基线（P9 的设计依据） |
| [design/](design/) | 设计素材：apple-design-skill、界面截图 |
| [NETWORK-DEPENDENCIES.md](NETWORK-DEPENDENCIES.md) | 网络/代理/镜像依赖清单 |

## 4. 历史归档（只作工作痕迹）

| 目录 | 说明 |
|---|---|
| [archive/2026-12/](archive/2026-12/) | 2026-12 归档：CP 审计与封存、P0–P11 各阶段实施/验收/修复记录、旧计划与旧路线图 |
| [archive/2026-10-legacy/](archive/2026-10-legacy/) | 2026-10 更早的审计与交接快照 |
| [evidence/](evidence/) | 真实栈 E2E / 截图证据（JSON、图片），按时间戳保留 |

> 归档约定：**只用于回答“当时是什么状态/当时怎么判断的”**；
> 任何“已完成/全绿/可用”的说法如果出自 archive，一律不作为验收依据（00-RULES R1）。
