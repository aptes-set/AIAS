# P3 · 原语图与链搜索（第一波）

> 状态：**三条基准链跑通**（文件读→凭据→后台 / 上传→写→反序列化→RCE / SSRF→元数据→云凭据）
> 对应 ADR-001（模型 C）与 ADR-003（四层收敛）；验收口径见 `03-BENCHMARKS.md` B02/B03。

## 1. 做了什么

```text
app/planner/
  graph.py      Fact（谓词+参数，* 为通配）；Graph 提供 applicable / producers / missing
                参数匹配支持三种写法：$var 变量绑定、* 通配、a|b 枚举
  grounding.py  观测 → 事实的确定性规则（passwd 结构、uid=、DB/JWT 密钥、云元数据、
                SQL 报错、参数回显），每条都带证据片段
  search.py     前向 BFS/束搜索（默认束宽 24、深度 ≤6），返回
                {found, path, next, cost, blocked}
```

API：`POST /api/v1/plan/next`（facts 或 observations + goal → 下一步/路径/缺什么）。

## 2. 输出契约（ADR-003 §3.4）

```jsonc
{
  "found": true,
  "next": {"primitive": "cloud.metadata", "name": "云元数据获取",
           "risk": "critical", "expected_evidence": {"signal": "body_regex", "control_required": true},
           "why": "执行它可以产出 can_cloud_metadata, has_credential"},
  "path": [{"primitive": "cloud.metadata", "produces": [...], "cost": 1}],
  "cost": 1,
  "blocked": []
}
```

找不到路径时不是只说"失败"，而是给 **`blocked` 列表**：哪个原语、还缺哪个前置。

## 3. 三条基准链（测试）

| 链 | 输入事实 | 目标 | 结果 |
|---|---|---|---|
| 1 文件读→后台 | `can_control_input(path)` + `can_read_file(.env)` + `has_secret(jwt_secret)` | `has_session(admin)` | `auth.session_forge`，信号 `session_diff` |
| 2 上传→RCE | `can_control_input(file/path)` + `can_upload(/uploads)` + `can_deserialize(php)` | `can_exec_cmd` | `http.write_file → deser.php` |
| 3 SSRF→云 | `can_control_input(url)` + `can_ssrf(169.254.169.254)` | `has_credential(cloud)` | `cloud.metadata`（risk=critical） |

实测：`/api/v1/plan/next` 返回 `found=true, next=cloud.metadata`；
缺前置时返回 `found=false` + 4 条 `blocked` 提示。
`pytest tests/test_chain_search.py -> 15 passed`。

## 4. 第二波：接入主循环 + 负经验 + Gadget（已完成）

| 组件 | 说明 |
|---|---|
| `app/planner/facts.py` | `FactStore`：任务内事实集合，支持否定事实（负经验），可 JSON 往返 |
| `app/planner/loop.py` | `LoopAdvisor`：`observe()` 把工具结果 ground 成事实；`advise()` 算下一步；`mark_failed()` 记负经验并**剪枝** |
| `ExploitAgent` | 每步先把"规划建议"写进 Prompt（原语 + 为什么 + 预期证据），执行后把结果 ground 成事实 |
| `Orchestrator` | 按 mission 的 mode/focus 选目标（flag→读文件 / rce→命令执行 / idor→后台），注入 `exploit.advisor` |
| `app/catalog/gadgets.py` + V13 | 7 条 Gadget（java×2 / php×2 / python / dotnet / node），每条带适用库、验证信号、失败原因 |

**剪枝规则**：`mark_failed(primitive)` 会加进 `failed_primitives`，搜索直接跳过，
避免"同一个死路重试 N 次"。

**审计边界**：工具报错**不**自动记负经验（`http_request` 超时可能只是网络抖动），
只有验证层确认"该原语在此目标上失败"时才调用 `mark_failed`。

## 5. 第三波：自动执行 + 断点 + 强制三元组（已完成）

| 组件 | 说明 |
|---|---|
| `app/planner/realize.py` | 实现器：原语 → 工具调用（**含对照请求**）。当前覆盖 `http.read_file` / `cloud.metadata` / `cmd.exec`，其余降级为"提示 LLM" |
| `app/planner/autoplan.py` | `run_chain()`：搜索 → 实现 → 执行 → 三元组判定 → 落事实；失败写负经验并剪枝 |
| 断点 | `AUTOPLAN_BREAKPOINTS=none|high_risk|every_step`，断点发生在**执行之前**，可从 `next_action` 继续 |
| 三元组 | 每步都发 probe + control；只有 `probe 命中 && control 未命中` 才算成立（`signal_without_control`） |
| 编排器 | `KERNEL_AUTOPLAN=1` 时先跑最多 `AUTOPLAN_MAX_STEPS` 步（默认 3），结果写 `stats.autoplan`，之后仍走 LLM 循环 |

**真实闭环实测**（对自控靶场 sx-lab-web，工具走内核 → backend）：

```text
链 1  LFI: probe=200 matched / control=404 not matched -> can_read_file(/srv/lab-files/secret.txt)
链 3  SSRF: probe=200 matched(371B) / control=200 not matched -> can_cloud_metadata(aws) + has_credential(lab-role, cloud)
断点：high_risk 模式下在执行前停下，next_action=cloud.metadata
```

**关键约束**：链的目标必须先在 egress 里登记为"任务目标"，否则内网被拦——
这正好证明治理生效（见审计 A6-1）。

## 6. 第四波：链 2 闭环 + Gadget 进图 + 断点续跑（已完成）

| 组件 | 说明 |
|---|---|
| Gadget 进图 | `build_graph(with_gadgets=True)`：Gadget 被转成"带版本的节点"（`gadget_as_primitive`），"反序列化入口 + 可用链"真正参与搜索 |
| 通用效果落地 | `_bind_facts` 不再按原语 id 写死：成功后按目录里声明的 `effects` 落事实（`$var` 用实现器 bind 填），新增原语不用改执行器 |
| `python.pickle` 实现器 | POST `/api/deserialize`（base64 pickle），对照用良性 pickle |
| 断点续跑 | `LoopAdvisor.snapshot()/restore()` + `ChainRun.snapshot`：断点处导出事实与剪枝集合，恢复后**从断点继续**，不重跑已完成步骤 |
| Gadget 前置收紧 | `php.laravel.rce` / `php.monolog` 增加 `has_vuln(<库>, <版本区间>)`——只凭"有反序列化入口"就成立太弱（V14 upsert） |

**三条链现在都在真实靶场上闭环**（工具经内核 → backend）：

| 链 | 证据 | 落库事实 |
|---|---|---|
| 1 LFI | probe 200 matched / control 404 not matched | `can_read_file(/srv/lab-files/secret.txt)` |
| 2 pickle | probe 200 matched / control 200 not matched | `can_exec_cmd(lab)` |
| 3 SSRF | probe 200 matched(371B) / control 200 not matched | `can_cloud_metadata(aws)` + `has_credential(lab-role, cloud)` |

## 7. 第五波：会话伪造实现器 + 报告画链（已完成）

| 组件 | 说明 |
|---|---|
| `auth.session_forge` 实现器 | 本地用弱密钥算 HS256 token → `GET /api/admin`；对照用**错密钥**签的同形 token。链路 1 现在能一路打到管理端 |
| 报告"攻击链"章节 | `_build_report` 新增：每步原语 / 结论 / probe / control / 信号 表格 + 已确认事实（否定事实不展示）+ 断点/停止原因 |
| 断点无步骤也上报 | 断点发生在第一步之前时，报告同样写"已在断点处暂停，等待审批 X" |

**实测（对自控靶场，全部带对照）**

| 链 | probe | control | 结论 |
|---|---|---|---|
| LFI 读配置 | 200 命中 | **404 未命中** | `can_read_file(...)` |
| 伪造会话进后台 | 200 命中（88B，含 admin 数据） | **401 未命中** | `has_session(admin)` |
| pickle → RCE | 200 命中 | 200 未命中 | `can_exec_cmd(lab)` |
| SSRF → 云凭据 | 200 命中（371B） | 200 未命中 | `can_cloud_metadata(aws)` + `has_credential(lab-role, cloud)` |

## 8. 第六波：上传实现器 + 链图 + 反向规划（已完成）

| 组件 | 说明 |
|---|---|
| `upload.write` / `http.write_file` 实现器 | **prelude** 支持"一条边要多次调用"：先登录、再上传；probe=回读刚上传的文件，control=回读不存在的文件名（404） |
| 报告链图 | `### 链图` 文本 DAG：入口事实 → `[原语]─▶ 产出事实` → 目标 ✅/⏳；同原语多效果时优先展示与目标相关的那条 |
| 反向规划 | `explain_gap()`：走不通时从目标倒推"先拿什么"，并指出"已有该谓词但参数不匹配"（比只说失败有用） |

实测（全部对自控靶场，工具经内核→backend）：

| 链段 | probe | control |
|---|---|---|
| LFI 读配置 | 200 命中 | 404 未命中 |
| 伪造会话进后台 | 200 命中 | 401 未命中 |
| pickle → RCE | 200 命中 | 200 未命中 |
| SSRF → 云凭据 | 200 命中 | 200 未命中 |
| 登录 → 上传（回读验证） | 200 命中 | 404 未命中 |

## 9. 还没做（交给 P4/P5）

> 2026-10-31 校正：本节原先列的"上传实现器 / 报告链图 / 反向规划"已在第六波（§8）完成，
> 属于过时条目，已删除。

| # | 项 | 说明 |
|---|---|---|
| 1 | 实现器跑在**任务级沙箱**里 | P4-6：现在实现器在 ai 进程内用 `http_request`/`execute_code`，P4 改成在任务容器内执行（工具链可装包/编译） |
| 2 | 链图的**图形化**（非文本 DAG） | 报告目前是文本 DAG + 表格；节点/边可视化留给报告页改造 |
| 3 | 反向规划的**预算感知** | `explain_gap()` 只做"先拿什么"的倒推，不做成本最优（A* 成本模型） |

