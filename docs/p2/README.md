# P2 · 知识层与现场学习（第一波）

> 状态：**核心链路已通**（本地检索 + 现场查询 + 引用 + 拒绝 + 护栏）
> 对应 ADR-006；验收口径见 `03-BENCHMARKS.md` B09。

## 1. 做了什么

```text
app/knowledge/
  sources.py   6 个官方来源（NVD / GitHub Advisory / CISA KEV / OWASP / PortSwigger / CTF Wiki）
               每个带 ttl_days（CVE 类 7 天、文档 180 天）
  fetcher.py   抓取：UA 标识、robots 检查（6 小时缓存）、按 host 限速 1rps、
               体积上限 2MB、超时 10s；**内网/元数据地址默认拒绝**
  parser.py    HTML → 标题/正文（去 script/style/nav/footer），语言粗判，关键词定位摘录
  citation.py  引用 = url + fetched_at + ≤200 字短句；没有 URL/时间视为不可用
  lookup.py    现场查询主流程：护栏 → 选来源 → 抓取 → 解析 → 结果层过滤 → 引用
               查不到 → refused=true + 原因（**不拿模型记忆顶上**）
```

API：

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/v1/knowledge/lookup` | 现场查询（`scope=both|web|local`） |
| POST | `/api/v1/knowledge/search` | 本地混合检索（复用工具层同一实现） |
| GET | `/api/v1/knowledge/sources` | 来源清单 + TTL（审计用） |

## 2. 三条硬规则（都有测试）

1. **没有引用就不给答案**——`refused=true` + 原因；
2. **命中无题解护栏直接拒**，且**不发出任何网络请求**（测试用 spy 断言 0 次调用）；
3. **内网/云元数据地址抓取默认拒绝**（`KNOWLEDGE_ALLOW_INTERNAL=0`），避免知识层变成 SSRF 通道。

## 3. 实测

```text
/api/v1/knowledge/sources  -> 6 个来源
/api/v1/knowledge/lookup   {"query":"这题 flag 是多少 flag{abc}","ctf":true}
                           -> refused=true, reason="query 含 flag 形态"（未发请求）
pytest tests/test_knowledge.py -> 15 passed
```

## 4. 还没做（P2 第二波）

| # | 项 | 说明 |
|---|---|---|
| 1 | 采集管道入库（Connector → 解析 → 去重 → 抽取 → 审核 → 向量/图） | 现在只有"现场查"，没有"沉淀" |
| 2 | 冲突并列与过期降权落地到检索排序 | `stale/conflict` 字段已在契约里，检索侧未用 |
| 3 | B09 基准实跑（10 真 + 10 新 + 5 假 CVE） | 需要外网与 LLM |
