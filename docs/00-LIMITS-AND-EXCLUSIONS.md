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
N-20  trivy / kube-bench 二进制不在当前镜像内（trivy release 资产在本网络 404，且本机没有可检查的 K8s 节点）。
      P12D-05/06 验的是“接线 + 归一化 + 显式降级”，不是“真扫到了 CVE/CIS”。
      engine/Dockerfile 已留出安装位；镜像内补二进制后同一工具无需改码即可产出 findings。
N-21  MCP 只能连 MCP_CONFIG 里显式列出的 server（fail-closed）；仓库不带默认 server 配置，
      验收用 scripts/e2e/mcp_fixture_server.py 夹具证明握手/列工具/调用/拒绝链路。
N-22  app/agents/** 其余 60 个文件与旧表（crawl_* / ai_session / http_exchange / scan_task）仍在：
      它们全部被现行代码引用，RENAME 会直接打断产品功能；P10 只做了可逆部分（见报告）。
N-23  auth_session 的 tenant/actor 来源仍由调用方给出（与 P8 的 actor 问题同源），
      多租户上线前需要产品定 tenant 来源（JWT claim / header / 后端下发）。
N-24  P9-05（视觉人眼签字）与 P11-04（发布签字）为 PENDING-HUMAN：截图与自动门禁已就绪，签字未做。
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
