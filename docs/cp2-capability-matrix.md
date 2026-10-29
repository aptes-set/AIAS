# CP-2 能力矩阵与验收（三闸门口径 · 2026-10-29 夜）

> 验收脚本：`scripts/cp2_verify.ps1` → **ALL GREEN**（加 `-WithTools` 会额外跑 nuclei/sqlmap/nikto 真实命中）
> e2e 前会探测 DeepSeek 可达性；网络不可达时显式 SKIP，不记为 CP-2 失败。

---

## 1. 前端产品化（2.0a–d）

| 块 | 产物 | 证据 |
|---|---|---|
| 2.0a 页面清理 | Vulnerability / Crawler / AiAssistant 页面与路由已删；`StructuredResult.vue` 无路由，仅作 ScanTask 内嵌子视图 | `router/index.js` 无对应路由 |
| 2.0b 双模式 | `view_mode` + 7 条 `requiresExpert` 路由 + Layout 菜单分流 | `store/user.js`、`router/index.js` |
| 2.0c AiPentest 三栏 | 模板下拉（4 种）+ 批量输入 + 任务队列 + 事件流 + 实时 Finding + 专家原始事件 | `AiPentest.vue` 含「任务队列」「Finding（实时）」、调用 `startOrchestrator` |
| 2.0d Finding 双视图 | 简版 6 列 / 专家 12 列；详情含攻击链、证据、指纹、五维折叠 | `Finding.vue` 含 `isExpert`、`五维分析` |

## 2. 工具与语义（1.1–1.6）

| 块 | 产物 | 验证 |
|---|---|---|
| 1.1 工具框架 | `_call_engine_tool` 重试（瞬时错误/5xx）+ `_cap_tool_output` 输出上限；`sandbox.py` 语言白名单/超时/截断/最小 env | `test_tool_framework.py` 8 例 |
| 1.2 Nuclei | tool_server `/internal/tool/nuclei`（`-duc -ni -stats=false`）+ 归一化 | **真实扫描 DVWA/靶场：10 条 finding**（missing security headers） |
| 1.3 sqlmap | tool_server `/internal/tool/sqlmap` + `-p` 参数选择 + 归一化 | **真实命中 DVWA**：`injectable=True`，UNION 注入，MySQL/MariaDB |
| 1.4 Nikto | tool_server `/internal/tool/nikto` + 文本解析兜底 | **真实命中 DVWA：13 条**（缺 X-Frame-Options、cookie 无 httponly 等） |
| 1.5 业务语义 | `js_extractor.py` / `state_machine.py` | `test_business_semantics.py` 10 例；修掉 method 误吸附 bug |
| 1.6 机制库 | 26 模式 | `test_mechanism_library.py` 8 例 |

## 3. 树突主干（1.7–1.12）

| 块 | 产物 | 验证 |
|---|---|---|
| 1.7 `branches[]` | `branches.py`，存 `verificationPlan.branches` | 8 例 |
| 1.8 反向假设 | `prompts.py` 严格 JSON + 确定性兜底 | 3 例 |
| 1.9 BranchIntegrator | 规则层/信号层分离；无证据成功 → needs_human | 9 例 |
| 1.10 攻击树 | `attack_tree.py` 12 战术 + Planner 引导 + Finding 回写 | 5 + 4 例 |
| 1.11 多轮编排 | `verification.py` 接入 Orchestrator | 7 例；真实 e2e 走通 |
| 1.12 SQLi 端到端 | `scripts/cp2_e2e_sqli.py` | **task 19：2 success + 1 fail 分支 → Finding `sqli` conf 0.775，evidence 14/15/16** |

---

## 4. 真实工具链证据（2026-10-29 夜，DVWA 靶场）

| 工具 | 命令/入口 | 结果 |
|---|---|---|
| nuclei | `POST /internal/tool/nuclei`（`-t http/misconfiguration`） | **真实命中：10 条**（missing security headers）；模板已固化进镜像 |
| sqlmap | `POST /internal/tool/sqlmap`（`params=["id"]`，DVWA cookie） | 1 条 `injectable=True`（UNION，MySQL/MariaDB） |
| nikto | `POST /internal/tool/nikto`（DVWA） | 13 条（缺 X-Frame-Options、cookie 无 httponly、目录索引等） |

靶场：`cp2-dvwa`（vulnerables/web-dvwa，sentinel-net 内），`cp2-sqli-target` 用于 http_request 分支 e2e。

---

## 5. 端到端证据（cp2_verify 输出）

```
[PASS] modules_import
[PASS] cp2_tests            84 passed
[PASS] pentest_routes       routes=5
[PASS] frontend_3col
[PASS] frontend_finding_dual
[PASS] frontend_api_client
[PASS] backend_proxy_guard  status=401
[PASS] e2e_target_up
[PASS] e2e_sqli_live
[PASS] CP-2 verify: ALL GREEN
```

---

## 5. 已知缺口（如实记录）

| 项 | 状态 | 说明 |
|---|---|---|
| 浏览器 e2e | ⏭ | 属 CP-9 9.5（Playwright） |
| 攻击树前端可视化 | ⏭ | 属 CP-9 9.2 |
| 现场 LLM e2e | ⚠️ | 开启 VPN 后 `api.deepseek.com` 从 host 与容器均 `SSL EOF`，复跑失败；VPN 关闭时此前已通过（task 18/19） |

**结论**：CP-2 的代码与自动化验收已闭环，三工具均已在真实靶场出 finding；
`v6.0-p1` 封板只差浏览器 e2e（CP-9 9.5）。
