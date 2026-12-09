# 夜间成果复核（2026-12-09 13:30–14:00）

- 目的：判断 2026-12-09 夜跑交付是「核心完成」还是「按标准真正完成」
- 方法：**不只复跑门禁**，另加四类独立复核
  1. 门禁复跑（P4.5 / P5 / P6 / P12A / GLOBAL，全部重跑，不看昨晚结论）
  2. 负向对照（防"背答案"：健康目标必须判 refuted / strict / 401）
  3. 证据等级审计（声明 L3/L4 的条目，其命令是否真的打到真栈）
  4. 数据面复核（报告是否真按数据生成、replay 是否真发请求、事件是否真落库）
- 结论口径：**只有本次复核证据算数**；昨晚的绿灯只作为对照

---

## 0. 一句话结论

**P6、P12-A 是「按标准真正完成」；P5 除 P5-11（人眼）外也是真正完成；
P4.5 昨晚是「核心完成、但有一条能力没接到产品路径、两条证据等级偏高」，本次已补齐并修掉 3 个真实缺陷。**

修完后的门禁：P4.5 **9/9**、P5 **10/10 + 1 PENDING-HUMAN**、P6 **4/4**、P12A **5/5**、GLOBAL **6/6**。

---

## 1. 复核发现（按严重度）

### 缺陷 1：沙箱多语言「装了但用不上」（P4.5，最严重）

- 现象：`execute_code` 的 `language` 白名单只有 `python/bash`；`manager.ALLOWED_LANGUAGES` 同样。
  镜像里装了 Temurin JDK17 / PHP 8.4 / Node 20，但**模型根本选不到这些语言**。
- 为什么昨晚会绿：P45-05 当初只做 `docker exec aias-sandbox java -version`（看二进制）+ `/v1/capabilities`，
  验的是"镜像内容"，不是"能力可用"。典型的高等级证据、低等级对象。
- 复核证据：`{"error":"unsupported language: java","allowed":["bash","python"]}`（本次实测）
- 修复：
  - `ALLOWED_LANGUAGES` 扩到 python/bash/java/php/node，新增 `language_plan()` 统一"语言→文件名+argv"；
  - `execute_code` schema 的 enum 同步（否则模型仍看不见）；
  - Java 需要 `javac` + 类名对文件名：从代码里取 `public class X`，无 public 则取任一 class，都没有退 `Main`。
- 新验收：`scripts/e2e/check_sandbox_langs.py` 走**产品路径**（`app.sandbox.client.execute_code`），
  五语言真实执行并断言版本输出（`php-8.4` / `node-20.19.2` / `java-17`）。matrix P45-05 已改成这条。

### 缺陷 2：JVM 在 1GB 地址空间起不来（P4.5 修复过程中暴露）

- 现象：`Failed to reserve memory for metaspace` / `Could not allocate compressed class space`。
- 根因：沙箱用 `RLIMIT_AS`（standard 档 1024MB）做内存硬限；JVM 的**虚拟**保留（Metaspace/CodeCache/线程栈）
  远超 RSS，1GB AS 下连启动都不行。
- 修复：java 单独把 AS 抬到 3GB（`JAVA_MIN_ADDRESS_SPACE_MB`），同时用
  `-XX:-UseCompressedClassPointers -Xmx256m -Xss512k -XX:MaxMetaspaceSize=192m -XX:ReservedCodeCacheSize=64m`
  把小堆钉死，RSS 仍 ~200MB（物理内存由容器 cgroup 兜底）。
- 证据：修复后 `java-17` 正常输出；单测 `tests/test_sandbox_multilang.py` 钉住命令形态。

### 缺陷 3：成功的 core 工具被判成 `output_schema_invalid`（P3/P4，影响面最大）

- 现象：runtime 里**任何成功的 core 工具调用**都会得到 `ok=False, error="output_schema_invalid"`，
  模型以为工具失败，attempt 也被记成 failed。
- 根因：`normalize()` 成功时把 `error` 设成 `None`，而 core 工具的 `output_schema` 把 `error` 声明为
  `type: string` → 严格校验不通过（`$.error: expected string, got NoneType`）。
- 影响：模型对自己成功的动作反复重试/换路（重复动作率、失败计数、报告质量都被污染）。
  昨晚的 P5-10 里 `http_request` 出现 `output_schema_invalid` 就是这个，当时被当成"工具本身失败"放过了。
- 修复：`observation.normalize()` 里 `error` 统一为字符串（空串语义等价于"无错误"）；
  新增 `tests/test_runtime_output_schema_success.py`（5 个 core 工具成功样本 + 1 个失败样本）防回归。

### 问题 4：证据等级偏高（P4.5 的两条 + 一条负向）

| 条目 | 昨晚声明 | 实际证据 | 本次处置 |
|---|---|---|---|
| P45-04 | L4（负向） | 只有单测（`-k six_steps`） | 诚实降为 **L1** |
| P45-07 上下文投影 | L3 | 单测 + 容器里调一次函数 | 新增真栈事件级验收，**现在是真的 L3** |
| P45-08 停滞检测 | L3 | 同上 | 同上（并补 critic 拒绝的 DB 级断言） |
| P45-09 capabilities | L3 | 真端点（容器内） | 维持 L3，只是命令形态被判分器低估 |

新增 `scripts/e2e/verify_p45_events.py`：真实 RuntimeWorker/ReasoningRuntime/executor/backend 跑一遍，
断言 **task_event 里有 `stagnation`、任务没有被终止、`task_context.context.stagnation` 已落库、
critic 把无证据的 confirmed 降级且 `task_finding.status=candidate`、reasoner 收到的 projection ≤4000 字符且含 target/budget**。
（模型层仍是 deterministic reasoner —— 夜间无 LLM key，这一点在证据 JSON 的 `note` 里写明。）

---

## 2. 逐阶段判定（复核后）

| 阶段 | 昨晚声明 | 复核判定 | 依据 |
|---|---|---|---|
| P4.5 | 9/9，✅ | **核心完成 → 本次补齐后真正完成** | 多语言未接产品路径（已修）、投影/停滞证据偏弱（已补真栈事件级）、P45-04 定级偏高（已改 L1） |
| P5 | 10/10 + 人眼 | **真正完成（除 P5-11 人眼）** | 报告真按数据生成、replay 真发请求、幂等/负向/PDF 抽检均独立复现 |
| P6 | 4/4 | **真正完成** | DNS/HTTP 真回连、TTL 真过期、跨任务真 403、盲 SSRF 真证据 |
| P12-A | 5/5 | **真正完成（且本次加了负向对照）** | 4 类 flag 真命中 + 健康目标判 refuted/strict/401 |
| GLOBAL | 6/6 | **真正完成** | 全量测试 0 新增失败、空 volume 16/16、主库 task=0、前端 build |

### 本次新增的独立复核证据

```text
scripts/e2e/audit_p5_content.py      → 7/7 PASS
  · 报告包含真实 finding 标题 / PoC 名称与请求行 / evidence id；第五段不是整段 insufficient_data
  · replay 后 OOB 回连 +1（用 P6 做 oracle，证明"真发请求"而不是回放旧响应）

scripts/e2e/audit_negative_controls.py → 4/4 PASS
  · 非 GraphQL 端点 → introspection_enabled=False（不崩、不乱报）
  · 严格 redirect 校验 → verdict=strict
  · 合规 JWT → weak_hmac/alg_none=refuted，kid_traversal=unknown（"不适用"而非硬报已证伪）
  · 用错误密钥伪造 → 靶场 401（说明工具的 confirmed 不是无条件的）

scripts/e2e/audit_evidence_levels.py  → 声明 L3/L4 但证据只有 L1 的条目：4 条（其中 1 条已降级，3 条已补强）
```

---

## 3. 仍然偏弱 / 未解决（不装绿）

1. **P5-07 的 matrix 断言只到 `status=200 && matchedExpected`**：理论上"复制上次响应"也能过。
   本次用 OOB oracle 单独证明了真发请求（`audit-p5-content.json`），但**还没把 oracle 合并进 P5-07 脚本**——建议下次改进。
2. **P5-11 报告可读性**：仍然 PENDING-HUMAN（人眼看九段是否通顺、业务影响是否合理）。
3. **文档历史块不一致**：`00-CURRENT-STATE.md` 顶部"2026-12-09 更新"段仍写 `AI 1554 passed / 27 failed`，
   而质量基线表写 1672 —— 前者是 P1 收口时的历史陈述，读起来会以为自相矛盾，应在 P9/P10 文档清理时统一。
4. **G-02/G-05 的门禁等级口径**：后端全量测试是"独立测试库"，严格说是 L2 而非 L3；前端 `npm test` 是 L1。
   这是 GLOBAL 的既有定义，本次只记录、不改。
5. **P5-10 / P45-07 / P45-08 的模型层都是 fixture**（无 LLM key）。运行时/工具/持久化是真的，
   但"真模型能不能稳定走通"仍未验证 —— 需要一次带 key 的端到端。
6. **OOB DNS 只监听 5353**：真部署要 DNAT 53→5353，本机验收用 `dig -p 5353` / HTTP 回连覆盖。

---

## 4. 修复清单（本次改动）

```text
ai-platform/app/sandbox/manager.py        ALLOWED_LANGUAGES + language_plan()（java 类名解析、JVM flags）+ java AS 抬升
ai-platform/app/agent/tools.py            execute_code.language enum: python/bash → +php/node/java
ai-platform/app/agent/observation.py      normalize()：error 统一字符串（修 output_schema_invalid 误报）
ai-platform/tests/test_sandbox_multilang.py        新增（9 用例）
ai-platform/tests/test_runtime_output_schema_success.py  新增（6 用例）
scripts/e2e/check_sandbox_langs.py        新增：execute_code 产品路径五语言验收
scripts/e2e/verify_p45_events.py          新增：停滞 / critic / 投影的真栈事件级验收
scripts/e2e/_runtime_p45_events.py        新增：容器内 driver（deterministic reasoner）
scripts/e2e/audit_p5_content.py           新增：报告数据面 + replay oracle 复核
scripts/e2e/audit_negative_controls.py    新增：P12-A 负向对照
scripts/e2e/audit_evidence_levels.py      新增：证据等级审计
docs/acceptance/matrix.json               P45-04 → L1；P45-05 → 产品路径；P45-07/08 → 事件级真栈
```

---

## 5. 复核后的门禁（本次运行）

| 阶段 | 结果 | 证据 |
|---|---|---|
| P4.5 | 9/9 PASS | `P4.5-20261209_134435.json` |
| P5 | 10/10 PASS + 1 PENDING-HUMAN | `P5-20261209_133528.json` |
| P6 | 4/4 PASS | `P6-20261209_133625.json` |
| P12A | 5/5 PASS | `P12A-20261209_133706.json` |
| GLOBAL | 6/6 PASS | `GLOBAL-*.json`（见当次运行输出） |
| 补充复核 | 7/7 + 4/4 | `audit-p5-content.json`、`audit_negative_controls.py` 输出 |

> 说明：本文件只回答"昨晚到底做成了什么、这次查出了什么"。任务计划与后续动作仍以
> `docs/00-PLAN.md` §2.1 和 `docs/NIGHT-REPORT-2026-12-09.md` 为准。
