# 06 · 报告与 PoC 契约

- 契约版本：8.0-p1-r1
- 目标：报告可证明、可复现、幂等；thinking 不冒充 final

---

## 1. 报告类型

```text
final       正常完成/已验证
incomplete  用户停止/异常/预算耗尽
```

`final` 条件：

```text
证据链完整
verified finding 有 PoC
无未处理的关键 gap
```

---

## 2. 报告结构

```markdown
# 渗透测试报告

## 一、目标与范围
## 二、执行摘要
## 三、已验证发现
## 四、PoC
## 五、证据链
## 六、未验证假设
## 七、停止/失败原因
## 八、修复建议
## 九、附录：时间线/工具
```

规则：

```text
已验证与未验证分开
每个 finding 引用 evidence_id
没有证据写 insufficient_data
LLM 正文保留，但不替代证据
```

---

## 3. PoC

```json
{
  "poc_id": "uuid",
  "finding_id": "uuid",
  "title": "...",
  "target": "http://...",
  "precondition": "需要 A 账号登录",
  "request": "GET /api/profile?user_id=B HTTP/1.1...",
  "response": "HTTP/1.1 200...",
  "reproduce_steps": [
    "登录 alice",
    "请求 bob 的 user_id",
    "对比响应"
  ],
  "expected_result": "返回 bob 的 fake api_key",
  "evidence_ids": ["EV-..."],
  "confidence": 0.95
}
```

来源：

```text
从 http_exchange/evidence 提取
不靠 LLM 编造
```

---

## 4. 生成流程

```text
1. 收集 task/tree/evidence/findings
2. 证据门禁
3. five_lens
4. PoC 模板
5. LLM 叙述（可选）
6. 写入 report
7. 发 report 事件
```

失败：

```text
report 写入失败 → finalizing 重试
重试仍失败 → failed + 错误日志
```

---

## 5. 幂等

```text
report.task_id UNIQUE
finalize 只允许一次
重复 stop/finalize 返回已有报告
```

---

## 6. 验收

```text
stop 后 5～10 秒内有 report
verified finding 必有 PoC
无 evidence 的 finding 不出现
thinking 不出现在 report 正文
重复 finalize 不产生第二份
```

---

## 7. 不做什么

```text
不把 thinking 当 final
不把未验证假设写成 confirmed
不让 LLM 生成不存在的请求/响应
```
