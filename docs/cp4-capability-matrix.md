# CP-4 能力矩阵（IDOR / JWT / OAuth / GraphQL + ReflectionAgent）

> 口径：**无靶机环境**。本文件只登记"逻辑已跑通 + 单测/离线闭环"的能力；
> 任何需要真实资产/真实 IdP/真实 Windows 服务的结论一律标注「待验证」，不伪造证据。
>
> 版本：Sentinel-X 6.0 · CP-4（2026-10-29 夜）

## 1. 能力总览

| 能力 | 模块 | 验证方式 | 判定依据 | 状态 |
|---|---|---|---|---|
| IDOR / 对象越权 | `app/agents/authz/idor.py` | 双会话对照：攻击者会话读受害者对象 vs 读自有对象 | 401/403/404/跳登录 → fail；受害者标记命中且对照不具备 → success；无标记 → uncertain | 逻辑完成，真实资产待验证 |
| 垂直越权 | `idor.plan` 追加分支 | 普通会话访问 `/admin` 类端点 | 200 且无鉴权拒绝特征 → success(0.65)；401/403 → fail | 逻辑完成 |
| JWT 弱点识别 | `app/agents/authz/jwt_toolkit.py` | 解析 header/claims，离线小字典碰撞 HMAC | alg=none、弱密钥、kid 注入字符、jku/x5u、无 exp/超长 exp、权限声明 | 完成（纯静态） |
| JWT 伪造验证 | `jwt_toolkit.forge_*` + `judges.judge_jwt` | alg=none / 弱密钥重签 / 声明提权 三类 token 实打请求 | 200 且无认证失败特征 → success；401/403/跳登录 → fail；400 → uncertain | 逻辑完成，真实服务待验证 |
| OAuth redirect_uri | `app/agents/authz/oauth.py` | 篡改 redirect_uri 到外部域，`followRedirects=false` 看 Location | 302 到攻击者域且带 code/token → success；400/error → fail | 逻辑完成，真实 IdP 待验证 |
| OAuth state / 隐式流 / PKCE | 同上 | 删 state、response_type=token、去 code_challenge 各一条 | 302 带凭据 → success；校验错误 → fail | 逻辑完成 |
| GraphQL 内省 | `app/agents/authz/graphql.py` | 最小内省查询（只取类型名） | 返回 `__schema` → success；明确禁用/errors → fail | 逻辑完成 |
| GraphQL 别名批量 | 同上 | 20 个别名 `__typename` | data 中别名数 ≥ 阈值 → success(0.7)；errors → fail | 逻辑完成 |
| GraphQL 深度 | 同上 | 8 层嵌套 `__typename` | 返回 data → success(0.65，DoS 面)；深度/复杂度限制 → fail | 逻辑完成 |
| ReflectionAgent | `app/agents/reflection.py` | 确定性规则 + 可选 LLM 严格 JSON | 401/403→换身份；404→枚举对象；缺 expect→补 expect；超时→重试 | 完成，默认确定性，LLM 可选 |
| CP-9 DAG 视图 | `app/agents/dag_view.py` + `BranchDag.vue` | attack_state 节点 → 图（nodes/edges/深度/分支树） | 纯函数，环安全 | 完成 |
| 浏览器 e2e | `scripts/e2e_frontend.py` | Playwright 真实登录（验证码取 Redis 真值）→ 三栏 → 分支图 → 规划预览 | 退出码 + 截图 | 完成（15/15） |

## 2. 接入点

```
planner_agent / Recon 信号
        │
        ▼
VerificationOrchestrator.plan_branches
  ├─ authz_planner.family_for(signal) 命中 idor/jwt/oauth/graphql
  │     → 确定性分支（带 payload + judge 规格），不调用 LLM
  └─ 未命中 → 原 LLM 反向假设 → fallback_branches
        │
        ▼
run_branch：branch.steps 多请求顺序执行 → judge_steps 机械判定
        │
        ▼
BranchIntegrator（fail-closed：success 无 evidence → needs_human）
        │
        ├─ confirmed → Finding（带 attack_chain / evidence_ids）
        └─ 非 confirmed → ReflectionAgent 复盘 → verificationPlan.reflection + 经验库回写
```

## 3. 新增接口（ai-platform，经 backend `/api/ai/orchestrator/*` 代理）

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/v1/agent/users/{uid}/pentest/plan` | 信号 → 分支规划预览（纯本地，无 LLM/无网络） |
| POST | `/api/v1/agent/users/{uid}/pentest/jwt/analyze` | JWT 静态分析（弱点 + 弱密钥碰撞 + 伪造样本） |
| POST | `/api/v1/agent/users/{uid}/pentest/reflection` | 确定性复盘（下一步建议） |
| GET | `/api/v1/agent/users/{uid}/pentest/{task_id}/dag` | 任务 DAG（节点/边/分支树/统计） |

后端代理：`PentestAgentController` + `AgentProxyService`（`/orchestrator/plan`、`/jwt/analyze`、
`/reflection`、`/{taskId}/dag`）。前端 API：`src/api/orchestrator.js`。

## 4. 验证证据（本窗口实测）

| 项 | 结果 |
|---|---|
| ai-platform 全量 | **718 passed**（CP-4 补强后） |
| CP-4 单测子集 | **95 passed**（jwt / jwt-advanced / idor / idor-sessions / oauth / oauth-flow / graphql / graphql-enum / planner-reflection / verification / api / env-key） |
| `scripts/cp4_smoke.py`（容器内离线） | **15/15 PASS**，含一次完整 IDOR 双会话闭环（confirmed 0.8563） |
| 前端 vitest | **15 passed**（含 BranchDag 6 例） |
| 前端 build | `vite build` 成功 |
| 浏览器 e2e | **15/15 步骤 OK**（真实登录 + 三栏 + 分支图 + 规划预览，无控制台异常） |
| 后端/前端镜像 | `docker compose build backend frontend` 后重建 |

复跑：

```powershell
powershell -File D:\projects\sentinel\scripts\cp4_verify.ps1
# 含浏览器 e2e（密码不落库，走环境变量；E2E_REGISTER=1 自动注册临时账号）：
$env:E2E_PASSWORD='<admin 密码>'; powershell -File D:\projects\sentinel\scripts\cp4_verify.ps1 -WithBrowserE2E
```

e2e 细节：
- 后端 CORS 白名单只放行 `https://localhost`，容器内脚本用 `--host-resolver-rules=MAP localhost <frontend-ip>`
  让浏览器以真实 Origin 访问；
- 验证码从 Redis **db0** 的 `captcha:<id>` 读取真实值（AI 中台业务缓存是 db1），不绕过校验；
- 临时账号可用以下 SQL 清理：

```sql
-- mysql -uroot -p sentinel_x
DELETE FROM user_role WHERE user_id IN (SELECT id FROM user_account WHERE username='e2e_cp9');
DELETE FROM user_account WHERE username='e2e_cp9';
```

## 5. 待验证（需要真实目标，按用户口径不计入失败）

| 项 | 已就绪 | 待验证 |
|---|---|---|
| IDOR 真实越权 | **双账号会话自动创建**（intent.accounts）+ 归属标记判定 | 双账号真实业务对象 |
| JWT 真实服务端接受度 | alg=none / 弱密钥（100+ 字典）/ **RS→HS 混淆** / **kid 注入** / **jku 注入** | 真实登录接口、真实公钥与 JWKS |
| OAuth 真实 IdP | 四分支 + **登录/同意前置步骤** + Location 判定 | 真实 client / 回调白名单 / 登录表单 |
| GraphQL 真实端点 | 内省 + **schema 驱动的无参字段枚举** + 别名/深度 | 真实 Schema 与限流策略 |
| 资产授权 | 规划/执行/证据链齐备 | CP-10 授权资产 |

## 6. 边界与安全约束

- **不自动兑换授权码**：OAuth 只验证是否回跳/下发，不拿 code 换 token，避免真实账号接管。
- **不爆破**：JWT 只碰撞内置弱密钥字典（100+ 条，仍属离线小字典）；不做在线字典攻击。
- **不做破坏性利用**：GraphQL 只查 Query 上**无参数**字段；.NET/YAML 不投 gadget。
- **fail-closed**：无 `evidence_ref` 的 success 一律降级 `needs_human`；400 类歧义响应记 uncertain。
- **env key fail-closed**：`DEEPSEEK_API_KEY` 非 `sk-` 前缀时按未配置处理。

## 7. CP-4 补强（2026-10-30）

| 缺口 | 处理 |
|---|---|
| IDOR 双会话需手工传 sessions | `VerificationOrchestrator._ensure_sessions`：按 `intent.accounts` 自动创建会话（session_create），并把 `victimMarker` 带入判定 |
| JWT 弱密钥字典只有 38 条 | 扩到 **100+**（框架/产品/环境/年份/拼接） |
| RS256→HS256 未覆盖 | `forge_rs_hs`：用公钥内容做 HMAC 重签；需 intent `publicKey` |
| kid/jku 只静态标记 | `forge_kid` / `forge_jku` **主动构造请求**；kid 支持路径穿越/空 kid，jku 需提供 `jkuUrl` |
| OAuth 无登录/同意流程 | `oauthLogin` / `oauthConsent` 前置步骤（form POST，同 session），判定看最后一步响应 |
| GraphQL 无 schema 枚举 | `graphql_enum.py`：内省 → 解析 Query 无参字段 → 别名批量真实查询 → 判定 |
| Reflection 默认开、耗 LLM | 默认关闭；`reflection: true` 或 `REFLECTION_ENABLED=1` 显式开启 |
