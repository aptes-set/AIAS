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
N-1  P5  报告/PoC/Claim/Experiment/PDF 导出 —— **2026-12-09 夜跑已落地并通过自动验收**
         （P5-02..P5-09 + P5-10 断点续跑；P5-11「报告可读性」仍是 PENDING-HUMAN，见 §1）
N-2  P6  OOB 服务与工具 —— **2026-12-09 夜跑已完成**（P6-01..P6-04，含盲 SSRF L4）
N-3  P7  内网/pivot/资产图（未开始）
N-4  P8  RAG/经验库可信（未开始）
N-5  P9  前端正式收口（未开始，大部分页面已在；PDF 导出按钮已加）
N-6  P10 旧控制面/旧表/旧品牌清理 + 27 条旧路由测试（未开始）
N-7  P11 全量 L6 验收（未开始）
N-12 P12 检测深度 A（感知）已完成；**B（构造）/C（验证）/D（机制库）未开始**
N-13 P13 治理/合规/实战准备（未开始）
N-14 P5  PDF 渲染依赖 AI 服务在线（WeasyPrint 在 AI 镜像内）：AI 不可用 → 503 PDF_UNAVAILABLE，
     不在 backend 本地做第二套渲染（避免两套字体/模板实现漂移）
N-15 P6  OOB DNS 监听在容器内 5353（非 root 绑不了 53）；生产需要前置 DNAT 53→5353 或
     把 `<token>.oob.<domain>` 解析到该端口，本夜只验证了 `dig @host -p 5353` 与 HTTP 回连
N-16 【已更正 2026-12-09】夜跑的"无 LLM key"结论是误判：当时只查了 `OPENAI_API_KEY`（空），
     实际 `DEEPSEEK_API_KEY` 一直在且可用（真调用返回"可用"）。夜跑用 deterministic reasoner
     fixture 是**为了验收确定性而主动选择**，不是环境缺 key。下午已用真模型跑通 1 步（1272 tokens）。
N-17 P5 real-lab bench（`tests/test_bench_p6.py::test_p5_api_real_lab_if_lab_running`）依赖旧靶场
     `sx-lab-web`（现栈已换 `labs/L1` + `lab-l1`），且 Docker DNS 偶发失败会让可达性守卫假通过。
     已改为 opt-in：默认 skip，需 `P5_REAL_LAB=1` 且旧靶场在线才跑（不计入 G-04 红）
N-18 BYOK "无 key → waiting_user" 只有单测证据（L1，`tests/test_runtime_ai_byok.py -k missing_credentials`）；
     真栈因 env 有 key 无法自然触发（要验证需临时清 env 后手工 tick），已在 matrix 标 L1
N-19 引擎沙箱修复通过"镜像重建 + 容器重启"落地；运行态由 `docker compose build engine` 保证可复现
     （修复前是无沙箱回退的进程内执行，扫描仍能出结果，所以没有"红"，属隐性缺陷）
```

## 3.5 P 系列收口新增限制（2026-12-09）

```text
N-20  【2026-12-09 夜已真扫】trivy 0.77.0 + kube-bench 0.16.0 已装进 aias/engine:7.0
      （engine/Dockerfile 用 TRIVY_VERSION/KUBE_BENCH_VERSION 从 GitHub release 下载并当场 --version 自证；
      docker build 不继承系统代理，compose 侧 build.args 已接 HTTP_PROXY/HTTPS_PROXY）。
      P12D-05 真扫 engine/data/iac 夹具（Dockerfile + k8s Deployment + Terraform）：40 条 findings
      （critical 1 / high 15 / medium 7 / low 17），首条 DS-0002 "Image user should not be 'root'"。
      P12D-06 真 CIS：kind 控制面节点 sx-lab-control-plane（k8s v1.30.0）内实跑
      `kube-bench run --targets master --benchmark cis-1.24` → PASS 40 / FAIL 9 / WARN 12（61 项），
      原始 JSON 落 engine/data/kube-bench/node-report.json（PROVENANCE.json 记 node/命令/sha256），
      engine-tools 本身不是节点，按 KUBE_BENCH_NODE_REPORT 回放该真报告（source=node-report）。
      仍存在的边界：镜像不内置 trivy 漏洞库，container_image_scan(target_type=image) 会显式降级
      （trivy_scanner 强制 --skip-db-update）；config/fs 扫描不需要 DB，已真跑。
      降级语义：degraded 一律 ok=false + error=tool_degraded，P12D-05/06 打 [DEGRADED] 且不计通过。
N-21  MCP 只能连 MCP_CONFIG 里显式列出的 server（fail-closed）；仓库不带默认 server 配置，
      验收用 scripts/e2e/mcp_fixture_server.py 夹具证明握手/列工具/调用/拒绝链路。
N-22  【2026-12-09 P10 收口已更新】`app/agents/**` **已整体物理删除（57 个 .py 文件 / 4 个包：根 + authz + business + web）**：
      旧表（crawl_* / ai_session / http_exchange / scan_task）与旧算法栈（orchestrator / branches /
      attack_tree / verification / dag / persister / mission / playbooks / authz / business / web）
      全部不在仓库里了；`scripts/e2e/scan_legacy_imports.py --root ai-platform/app --exclude agents` = 0 行。
      能力对照与**确实没有新实现的 8 条**（IDOR 会话比对、业务模型库/规则/TDG、跨步骤占位符解析、
      flag 主动探测、源码审计引擎、phar hunter、命令注入 hunter、研究结论回注任务树）
      见 `ai-platform/tests/archive/README.md` 的「能力缺口清单」。
N-23  auth_session 的 tenant/actor 来源仍由调用方给出（与 P8 的 actor 问题同源），
      多租户上线前需要产品定 tenant 来源（JWT claim / header / 后端下发）。
N-24  **2026-12-11 关闭**：P9-05（视觉人眼签字）与 P11-04（发布签字）已由项目负责人本人完成
      人工视觉核对与发布签单，不再作为待办项；截图与自动门禁仍留在 evidence 里备查。
N-25  P7 pivot 的能力边界（B6 复核确认）：通道是“入口代理参数”式 **HTTP 转发**，只支持 GET/HEAD，
      要求目标侧存在登录后可用的代理/SSRF 式入口；不做任意 TCP 隧道、端口转发、SOCKS，
      跑不了 MySQL/Redis/SMB 协议层。需要真隧道属于新工作项（见 P7-CONTRACT §4.1）。
      负向用例：tests/test_pivot_tools.py::test_exec_channel_rejects_write_methods。
N-26  网络品牌：Docker 网络 `sentinel-net` 计划改名 `aias-net`，但**必须 recreate 整张网络**
      （所有容器重建 + L2「非内网来源 403」要重验），因此不在验收窗口内直接改仓库文件。
      已交付一键脚本 `scripts/migrate-network-sentinel-to-aias.ps1`（`-DryRun` 演算 / `-Apply` 执行 /
      `-Rollback` 一条命令回滚）与逐行清单 `docs/P10-NETWORK-RENAME-PLAN.md`（73 处 / 22 文件）。
      兼容别名保留**一个版本**：`-Apply` 会额外 `docker network create sentinel-net` 建一张空网络，
      让仓库外老脚本的 `docker run --network sentinel-net` 不报 "network not found"（连不到 aias-net
      上的服务）；下个大版本删掉。Java 包名 `com.sentinel.sentinel_x`、库名 `sentinel_x`、
      `MYSQL_USER=sentinel`、前端包名一律不动。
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
N-29  【2026-12-09 复审 C6】ROE 闸门覆盖两条路径：任务创建（engagement 归属/状态/目标范围）
      与 runtime 取 scope 时的 `roe.active` 判定（pivot/越界动作在发请求前被拒，layer=roe）。
      **尚未覆盖**：backend 侧 PoC replay 的 ROE 复核（仍只查 task scope）、
      工具层直连（construct/logic/authz 等工具不做 ROE 判定，只受 egress/scope 约束）。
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

N-31  【2026-12-10 登记】`G-04` 的稳定性依赖"本地测试服务器不起抖动"：
      `tests/test_authz_tools.py::test_graphql_non_json_endpoint_is_explained` 在全量跑时
      偶发 `ReadError`（连接重置）。当前处置：**只对传输层抖动重试一次**，且重试必须留痕
      （`warnings.warn("[g04-retry] …")` + `docs/evidence/acceptance/g04-retries.jsonl`
      + G-04 detail 里的 `g04_retries_total=N`）；断言原样保留。
      根治（`local_server()` 启动后先做 ready 探测）留待后续批次。

N-32  【2026-12-10 批 2A 登记】`args_hint` **保留**，依据是真实测而不是推测：
      真 LLM（deepseek-chat）8 步里 8 步输出 args_hint（出现率 1.0），
      `compiled_args.sources` 里 `from_hint` 11/13 个键，且有 1 例只有 hint 能给
      （next_action 写 `with JSON body {...}`，`BODY_RE` 抽不出 body）。
      注意口径：`docs/REPORT-2026-12-10-1B-FOLLOWUP.md` 的 `from_decision_frame=0`
      只属于"喂了 user_instruction 的那一次"；同一报告第 2.2 节的自主模式是
      `from_hint 13~28 条/次`。**下一会话不要再按"从不出现"去删它。**
      证据：`docs/REPORT-2026-12-10-BATCH-2A.md` §2、`docs/evidence/batch2a/T2-frames-*.json`。

N-33  【批 2A 登记】多会话的 label 上限 4 是常量（`AUTH_HELPER_MAX_LABELS` 可覆盖）；
      `POST /login-handoff/screen/close` 只释放浏览器 context + 删该 label 的
      storage_state 文件，**不删** DB 里的 auth_session（按 28800s TTL / 任务清理回收）。
      越权判定器（批 2B）如果需要"删 label 即失效"，要在那一批里补一条会话作废通道。

N-34  【批 2A 登记】多步登录的"第几步"由 `auth_step` / `step_advanced` 事件回读得出
      （不落独立表），容器重启后仍可续算；但同一登录面若被 `/probe` 重新探测
      （新 session_id），步数从头开始 —— 这是有意的：新会话就是新流程。

N-35  【批 2A 登记】T3 的验收链依赖 auth-lab 的调试开关（`AUTH_LAB_DEBUG=true`）才能拿到
      邮箱码、依赖 Redis 里的一次性图形码原文；真实站点走人工填码。这条只是验收便利，
      不是产品依赖（产品里验证码由人看着图输入）。

N-36  【批 2A 登记，2026-12-10 **关闭**】`/login-handoff/*` 的 label 已透传到前端；
      跨任务枚举：后端 `GET /api/v1/login-handoff/screens`（按当前用户汇总 task_id + label + usable，
      不含 cookie 明文；limit 上限 200），前端 `AuthPanel` 底部「其它任务用过」下拉可复用 label，
      选中即 `addSession(label)` 多一个登录位。单测：后端 2 条 + 前端 1 条（vitest 11 passed），
      GLOBAL 9/9。同 label 的"重复打开页面"是幂等复用，只有 `create=true` 才判重复 label（409）。

```

## 3.6 P 系列收口新增：N-37..N-43（2026-12-10 实测登记）

```text
N-37  trivy 漏洞库解压后 1.98GB（不是任务书估的 200-300MB，那是压缩传输量），
      aias/engine:7.0 镜像从 1.01GB 涨到 3.35GB。要瘦身：删掉 engine/Dockerfile 的
      trivy-db stage + COPY，只保留宿主 volume，缺库时走显式 degraded。
N-38  phar / cmdi 靶场是**模拟**：phar 靶场用 python 复现"元数据被反序列化 → 副作用"，
      不跑 PHP；cmdi 靶场用确定性命令模拟器，不调真 /bin/sh。判据与真实场景一致，
      但不构成真实 RCE 证据（真实利用仍需目标侧 gadget 链 / 真 shell）。
N-39  跨步骤占位符的 observation 历史是**进程内**最近 20 步（service._step_history）：
      aias-ai 重启后 {{stepN.x}} 会显式报 placeholder_undefined（不会给出错值）。
      要跨重启就必须落表；本轮不为此新增表。
N-40  BYOK 错 key 仍停在 running（DEF-01）：provider 侧把 401 吞掉并回落成确定性推理，
      异常冒不到 worker。已加 worker 级兜底（_is_llm_auth_error → waiting_user，
      12 条单测）但真栈实测仍 DEGRADED。真修点在 provider/runner 边界。
N-41  Phase 3 的 4 个测试文件在容器内会 skip 21 条（它们需要 labs/ 靶场树，容器只挂
      app/tests/data/knowledge）。宿主跑 0 skip。用 skipif 条件跳过，没有塞 known-red。
N-42  探索偏置（EXP-01..03）是**离线回放**：把 observation 序列喂给 projection，证明
      "上下文里有覆盖度提示/未探测候选/停滞提示"，不证明"真模型一定换面"（后者要真
      LLM 预算与长跑，见 Phase 7 的 BLOCKED 说明）。
N-43  Phase 5 的 24h 观察窗口（sentinel 用户降只读、http_exchange 双写、读切 v2）在单会话内
      不可能完成，一律登记 BLOCKED-BY-TIME，不写成 PASS（DECISIONS D-010）。
      **2026-12-11 B5 关闭**：改成"主动流量法"（真写 28 行 + 3 次采样 delta=0 + 切读 GLOBAL 9/9
      + 旧表 REVOKE 写权限实测 1142），不再依赖 24h 观察窗口。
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
