# ADR-002 · 事实用类型化谓词（v1：20 个）

- 状态：**已接受**（2026-10-30）
- 约束阶段：P1（存储）、P3（搜索）、P5（每域扩谓词）
- 相关：ADR-001、ADR-003

## 背景

`attack_state.fact_type` 现在只有三个值：`observation` / `confirmed_vuln` / `negative`（`migration/V8__attack_engine.sql:43`）。
这是**给人看的叙事词**：它能说"我观察到一条路径穿越"，但回答不了规划器真正要问的问题：

> "我要执行 `cmd.exec`，它的前置条件满足了吗？"

不换成"带参数、可匹配"的谓词，P3 的搜索就只能在字符串上模糊匹配，必然失败。

## 决策

**事实 = 谓词（predicate）+ 类型化参数 + 置信度 + 证据引用。**

### 2.1 事实记录（落在 `attack_state`，`node_type='fact'`）

```jsonc
{
  "node_type": "fact",
  "node_id": "fact-7a1c",
  "predicate": "can_read_file",
  "args": {"path": "/var/www/.env"},
  "negated": false,                 // 显式否定，而不是用字符串描述
  "confidence": 0.92,               // 0..1；确定性 grounding 可给 1.0
  "source": "deterministic",        // deterministic | llm | user
  "evidence_ids": [8811],
  "derived_from": ["prim-3f2a"],    // 支撑这条事实的原语/事实
  "content": "GET /download?f=../../.env → 200, 431B，含 DB_PASSWORD"
}
```

**写入规则**：

1. **单调**：事实只增不删不改；推翻用新的 `negated=true` 事实；
2. **可追溯**：`source=llm` 且 `evidence_ids=[]` 的事实，`confidence` 上限 0.5；
3. **`source=user`** 表示客户/用户口述（如"这个账号是只读的"），置信度 0.8，可被证据覆盖；
4. 参数**规范化**后再写入（路径 `normpath`、host 小写去尾点、端口补默认），否则同一事实会写两遍。

### 2.2 v1 二十个谓词

> 参数类型：`path` 绝对路径；`where` 入口标识（url+method+param）；`principal` 用户名/角色；`host` 域名或 IP。

| # | 谓词 | 参数 | 含义 | 主要 grounding 信号（确定性优先） |
|---|---|---|---|---|
| 1 | `can_control_input` | `where, kind` | 攻击者能控制某个入口的值 | 参数回显、长度/状态差、diff 对照 |
| 2 | `can_read_file` | `path` | 能读到指定路径内容 | 响应含该文件特征串 / 长度与基线差 / 报错含路径 |
| 3 | `can_write_file` | `path` | 能写入指定路径 | 写入后回读一致（哈希相等） |
| 4 | `can_exec_cmd` | `user` | 能以某身份执行系统命令 | 命令输出回显 / OOB 回调 / 时间差 |
| 5 | `can_eval_template` | `engine` | 模板表达式可求值 | `{{7*7}}` → 49 类算术回显 |
| 6 | `can_deserialize` | `ecosystem` | 存在可用的反序列化入口 | 已知 gadget 的回调/回显 |
| 7 | `can_ssrf` | `host_port` | 服务端可被诱导访问目标 | 内网 banner / 元数据响应 / OOB |
| 8 | `can_redirect` | `url` | 存在开放重定向 | `Location` 头等于受控域 |
| 9 | `can_upload` | `dir` | 可上传可控文件到目录 | 上传后能取回且字节一致 |
| 10 | `has_credential` | `principal, kind` | 持有可用凭据 | 登录成功（会话建立） |
| 11 | `has_session` | `role` | 持有有效会话 | 受保护端点返回 200 且内容属该角色 |
| 12 | `can_forge_token` | `scheme` | 可伪造令牌 | 伪造令牌被接受（admin 资源 200） |
| 13 | `has_secret` | `kind` | 泄露了密钥/口令 | 配置内容匹配密钥模式 + 去重 |
| 14 | `is_privileged` | `principal, level` | 该主体具备某权限级别 | 管理端点可达 + 返回管理数据 |
| 15 | `has_data` | `class` | 可读取某类数据 | 抽样命中该类字段（PII/支付/源码） |
| 16 | `can_reach` | `host, port` | 网络可达 | 连接成功/banner/HTTP 200 |
| 17 | `has_pivot` | `network` | 具备内网通道 | 从目标侧发起可达（非本地代理） |
| 18 | `can_cloud_metadata` | `provider` | 可达云元数据 | `169.254.169.254` 返回凭据结构 |
| 19 | `has_vuln` | `component, range` | 已知漏洞适用 | 指纹版本落在 advisory 区间 + 引用 |
| 20 | `has_oob_channel` | `channel` | 具备带外通道（dns/http） | 收到回调记录 |

**注意**：目标（Goal）**不引入新词汇**，直接用谓词表达：

- 拿 flag → `can_read_file("/flag")`
- 拿 shell → `can_exec_cmd("www-data")`
- 进后台 → `has_session("admin")`
- 拿数据 → `has_data("payment")`

这是本 ADR 最省事的一处：**搜索引擎不需要区分"事实"和"目标"**，A* 的启发函数就是"还差几个参数匹配"。

### 2.3 谓词目录（`predicate_registry`，随 P1 迁移落库）

```jsonc
{
  "id": "can_read_file",
  "args_schema": {"path": {"type": "path"}},
  "domain": "any",
  "grounding": "deterministic_first",
  "evidence_schema": {"kind": "file_read", "fields": ["path", "sha256", "snippet"]},
  "produced_by": ["http.read_file", "deser.java", "cmd.exec"],
  "consumed_by": ["credential.use", "has_secret", "ssti.eval"],
  "version": 1
}
```

目录是**代码生成 + 落库**的（不放手工 SQL），避免"文档有、代码没有"。

## 2.4 增强（比规格书更强的两处）

规格书 §7.1 的原语只有 `preconditions/effects` 两个字符串数组。本 ADR 额外要求：

1. **`produced_by` 双向可查**：给定事实，能反查"哪些原语能产出它"——这是**反向规划**（从目标倒推）的前提，
   比正向穷举快一个数量级。规格书没有要求反向规划，但它是"从入口找到目标的最短链"的关键。
2. **参数级匹配**：`can_read_file(path="/etc/passwd")` 能**部分满足** `can_read_file(path="/etc/shadow")`
   （同机制、不同路径可重试）。搜索时需要"同谓词不同参数"的软匹配，否则每条路径都要重新证明。

## 后果

**好处**：可搜索、可解释、可复现；目标与事实同构；反向规划可行。

**代价**：

- grounding 成为瓶颈（见 ADR-001 的风险段）；
- 20 个谓词必须在 P1 就落库，否则 P3 要返工；
- 参数规范化不做，会写出大量重复事实。

## 推翻条件

1. 三条预定义链跑完，发现 >30% 的步骤无法用这 20 个谓词表达 → 扩谓词（不是废 ADR）；
2. 参数级软匹配导致误报（把"能读 /a"当成"能读 /b"）→ 收紧为"必须重试验证"。

## 与规格书对照

规格书 §7.1 列了 8 个示例原语，本 ADR 覆盖并扩展为 20 个谓词；
规格书要求"前置/效果/成本/风险/置信度"，本 ADR 全部保留，另加 `produced_by` 反查与参数软匹配。
**没有删减任何规格书内容。**
