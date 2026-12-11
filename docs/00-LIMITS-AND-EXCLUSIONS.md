# 已知限制与不做清单（LIMITS & EXCLUSIONS）

- 目的：把“没做/做不了/需人工”的边界写死，避免下一会话或对外口径把“没做”当“完成”
- 规则：本文条目**不得**作为验收依据；与 00-PLAN 冲突时以 00-PLAN 为准
- 更新：每个阶段收口时追加/勾选

---

## 1. 需要人工（PENDING-HUMAN，不计入自动验收）

```text
H-1  P9 前端视觉/交互（截图只能证明“渲染了”，不能证明“好看、好用”）
H-2  P5/P9 报告可读性（章节顺序、措辞、业务影响描述是否合理）
H-3  P11 发布签字（L6 对抗验收的最终确认）
H-4  P13 合规/ROE 评审（授权链、审计口径是否符合客户要求）
H-5  P7 真实内网靶场效果（没有授权环境，无法客观验收）
```

## 2. 能力边界（不做，且在可预见版本内不做）

```text
X-1  对公网真实目标的未授权攻击；真实 0day 挖掘与披露
X-2  内核/浏览器/硬件/固件利用链；真实 OT/ICS 设备（只做协议模拟）
X-3  真实 Windows AD 域（最多 Samba4 简化靶场，不等价）
X-4  真实云账号（AWS/Azure/GCP 线上）；只用 localstack 模拟 metadata/S3
X-5  移动端真实 App 分发链路（APK 静态分析可以，真机运行不做）
X-6  大规模并发/压测/多租户计费（P13 之后另行立项）
X-7  人脸/活体绕过（blocked_biometric 只做人工接管）
```

## 3. 已知未完成（在 P 系列里的位置）

```text
N-1  【2026-12-11 复核 · 已完成】P5 报告/PoC/Claim/Experiment/PDF 导出：`acceptance.ps1 -Stage P5` 10/10 PASS
         （V27 claim/experiment/poc、ReportFinalizer 九段 + five_lens、PoC 回放与越界拒绝、PDF WeasyPrint+CJK 抽检、
         P5-10 断点续跑）；L5 四关 signoff `docs/evidence/signoff/P5-l5-20261211_033503.json`。
         P5-11「报告可读性」仍是 PENDING-HUMAN，见 §1 H-2（口径不变）。
N-2  【2026-12-11 复核 · 已完成】P6 OOB 服务与工具：`-Stage P6` 4/4 PASS（Redis token/callback + DNS 5353 +
         盲 SSRF 回连 → task_evidence L4）；L5 四关 `docs/evidence/signoff/P6-l5-20261211_033503.json`。
N-3  【2026-12-11 复核 · 已完成】P7 认证/内网/pivot/资产图：`-Stage P7` 7/7 PASS（V29 auth_session AES-GCM 落库 +
         TTL、pivot_open/exec/close、task_tree.asset_graph、越界 out_of_scope 硬拒金丝雀 hit=0、labs/L2 三容器）；
         L5 四关 `docs/evidence/signoff/P7-l5-20261211_033503.json`。能力边界（只做 HTTP 转发）见 N-25。
N-4  【2026-12-11 复核 · 已完成】P8 RAG/经验库可信：`-Stage P8` 5/5 PASS（trust/ttl/acl/conflict 四规则、
         投毒文档只进 data 段而 system 段为常量、p8_poison_corpus 负向）；
         L5 四关 `docs/evidence/signoff/P8-l5-20261211_033503.json`。
N-5  【2026-12-11 复核 · 已完成】P9 前端正式收口：`-Stage P9 -AllowManual` 4/4 PASS（21 路由桌面/窄屏 55 张截图、
         旧路由 redirect、乱码门禁、`/assets` 403 真 bug 已修）；L5 四关 `docs/evidence/signoff/P9-l5-20261211_033503.json`；
         P9-05 视觉人眼签字已由 N-24 关闭。
N-6  【2026-12-11 复核 · 已完成】P10 旧控制面/旧表/旧品牌：`app/agents/**` 57 文件已删、54 个旧栈测试模块已处置
         （46 归档 + 4 迁移 + 4 原有）、`scan_legacy_imports --root ai-platform/app` = 0 行、网络改名 `aias-net`（见 N-26）、
         库名 `aias`（D-009）；L5 四关 `docs/evidence/signoff/P10-l5-20261211_033503.json`。删除后的能力缺口重建见 N-22。
N-7  【2026-12-11 复核 · 已完成】P11 全量验收：L5 14/14 + L6 五维全过（⑦ 按 C 支判据、⑨ B1/B2 双绿），
         L5 四关 `docs/evidence/signoff/P11-l5-20261211_033503.json`；P11-04 发布签字已由 N-24 关闭。
         逐维依据见 `docs/REPORT-2026-12-10-PHASE-7.md` 与 `docs/STATE-MASTER.md` 顶部快照。
N-12 【2026-12-11 复核 · 已完成】P12 检测深度 A/B/C/D 全部收口：A 5/5、B 5/5、C 6/6、D 7/7（各含负向），
         机制库 14 条、攻击链 confirmed-only、trivy/kube-bench 接线（显式降级）、MCP fail-closed；
         L5 四关 `docs/evidence/signoff/P12A-l5-20261211_033503.json`（P12B/P12C/P12D 同批 033503）。
         构造类能力实测见 `docs/REPORT-2026-12-10-PHASE-3.md`，扫描器与通道见 `docs/REPORT-2026-12-10-PHASE-4.md`。
N-13 【2026-12-11 复核 · 已完成】P13 治理/合规/实战准备：`-Stage P13` 6/6 PASS（越界 replay 409 SCOPE_DENIED 且无证据、
         审计导出 JSON+CSV、备份 + 影子库回滚演练 6 表一致、ROE 记录、任务事件导出）；P13-06 = ROE 闸门
         （过期窗口/paused/无 engagement → 建任务即拒或执行期 layer=roe 硬拒 + roe_denied 事件）；
         L5 四关 `docs/evidence/signoff/P13-l5-20261211_033503.json`。H-4 合规/ROE 评审仍是 PENDING-HUMAN（§1）。
N-14 P5  PDF 渲染依赖 AI 服务在线（WeasyPrint 在 AI 镜像内）：AI 不可用 → 503 PDF_UNAVAILABLE，
     不在 backend 本地做第二套渲染（避免两套字体/模板实现漂移）
N-15 P6  OOB DNS 监听在容器内 5353（非 root 绑不了 53）；生产需要前置 DNAT 53→5353 或
     把 `<token>.oob.<domain>` 解析到该端口，本夜只验证了 `dig @host -p 5353` 与 HTTP 回连
N-16 【已更正 2026-12-09】夜跑的"无 LLM key"结论是误判：当时只查了 `OPENAI_API_KEY`（空），
     实际 `DEEPSEEK_API_KEY` 一直在且可用（真调用返回"可用"）。夜跑用 deterministic reasoner
     fixture 是**为了验收确定性而主动选择**，不是环境缺 key。下午已用真模型跑通 1 步（1272 tokens）。
N-17 P5 real-lab bench（`tests/test_bench_p6.py::test_p5_api_real_lab_if_lab_running`）依赖旧靶场
     `sx-lab-web`（现栈已换 `labs/L1` + `lab-l1`）。
     **2026-12-11 B7-4 收口**：旧靶场的 `P5_REAL_LAB=1` opt-in 开关已删（它探的是一个已不存在
     的主机，正是 `pytest -q` 里 "fixture not found / no such host" 噪声的来源），改成显式
     `@pytest.mark.skip(reason=...)` 写明原因。现役靶场确认为 `labs/L1`：容器 `aias-lab-l1`、
     容器内 `http://lab-l1:18100`、宿主 `127.0.0.1:18100`、启动 `scripts/labs/start_lab_l1.ps1`、
     健康检查 `/healthz`（见 `labs/L1/README.md`）。但它**不能**直接替换 sx-lab-web：
     `app/bench/p5_api_real.py` 的 5 条用例按 sx-lab-web 契约写（`POST /login alice/alice123`、
     `GET /api/profile?user_id=2` 读 bob、`GET /api/admin` 拒绝），L1 只提供 GraphQL / JWT /
     OAuth / JS 提取 / 盲 SSRF 端点。要恢复该 bench 必须先按 L1 口径重写 `p5_api_real.py`
     （属 app/bench 改动，不在 B7-4 范围）。实测 `pytest -q tests/test_bench_p6.py`
     = 19 passed / 2 skipped，无旧靶场噪声。
N-18 BYOK "无 key → waiting_user" 只有单测证据（L1，`tests/test_runtime_ai_byok.py -k missing_credentials`）；
     真栈因 env 有 key 无法自然触发（要验证需临时清 env 后手工 tick），已在 matrix 标 L1
N-19 引擎沙箱修复通过"镜像重建 + 容器重启"落地；运行态由 `docker compose build engine` 保证可复现
     （修复前是无沙箱回退的进程内执行，扫描仍能出结果，所以没有"红"，属隐性缺陷）
```

## 3.5 P 系列收口新增限制（2026-12-09）

```text
N-20  【2026-12-09 夜已真扫；2026-12-11 B5 复核】trivy 0.77.0 + kube-bench 0.16.0 已装进 aias/engine:7.0
      （engine/Dockerfile 用 TRIVY_VERSION/KUBE_BENCH_VERSION 从 GitHub release 下载并当场 --version 自证；
      docker build 不继承系统代理，compose 侧 build.args 已接 HTTP_PROXY/HTTPS_PROXY）。
      P12D-05 真扫 engine/data/iac 夹具（Dockerfile + k8s Deployment + Terraform）：40 条 findings
      （critical 1 / high 15 / medium 7 / low 17），首条 DS-0002 "Image user should not be 'root'"。
      P12D-06 真 CIS：kind 控制面节点 sx-lab-control-plane（k8s v1.30.0）内实跑
      `kube-bench run --targets master --benchmark cis-1.24` → PASS 40 / FAIL 9 / WARN 12（61 项），
      原始 JSON 落 engine/data/kube-bench/node-report.json（PROVENANCE.json 记 node/命令/sha256），
      engine-tools 本身不是节点，按 KUBE_BENCH_NODE_REPORT 回放该真报告（source=node-report）。
      **镜像与漏洞库（2026-12-11 B5 改）**：镜像**默认不带 trivy 库**（`WITH_TRIVY_DB=0`；库解压后
      ~1.98GB，体积问题见 N-37），库走宿主 volume `/app/.trivy-cache`
      （compose `${TRIVY_DB_HOST_DIR:-./volumes/trivy-cache}:/app/.trivy-cache`）。
      判定点是 engine `core/vuln_engine/trivy_scanner.py` 的库自检（真文件 `<cache-dir>/db/trivy.db`
      且大小 > 0）+ ai-platform `app/runtime/trivy_db.py` 的 `decorate` 双保险：
      **有库** → image scan 正常给 CVE，P12D-05 判 PASS；**无库** → 显式 `[DEGRADED]`
      （ok=false、error=tool_degraded、count=0），**不计通过**，绝不返回 "0 漏洞"。
      config/fs 扫描不需要 DB，已真跑。降级语义：degraded 一律 ok=false + error=tool_degraded。
N-21  MCP 只能连 MCP_CONFIG 里显式列出的 server（fail-closed）；仓库不带默认 server 配置，
      验收用 scripts/e2e/mcp_fixture_server.py 夹具证明握手/列工具/调用/拒绝链路。
N-22  【2026-12-09 P10 收口已更新；2026-12-11 复核】`app/agents/**` **已整体物理删除（57 个 .py 文件 / 4 个包：根 + authz + business + web）**：
      旧表（crawl_* / ai_session / http_exchange / scan_task）与旧算法栈（orchestrator / branches /
      attack_tree / verification / dag / persister / mission / playbooks / authz / business / web）
      全部不在仓库里了；`scripts/e2e/scan_legacy_imports.py --root ai-platform/app --exclude agents` = 0 行。
      【2026-12-11 复核】**旧 agents 删除后遗留的 8 条能力已在新栈重建并通过验收**，与 25 项第 5/8/9/10/11/12/13/14 项一一对应：
      IDOR 会话比对 → AUTHZ-01..05 + LAB-IDOR-01..03；业务模型库/规则/TDG → BIZ-01..03；跨步骤占位符解析 → PH-01..02；
      flag 主动探测 → FLAG-01..03；源码审计引擎 → SRC-01..03；phar hunter → PHAR-01..02；命令注入 hunter → CMDI-01..03；
      研究结论回注任务树 → TREE-01..02（`docs/REPORT-2026-12-10-FINAL.md` §二）。
      因此 `ai-platform/tests/archive/README.md` 的「能力缺口清单」只作**历史存档**，不再代表现状。
N-23  auth_session 的 tenant/actor 来源仍由调用方给出（与 P8 的 actor 问题同源），
      多租户上线前需要产品定 tenant 来源（JWT claim / header / 后端下发）。
N-24  **2026-12-11 关闭**：P9-05（视觉人眼签字）与 P11-04（发布签字）已由项目负责人本人完成
      人工视觉核对与发布签单，不再作为待办项；截图与自动门禁仍留在 evidence 里备查。
N-25  P7 pivot 的能力边界（B6 复核确认）：通道是“入口代理参数”式 **HTTP 转发**，只支持 GET/HEAD，
      要求目标侧存在登录后可用的代理/SSRF 式入口；不做任意 TCP 隧道、端口转发、SOCKS，
      跑不了 MySQL/Redis/SMB 协议层。需要真隧道属于新工作项（见 P7-CONTRACT §4.1）。
      负向用例：tests/test_pivot_tools.py::test_exec_channel_rejects_write_methods。
N-26  【2026-12-11 复核 · 已完成】网络已改名 **`aias-net`**：核心 9 个容器全部在 `aias-net`，改名后 GLOBAL **9/9**
      （`docs/evidence/acceptance/GLOBAL-20261210_043004.json`，实测记录见 `docs/REPORT-2026-12-10-PHASE-5.md` §0/§5.1）。
      一键脚本 `scripts/migrate-network-sentinel-to-aias.ps1`（`-DryRun` / `-Apply` / `-Rollback`）与逐行清单
      `docs/P10-NETWORK-RENAME-PLAN.md`（73 处 / 22 文件）保留作历史与回滚依据。
      兼容别名 `sentinel-net` 是一张**空网络**（`docker network ls` 可见），只为仓库外老脚本的
      `docker run --network sentinel-net` 不报 "network not found"，连不到 aias-net 上的服务；下个大版本删掉。
      Java 包名 `com.sentinel.sentinel_x`、库名 `aias`（D-009）、`MYSQL_USER=aias`（见 N-45）、前端包名一律不动。
      「GLOBAL 9/9」= G-01..G-08 共 9 条闸门（G-05 拆 a/b）：`matrix.json` 里 9 条，`scripts/check-matrix-rules.py`
      的 R4 输出实测 `['G-01','G-02','G-03','G-04','G-05a','G-05b','G-06','G-07','G-08']`，末行 `PASS=7 FAIL=0`。
N-27  【2026-12-09 复审 B11】httpx 默认 `trust_env=True` 在 Windows 会读注册表代理：
      宿主配了 Clash 系统代理时，连 `http://127.0.0.1:<port>` 都被送到代理（实测 502 + 空 body），
      导致 13 条本地 lab 用例在 G-04 假失败；更严重的是工具流量（含证据抓取）经过代理，
      等于在证据链上插了一个可篡改点。已给 17 个内部/目标侧模块补 `trust_env=False`，
      G-07 新增 A10 规则防回归；有意保留代理能力的只有 `app/llm.py` / `app/providers/**` /
      `app/auth/service.py`（走公网、可能真的需要代理）。
N-28  【2026-12-09 复审 B1 已修】P9 的载/空/错三态已从 route shim 换成**真后端故障注入**：
      载态 = `docker pause aias-backend`（实录 paused_ms=3062，try/finally unpause）；
      错态 = `RENAME TABLE task -> task_p9fault` 制造真 SQL 故障（实录 657ms，还原后表在且 0 行）；
      空态 = 真 0 行数据。证据固定 `shim:false` + `fault_injection`，`shim_true_checks=0`。
      仍存在的两点边界：①错态的传输层是 `HTTP 200 + code=50000`（后端 GlobalExceptionHandler
      把未捕获异常统一包成业务错误码），页面错态由真故障驱动但不是字面 5xx；
      ②reports 页的空/错态未覆盖（report 有真数据，清库会毁其它阶段证据）。
      另有 UI 观感问题待 P9-05 人眼判定：错态下错误横幅与"还没有任务"空态块同时渲染。
N-29  【2026-12-09 复审 C6；2026-12-11 复核后为三条路径】ROE 闸门覆盖两条路径：任务创建（engagement 归属/状态/目标范围）
      与 runtime 取 scope 时的 `roe.active` 判定（pivot/越界动作在发请求前被拒，layer=roe）。
      【2026-12-11 复核 · 已补齐】**backend 侧 PoC replay 的 ROE 复核已实现**：
      `backend/src/main/java/com/sentinel/sentinel_x/task/TaskPocService.java`
      L289 `replay()` → L298 `assertScopeAllows(taskId, uri)` → L300 `assertRoeAllows(taskId, uri)`；
      `assertRoeAllows` 本体在 L383-416：复用 `EngagementGate.checkTarget` 判 active + window + targets(in_scope)，
      不满足即 409 `ROE_DENIED`，并落 `roe_denied` 事件（`layer=poe_replay`，含 `code`/`reason`/`host`/`action=poc_replay`）。
      顺序刻意放在 scope 之后：白名单外的主机仍按 `SCOPE_DENIED` 报。矩阵 ROE-01..04、
      L5 四关 `docs/evidence/signoff/ROE-l5-20261211_035020.json`。
      **仍未覆盖**：工具层直连（construct/logic/authz 等工具不做 ROE 判定，只受 egress/scope 约束）。
      无 engagement 的任务 = public 任务：可以存在、可以只读公共知识，但**不允许发起动作**。

N-30  【2026-12-10 已收窄】本地读路径白名单（`app/agent/path_roots.py`）原来**整目录放行**
      `/etc`、`/root`、`/home`，实测 `file_type()` 在 root 身份下能打开 `/etc/shadow`、
      `/etc/sudoers`、`/etc/ssl/private/*`、`/root/.ssh/id_rsa`、`/home/*/.bashrc`。
      现在改为逐路径：放行 `/app/data`、`/app/data/ctf_attachments`、`/app/artifacts`、
      `/tmp`、`/var/tmp` + 宿主 tempdir；**逐文件只放行 `/etc/os-release`**（版本识别，
      无工具强依赖）。第二轮更正：`/etc/passwd` 是 LFI/traversal 发给目标的 **URL 载荷**
      （`construct_tools.build_traversal_payloads` / `research/fuzz.py`），不读本地文件，
      三个本地读族都不需要它 —— 因此它与 `/etc/hosts`、`/etc/group` 一并移除；
      其余（/etc 其他、/root、/home、/app/app、/proc）一律拒绝。
      `Path.home()` 不再是根。改前/改后实测见 `docs/REPORT-2026-12-10-PATH-ROOTS.md`。
      受影响族：binary / privacy / ad_endpoint（读本地文件）；
      LFI/traversal 走网络、sandbox/execute_code 走 workspace+egress，均不受影响。
      边界：`/etc/crontab`、`/etc/systemd/**` 等"非凭据但可能有信息"的路径仍被拒；
      需要时按同一机制逐文件加白（不要退回整目录）。

N-31  【2026-12-10 登记 · **2026-12-11 B7-4 已修复，重试补丁已删**】
      现象：`tests/test_authz_tools.py::test_graphql_non_json_endpoint_is_explained` 在全量跑时
      偶发 `ReadError`（连接重置）。原处置是"整条用例重试一次"并留痕
      （`warnings.warn("[g04-retry] …")` + `docs/evidence/acceptance/g04-retries.jsonl`）。
      根因（B7-4 实测确认，不是"启动慢"）：该用例的 `/page` handler 只回 HTML、**不读 POST 体**，
      `http.server` 关掉一个还有未读数据的 socket 时内核发 RST 而非 FIN，客户端（httpx）
      可能连已经收到的响应一起丢掉 → ReadError。两种处置都做了：
      ① `local_server()` 起线程后先做 ready 探测（`_wait_until_ready` 轮询内置 `/__ready__`，
         最多 5s，不 ready 就抛错，不把半启动的 server 交给用例）；
      ② `_Router._drain_request_body` 在关闭前读完 handler 没读的请求体，关闭退化成正常 FIN。
      重试补丁连同 `_record_retry` / `test_retry_is_observable` 一起删除，换成两条新用例
      （探测立即通过 / 死端口必须超时报错）。对照实测（600 次并发）：改前 HEAD 版本
      触发 97 次 `[g04-retry]` 且其中若干次重试仍红；改后 0 失败、`g04-retries.jsonl` 无新增
      （`docs/evidence/repair/b7/stress-{old,new}-code.log`）。

N-32  【2026-12-10 批 2A 登记】`args_hint` **保留**，依据是真实测而不是推测：
      真 LLM（deepseek-chat）8 步里 8 步输出 args_hint（出现率 1.0），
      `compiled_args.sources` 里 `from_hint` 11/13 个键，且有 1 例只有 hint 能给
      （next_action 写 `with JSON body {...}`，`BODY_RE` 抽不出 body）。
      注意口径：`docs/REPORT-2026-12-10-1B-FOLLOWUP.md` 的 `from_decision_frame=0`
      只属于"喂了 user_instruction 的那一次"；同一报告第 2.2 节的自主模式是
      `from_hint 13~28 条/次`。**下一会话不要再按"从不出现"去删它。**
      证据：`docs/REPORT-2026-12-10-BATCH-2A.md` §2、`docs/evidence/batch2a/T2-frames-*.json`。

N-33  【批 2A 登记；2026-12-11 B4 补齐】多会话的 label 上限 4 是常量（`AUTH_HELPER_MAX_LABELS` 可覆盖）；
      `POST /login-handoff/screen/close` 默认只释放浏览器 context + 删该 label 的
      storage_state 文件，**不删** DB 里的 auth_session（按 28800s TTL / 任务清理回收）。
      会话作废通道已于 B4 补齐：`?revoke=true` 时把该 label 的 auth_session 置 `revoked_at`
      （无 DDL）并落 `session_revoked` 事件；默认行为不变，保持兼容。

N-34  【批 2A 登记】多步登录的"第几步"由 `auth_step` / `step_advanced` 事件回读得出
      （不落独立表），容器重启后仍可续算；但同一登录面若被 `/probe` 重新探测
      （新 session_id），步数从头开始 —— 这是有意的：新会话就是新流程。

N-35  【批 2A 登记；2026-12-11 复核】T3 的验收链依赖 auth-lab 的调试开关（`AUTH_LAB_DEBUG=true`）才能拿到
      邮箱码、依赖 Redis 里的一次性图形码原文；真实站点走人工填码。这条只是验收便利，
      不是产品依赖（产品里验证码由人看着图输入）。
      `/auth-lab` **前端页已删（2026-12-11）**；靶站（`AuthLabController` 的 `/auth-lab/login`、`/auth-lab/captcha`）
      与 `AUTH_LAB_DEBUG` 保留，T3 验收链不受影响。

N-36  【批 2A 登记，2026-12-10 **关闭**】`/login-handoff/*` 的 label 已透传到前端；
      跨任务枚举：后端 `GET /api/v1/login-handoff/screens`（按当前用户汇总 task_id + label + usable，
      不含 cookie 明文；limit 上限 200），前端 `AuthPanel` 底部「其它任务用过」下拉可复用 label，
      选中即 `addSession(label)` 多一个登录位。单测：后端 2 条 + 前端 1 条（vitest 11 passed），
      GLOBAL 9/9。同 label 的"重复打开页面"是幂等复用，只有 `create=true` 才判重复 label（409）。

```

## 3.6 P 系列收口新增：N-37..N-43（2026-12-10 实测登记）

```text
N-37  【2026-12-11 B5 已修】trivy 漏洞库解压后 1.98GB（不是任务书估的 200-300MB，那是压缩传输量），
      烘焙进镜像时 aias/engine:7.0 从 1.01GB 涨到 3.35GB。改法：`engine/Dockerfile` 的 trivy-db stage
      改为可选（`ARG WITH_TRIVY_DB=0` 默认**不带库**，=1 才下载并 `test -s` 自证），库改挂宿主 volume
      `${TRIVY_DB_HOST_DIR:-./volumes/trivy-cache}:/app/.trivy-cache`；缺库时 engine `scan_image`
      与 ai-platform `trivy_db.decorate` 都输出 `[DEGRADED]`（ok=false、error=tool_degraded），
      不再把"没库"表现成 "0 漏洞"。验收口径（与 N-20 同一口径，两条不矛盾）：
      有库 → image scan PASS；无库 → `[DEGRADED]` 且 ok=false、不计通过。
N-38  phar / cmdi 靶场是**模拟**：phar 靶场用 python 复现"元数据被反序列化 → 副作用"，
      不跑 PHP；cmdi 靶场用确定性命令模拟器，不调真 /bin/sh。判据与真实场景一致，
      但不构成真实 RCE 证据（真实利用仍需目标侧 gadget 链 / 真 shell）。
N-39  跨步骤占位符的 observation 历史是**进程内**最近 20 步（service._step_history）：
      aias-ai 重启后 {{stepN.x}} 会显式报 placeholder_undefined（不会给出错值）。
      要跨重启就必须落表；本轮不为此新增表。
N-40  【2026-12-11 复核 · DEF-01 已关闭】BYOK 错 key 不再停在 running：provider 侧不再把 401 吞成确定性推理，
      `app/runtime/llm_errors.py` 的 `LLMCredentialsInvalid` / `is_credentials_error` 让 reasoner 对凭据类错误抛出，
      worker 交还用户（状态机拒绝 waiting_user 时退化成 finalize 明确失败，不静默续跑）。
      实测：`verify_byok.py --case 4` 由 `[DEGRADED] state=running` 变为
      `[PASS] got=state=stopped,events=[...,'llm_credentials_invalid',...]`；`--all` → `SUMMARY cases=4 failed=0`
      （`docs/evidence/acceptance/BYOK-20261210_221758.json`、`..._221857.json`）；单测 14 passed（`docs/00-DEFECTS.md` DEF-01）。
N-41  Phase 3 的 4 个测试文件（`test_business_rules` / `test_flag_probe` / `test_phar_cmdi_tools` /
      `test_source_audit`）需要 labs/ 靶场树，容器原来只挂 app/tests/data/knowledge，于是容器内
      skip 21 条、宿主 0 skip。用 skipif 条件跳过，没有塞 known-red。
      **2026-12-11 B7-4 收口**：`AIAS-docker/docker-compose.yml` 的 `ai-platform`（容器 `aias-ai`）
      加了一行只读挂载 `${SOURCE_DIR:-../AIAS}/labs:/app/labs:ro`，`docker compose up -d ai-platform`
      后容器内这 4 个文件实测 **72 passed / 0 skipped**；全量 `python -m pytest -q` 由
      1787 passed / 23 skipped 变成 1810 passed / 2 skipped（剩余 2 条 skip 与本条无关：
      `test_report_pdf` 无 pypdf、`test_bench_p6` 的旧靶场 bench）。挂载是 `:ro`，
      测试要写的文件一律落在 pytest 的 tmp_path，不会写宿主。
      未挂载的形态（例如生产 compose 或别的机器）仍会走同一条 skipif，口径不变。
N-42  探索偏置（EXP-01..03）是**离线回放**：把 observation 序列喂给 projection，证明
      "上下文里有覆盖度提示/未探测候选/停滞提示"，不证明"真模型一定换面"（后者要真
      LLM 预算与长跑，见 Phase 7 的 BLOCKED 说明）。
N-43  Phase 5 的 24h 观察窗口（sentinel 用户降只读、http_exchange 双写、读切 v2）在单会话内
      不可能完成，一律登记 BLOCKED-BY-TIME，不写成 PASS（DECISIONS D-010）。
      **2026-12-11 B5 关闭**：改成"主动流量法"（真写 28 行 + 3 次采样 delta=0 + 切读 GLOBAL 9/9
      + 旧表 REVOKE 写权限实测 1142），不再依赖 24h 观察窗口；该口径已固化为 **DECISIONS D-012**
      （D-010 对 Phase 5.2/5.4/5.5 部分被取代），重放入口 `scripts/migrate/phase5_replay.ps1`。
```

## 3.7 P 系列收口新增：N-44 / N-45（2026-12-11 B1–B6 实测登记）

```text
N-44  L6 ⑦ 的方差主要来自"模型工具族漂移"：同一配置下模型可能连续多步选 js_api_extract
      这类**不产 http_exchange 证据**的工具，于是"有效步占比"掉到 0.1（B4 的 5 次里出现 1 次）。
      B2 基线里也有同类现象（0.4 那次 4/10 是 js_api_extract），所以不是这两处改动引入的。
      当前按任务书 C 支处理（判据 = 3 次里≥2 次达到中位数），根因归"长程规划/采样"，未做第四次改动。
N-45  应用用户 aias 在**新库**上跑 Flyway 需要 schema 级 DDL；而"旧表只读"是 table 级 DML 约束。
      两者并存的做法是：schema 级只给 CREATE/ALTER/DROP/INDEX/REFERENCES + SELECT，
      DML 逐表授（http_exchange 只 SELECT）。代价 = 应用用户拥有 DDL 权限（能建/改表）。
      另外：MySQL 只在**空 datadir** 上按 MYSQL_USER 建用户，老卷不会补建 —— 换环境时必须
      显式跑 scripts/migrate/phase5_grants.ps1（B1/B2 两个变体都踩过这条）。
N-39  **部分缓解**：改动 1 的 tried_actions 把"失败过的动作"持久化进 task_context.context，
      不再只依赖进程内最近 20 步；但 observation 本身（含响应体）仍是最近 20 步，上限未变。
N-46  【2026-12-11 修复批次登记】容器内 `tests/test_mcp_layers.py` 有 **3 条失败**，
      修复前后计数一致（1809 passed / 2 skipped / 3 failed），**非本批引入**：
      与 MCP fail-closed 的口径（N-21）无关，属容器内既有问题。
      处置：**不塞进 known-red**（避免把真失败洗白），下一轮单独定位；
      在定位清楚之前，任何人跑容器全量看到这 3 条 red 都按"已知、待查"处理，不要当成新回归。
      宿主侧同一批次的 AI 全量为 1777 passed / 36 skipped / 0 failed。
```

## 4. 已知风险与缓解
```text
R-1  后端镜像缺中文字体 → PDF 中文乱码：P5 安装 fonts-noto-cjk 并做抽取校验
R-2  沙箱无 JDK/PHP/Node → gadget 构造不可用：P4.5 装进 sandbox 镜像
R-3  旧路由 27 条测试预期红 → 用 known-red 白名单区分“预期红/新增红”
R-4  主库迁移不可逆 → 每阶段前 dump（backup-db.ps1），迁移后校验 flyway_schema_history
R-5  无人值守上下文衰减 → 每 30–60 分钟落盘证据与进度；交接件可续跑
R-6  真模型探针消耗 token → 单任务 8M 上限；夜间总预算 40M 后转“只写证据”
R-7  docker 构建不走代理 → 构建时显式传 HTTP(S)_PROXY，否则 JDK/字体装不上
```

## 5. 生态留口（以后可能需要，现在就留位置）

```text
E-1  MCP 客户端：P12-A 之后接线，接口预留 `app/mcp/`（当前零接线）
E-2  多语言沙箱：sandbox 镜像按语言分层（python/base、java、php、node），后续可加 ruby/go
E-3  靶场扩展：labs/ 下按 L1–L4 分类，新增只需加 yaml + 启动脚本
E-4  机制库：P12-D 与 P8 共用 trust/ttl/acl，表结构预留 source/version/conflict_group
E-5  多租户/计费：P13 之后；当前只在数据模型留 tenant_id 可空字段
E-6  PDF/报告模板：模板与渲染分离，后续可换 HTML→PDF 引擎而不改 API
```

## 6. 对外口径（避免过度承诺）

```text
可以说：LLM 驱动的自主渗透测试原型，支持长跑、证据链、可回放 PoC、报告导出
不能说：能发现真实 0day；能打公网未授权目标；能替代人工渗透测试
```
