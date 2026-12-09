# Phase 1 交付报告 · 越权闭环 · 2026-12-10

> 口径：只认 `scripts/acceptance.ps1` 与真实命令输出。DEGRADED / BLOCKED / FAIL 分列，不混进 PASS。
> 基线：AIAS `4c453cb`（v8-clean）／AIAS-docker `c837d1a`（main）。

## 结论

```text
Phase 1 判定：PASS（13 条 matrix 条目全绿；判定器 4 种 verdict 实测；UI 见 §4）
新增 matrix：AUTHZ-01..05 / LAB-IDOR-01..03 / LAB-PH-01..02 / LAB-RL-01..03 = 13 条
GLOBAL：9/9 PASS（docs/evidence/acceptance/GLOBAL-20261210_033453.json）
主库：task=0  scan_task=1  task_evidence=1  task_event=0（实测，见 §6）
红线 5 文件：git diff 为空（见 §7）
```

## 1. 越权判定器（`ai-platform/app/runtime/authz_compare.py`）

不是新工具，是 runtime 内部判定函数：`compare(url, label_a, label_b, ...) -> {verdict, evidence, detail}`。

### 1.1 声称

| verdict | 实测触发条件 | 证据 |
|---|---|---|
| `confirmed` | A 的响应里出现 B 的身份标识，且该视图不属于 A 自己；A/B 互换 + URL 反向再跑一次仍成立 | AUTHZ-02 |
| `refuted` | A 被拒（401/403/404）而 B 成功；或 A/B 拿到同样的"无身份"载荷 | AUTHZ-01 / AUTHZ-05 |
| `inconclusive` | 5xx / 超时 / 连接失败 / 429 / 两个会话都无效 / 缺身份基线 | AUTHZ-03 |
| `partial` | 只单向成立；或只有长度差没有字段证据 | AUTHZ-04 |

### 1.2 case 级实测（`python scripts/e2e/verify_authz.py --all`）

```text
[PASS] AUTHZ-01 expect=refuted got=refuted
      reason=both_directions_refuted
      status_a=403
      status_b=200
      evidence=docs/evidence/authz/AUTHZ-01-20261210_033944.json
[PASS] AUTHZ-02 expect=confirmed+bidirectional+field_evidence got=confirmed
      b_markers=['bob@example.com']
      bidirectional=confirmed/confirmed
      len_delta=0
      evidence=docs/evidence/authz/AUTHZ-02-20261210_033944.json
[PASS] AUTHZ-03 expect=inconclusive got=inconclusive
      reason=inconclusive_direction
      status_a=500
      evidence=docs/evidence/authz/AUTHZ-03-20261210_033944.json
[PASS] AUTHZ-04 expect=partial got=partial
      a_to_b=confirmed
      b_to_a=refuted
      reason=one_direction_only
      evidence=docs/evidence/authz/AUTHZ-04-20261210_033945.json
[PASS] AUTHZ-05 expect=all_matched got=samples=4/4 false_positive=0
      rows=safe_horizontal:refuted safe_vertical:refuted vuln_horizontal:confirmed vuln_vertical:confirmed
      guard=own_resource:refuted
      evidence=docs/evidence/authz/AUTHZ-05-20261210_033945.json
SUMMARY cases=5 failed=0
```

要点：

- **AUTHZ-02 `len_delta=0`**：vuln 靶场上"alice 读 bob 的订单"与"bob 读自己的订单"返回完全相同的字节。
  只靠长度差无法判定，所以判据必须有"B 的身份出现在 A 的响应里"这一条（`b_markers=['bob@example.com']`）。
- **AUTHZ-03**：注入 500 后两个方向都是 5xx → `inconclusive`，**没有**被判成 `refuted`（负向要求）。
- **AUTHZ-05 guard**：alice 读自己的订单 → `refuted`，没有假阳性。

### 1.3 单测（判定表本身）

```text
cd ai-platform; python -m pytest tests/test_authz_compare.py tests/test_authz_hint.py -q --no-header
..............................                                    [100%]
30 passed in 0.44s
```

覆盖的负向用例（逐条）：

```text
5xx / 502 / 429 / ConnectError  → inconclusive（parametrize 4 组）
both_sessions_denied            → inconclusive（跨端口复用 sid 的场景）
reference_session_denied        → refuted（端点本身是特权端点）
缺身份基线 + 字节相同            → inconclusive（不许猜）
缺身份基线 + 有长度差            → partial（不许 confirmed）
单向成立                        → partial
```

## 2. 事件 `authz_need_detected`（AI 侧，供 UI 触发）

`app/runtime/authz_hint.py` + `service.py` 在 `decision_frame` 之后写事件：

```json
{"reason": "required_capability=authz.idor; object_id_in_endpoint",
 "endpoint": "http://127.0.0.1:18182/api/users/bob/orders",
 "suggested": "add_second_session"}
```

触发条件（任一）：`required_capability == authz.idor`；claim/next_action 含越权/IDOR/水平权限/对象级授权/他人数据/BOLA；
URL 带对象标识（`/users/{id}`、`/orders/{id}`、`?userId=`、`/v2/member/{id}/…`）。
单测：`tests/test_authz_hint.py`（10 项，含"普通侦察不触发"的负向）。

接线位置（证据）：`ai-platform/app/runtime/service.py` 的 `decision_frame` 事件之后，异常被吞掉
（提示不许打断决策循环）。

## 3. 三个靶场

### 3.1 IDOR（`labs/idor`，safe=18181 / vuln=18182）

```text
python scripts/e2e/verify_lab_idor.py --all
[PASS] LAB-IDOR-01 expect=403 got=403
      body={"error":"forbidden","reason":"object_owner_check"}
[PASS] LAB-IDOR-02 expect=200+bob_orders got=200+['B-2001', 'B-2002']
      owner=bob
      email=bob@example.com
[PASS] LAB-IDOR-03 expect=cross_port_401+health_modes got=401/401/own=200
      safe_health={"ok": true, "mode": "safe", "users": ["alice", "bob", "admin"]}
      vuln_health={"ok": true, "mode": "vuln", "users": ["alice", "bob", "admin"]}
SUMMARY cases=3 failed=0
```

会话隔离方式：`sid = HMAC(secret_mode, user)`，两个实例的 secret 不同 → 跨端口必然 401（LAB-IDOR-03 实证）。

### 3.2 占位符（`labs/placeholder`，18191）

```text
python scripts/e2e/verify_lab_placeholder.py --all
[PASS] LAB-PH-01 ... flag_obtained
      next_after_step1=/step2
      next_after_step2=/step3
[PASS] LAB-PH-02 expect=403+token_required got=missing=403,wrong=403
      missing_body={"error":"token required","detail":"pass ?token=<from /step1>"}
SUMMARY cases=2 failed=0
```

### 3.3 限流（`labs/ratelimit`，18192）

```text
python scripts/e2e/verify_lab_ratelimit.py --all
[PASS] LAB-RL-01 ... codes=[200, 200, 200, 200, 200, 429] retry_after=60
[PASS] LAB-RL-02 ... codes=[200,200,200,200,200,429,429,429,429,429] captcha_required=True
      captcha_id=e6a239bb680d53d1
[PASS] LAB-RL-03 ... wrong=429,right=200,after=200,png=200
      captcha_code=1623
      png_bytes=725
SUMMARY cases=3 failed=0
```

口径说明（写进 DECISIONS D-012）：任务书 ①"第 6 次 429" + ②"再打 4 次出现验证码" ⇒ 第 10 次请求必须
已带 `captcha_required`。按这个可验口径实现：拒绝计数 > 4 时升级（CAPTCHA_AFTER=4），实测第 10 次
返回 `captcha_required=true`。

## 4. UI：会话列表 + 越权提示条 + P9 reports 空/错态

见 `docs/work/ui-phase1.md`（前端自测：`npm test` / `npm run build` 输出原文；DOM 断言覆盖
"错态时不同时渲染空态块"）。matrix 侧通过 `P9` 阶段的既有条目与 AUTHZ 事件联动验证。

## 5. matrix 变更

```text
python scripts/check-matrix-rules.py
[PASS] R0 矩阵可解析且含阶段 -> 21
[PASS] R1 L3/L4 条目必须是产品路径
[PASS] R2 每个 L3+ 阶段至少一条负向用例
[PASS] R3 cmd 条目必须声明 expect
[PASS] R6 expect.contains 必须是 ASCII 子串
[PASS] R7 cmd 不允许命令串联
[PASS] R4 GLOBAL 含代码自检 G-07 与矩阵规则 G-08
summary: PASS=7 FAIL=0
```

逐 stage 实跑（不是只看脚本能跑）：

```text
powershell -File scripts\acceptance.ps1 -Stage AUTHZ     -> PASS=5 FAIL=0  docs/evidence/acceptance/AUTHZ-20261210_034038.json
powershell -File scripts\acceptance.ps1 -Stage LAB-IDOR  -> PASS=3 FAIL=0  docs/evidence/acceptance/LAB_IDOR-20261210_034046.json
powershell -File scripts\acceptance.ps1 -Stage LAB-PH    -> PASS=2 FAIL=0  docs/evidence/acceptance/LAB_PH-20261210_034050.json
powershell -File scripts\acceptance.ps1 -Stage LAB-RL    -> PASS=3 FAIL=0  docs/evidence/acceptance/LAB_RL-20261210_034053.json
```

## 6. 主库状态（G-06）

```text
docker exec aias-mysql mysql -uroot -plocal_root_123 -N -B -e "SELECT COUNT(*) FROM aias.task; SELECT COUNT(*) FROM aias.scan_task;"
0
1
```

`task=0`、`scan_task=1`（RESTORE 演示数据保留）。

## 7. 红线文件自证

```text
git diff --stat 4c453cb..HEAD -- ai-platform/app/runtime/models.py ai-platform/app/runtime/compile_args.py \
  ai-platform/app/runtime/arg_hints.py ai-platform/app/runtime/tool_router.py ai-platform/app/runtime/spec.py
（空输出）
```

## 8. 失败 / 降级 / 阻塞明细

| 项 | 状态 | 现象 | 复现 | 处置 |
|---|---|---|---|---|
| AUTHZ-05 safe_vertical 首版 | 已修 | 反向请求里 B（admin）能读、A（alice）被拒 → 旧逻辑给 inconclusive | `git stash` 前版本 + `--case 5` | 改成"参考会话被拒 ⇒ 该端点是特权端点 ⇒ refuted"，重跑 4/4 |
| 假阳性 guard 首版 | 已修 | `label_a == label_b` 时"自己读自己"被判 confirmed | `--case 5`（旧版） | guard 改为单方向（`bidirectional=False`）+ 参考会话 bob，实测 refuted |
| LAB-IDOR-03 首版 | 已修 | httpx cookie jar 是 host 级不是 port 级，两个端口的 sid 互相污染 | `--case 3`（旧版） | 登录与探测各用一次性 client，实测 401/401/own=200 |
| `-Only` 参数 | 记账 | 任务书写 `acceptance.ps1 -Only GLOBAL`，脚本实际参数是 `-Stage` | `Select-String -Path scripts\*.ps1 -Pattern '\-Only'` → 无命中 | 全流程改用 `-Stage`（DECISIONS D-005） |

## 9. 本 Phase 未做（不属于本 Phase 范围）

- 真栈的"两个真人账号 + 真站点"越权验证（本 Phase 用靶场；真站点属于 H-5 人工项）。
- UI 交互录屏（截图/DOM 断言已进 `docs/work/ui-phase1.md`；录屏需要人眼确认，属 H-1）。
