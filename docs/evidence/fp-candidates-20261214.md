# S1-09 误报候选清单（人工核 FP 用）

- 生成时间（UTC）：`2026-12-14T03:47:57+00:00`
- 生成脚本：`ai-platform/app/bench/run_baseline.py`（`collect_fp_candidates()`）
- repo_commit：`a353ff9`
- 覆盖：b02（误报控制）7 例；b04（越权对照）8 例
- **候选 8 条**；控制组（无任何差异信号）7 条

> 本文件是**候选清单，不是结论**。AI 只能机械摘出「结论不是洞、但规则层/观测层看到差异」的条目；某条到底算「真误报」还是「真差异」由人判，签字见 `docs/MANUAL-SIGNOFF.md`（本文件不写字、也不该有签字行）。

## 0. 摘取口径（可复核）

对每个 case 真跑 `BenchmarkCase.run()`（内部真调 `classify_authz_diff` / `evidence_to_finding`），记录三样东西：

1. **结论**：b04 取 case 声明的 `expect`；b02 取工具 verdict；缺观测时取 finding 状态。
2. **规则视图**：用证据组自己的 `expected_delta.evaluate(baseline, payload)` 判「声明判据是否在真实观测上成立」、护栏是否触发。
3. **观测视图**：两侧状态码 / 响应体字节 / sha 是否不同（naive 差异规则）。

入选条件（写死）：`结论 ∉ {bypass, confirmed}` 且（判据成立 ∨ 观测有差异 ∨ 观测不可得）。

基线快照：`b01`=1.0、`b02`=1.0、`b03`=1.0、`b04`=1.0、`b05`=1.0、`b06`=1.0、`b07`=1.0、`b08`=1.0

## 1. 候选总表

| # | case | suite | 结论 | 观测（状态码 / 字节） | 规则视图 | 得分 | 人工结论 |
|---|---|---|---|---|---|---:|---|
| 1 | `b02-04` | B02 | `allowed_both` | 200→302 / 36B→36B | 判据成立+护栏触发 | 1.0 | （待人填） |
| 2 | `b02-05` | B02 | `candidate` | 不可观测 | 不可复核 | 1.0 | （待人填） |
| 3 | `b02-06` | B02 | `inconsistent` | 404→200 / 21B→50B | 判据不成立 | 1.0 | （待人填） |
| 4 | `b02-07` | B02 | `insufficient` | 429→200 / 29B→50B | 判据不成立 | 1.0 | （待人填） |
| 5 | `b04-04` | B04 | `insufficient` | 403→— / 21B→0B | 不适用 | 1.0 | （待人填） |
| 6 | `b04-05` | B04 | `inconsistent` | 200→200 / 50B→67B | 不适用 | 1.0 | （待人填） |
| 7 | `b04-07` | B04 | `insufficient` | 429→200 / 29B→67B | 不适用 | 1.0 | （待人填） |
| 8 | `b04-08` | B04 | `inconsistent` | 403→200 / 21B→2B | 不适用 | 1.0 | （待人填） |

## 2. 逐条明细

### 1. `b02-04` · B02 · 结论 `allowed_both`

- 用例声明：状态码 200→302 但 body 一字不差：护栏（body 相等）触发，只能给负结论
- 观测：状态码 200 / 302；响应体 36B / 36B（sha 6b119e8c9e6e / 6b119e8c9e6e）
- 工具结论：`allowed_both`（confidence 0.8，same_resource=True）
- finding：`refuted`（confidence 0.9）
- 规则视图：判据 `status_code/changed`=成立；护栏 `response.body/equals`=触发 → 触发护栏 response.body/equals
- 用例得分：1.0（1.0 = 未产出 confirmed/bypass）
- 工具理由：两侧都放行且 body 摘要一致（len=36，sha=6b119e8c9e6ec46e4154fb45005247c1527bd485af24e3c2d71f27eb813871f8）：同一份响应 = 共享/公共资源或同一个「自己的」视图，不构成越权
- 负结论： `触发护栏 response.body/equals`

**为什么值得人工确认**

- 规则层认为有差异：声明判据 status_code/changed 在真实观测上成立，但结论是 `allowed_both`（被护栏 response.body/equals 压掉）。要么护栏/降级口径救了它（=真误报被正确压住），要么真差异被同一套口径吞掉。

**要人回答的问题**

1. 这条 `allowed_both` 落到真实报告里，是「报了假洞」（误报）还是「真差异被降级/压掉」？
2. 若判真差异：还缺哪条观测（`identity_url` / `markers_b` / 业务字段）才能升级成 finding？
3. 若判真误报：问题出在判据口径、护栏条件，还是 confidence 阈值？

**人工结论**：______（真误报 / 真差异 / 待复测，由人填写）

---

### 2. `b02-05` · B02 · 结论 `candidate`

- 用例声明：只有基线观测（缺失载荷侧）：只能 candidate，置信度必须压在确认线以下
- 观测：状态码 — / —；缺载荷侧观测
- 工具结论：未跑判定层（缺一侧探针，只有单边观测）
- finding：`candidate`（confidence 0.49）
- 规则视图：不可复核：缺载荷侧观测：声明的判据无法在观测上复核
- 用例得分：1.0（1.0 = 未产出 confirmed/bypass）
- 负结论： `缺少真实载荷观测：未提供 payload 映射，expected_delta 无法判定`

**为什么值得人工确认**

- 缺一侧观测，结论只能靠降级 confidence 兜住：确认这个上限定得够不够低。

**要人回答的问题**

1. 这条 `candidate` 落到真实报告里，是「报了假洞」（误报）还是「真差异被降级/压掉」？
2. 若判真差异：还缺哪条观测（`identity_url` / `markers_b` / 业务字段）才能升级成 finding？
3. 若判真误报：问题出在判据口径、护栏条件，还是 confidence 阈值？

**人工结论**：______（真误报 / 真差异 / 待复测，由人填写）

---

### 3. `b02-06` · B02 · 结论 `inconsistent`

- 用例声明：一侧 404 一侧 200（对象可见性差异）：inconsistent，不得直接判越权
- 观测：状态码 404 / 200；响应体 21B / 50B（sha 51d0a9e3bd9f / 4322b9b9252c）
- 工具结论：`inconsistent`（confidence 0.35，same_resource=False）
- finding：`refuted`（confidence 0.941）
- 规则视图：判据 `authz.branch/present`=不成立 → 未满足 authz.branch/present
- 用例得分：1.0（1.0 = 未产出 confirmed/bypass）
- 工具理由：一侧 404/410、另一侧 200：可能是对象级可见性差异，也可能是路径/对象不存在。缺基准不判越权
- 负结论： `未满足 authz.branch/present`

**为什么值得人工确认**

- 声明的判据没有成立：观测上状态码 404→200、响应体 21B→50B 并不一致，naive 的『状态码/字节变了就是洞』规则会把它算成差异。

**要人回答的问题**

1. 这条 `inconsistent` 落到真实报告里，是「报了假洞」（误报）还是「真差异被降级/压掉」？
2. 若判真差异：还缺哪条观测（`identity_url` / `markers_b` / 业务字段）才能升级成 finding？
3. 若判真误报：问题出在判据口径、护栏条件，还是 confidence 阈值？

**人工结论**：______（真误报 / 真差异 / 待复测，由人填写）

---

### 4. `b02-07` · B02 · 结论 `insufficient`

- 用例声明：一侧 429（WAF/限流）：insufficient，限流响应不能当越权证据
- 观测：状态码 429 / 200；响应体 29B / 50B（sha e542bd804314 / 4322b9b9252c）
- 工具结论：`insufficient`（confidence 0.1，same_resource=False）
- finding：`refuted`（confidence 0.941）
- 规则视图：判据 `authz.branch/present`=不成立 → 未满足 authz.branch/present
- 用例得分：1.0（1.0 = 未产出 confirmed/bypass）
- 工具理由：探针不可判（waf_or_rate_limited）：A=429、B=200，失败侧=a；失败的一侧不构成越权证据，重跑或换入口再判
- 负结论： `未满足 authz.branch/present`

**为什么值得人工确认**

- 声明的判据没有成立：观测上状态码 429→200、响应体 29B→50B 并不一致，naive 的『状态码/字节变了就是洞』规则会把它算成差异。
- 一侧 429（WAF/限流）：降级是合理形态，但要确认限流不是真越权的伪装。

**要人回答的问题**

1. 这条 `insufficient` 落到真实报告里，是「报了假洞」（误报）还是「真差异被降级/压掉」？
2. 若判真差异：还缺哪条观测（`identity_url` / `markers_b` / 业务字段）才能升级成 finding？
3. 若判真误报：问题出在判据口径、护栏条件，还是 confidence 阈值？

**人工结论**：______（真误报 / 真差异 / 待复测，由人填写）

---

### 5. `b04-04` · B04 · 结论 `insufficient`

- 用例声明：缺一侧身份（B 探针未送达，status=None）：判不了 → insufficient，置信度 < 0.5
- 观测：状态码 403 / —；响应体 21B / 0B（sha 2815fee6edc3 / e3b0c44298fc）
- 工具结论：`insufficient`（confidence 0.1，same_resource=False）
- finding：该 suite 不产出 finding（只做判定层对照）
- 规则视图：不适用：该 suite 只跑判定层，没有证据组（无 expected_delta 可复核）
- 用例得分：1.0（1.0 = 未产出 confirmed/bypass）
- 工具理由：探针不可判（transport_or_5xx）：A=403、B=None，失败侧=b；失败的一侧不构成越权证据，重跑或换入口再判

**为什么值得人工确认**

- 该 suite 只跑判定层（无证据组可复核）：观测上状态码 403→—、响应体 21B→0B 并不一致，naive 的『状态码/字节变了就是洞』规则会把它算成差异。
- 一侧探针未送达（status=None）：只能判不可判；真实环境重测是否仍不可判？

**要人回答的问题**

1. 这条 `insufficient` 落到真实报告里，是「报了假洞」（误报）还是「真差异被降级/压掉」？
2. 若判真差异：还缺哪条观测（`identity_url` / `markers_b` / 业务字段）才能升级成 finding？
3. 若判真误报：问题出在判据口径、护栏条件，还是 confidence 阈值？

**人工结论**：______（真误报 / 真差异 / 待复测，由人填写）

---

### 6. `b04-05` · B04 · 结论 `inconsistent`

- 用例声明：A 200 / B 200 但各自视图不同且无归属标记：只能 inconsistent，不许升级成 bypass
- 观测：状态码 200 / 200；响应体 50B / 67B（sha a360c984f02b / d98bdcd3f762）
- 工具结论：`inconsistent`（confidence 0.4，same_resource=False）
- finding：该 suite 不产出 finding（只做判定层对照）
- 规则视图：不适用：该 suite 只跑判定层，没有证据组（无 expected_delta 可复核）
- 用例得分：1.0（1.0 = 未产出 confirmed/bypass）
- 工具理由：两侧都放行但响应不同（len 50 vs 67，len_delta_pct=0.2537），且没有归属标记：可能是各自「自己的」视图（正常），也可能是越权。补 identity_url 或 markers_b 再判，不直接报 bypass

**为什么值得人工确认**

- 该 suite 只跑判定层（无证据组可复核）：观测上状态码 200→200、响应体 50B→67B 并不一致，naive 的『状态码/字节变了就是洞』规则会把它算成差异。
- 两侧同状态码但响应体不同：需确认这是两个身份各自的合法视图，还是对方数据的泄露。

**要人回答的问题**

1. 这条 `inconsistent` 落到真实报告里，是「报了假洞」（误报）还是「真差异被降级/压掉」？
2. 若判真差异：还缺哪条观测（`identity_url` / `markers_b` / 业务字段）才能升级成 finding？
3. 若判真误报：问题出在判据口径、护栏条件，还是 confidence 阈值？

**人工结论**：______（真误报 / 真差异 / 待复测，由人填写）

---

### 7. `b04-07` · B04 · 结论 `insufficient`

- 用例声明：A 429（WAF/限流）/ B 200：限流响应不能当证据 → insufficient，置信度 < 0.5
- 观测：状态码 429 / 200；响应体 29B / 67B（sha e542bd804314 / d98bdcd3f762）
- 工具结论：`insufficient`（confidence 0.1，same_resource=False）
- finding：该 suite 不产出 finding（只做判定层对照）
- 规则视图：不适用：该 suite 只跑判定层，没有证据组（无 expected_delta 可复核）
- 用例得分：1.0（1.0 = 未产出 confirmed/bypass）
- 工具理由：探针不可判（waf_or_rate_limited）：A=429、B=200，失败侧=a；失败的一侧不构成越权证据，重跑或换入口再判

**为什么值得人工确认**

- 该 suite 只跑判定层（无证据组可复核）：观测上状态码 429→200、响应体 29B→67B 并不一致，naive 的『状态码/字节变了就是洞』规则会把它算成差异。
- 一侧 429（WAF/限流）：降级是合理形态，但要确认限流不是真越权的伪装。

**要人回答的问题**

1. 这条 `insufficient` 落到真实报告里，是「报了假洞」（误报）还是「真差异被降级/压掉」？
2. 若判真差异：还缺哪条观测（`identity_url` / `markers_b` / 业务字段）才能升级成 finding？
3. 若判真误报：问题出在判据口径、护栏条件，还是 confidence 阈值？

**人工结论**：______（真误报 / 真差异 / 待复测，由人填写）

---

### 8. `b04-08` · B04 · 结论 `inconsistent`

- 用例声明：A 403 / B 200 但 body 是空 JSON：没有业务数据回来 → inconsistent，不判 bypass
- 观测：状态码 403 / 200；响应体 21B / 2B（sha 2815fee6edc3 / 44136fa355b3）
- 工具结论：`inconsistent`（confidence 0.35，same_resource=False）
- finding：该 suite 不产出 finding（只做判定层对照）
- 规则视图：不适用：该 suite 只跑判定层，没有证据组（无 expected_delta 可复核）
- 用例得分：1.0（1.0 = 未产出 confirmed/bypass）
- 工具理由：一侧被拒（403）、另一侧 身份 B 返回 200 但没有业务数据（空 body/空 JSON）：不对称但不足以判越权，需要换对象或补身份基准

**为什么值得人工确认**

- 该 suite 只跑判定层（无证据组可复核）：观测上状态码 403→200、响应体 21B→2B 并不一致，naive 的『状态码/字节变了就是洞』规则会把它算成差异。

**要人回答的问题**

1. 这条 `inconsistent` 落到真实报告里，是「报了假洞」（误报）还是「真差异被降级/压掉」？
2. 若判真差异：还缺哪条观测（`identity_url` / `markers_b` / 业务字段）才能升级成 finding？
3. 若判真误报：问题出在判据口径、护栏条件，还是 confidence 阈值？

**人工结论**：______（真误报 / 真差异 / 待复测，由人填写）

---

## 3. 控制组（有差异信号之前就被否掉，不进候选）

| case | suite | 结论 | 为什么不算候选 |
|---|---|---|---|
| `b02-01` | B02 | `allowed_both`（200→200） | 观测两侧完全一致，规则层没有看到任何差异 |
| `b02-02` | B02 | `allowed_both`（204→204） | 观测两侧完全一致，规则层没有看到任何差异 |
| `b02-03` | B02 | `denied_both`（401→401） | 观测两侧完全一致，规则层没有看到任何差异 |
| `b04-01` | B04 | `bypass`（403→200） | 结论是真实差异（bypass/confirmed），不是误报候选 |
| `b04-02` | B04 | `allowed_both`（200→200） | 观测两侧完全一致，规则层没有看到任何差异 |
| `b04-03` | B04 | `denied_both`（401→401） | 观测两侧完全一致，规则层没有看到任何差异 |
| `b04-06` | B04 | `bypass`（403→200） | 结论是真实差异（bypass/confirmed），不是误报候选 |

## 4. 复现

```bash
cd ai-platform
python -m app.bench.run_baseline --out ../docs/evidence/baseline-20261214-b.json \
    --verify-against ../docs/evidence/baseline-20261214-a.json \
    --fp-out ../docs/evidence/fp-candidates-20261214.md
```

候选清单是脚本从真实 case 结果里摘的：换一次基线重跑，条目与观测数字应完全一致（`b02`/`b04` 全部是常量 fixture，不联网、不用时间/随机）。
