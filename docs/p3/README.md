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

## 5. 还没做（P3 第三波）

| # | 项 | 说明 |
|---|---|---|
| 1 | Gadget 参与搜索 | 目前 Gadget 只入库可查，搜索还没把"反序列化入口 + 可用链"编成边 |
| 2 | 每边验证（ADR-005 三元组） | 边只有 `verification.signal` 声明，未强制 control/probe 落证据 |
| 3 | 反向规划 | `producers()` 已有，尚未做预算感知的倒推 |
| 4 | 真实目标回归 | 三条链只在单测与接口层验证，未在 lab 上跑完整闭环 |
