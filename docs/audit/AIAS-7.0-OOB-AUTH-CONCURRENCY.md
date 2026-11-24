# AIAS 7.0 能力短板审计：OOB、登录态与并发隔离

> 版本：7.0  
> 审计日期：2026-11-17  
> 范围：`D:\projects\AIAS` 当前代码，不含仅存在于旧文档/计划中的能力  
> 结论口径：**代码里能跑通的才算“已有”；设计稿、playbook 文案、环境变量占位不算实现**

---

## 一、先说结论

你提出的三点，不能简单回答“是”或“不是”，要分开看：

| 议题 | 结论 | 准确表述 |
|---|---|---|
| 缺失 OOB 通道 | **部分成立，且是 AI 层的关键缺口** | 传统扫描引擎有 DNS OOB；AI-Core 没有统一 OOB 服务/工具，盲打能力没有进入 Agent 主链路 |
| 无登录态维持/复杂验证码 | **基本成立** | 有 Cookie/CSRF/自动登录，但没有 OAuth2/OIDC、Refresh Token 轮换、短信/2FA、验证码自动识别 |
| 并发资源死锁/状态污染 | **部分成立** | 默认 `sandbox-runner` 已有任务级 bwrap 隔离、Redis 工具锁和超时；但没有目标级 QPS、通用工具并发隔离和完整背压 |
| 文档说集成了 sqlmap/nmap/nuclei 但没提 OOB | **文档确实不完整** | 代码里 OOB 只覆盖 engine 的 SSRF/命令执行/SQL 盲注，AI 工具层没有 |

所以不能说“整个平台完全没有 OOB”，但可以说：

> **AIAS 7.0 目前的 OOB 是“引擎局部能力”，不是“Agent 可编排的带外验证基础设施”；登录态和并发隔离也只完成了一半。**

---

## 二、OOB 现状

### 2.1 已有的部分

传统扫描引擎中确实有 DNS 外带逻辑：

```text
engine/core/vuln_engine/ssrf_engine.py     DNS 回弹检测
engine/core/vuln_engine/command_engine.py 命令执行 DNS 外带
engine/core/vuln_engine/sql_injection_engine.py  SQL 盲注 DNS 外带
engine/config.py                          SSRF_DNSLOG_* / CMD_DNSLOG_*
engine/plugins/ssrf_plugin.py             把配置传给插件
engine/plugins/command_execution_plugin.py
```

它们通过：

```text
SSRF_DNSLOG_DOMAIN
SSRF_DNSLOG_API_KEY
SSRF_DNSLOG_API_URL
CMD_DNSLOG_DOMAIN
CMD_DNSLOG_API_KEY
CMD_DNSLOG_API_URL
```

向 DNSLog 平台查询回连记录，命中后才报告，未配置时跳过。

这部分说明：**盲 SSRF、盲命令执行、部分 SQL 盲注在传统引擎里不是完全没有验证手段。**

### 2.2 真正缺的部分

#### 缺口 1：AI-Core 没有 OOB 工具

`ai-platform/app/agent/tools.py` 中没有：

```text
oob_create
oob_poll
oob_verify
dns_callback
http_callback
interactsh
```

`app/intent/ctf.py` 的 playbook 里写了 `interactsh`，但这只是策略文案，不是可调用工具；`app/catalog/predicates.py` 里有 `has_oob_channel` 谓词，但没有对应的 realizer/tool。

结果：

- LLM 可以发一个盲 SSRF payload；
- 但 LLM 无法通过统一工具注册 token、轮询 DNS/HTTP 回调、把回调写成 evidence；
- 引擎的 OOB 命中不会自动成为 Agent 可读取的 Observation；
- 盲打仍然依赖确定性引擎，不是 LLM 主导。

#### 缺口 2：没有统一的 DNS + HTTP + LDAP 回调服务

目前只有 DNSLog 查询，没有：

```text
HTTP callback sink
LDAP callback sink
自定义 DNS zone
每任务唯一 token
回调事件持久化
回调去重/过期清理
```

Log4j2（JNDI/LDAP）、盲 XXE、盲 SSRF、blind RCE 需要不同协议；只有 DNS 不够。

#### 缺口 3：默认 OOB 平台是 `dnslog.cn`

`engine/config.py` 默认：

```text
http://dnslog.cn/api/getrecords
```

这有两个问题：

1. 依赖公网第三方服务，不稳定、可能被墙、可能限流；
2. 与项目“国内社区、无外网依赖”的定位冲突；
3. 任务隔离和证据归属不清晰，无法保证回调属于当前任务。

#### 缺口 4：没有 OOB 与 Finding 的证据链

当前引擎命中后返回 `dnslog_domain`、`callbacks`，但没有：

```text
oob_token
task_id
target
channel
received_at
raw_callback
```

这些字段进入 Finding 证据链的路径不完整。结果是报告能写“疑似盲打”，但无法形成可复现的带外证据。

### 2.3 OOB 风险评级

| 风险 | 等级 | 影响 |
|---|---|---|
| 盲 SSRF/盲 RCE 无 Agent 级验证 | 高 | 高价值漏洞漏报，或被误报为“无回显” |
| Log4j2/XXE 无 LDAP/DNS 回调 | 高 | 真实内网高频漏洞无法确认 |
| 依赖 dnslog.cn | 中高 | 外部依赖、合规风险、不可控 |
| 回调未绑定任务 | 高 | 多任务串证据，报告不可信 |

---

## 三、登录态与验证码现状

### 3.1 已实现的部分

`app/collector/session.py` 已经支持：

- 命名 Session；
- 用户名/密码自动登录；
- `Set-Cookie` 提取与回填；
- CSRF token 自动提取（form / meta / JS）；
- 多身份切换；
- 登录响应无 Cookie/无 WWW-Authenticate 时提示认证流程缺失；
- 凭证通过 `credential_use` 解析，明文不回传给模型。

`session_create` / `session_switch` / `credential_use` 是实际存在的工具。

验证码方面：

- 有 `captcha_submit`；
- 但它是**人工暂停 → 用户输入 → 恢复**，不是自动识别/绕过。

### 3.2 缺口

| 能力 | 状态 | 说明 |
|---|---|---|
| Cookie 注入/维持 | 有 | 基础可用 |
| 表单登录 | 有 | 自动登录 |
| CSRF 提取 | 有 | form/meta/JS |
| JWT Bearer | 部分 | 可注入 Authorization，但没有自动刷新 |
| OAuth2/OIDC | 无 | 没有 Authorization Code + PKCE、state、redirect_uri 回调处理 |
| Refresh Token | 无 | Token 过期后不会自动刷新，任务中途掉登录 |
| 短信验证码 | 无 | 只能人工暂停/输入 |
| 2FA/TOTP | 无 | 没有 TOTP 生成/提交 |
| 验证码自动识别 | 无 | 仅人工 |
| 会话健康检查 | 部分 | 没有登录后定期探测，失效后不会自动重登 |
| 多标签/多租户隔离 | 部分 | SessionStore 按 user_id 分区，但任务级隔离仍靠调用方传参 |

### 3.3 影响

现实中后台资产占大多数。没有 OAuth/Refresh/SMS/2FA，平台只能：

- 做匿名面；
- 做简单表单登录；
- 遇到 OAuth 跳转、短信、2FA 就停下等人工；
- Token 过期后任务继续用失效会话，产生大量 401/302 误判。

这不是“完全没有登录能力”，但离“真实后台资产全链路测试”还有明显距离。

---

## 四、并发与资源隔离现状

### 4.1 已经做得比较扎实的部分

#### 4.1.1 默认任务级沙箱

`AIAS-docker/docker-compose.yml`：

```text
SANDBOX_BACKEND=runner
SANDBOX_RUNNER_URL=http://sandbox-runner:8101
SANDBOX_MAX_TASKS=8
```

`ai-platform/app/sandbox/manager.py`：

- `TaskSandboxManager` 按任务创建 bwrap 命名空间；
- 每个任务独立 workspace；
- `asyncio.Semaphore(max_tasks)` 限制并发沙箱；
- 每个 workspace 有独立 `asyncio.Lock`；
- 有执行超时、kill、overlay、快照、egress 代理。

`ai-platform/app/sandbox/client.py` 明确：

```text
runner 不可达时不降级到 process（避免静默削弱隔离）
```

所以“共享一个 Python 沙箱”这个判断，在默认 `runner` 模式下**不成立**。

#### 4.1.2 外部工具 Redis 租约锁

`app/agents/tool_lock.py`：

- Redis + Lua CAS；
- `SET NX PX` 获取；
- 仅 owner 可续期/释放；
- 续期失败 → 任务 cancel；
- Redis 不可用 → pause，不降级本地锁；
- TTL 900s，适配 nuclei 600s。

`app/agent/executor.py` 对：

```text
nuclei
sqlmap
nikto
```

使用 `_acquire_tool_lock_ctx`。

#### 4.1.3 浏览器串行

`app/collector/browser_engine.py`：

```text
BROWSER_MAX_INSTANCES=1
asyncio.Semaphore
```

避免多个 Chromium 同时跑导致 OOM。

#### 4.1.4 超时/取消

- 工具调用有 timeout；
- 沙箱有 max timeout；
- 引擎调用有 httpx timeout；
- 任务有 stop event；
- 工具锁有 lease 丢失 cancel。

### 4.2 真实缺口

#### 缺口 1：没有目标级 QPS / 全局限流

`http_request` 可以按任意节奏打目标；目前没有看到：

```text
per-target token bucket
per-host concurrency limit
global request budget per minute
```

`app/agents/rate_limiter.py` 的 TokenBucket 只用于 **LLM**，不是目标 HTTP。

结果是：LLM 如果连续发请求，可能对目标造成压力，也存在“用户说别 DDOS 但执行层没有硬限制”的风险。

#### 缺口 2：工具锁覆盖不全

只有 nuclei/sqlmap/nikto 有 Redis 锁；以下工具没有统一锁：

```text
http_request
execute_code
browser_capture（有 semaphore，但不是 Redis 租约）
nmap 等 engine 工具（取决于 engine 调用路径）
```

多任务同时打同一目标时，可能出现：

- 同一目标被多个任务并发扫；
- 大模型给出错误参数导致 nmap/sqlmap 长时间占用；
- 工具锁等待 900s，任务卡住但没有明确“排队/退避”状态。

#### 缺口 3：锁粒度过粗

nuclei/sqlmap/nikto 是**全局资源锁**，不是 per-target 锁。  
好处是防 OOM，坏处是：

- A 任务跑 nuclei 时，B 任务即使打另一个目标也要排队；
- 并发吞吐被压到很低；
- 大量任务等待时没有公平队列/优先级。

#### 缺口 4：缺少任务级资源配额

目前有：

```text
sandbox max_tasks=8
browser max_instances=1
tool lock TTL
```

但没有完整的：

```text
每任务 CPU/内存配额
每任务最大并发工具数
每目标任务队列
超时后的强制回收
```

#### 缺口 5：死锁/状态污染仍可能出现在参数层

沙箱进程隔离解决了“共享 Python 解释器”的问题，但不能解决：

- 同一 Session 被两个任务同时切换；
- 同一目标被两个任务同时改状态；
- 工具参数错误导致外部进程僵死；
- 锁等待期间任务状态仍是 running，前端看不到“排队中”。

### 4.3 并发风险评级

| 风险 | 等级 | 影响 |
|---|---|---|
| 目标级 QPS 缺失 | 高 | 可能压垮目标，违反“别 DDOS”约束 |
| 工具锁覆盖不全 | 中高 | 资源争用、任务互相拖慢 |
| 全局锁粒度过粗 | 中 | 吞吐低，任务排队不透明 |
| 无任务级配额 | 中 | 单任务可能占满沙箱/浏览器 |
| Session 状态污染 | 高 | 多任务并发时可能串会话 |

---

## 五、与旧总结的偏差

之前的《AIAS 7.0 项目开发总结》写得偏宏观，容易让人误以为：

```text
OOB 已完整
登录态已完整
并发已完整
```

准确说法应是：

```text
OOB：engine 局部有，AI 主链路没有
登录态：基础 Cookie/表单/CSRF 有，OAuth/SMS/2FA/刷新没有
并发：沙箱隔离和部分工具锁有，目标级限流/通用工具隔离/配额没有
```

这份文档以代码为准，修正上述表述。

---

## 六、修复方案

### P0-1：自托管 OOB 服务

目标：不依赖 dnslog.cn，AI 可直接使用。

组成：

```text
oob-dns      权威 DNS，按任务生成 <token>.oob.aias.local
oob-http     HTTP callback sink，记录 method/path/headers/body/ip/time
oob-ldap     可选，Log4j2/JNDI 验证
oob-store    Redis/MySQL：token -> task_id/target/channel/expire
oob-api      /api/v1/oob/register /poll /verify
```

工具：

```text
oob_register(channel, ttl) -> token, host
oob_poll(token, timeout) -> callbacks[]
oob_verify(token, expect) -> evidence
```

接入点：

- SSRF：`http://<token>.oob/…`
- 盲命令：`nslookup <token>.oob`
- Log4j2：`jndi:ldap://<token>.oob/a`
- 盲 XXE：外部实体 URL
- SQL 盲注：DNS/HTTP 外带

验收：

```text
本地 DNS/HTTP sink 收到回调
回调必须绑定 task_id
未收到回调不得报“已确认”
OOB 事件进入 evidence/finding
不访问公网 dnslog.cn
```

### P0-2：真实登录态

新增：

```text
oauth2_pkce_login
refresh_token
totp_submit
sms_wait / sms_submit
session_health_check
cookie_import
```

要求：

- OAuth2 Authorization Code + PKCE；
- refresh token 自动轮换；
- 登录后定期探测，401/302 自动重登；
- 短信/2FA/验证码仍可人工暂停，但要有结构化回调；
- 所有 token 加密存储，不返回给 LLM。

### P0-3：目标级并发与限流

新增：

```text
per-target token bucket
per-host semaphore
global request budget
task queue + backpressure
tool call deadline/cancel
```

建议默认：

```text
每目标 2~5 QPS（可配置）
每任务最大并发工具 2
nuclei/sqlmap 等重工具 per-target 锁，而不是全局锁
等待超过 N 秒 → 任务 paused/queued，前端可见
```

### P1：测试与观测

- 本地 OOB DNS/HTTP 集成测试；
- OAuth mock server（PKCE/refresh/过期）；
- 并发压测：两个任务同目标、同 Session、同工具；
- 断言：无串会话、无重复锁释放、无僵尸进程；
- 指标：队列等待、工具占用、回调延迟、401 重登次数。

---

## 七、最终判断

你的批评方向是对的，但需要精确化：

1. **OOB 不是完全没有，而是“engine 有、AI 没有、且依赖外部 dnslog.cn”**。这是高优先级缺口。
2. **登录态不是完全没有，而是“基础 Cookie/CSRF 有，OAuth/Refresh/SMS/2FA 没有”**。后台资产测试会被卡住。
3. **并发不是“共享 Python 沙箱”**，默认 runner 已经是任务级 bwrap 隔离；真正缺的是目标级限流、通用工具锁、任务配额和可见的排队状态。

AIAS 7.0 已经具备“能跑”的骨架，但距离“盲打可验证、后台可登录、并发可控”还有明确的工程缺口。下一步应优先补 OOB 和认证，再做目标级限流；否则平台在真实内网场景里仍然只能覆盖有回显、无登录、低并发的部分。
