# Sentinel 4.0 代码审计报告（code-audit-report）

- 审计时间：2026-09-09
- 范围：sentinel-x-engine（Python）/ sentinel-x（Java/Spring）/ ai-platform（Python/FastAPI）/ sentinel-x-frontend（Vue3）
- 方式：静态走查（并发/资源/异常/SQL 注入面）+ 编译/语法验证 + Mimosa L3 封印扫描

## 1. 扫描引擎（sentinel-x-engine）

| 项 | 结论 |
| --- | --- |
| 异步/并发 | 引擎 worker 为 asyncio 单循环 + 插件子进程沙箱；`asyncio.to_thread` 用于同步 IO，无阻塞事件循环问题；`passive_collector` 本轮已移除 `to_thread` 包装改为原生 aiohttp（消除线程池开销） |
| 资源泄漏 | aiohttp ClientSession 均按请求 `async with` 创建/释放（OSINT 请求频度低，可接受；后续高频场景建议复用 session） |
| 异常处理 | 出站请求异常统一捕获降级（fail-open），不阻断扫描主流程 |
| SSL/SSRF | 本轮修复（统一 ssl_policy + url_guard 出站校验，见 security-fix-report.md） |
| 随机数 | 8 处低危（UA/payload/DNS 事务 ID）非密码学场景，评估接受 |

## 2. 后端（sentinel-x / Spring Boot）

| 项 | 结论 |
| --- | --- |
| SQL | 全部经 MyBatis-Plus 条件构造器/@Update 参数绑定，**无字符串拼接 SQL**；新增商业化代码同口径 |
| 事务 | 钱包扣减/流水写入 `@Transactional` 同事务；余额变更走条件原子 UPDATE（`balance >= cost`），防并发超扣 |
| 事务边界 | `PaymentServiceImpl.markPaidAndCredit` 幂等（条件更新 created→paid），重复回调零副作用；已修复一个 MySQL SET 多赋值求值顺序隐患（total_consumed 先于 balance 更新） |
| Redis | 既有 RedisConfig/Lettuce 连接池配置合理；AI 限流 fail-open 设计明确 |
| 连接池 | HikariCP maximum-pool-size=20，与 MAX_WORKERS=5 的引擎规模匹配 |
| 新增风险点 | `AiServiceClient` 计费集成：计费异常不阻断 AI 结果返回（内部兜底记录告警，可能漏扣，已在对账表 token_usage 可查）——接受并记录 |

## 3. AI 中台（ai-platform / FastAPI）

| 项 | 结论 |
| --- | --- |
| async | 全链路 async；LLM/外部调用经 httpx AsyncClient（每次请求独立 client，频度低可接受） |
| 并发控制 | 信号量限流（analyze/chat/batch/fusion 独立），LLM 上游过载保护到位 |
| 降级链 | Qdrant→内存索引 / Redis→进程内缓存 / LLM→规则引擎，三级 fail-open 完整 |
| usage 计量 | 本轮在 llm.py 两条请求路径补齐真实 usage 捕获（此前响应丢弃 usage，计费只能估算）——修复 |
| Provider 层 | 新增多模型中心：统一 chat/embedding/analyze，凭据仅环境变量；registry 进程内单例 |

## 4. 前端（sentinel-x-frontend / Vue3）

| 项 | 结论 |
| --- | --- |
| API 层 | axios 实例统一封装（token 刷新/错误提示）；新增 `api/aiSaas.js` 复用同实例 |
| 状态管理 | 商业化状态（模型/余额）为页面局部状态 + store(user) 既有全局态，未引入跨页竞态 |
| 错误处理 | 钱包/模型目录拉取失败均静默降级（不阻塞主功能）；计费失败有对话内友好反馈 |
| 性能 | 模型目录/余额均为轻量接口且仅挂载时拉取；流水表 max-height 虚拟滚动由 el-table 自带分页上限保护 |

## 5. 编译/测试验证

| 目标 | 方式 | 结果 |
| --- | --- | --- |
| 引擎 + AI 中台 Python | AST 解析 + py_compile（全部新增/修改文件） | PASS |
| 后端 Java | Maven compile（全模块） | 见最终验证输出 |
| 前端 | 构建/单测 | 由 CI（.github/workflows/ci.yml）承载；本机未装 node_modules |
