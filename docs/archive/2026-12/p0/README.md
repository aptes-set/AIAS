> **2026-12-08 注**：CP 系列已封存，本文为历史口径，不再作为当前能力/完成度依据。
> 当前状态看 [../00-CURRENT-STATE.md](../00-CURRENT-STATE.md) 与 [../P2-P3-P4-ACCEPTANCE-REPORT-2026-12-08.md](../P2-P3-P4-ACCEPTANCE-REPORT-2026-12-08.md)；
> 封存规则见 [../00-RULES.md](../00-RULES.md) 与 [../CP任务计划现状总结.md](../CP任务计划现状总结.md)。

# P0 · 规格与基线（Spec & Baseline）

> 阶段：P0（原规格书 `docs/AI-CAPABILITY-ROADMAP.md`，已移至外部归档 `D:\projects\_AIAS-archive-20261207\docs-superseded`）
> 状态：**已交付，待评审签字**
> 日期：2026-10-30
> 口径：本阶段**只做规格、盘点、基线**，不写产品功能代码。仓库仍为 CLEAN（除本目录新增文档）。

---

## 1. 本阶段要解决什么

P0 不是“开胃菜”，它解决三件会持续影响后面 8 个阶段的事：

1. **事实对齐**：规格书第 4 节的“当前能力”是*声明*，本阶段逐条用代码/库/测试验证成*证据*。声明与实测不一致的地方，全部记入 [02-CAPABILITY-INVENTORY.md](02-CAPABILITY-INVENTORY.md) 第 4 节。
2. **可评分**：没有基准就没有“变强了”这句话。定 10 个可重复任务与评分口径，见 [03-BENCHMARKS.md](03-BENCHMARKS.md)。
3. **可交接**：数据结构与接口先冻结（[04-CONTRACTS.md](04-CONTRACTS.md)），后面 8 个阶段才不会各写一套；护栏先立（[05-GUARDRAILS.md](05-GUARDRAILS.md)），才不会先跑起来再补刹车。

---

## 2. 交付物

| # | 文件 | 内容 | 对应 §14 交付项 |
|---|---|---|---|
| 1 | [01-SPEC-REVIEW.md](01-SPEC-REVIEW.md) | 规格书评审：结论、与代码事实的偏差、规格自身问题、7 项待决策的默认建议 | 规格书评审通过 |
| 2 | [02-CAPABILITY-INVENTORY.md](02-CAPABILITY-INVENTORY.md) | 逐条验证的能力盘点（绿/黄/红 + 证据位置）、结构性缺口、声称-vs-实测差异 | 现有能力 inventory |
| 3 | [03-BENCHMARKS.md](03-BENCHMARKS.md) | 10 个基准任务、评分维度、baseline 采集协议、首发基线计划 | 10 个基准任务清单 |
| 4 | [04-CONTRACTS.md](04-CONTRACTS.md) | Engagement / Plan / Primitive / Chain / Lesson / Approval 的 JSON schema 草案、API 草案、V9 迁移草案、复用与不新建的边界 | 数据模型/接口草案 |
| 5 | [05-GUARDRAILS.md](05-GUARDRAILS.md) | 无题解 guard 的硬规则与实现点、安全合规 checklist（逐项映射到已有实现或待建） | 无题解 guard 规则 + 合规 checklist |
| 6 | [06-P05-ENGINEERING.md](06-P05-ENGINEERING.md) | **P0.5 已执行**：AI 容器改为代码挂载、自控靶场 `sx-lab-web`、顺带发现并修复“容器丢失 CVE 库” | P1 前置工程风险 |
| 7 | 本文件 | 索引、实测基线、P0 验收自检、复现命令 | 基线测试全绿 |

---

## 3. 实测基线（本阶段亲自跑过，非引用旧文档）

采集时间：2026-10-30 21:40–21:52（Asia/Shanghai）
仓库：`D:\projects\sentinel`，HEAD `485a342`（= 规格书提交，父提交 `7360527`），`git status` CLEAN。

| 套件 | 命令 | 结果 | 备注 |
|---|---|---|---|
| AI 中台 | `docker exec -w /app -e PYTHONPATH=/app sentinel-ai python -m pytest tests -q` | **1061 passed**, 19.42s | 与规格书 §18.2 一致 |
| backend | `cd backend; mvn -o test` | **83 passed**, BUILD SUCCESS | 与规格书一致 |
| frontend | `cd frontend; npx vitest run` | **15 passed**（4 files） | 与规格书一致 |
| engine | `cd engine; py -3.10 -m pytest tests\tests -q` | **188 passed**, 3.82s | 与规格书一致 |

### 3.1 基线采集的三个坑（新窗口必看）

1. **宿主直跑 AI 测试会挂住**。`py -3.10 -m pytest tests -q` 在宿主上 CPU 停在 ~4.8s 后不再增长，十几分钟无输出（观察到的现象；推断是某用例在等外部服务/网络，未定位到具体用例）。**权威基线以容器内为准**。P1 起若要“宿主可测”，需单独开一项“测试环境可移植性”任务，本阶段不动。
2. **`--timeout` 不可用**。`ai-platform` 未安装 `pytest-timeout`，写 `--timeout=300` 会直接 usage error。要防挂死请用外层作业超时，不要指望 pytest 参数。
3. **容器代码与宿主同步（P0.5 已结构性解决）**。原先 ai 容器无挂载、靠 `docker cp`，重建即回退。
   现已改为 bind mount，`/app/app`、`/app/tests`、`/app/knowledge`、`/app/data` 直接指向仓库，
   pytest 放在 named volume 里跨重建保留（详见 06-P05-ENGINEERING.md）。
   **改完代码只需 `docker restart sentinel-ai`，不再需要 `docker cp`。**

验证容器代码一致性的命令（改完代码先跑这个）：

```powershell
(Get-FileHash ai-platform\app\agents\orchestrator.py -Algorithm MD5).Hash
docker exec sentinel-ai md5sum /app/app/agents/orchestrator.py
docker exec sentinel-ai sh -c "find /app/app -name '*.py' | wc -l"   # 期望 175（后续阶段会增长）
```

---

## 4. P0 验收自检（对照 §14 P0）

| 验收项 | 结论 | 证据 |
|---|---|---|
| 规格书评审通过 | **待你签字** | 01-SPEC-REVIEW.md（含 7 项待决策默认值） |
| 现有能力 inventory | ✅ | 02-CAPABILITY-INVENTORY.md，每条带文件/行号或查询证据 |
| 10 个真实/靶场基准任务清单 | ✅（清单）／⏳（分数） | 03-BENCHMARKS.md；分数需跑第一轮，见该文件 §4 |
| 数据模型/接口草案 | ✅ | 04-CONTRACTS.md |
| 无题解 guard 规则 | ✅ | 05-GUARDRAILS.md §1–§4 |
| 安全/合规 checklist | ✅ | 05-GUARDRAILS.md §5 |
| 新窗口能只读本文件复述目标/边界/阶段 | ✅ | 本文件 + 01 的“一页结论” |
| 基线测试全绿（1061/83/15/188） | ✅ | 本文件 §3 |
| 基准任务可重复执行且有当前分数 | ⏳ | 环境已就绪（§4.1），分数待首跑 |

> **诚实标注**：P0 唯一未闭环的是“基准当前分数”。跑一轮 10 个任务需要真实 LLM 额度与数小时，
> 且部分任务（0eeb 案例）已知失败。建议作为 **P0.5 基线冲刺**单独执行，不阻塞 P1 开发。
> 详见 03-BENCHMARKS.md §4。

### 4.1 现成靶场（已确认在跑，可直接用于基准）

| 靶标 | 地址 | 用途 |
|---|---|---|
| **sx-lab-web（自控）** | `http://sx-lab-web:8080`（容器内）/ `http://127.0.0.1:18080`（宿主调试） | IDOR / JWT 提权 / 业务竞态与超卖 / 上传 / LFI —— **P0.5 新建，19/19 断言通过** |
| DVWA | `http://172.19.0.11`（sentinel-net 内） | SQLi / XSS / 上传 / LFI / 命令注入 |
| cp2-sqli-target | `http://172.19.0.12` | 定制 SQLi 基线 |
| cp2-smb | 容器 8081 | 协议探测/弱口令 |
| kind 集群 | `https://127.0.0.1:21444` | K8s 匿名/RBAC（kubeconfig 在 `D:\projects\tools`） |
| 0eeb 案例 | 需确认存活 | 已知失败案例（认证成功、可读模板、未组合出 flag） |

> **背景**：CP-4/5/6 当年按“无靶机口径，只验证逻辑与离线闭环”收口，所以 IDOR / JWT / 业务逻辑
> 三类原本没有在线靶标。P0.5 已补自控靶场 `labs/sx-lab-web`
> （见 [labs/README.md](../../labs/README.md) 与 [06-P05-ENGINEERING.md](06-P05-ENGINEERING.md) §3）。
>
> **2026-12-08 注**：CP 系列已封存，原 `cp*_verify` 脚本与 CP 文档已删除，
> 现状与未完成项见 [../CP任务计划现状总结.md](../CP任务计划现状总结.md)。

---

## 5. 阶段推进建议（你的决定：**质量优先，晚点就晚点**）

你已确认两条：

1. **阶段顺序**：不为了赶进度提前 P3，**严格按 P1 → P2 → P3 走**，每阶段做完做透再进下一阶段；
2. **链模型**：`Primitive` 作为 `attack_state` 的节点类型扩展，**不新建平行表**（这条已定，写入 04-CONTRACTS §2.4）。

我补充两点判断，供参考（不影响顺序）：

1. **P1 的“计划批准/暂停/恢复”已经有一半**：`POST /pentest/plan`、`/{id}/stop`、`/pause-info`、`/resume`、`/intervene` 都已存在（见 04 §2.4）。P1 的真实工作量在 **Engagement/ROE 模型 + 凭据保险箱 + 审批门禁 + 无题解 guard**，不在“从零做对话”。
2. **P2 之前必须先钉 Qdrant 版本**（client 1.20.0 / server 1.12.4），否则知识层做完也不知道召回是真的还是退化的。

---

## 6. 规格书 §16 的 7 项待决策（**状态：等你逐条定**）

> 2026-10-30 你的选择是“先只接受事实修正，4 处设计另议”，因此下表**尚未生效**，
> 仅作为我的建议记录。开工 P1 前需要你逐条确认（或说“按建议”）。

| # | 决策 | 我的建议 |
|---|---|---|
| 1 | 社工是否允许真实外发（钓鱼/电话） | **默认只做 OSINT + 演练方案**；真实外发需 Engagement 显式开启 + 每次人工审批 + 受控域名 |
| 2 | aggressive 沙箱激进程度 | 允许装包/编译/raw socket，**不允许** host network / docker socket / 宿主挂载；按 Engagement 配置 |
| 3 | 知识采集是否存全文 | **只存结构化摘要 + ≤200 字短引用 + 链接**；不存付费墙内容 |
| 4 | 模型训练路线 | 先 RAG/经验（P2/P6），**SFT/LoRA 暂不启动**（无 GPU 预算判定） |
| 5 | CTF 平台优先级 | 只做 CTFd（API 稳定）；自定义平台按需适配；**P7 保持可选** |
| 6 | 生产变更（写操作/云变更） | **默认只读**；写操作逐次审批；云变更需 Engagement 显式白名单 |
| 7 | 证据/凭据保留期 | 凭据加密存 `ai_session` 风格，**任务结束后 30 天**自动过期；证据默认 180 天，可配置 |

### 6.1 仍待“另议”的 3 处设计问题

| # | 问题 | 我的建议 | 不定的后果 |
|---|---|---|---|
| D-A | 验收标准不可测（“效果好”“能力提升”无阈值） | 按 [03-BENCHMARKS.md](03-BENCHMARKS.md) §1 的 `score` 公式与 §6 的阶段门槛执行 | 每个阶段结束时无法判断能否收口 |
| D-B | 新能力缺“可关闭/可灰度”要求 | 写进 DoD：每个阶段功能挂 `settings.<phase>_enabled`，默认 off；关闭后行为与上线前一致 | 出问题只能回滚镜像，无法单点关闭 |
| D-C | 时间估算与人力不匹配（25–31 人周） | 按“每阶段必须可演示 + 可回归”切分，不按周数切分（你已选质量优先） | 计划失真，压力传导到质量 |

---

## 7. 复现命令（新窗口第一次进来照抄）

```powershell
cd D:\projects\sentinel
git log --oneline -3; git status --short
docker ps --format "{{.Names}}`t{{.Status}}"

# 基线四件套
docker exec -w /app -e PYTHONPATH=/app sentinel-ai python -m pytest tests -q   # 1061
cd backend;  mvn -o test                                                       # 83  (BUILD SUCCESS)
cd ..\frontend; npx vitest run                                                 # 15
cd ..\engine; py -3.10 -m pytest tests\tests -q                                # 188

# 部署与库
powershell -File D:\projects\sentinel\scripts\preflight.ps1                    # 28 项
docker exec sentinel-mysql mysql -uroot -plocal_root_123 -N -e "show tables" sentinel_x   # 32 张
```

---

## 8. P1 的入口（等你确认后开始）

P1 首批工作项（详见 04-CONTRACTS.md §7 的落地顺序）：

1. `Engagement` 模型 + `V9` 迁移（扩展现有 `scan_task.authorization_ref`，不另起一套）；
2. `IntentDialog` 多轮澄清（扩展现有 `/intent/analyze` 的 `clarify` 字段，最多 3 问）；
3. 计划卡片 + 审批门禁（复用 `/pentest/plan`，新增 `approval_required` 步骤的阻塞执行）；
4. 凭据保险箱（复用 `ai_session` 的加密方式，新增 `credential_ref` 间接引用，密钥不进 prompt）；
5. 审计（复用 `operation_log`，补 `task_id` 与 `decision` 字段）。

**我不会在 P1 动的东西**：现有「理解需求」交互、事件 `since` 去重、真实 HTTP 基线/认证 session、报告/五维、一键部署、四套测试。

