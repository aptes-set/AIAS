# P12-C 契约：验证类工具（状态空间 / 竞态 / 金额数量篡改 / 幂等）

- 阶段：P12-C（检测深度 C：验证）
- 状态：现行（2026-12-09）
- 上游：P12-A 感知、P12-B 构造、P5（PoC）
- 下游：P12-D（链）、P5 报告（业务逻辑一节）

## 1. 目的

构造类工具回答“能不能打进去”，验证类工具回答“**打进去之后，业务上真的错了吗**”：

```text
1. 状态空间   伪 TDG：按声明的迁移序列重放，判“非法迁移被接受”
2. 竞态       并发打单次资源，判“成功次数超过上限”
3. 金额/数量  负价/负量/客户端 total 覆盖，判“服务端是否信任客户端金额”
4. 幂等       同 key 重复提交，判“副作用是否只发生一次”
```

## 2. 不变量（硬）

```text
I1  判定器是纯函数（judge_state_space / judge_race / judge_amount_tamper / judge_idempotency），
    不联网、可离线单测；
I2  confirmed 必须有“可解释证据”：非法迁移的状态前后 + 状态码 / 成功次数 / 回包金额 / 副作用标记；
I3  无副作用证明最高只能 candidate（“发了两次请求” ≠ “重复扣款”）；
I4  网络只在 handler 里：check_egress + 12s 超时 + 不跟随重定向；并发上限 32；
I5  所有失败都是结构化字典（{"ok": false, "error": ..., "reason": ...}），不外抛；
I6  禁止 import app.agents.*。
```

## 3. 工具（4 个）

| 工具 | 输入要点 | confirmed 条件 |
|---|---|---|
| `state_space_probe` | `steps[]`（label/method/url/json/expect=ok\|reject/before）、`state_field` | 声明 reject 的步骤被 2xx 接受（状态 before→after） |
| `race_probe` | `url`/`json`/`concurrency`(2–32)/`expected_max`/`rounds` | 成功次数 > expected_max |
| `amount_tamper_probe` | `url`/基线 json/字段名 | 非法输入（负价/负量/分数数量）被接受，或客户端 total 覆盖被接受且回包金额与重算不符 |
| `idempotency_probe` | `url`/`json`/`key_header`/`attempts`/`effect_field` | 同 key 重复提交产生 >1 种副作用结果 |

payload/变体集固定（可复现）：金额 8 条（4 条 invalid + 2 条 tamper + 2 条边界）、
竞态并发 8（默认）、状态迁移由调用方声明。

## 4. 靶场（labs/L1 扩展）

| 端点 | variant=a | variant=b |
|---|---|---|
| `POST /biz/order` | 信任客户端 total / 不校验负价负量 | 服务端重算 + 拒绝非法值 |
| `POST /biz/order/{id}/{pay,ship,refund}` | refund 不校验前置状态 | 只允许 paid/shipped 退款 |
| `POST /biz/coupon/redeem` | check-then-set 有竞态窗口 | 锁内原子 |
| `POST /biz/withdraw` | 忽略 Idempotency-Key | 同 key 去重 + 同 key 换 body → 409 |
| `POST /biz/reset` | 重置状态（验收专用） | 同 |

## 5. 验收（matrix P12C）

```text
P12C-01 L1  4 工具注册 + 判定器纯函数四态（离线）
P12C-02 L4  状态空间：a 非法退款 confirmed / b 409 refuted
P12C-03 L4  竞态：a 单券并发消费 8 次 confirmed / b 只成 1 次 refuted
P12C-04 L4  金额：a 负单价被接受 confirmed / b 全部 4xx refuted
P12C-05 L4  幂等：a 重复扣款 confirmed / b 去重 refuted
P12C-06 L4  负向：健康目标（严格实现）四条工具全部 refuted
```

## 6. 回滚

```text
代码：git revert <commit>
数据：无表变更（靶场状态在内存，容器重启即清空）
```
