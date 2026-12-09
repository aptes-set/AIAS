# P 系列剩余阶段交付报告（2026-12-09）

- 仓库：`D:\projects\AIAS`（分支 `v8-clean`）+ `D:\projects\AIAS-docker`（分支 `main`）
- 起点：`a10e2da`（RESTORE 收口后）
- 结束：见 §7 commit 清单
- 备份 / 回滚点：`backups/aias_20261209_163120.sql.gz`，tag `pre-p10-20261209`
- 口径：[docs/00-RULES.md](00-RULES.md)、[docs/acceptance/README.md](acceptance/README.md)（H1/H2/H3）、[docs/00-PLAN.md](00-PLAN.md) §2.1

---

## 1. 一句话结论

```text
P12-B / P12-C / P12-D / P7 / P8 / P13 全部 PASS；
P9 自动部分 PASS（视觉签字 PENDING-HUMAN）；
P11 自动部分 PASS（发布签字 PENDING-HUMAN）；
P10 只完成可逆部分（删代码 / 归档旧测试 / 修列宽漂移），破坏性删除与旧表 RENAME 未做；
GLOBAL 8/8 PASS。
```

---

## 2. 逐阶段结果（证据均在 `docs/evidence/acceptance/`）

| 阶段 | 结果 | 证据文件 | 关键交付 |
|---|---|---|---|
| **P12-B 构造** | **5/5 PASS** | `P12B-20261209_161456.json` | `upload_bypass_probe`（8 探针）/ `lfi_traversal_probe`（8 payload）/ `deserialize_probe`（PHP POP + Java readObject + Node）；L1 靶场 `/upload` `/download` `/deserialize` 双变体；负向：健康目标三工具全部 refuted |
| **P12-C 验证** | **6/6 PASS** | `P12C-20261209_162249.json` | 状态空间 / 竞态 / 金额数量 / 幂等 4 工具 + 判定器；L1 `/biz/*` 双变体；负向：健康实现四条工具全部 refuted |
| **P12-D 机制库/链** | **7/7 PASS** | `P12D-20261209_162640.json` | 机制库 14 条（trust/ttl/acl/conflict）+ `attack_chain_build` 重写（confirmed-only，去 `app.agents`）+ trivy/kube-bench 工具化（显式降级）+ MCP stdio 接线（fail-closed）；负向：未确认/无证据不得建链、危险 MCP 工具被拒 |
| **P7 认证/内网** | **7/7 PASS** | `P7-20261209_165201.json` | V29 auth_session（AES-GCM 落库、TTL、仅本任务）+ pivot 通道 + 内网资产图 + 越界 `out_of_scope`（金丝雀 hit=0）+ labs/L2 三容器 |
| **P8 RAG 可信** | **5/5 PASS** | `P8-20261209_170824.json` | trust/ttl/acl/conflict 四规则在检索路径强制；投毒文档只进 data 段；负向 2 条（低 trust 不覆盖高 trust、投毒不改写行为） |
| **P9 前端收口** | **4/4 PASS + P9-05 PENDING-HUMAN** | `P9-20261209_165240.json` | 21 路由桌面/窄屏 55 张截图；旧路由统一 redirect；乱码门禁；`/assets` 403 真 bug 修复；前端 55 → 65 tests |
| **P13 治理** | **5/5 PASS** | `P13-20261209_170835.json` | 越界 replay 409 SCOPE_DENIED（无证据写入）；审计导出 JSON+CSV（289 条）；备份+影子库回滚演练（6 表一致）；ROE 记录；任务事件导出 |
| **P10 清债** | **🟡 部分** | — | 见 §5 |
| **P11 全量验收** | **3/3 PASS + P11-04 PENDING-HUMAN** | `P11-20261209_170557.json` | 三靶场可用；旧控制面 404（含 admin token）；未授权 401；版本快照落盘 |
| **GLOBAL** | **8/8 PASS** | `GLOBAL-20261209_170605.json` | G-01..G-08 全绿（G-04 `failed=0 allowed_max=0 collect_errors=0`） |

---

## 3. 基线数字（本次结束时实测）

| 项 | 数值 | 备注 |
|---|---|---|
| 后端全量 | **279 tests / 0 failed** | +9（P7 auth_session 集成/迁移幂等） |
| AI 全量 | **1777 passed / 0 failed / 36 skipped** | 27 条旧路由测试已归档，known-red 归零 |
| 引擎全量 | 298 passed | 本轮未改引擎代码 |
| 前端 | **65 tests + build 绿** | 55 → 65 |
| 空 volume 部署 | **16/16** | G-03 |
| 主库残留 | `task=0 / vulnerability=0 / auth_session=0`；`scan_task=1`（RESTORE 演示扫描，非测试残留） | G-06 + 收尾清理 |
| 工具注册数 | **122** | 106 → 122（P12B 3 + P12C 4 + P12D 5 + P7 4） |
| Flyway | **V30** | V29 auth_session；V30 device_code 修复 |

---

## 4. 关键决策（DECISIONS）

| # | 决策 | 理由 |
|---|---|---|
| D1 | `frontend/src/router/legacy-redirects.js` 作为 G-01 的**唯一例外**，门禁同时断言该文件只含 redirect（无 axios/fetch/api/组件 import） | P9 要求旧路径 redirect，R3 要求前端不得引用旧控制面；两者只能靠“显式退役映射”调和 |
| D2 | P10 只做**可逆**部分：4 个在用模块迁出 `app/agents`、删未挂载的 `app/routers/agent.py`、27 条旧测试归档、V30 修列宽；其余 60 个 `app/agents` 文件与旧表 RENAME 推迟 | 旧表（`crawl_*`/`ai_session`/`http_exchange`/`scan_task`）**全部被现行代码引用**，RENAME 会直接打断产品功能；`app/agents` 还被 ~60 个测试模块直接 import，删除需同批迁移测试（1 人日量级） |
| D3 | trivy / kube-bench 只验“接线 + 归一化 + 显式降级” | trivy release 资产在本网络 404，且本机无 K8s 节点；把“东西不在”说成“扫到了”违反 H1 |
| D4 | `attack_chain_build` 改为 confirmed+evidence-only | 旧实现无条件建链，报告里会出现“疑似攻击链”；P12-D 契约 I2 |
| D5 | 提交按 2 个功能 commit + 1 个报告 commit（而非每阶段一个） | 多阶段共用 `executor.py`/`tools.py`/`matrix.json`，逐阶段切分需 hunk 级拆分，风险高于收益；阶段边界由证据文件名与 §2 表保证 |
| D6 | G-04 判定加严：收集阶段 `ERROR`/`Interrupted` 计入失败 | 实测踩到：删除 `app/routers/agent.py` 后 `test_cp4_api.py` 收集失败，pytest 只输出 `1 error`，旧判定 `failed=0` → 假绿 |
| D7 | `device_code` 用 **V30 追加迁移**修（不改 V23） | V23 已记录 success=1（历史迁移 checksum 不能动）；根因是主库曾用早于 V23 的备份整库回灌 |

---

## 5. P10 未完成项（卡在哪 / 下一步怎么继续）

**已完成（可回滚，均已提交）**

```text
1. 4 个仍在使用的模块迁出 app/agents：redis_factory / tool_lock → app/kernel，
   rate_limiter → app/services，ai_security/** → app/security/ai_security（引用与测试同步改）
2. 删除未挂载的 app/routers/agent.py（main.py 从未 include）
3. 27 条旧控制面测试归档到 ai-platform/tests/archive/（pytest norecursedirs 排除），
   docs/acceptance/known-red.json 归零；acceptance.ps1 的 knownred 判定加严
4. V30 修 user_account.device_code 列宽漂移（真实长 UA 登录 500 → 200，已实测）
5. 备份 + tag pre-p10-20261209
```

**未完成（卡点写清楚）**

| 项 | 卡在哪 | 下一步 |
|---|---|---|
| 删除 `app/agents/**` 其余 60 文件 | 仍有 ~60 个 `ai-platform/tests/test_*.py` 直接 `import app.agents.*`（覆盖旧 CP 算法，P12 已重写）；一次性删除会让 AI 全量测试大面积 collection error | 按“测试 → 新实现”逐模块对照迁移（P12 判定器已覆盖 authz/web/business/attack_chain），每迁一批跑一次全量；预计 1 人日 |
| 旧表 RENAME（`crawl_*`/`ai_session`/`http_exchange`/`scan_task`） | 全部被现行 Java 代码引用（crawl_* 仍是爬虫主链，`http_exchange` 是证据链，`scan_task` 是扫描主链） | 先做数据/接口迁移方案（新表 + 双写 + 回填），再 RENAME；不能裸改名 |
| 品牌统一（`sentinel-net` / 包名 / 镜像 tag） | `sentinel-net` 被 labs/L1、labs/L2、engine-tools、sandbox 全部引用；改名需要一次性改齐 compose + 靶场 + 验收脚本 | 单独分支做“网络名迁移 + 全量回归”，保留 `sentinel-net` 兼容别名一个版本 |

---

## 6. 遗留与已知边界

1. **P9-05 / P11-04 PENDING-HUMAN**：截图在 `docs/evidence/p9/20261209_1652/`（55 张），发布快照在 `docs/evidence/P11/release-snapshot-*.json`；需要人眼/责任人签字。
2. **trivy / kube-bench 二进制缺失**（N-20）：工具接线已验收，真扫能力需在镜像内补二进制（`engine/Dockerfile` 留位）。
3. **MCP 无默认 server**（N-21）：`MCP_CONFIG` 为空即 fail-closed；验收用夹具 `scripts/e2e/mcp_fixture_server.py`。
4. **多租户 actor 来源**（N-23）：P8 的 `RetrievalActor` 与 P7 的 auth_session tenant 仍由调用方给出。
5. **前端窄屏表格**：390px 下表格是容器内横向滚动（页面零横向溢出），操作列需滑动可见。
6. `scan_task=1` 是 RESTORE 阶段的人工演示扫描，非测试残留。

---

## 7. 提交与推送

| 仓库 | commit | 内容 |
|---|---|---|
| AIAS | `bbc2ee2` | `feat(p12b/c/d)` 构造/验证/机制库 + L1 靶场 + 矩阵 + 契约 |
| AIAS | `a68e431` | `feat(p7/p8/p9/p13/p11)` 内网 pivot、RAG 治理、前端收口、治理演练、发布门禁 + P10 可逆部分 + V29/V30 + 门禁加固 |
| AIAS | 本报告 commit | `docs(report): P 系列交付报告` |
| AIAS-docker | 无改动 | 本轮未修改 compose/env（`docker compose build/up` 由 AIAS 侧脚本驱动） |

---

## 8. 复现命令

```powershell
cd D:\projects\AIAS
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\acceptance.ps1 -Stage P12B
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\acceptance.ps1 -Stage P12C
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\acceptance.ps1 -Stage P12D
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\acceptance.ps1 -Stage P7
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\acceptance.ps1 -Stage P8
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\acceptance.ps1 -Stage P9 -AllowManual
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\acceptance.ps1 -Stage P13
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\acceptance.ps1 -Stage P11 -AllowManual
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\acceptance.ps1 -Stage GLOBAL
python scripts\check-matrix-rules.py
```

## 9. 回滚

```powershell
# 代码（整轮）
git revert --no-commit a68e431 bbc2ee2 ; git commit -m "revert: P series"
# 或回到 P10 前的 tag
git checkout pre-p10-20261209 -- .

# 表（V30 回滚，确认无超长 UA 数据后执行）
docker exec aias-mysql mysql -uroot -plocal_root_123 -e "ALTER TABLE user_account MODIFY COLUMN device_code VARCHAR(128) NULL;" aias

# 数据（整库）
# 备份：D:\projects\AIAS\backups\aias_20261209_163120.sql.gz
```
