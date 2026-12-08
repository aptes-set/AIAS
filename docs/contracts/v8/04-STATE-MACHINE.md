# 04 · 状态机契约

- 契约版本：8.0-p1-r1
- 状态源：backend TaskRuntime
- 目标：一个任务一套状态，任何终止先 finalizing

---

## 1. 状态

```text
created
planning
running
waiting_user
waiting_captcha
waiting_credential
waiting_approval
finalizing
done
stopped
failed
```

说明：

| 状态 | 含义 |
|---|---|
| created | 已创建，未开始规划 |
| planning | Reasoner 正在建立目标/假设 |
| running | 正在执行 DecisionFrame |
| waiting_user | 等待用户补充范围/决策 |
| waiting_captcha | 等待人工完成验证码 |
| waiting_credential | 等待账号/2FA/凭证 |
| waiting_approval | 等待高风险动作批准（可配置关闭） |
| finalizing | 正在生成报告，幂等 |
| done | 正常完成 |
| stopped | 用户停止 |
| failed | 异常/目标不可达/预算耗尽 |

---

## 2. 转换表

| From | To | Actor | 条件 |
|---|---|---|---|
| created | planning | system | 请求已校验 |
| planning | running | system | DecisionFrame 就绪 |
| planning | failed | system | 无法建立目标/模型错误 |
| running | waiting_user | system | 缺少用户决策 |
| running | waiting_captcha | system/tool | 工具返回验证码挑战 |
| running | waiting_credential | system/tool | 会话/2FA 缺失 |
| running | waiting_approval | policy | 高风险动作挂起 |
| waiting_* | running | user/system | resume payload 有效 |
| waiting_* | finalizing | user/system | 用户停止/超时 |
| running | finalizing | user/system/watchdog | stop/error/预算耗尽 |
| finalizing | done | system | final report 写入 |
| finalizing | stopped | system | incomplete report 写入 |
| finalizing | failed | system | 无法生成报告 |
| done/stopped/failed | — | — | 终态 |

禁止：

```text
running → done 直接跳转
running → stopped 不生成报告
waiting_* → done 直接跳转
```

---

## 3. Transition Log

每次转换写 `task_transition`：

```json
{
  "task_id": "uuid",
  "from_state": "running",
  "to_state": "waiting_captcha",
  "actor": "tool",
  "reason": "captcha challenge",
  "metadata": {"tool": "http_request", "challenge_id": "..."},
  "created_at": "..."
}
```

要求：

```text
backend 校验 from→to 合法性
使用 task.version 乐观锁
同一 task 的 transition 有严格顺序
```

---

## 4. 停止

```http
POST /api/v1/tasks/{uuid}/stop
```

流程：

```text
1. task.stop_requested = true
2. 向 AI 发 StopToken
3. AI 停止新工具调用
4. backend: running → finalizing
5. ReportFinalizer 生成 incomplete
6. finalizing → stopped
```

要求：

```text
5～10 秒内有 report
重复 stop 幂等
已 done/failed 不再改
```

---

## 5. 恢复

```http
POST /api/v1/tasks/{uuid}/resume
```

```json
{
  "type": "captcha",
  "payload": {"code": "..."}
}
```

规则：

```text
waiting_captcha → running
waiting_credential → running
waiting_user → running
waiting_approval → running（仅批准）
```

恢复后继续原 DecisionFrame/工具，不重新规划。

---

## 6. 重启恢复

```text
服务启动扫描 task:
  running/planning/finalizing:
    finalizing → 继续 finalize
    planning/running → recovering
  waiting_*:
    保留等待，超时后 finalizing
```

禁止：

```text
running 直接改 failed
无报告直接丢任务
```

---

## 7. Watchdog

```text
running 无事件 > 45 分钟
waiting_* 超时
finalizing 超时
→ finalizing → stopped/failed
→ 写 transition + report
```

---

## 8. 测试

```text
合法转换通过
非法转换拒绝
stop 后 report 非空
重复 stop 幂等
重启 running 可恢复
captcha resume 继续原动作
```

---

## 9. 验收

```text
一个任务只有一套 state/transition
旧 TaskRegistry 状态删除
UI 可见 waiting_* 和 resume
```
