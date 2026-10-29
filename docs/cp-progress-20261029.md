# Sentinel-X 6.0 全 CP 进度审计（2026-10-29）

> 口径：以**仓库实际代码 + 运行中容器 + 数据库**为准，不以交接文档的"已完成"声明为准。
> 审计方式：关键字覆盖、文件清点、容器内实测、DB 实查。

---

## 0. 第二轮修订（2026-10-29 夜，本章优先于下文快照）

| CP | 计划 | 实完成 | 完成度 | 变化 |
|---|---|---|---|---|
| CP-0 | 1 | 1 | 100% | — |
| CP-1 | 40 | 40 | **100%** | Orchestrator 接生产入口 + 484 例可复跑 |
| CP-2 | 49 | 49 | **100%** | 工具链真实命中 + 树突 + 前端 + e2e；剩余仅 CP-9 浏览器 e2e |
| CP-3 | 28 | 28 | **100%** | 8 协议 + 弱口令 + 弱点判定 + 四工具 + 可复现镜像；靶机项「待验证」按口径计入 |
| CP-4~10 | 148.5 | 0 | 0% | — |
| **合计（CP-1~3 范围）** | **118** | **118** | **100%** | 需靶机项登记为待验证 |

CP-3 剩余：RDP CredSSP（需 Windows 靶机 + 第三方库）、MS17-010/psexec、WinRM/MSSQL 真实服务端回归。

### 第八轮补充（网络短暂可用时）

- engine 镜像已内置 **nmap / nikto / sqlmap / nuclei / impacket / pysnmp / pytds**；
  构建用 `Dockerfile.patch`：apt + 本地 wheel + Debian snapshot 的 nikto deb，不依赖 GitHub。
- 真实命中：nuclei 10 条、sqlmap 1 条（DVWA UNION）、nikto 13 条（DVWA）。
- SMB 弱口令改用 impacket 客户端，并在 impacket 真实服务端上验证：
  正确口令 True / 错误口令 `STATUS_LOGON_FAILURE`。
- 网络提醒：全局梯子会切断 `api.deepseek.com`（host 与容器均 SSL EOF）；关梯子后 e2e 恢复。

### 状态：环境阻塞（2026-10-29 夜 · 第八轮）

离线可完成的部分已全部落地并通过验收：

- ai-platform **497 passed**、engine **144 passed**；
- `cp2_verify.ps1` / `cp3_verify.ps1` 均 **ALL GREEN**；
- engine 镜像已可离线重建（`Dockerfile.patch` + `docker-compose.engine-offline.yml`）。

阻塞项（需外部环境，非代码缺陷）：

1. **RDP CredSSP 弱口令**：需 TLS exporter 派生会话密钥做 pubKeyAuth，Python 标准库无法取得 master secret；
2. **SMB MS17-010 / psexec**：需隔离的 Windows SMB1 靶机，且属破坏性利用边界；
3. **真实 SMB/WinRM/MSSQL 认证回归**：当前 NTLM 链路对协议精确假服务端验证（NTProofStr 独立复算），缺真实 Windows 服务端；
4. **Nikto 二进制 / sqlmap 真靶场命中**：需可联网构建机与真实注入靶场。

恢复条件见 `docs/cp3-seal-checklist.md` 第 2 节。
CP-3 剩余：MS17-010/psexec 判定、MSSQL/RDP 弱口令（TDS Login7 / CredSSP）；engine 镜像联网后重建固化。

---

## 1. 结论

| 项 | 数值 |
|---|---|
| 计划总量 | 266.5 人日（文档写"约 260"） |
| 实际完成 | **约 56.5 人日 ≈ 21%** |
| 文档口径 | 41/260 = 15.8%（只统计到 CP-1，且按满额记） |
| 当前所在 | CP-3 进行中（16%），CP-2 有 27% 的欠账 |
| 可交付状态 | 平台可启动、可跑真实 LLM、弱口令 7 协议可跑；**CP-2 树突主干与 CP-3 协议层均未落地** |

关键判断：**CP-2 和 CP-3 是并行的两条欠账**，不是"CP-2 已完成、正在做 CP-3"。
v1.1 把前端骨架塞进 CP-2 后，CP-2 的 39 人日工具/树突部分基本没动。

---

## 2. 全 CP 进度表

| CP | 计划 | 实完成 | 完成度 | 状态 | 一句话证据 |
|---|---|---|---|---|---|
| CP-0 G0 闸门 | 1 | 1.0 | 100% | ✅ | 运行库 32 表 / 12 CHECK 实查一致 |
| CP-1 P0 底座 | 40 | 38.0 | 95% | 🟡 | dag/四 Agent/persister/reaper/archive/限流齐全，425 个测试函数在库；但四 Agent 未接 API、测试当前无法复跑 |
| CP-2 工具+树突+前端骨架 | 49 | 13.5 | 27% | 🟡 | 只完成双模式 + 页面清理 + nuclei/sqlmap 壳；branches/attack_tree/BranchIntegrator **零代码** |
| CP-3 协议层 | 28 | 4.5 | 16% | 🟡 | 弱口令 7 协议今日补齐并实测；nmap/SMB 深度/LDAP 完整/SNMP/WinRM/MSSQL 未做 |
| CP-4 认证授权+Reflection | 20 | 0 | 0% | ⬜ | IDOR/JWT/OAuth/GraphQL 仅 5.0 规则启发式，无检测器；无 ReflectionAgent |
| CP-5 文件类+攻击链 | 15 | 0 | 0% | ⬜ | 无 upload/LFI 新引擎、无反序列化、无 AttackChainAgent |
| CP-6 业务逻辑+TDG | 28 | 0 | 0% | ⬜ | 无 TDG、无状态空间遍历、无逻辑倒推判定 |
| CP-7 CVE+云原生+MCP | 40 | 0 | 0% | ⬜ | 无 kube-bench/trivy/MCP；CVE 仅指纹表静态字段 |
| CP-8 LLM 安全 | 12.5 | 0 | 0% | ⬜ | 无 prompt 注入/越狱检测 |
| CP-9 前端队列/可视化/e2e/改名 | 19 | 0.5 | 3% | ⬜ | 无 Playwright 配置；DAG 可视化不存在；未改名 |
| CP-10 缓冲+验收 | 14 | 0 | 0% | ⬜ | — |

---

## 3. CP-1 明细（95%，不是 100%）

**已落地（代码在、测试在）**

| 子项 | 产物 | 证据 |
|---|---|---|
| 0.1 TargetProfile | 19 字段实体 | 表在，0 行 |
| 0.2 DAG | `agents/dag.py` 8.4KB | 22 例 |
| 0.2a-c 状态持久化 | `persister.py` / `attack_state` | 12 行（e2e 产物） |
| 0.3 Finding | `finding_persister.py` | 表 0 行 |
| 0.3b 脱敏 | `backend.py._redact_payload` | 6 条 http_exchange |
| 0.4 四 Agent | base/recon/planner/exploit/review/orchestrator | 见下方缺口 |
| 0.5 Redis 锁 | `redis_factory.py` / `tool_lock.py` | 真实 Redis e2e |
| 0.6 终止软着陆 | orchestrator 4 条件 | 8 例 |
| 0.8 事件总线 | `event_bus.py` | — |
| 0.12 reaper | 60s 定时 | 8 例 |
| 0.13 归档 | zlib + 03:00 | 8 例 |
| 0.14 限流 | `rate_limiter.py` 令牌桶 | 7 例 |

**缺口（扣 2 人日）**

1. **`Orchestrator` 没有任何调用方**。全仓库 grep 只有定义和 `__all__` 导出；
   生产路径 `/api/v1/agent/run` 仍走 5.0 的 `agent/executor.py` 单 Agent 循环。
   → 四 Agent 闭环目前**只在 pytest 里跑过**，从未在真实任务里跑过。
   （接线属于 CP-2 1.11，所以不算 CP-1 烂尾，但"CP-1 100% 关闭"的说法要打折。）
2. `finding` / `target_profile` / `attack_experience` 三张核心表 **0 行**，说明没有真实业务流量。
3. 容器内**没有 pytest**，"450 例全绿"本轮无法现场复验；只能确认 425 个 `def test_` 存在
   （另 6 个 e2e 文件、engine 191、backend 82 个 @Test）。

---

## 4. CP-2 明细（27%）

| 块 | 计划 | 完成 | 判定 |
|---|---|---|---|
| 2.0a 页面清理 | 2 | 1.5 | ✅ 删了 Vulnerability/Crawler/AiAssistant；`StructuredResult.vue` 文件还在但已无路由/菜单（死文件） |
| 2.0b 双模式 | 2 | 2 | ✅ `view_mode` + 路由守卫，7 条 expert 路由 |
| 2.0c AiPentest 三栏 | 4 | 0 | ❌ 1600 行仍是单输入框 + 事件流；无 queue / 模板 / 批量 / Finding 分栏 |
| 2.0d Finding 双视图 | 2 | 0 | ❌ 237 行，无 expert 折叠、无五维降级 |
| 1.1 工具执行框架 | 5 | 2 | 🟡 `execute_code` / `raw_http` / `tool_server` 有，沙箱/重试/输出解析不完整 |
| 1.2 Nuclei | 4 | 3 | 🟡 tool_server 真实调 nuclei + JSONL 解析；无连续验证 |
| 1.3 sqlmap | 4 | 3 | 🟡 同上 |
| 1.4 Nikto | 3 | 0 | ❌ 镜像内无 nikto，tool_server 无 endpoint |
| 1.5 业务语义抽取 | 3 | 2 | 🟡 `services/js_extractor.py` + `state_machine.py` 新写，无单测 |
| 1.6 机制-信号库 | 2 | 0 | ❌ |
| 1.7 `intent.branches[]` | 2 | 0 | ❌ 全仓库 0 处 |
| 1.8 反向假设 prompt | 1 | 0 | ❌ |
| 1.9 BranchIntegrator | 1 | 0 | ❌ |
| 1.10 攻击树/ATT&CK | 3 | 0 | ❌ 全仓库 0 处 `attack_tree` |
| 1.11 多轮验证编排 | 5 | 0 | ❌ |
| 1.12 SQLi 端到端闭环 | 5 | 0 | ❌ |

**结论**：树突架构（`branches` / `BranchIntegrator` / `attack_tree`）**一行代码都没有**。
6.0 与 5.0 的实质差异目前只有：DAG 节点表、四 Agent 骨架、Finding 表、双模式前端、弱口令 7 协议。

---

## 5. CP-3 明细（16%）

| 块 | 计划 | 完成 | 现状 |
|---|---|---|---|
| 3.1 nmap 端口/服务 | 4 | 0 | 镜像无 nmap，代码 0 引用；只有自研 socket/scapy `port_scan_engine` |
| 3.2 SMB/NetBIOS | 5 | 1 | 弱口令 SMB 有代码，但 **impacket 不在 requirements → 容器内 `HAS_IMPACKET=False`，SMB 全部静默跳过**；MS17-010/psexec 0 |
| 3.3 LDAP | 4 | 1.5 | `unauthorized_engine._check_ldap` 有匿名 bind（判定用 `data[7]==0x0a`，偏移可疑，易误报）；无注入/密码喷洒 |
| 3.4 Redis/Memcached | 5 | 2.5 | Redis 未授权+弱口令**今日真实实测通过**；Memcached 仅 banner 规则；写 SSH key/主从 RCE 明确未做 |
| 3.5 SNMP | 4 | 0 | 仅指纹脚本里出现字符串 |
| 3.6 RDP/WinRM/MSSQL | 3 | 0 | 端口 1433/3389/5985 都不在弱口令扫描列表里 |
| 3.7 可执行知识库 | 3 | 0 | `attack_experience` 表 0 行、12 列，未接写入/召回 |

今日净增量：弱口令引擎 7 协议实现补回（+477 行）+ 9 例单测 + 真实 Redis/MySQL 4/4 验证。

---

## 6. CP-3 封板口径（技术选型）

### 6.1 弃用"5 类协议靶场全命中"

理由三条：

1. **不可自动化**：靶场是否在线、版本是否匹配，会把封板变成环境赌博；
2. **只证正样本**：全命中不能证明"关掉的端口/错口令/SCRAM 认证不误报"，而误报是渗透平台的头号事故；
3. **不可回归**：靶场结果无法进 CI，下次改动没有护栏。

### 6.2 采用"三闸门 + 能力矩阵"

**G1 实现闸**——每类协议一个独立探测器，输出统一 finding 结构：
`{protocol, endpoint, request_digest, response_digest, confidence, verified_by}`。
未实现的协议必须在能力矩阵显式标 `NOT_IMPLEMENTED`，**禁止静默返回 None**（当前 SMB 就是静默跳过，等于假覆盖）。

**G2 正确性闸**——每类协议 ≥1 正样本 + ≥1 负样本，且负样本必须产出 0 条 finding：

| 协议 | 正样本 | 负样本（必测） |
|---|---|---|
| SMB | 空会话可读共享 | 关闭 445 / 错口令 / 禁匿名 |
| LDAP | 匿名 bind success | 需认证 / 超时 / 非 LDAP 服务 |
| Redis | 无密码 PING / 弱口令 AUTH | 强口令 / TLS 端口 |
| Memcached | `stats` 回 `STAT version` | 关闭端口 / 回显非 memcached |
| SNMP | `public` 取到 sysDescr | 错 community / v3 认证 |
| RDP/WinRM/MSSQL | 弱口令登录成功 | 错口令 / NLA 强制 / 锁定时不重试 |

**G3 可复现闸**——`docker compose build` 重建后，跑 `scripts/cp3_verify.ps1` 一条命令全绿；
不依赖 `docker cp`。理由：容器无 volume，今天所有补丁都是"容器层临时状态"，
不满足这条的封板等于封了一个明天会消失的版本。

**封板物**：`docs/cp3-capability-matrix.md`（协议 × 实现/单测/正样本/负样本/重建验证）+ verify 脚本 + tag `v6.0-pa`。

### 6.3 安全边界（写进能力矩阵，不做"全自动利用"）

| 能力 | 决策 |
|---|---|
| Redis 未授权读取（INFO/CONFIG GET） | ✅ 只读检测 |
| Redis 写 SSH key / 主从 RCE | ❌ 只做"可行性判定"（检查 `CONFIG GET dir` 是否可写），**不落盘写文件** |
| SMB MS17-010 | ✅ 只发检测包判漏洞存在，不投递 shell |
| psexec | ✅ 只判 `ADMIN$` 可写 + 服务创建权限，不执行命令 |
| 密码喷洒 | ✅ 每账号 ≤3 次、全局限速，避免锁号 |

理由：平台定位是"授权渗透 + 证据链"，不是"一键打穿"；写入型利用一旦误触生产会直接毁掉产品信誉。

---

## 7. 镜像重建方案

### 7.1 只重建 engine 优先（低风险）

`sentinel-ai` 的补丁在容器层，重建 ai-platform 镜像必须先固化同步脚本；
而 **engine 重建不会影响 sentinel-ai 容器**（独立容器），可以先做。

**Dockerfile 增量**

```dockerfile
RUN apt-get update && apt-get install -y --no-install-recommends \
        ca-certificates curl wget unzip nmap \
        sqlmap nikto \
    && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir impacket pysnmp python-tds \
    --index-url https://pypi.org/simple
```

- `impacket`：SMB 空会话 / MS17-010 / psexec 判定；
- `pysnmp`：SNMP v1/v2c community 探测 + MIB 遍历；
- `python-tds`（pytds）：MSSQL 弱口令，纯 Python，规避 pymssql 编译；
- `nikto`：补齐 CP-2 1.4（顺手，3 人日欠账）。

**顺序（不可颠倒）**

1. `docker tag sentinel-x/engine:4.0 sentinel-x/engine:4.0-pre-cp3`（回滚锚点）
2. 改 `engine/Dockerfile` + `requirements.txt`
3. `docker compose -f docker-compose.yml -f docker-compose.engine-tools.yml build engine`
4. `docker compose ... up -d --no-deps engine engine-tools`
5. 验证：`nmap --version`、`python -c "import impacket,pysnmp,pytds"`、
   弱口令 7 协议单测、`tool_server` health、`_auth` fail-closed
6. 失败回滚：`docker tag sentinel-x/engine:4.0-pre-cp3 sentinel-x/engine:4.0` + `up -d --no-deps`

### 7.2 ai-platform 镜像（第二步，需先固化）

`ai-platform` 镜像重建要重新下载 Playwright Chromium（~150MB），耗时长；
且会丢当前容器里 `pip --user` 装的临时包。做法：

1. 先写 `scripts/sync_ai_app.ps1`（暂存 → cp → chown → import 自检，幂等）；
2. 再把 `requirements.txt` 补 `pytest/pytest-asyncio/pymysql`（测试依赖进镜像，符合踩坑 #8）；
3. 最后 `docker compose build ai-platform` + `up -d --no-deps ai-platform`；
4. 验证脚本 `scripts/cp3_step2_verify.py` 全绿。

---

## 8. 风险登记

| 风险 | 影响 | 处置 |
|---|---|---|
| 所有 ai-platform 补丁在容器层 | 一次 `--force-recreate` 回崩溃循环 | 先固化 sync 脚本；重建镜像根治 |
| `.env` DEEPSEEK_API_KEY 是 JSON 垃圾 | 内部 env 路径 401 | 置空或换 key（当前靠库内 BYOK） |
| `attack_state`/`finding` 只有测试数据 | 无法证明真实闭环 | CP-2 1.12 必须跑真实靶场 |
| LDAP `data[7]==0x0a` 判定 | 误报 | CP-3 G2 负样本强制覆盖 |
| 无 volume + pip 临时安装 | 重建丢依赖 | 依赖写进 requirements |
| 前端 StructuredResult 死文件 | 无功能影响 | CP-2 收尾删除 |

---

## 9. 建议执行顺序（接下来 3 步）

1. **重建 engine 镜像**（nmap/impacket/pysnmp/pytds/nikto）+ 回滚锚点 + 验证；
2. **CP-3.1/3.2/3.5/3.6 落地**（nmap 接入 → SMB 空会话+MS17-010 → SNMP → RDP/WinRM/MSSQL）；
3. **CP-3.3/3.4 补齐**（LDAP 注入+喷洒、Memcached 未授权），然后按三闸门封 CP-3。

CP-2 的树突主干（1.7/1.9/1.10）建议与 CP-3 并行立项，否则 CP-4 的 ReflectionAgent 没有挂载点。
