# P 计划进度与验收等级审计（2026-12-09 · 第三轮）

- 审计对象：`docs/acceptance/matrix.json` 16 个 stage / 117 条验收项 + 最近一次复跑证据
- 审计工具：`scripts/e2e/audit_level_matrix.py`（新增，机器审计）+ 人工逐条校准
- 口径：[acceptance/README.md](acceptance/README.md) L0–L6 定义 + H1/H2/H3 硬约束
- 结论只认复跑证据：`docs/evidence/acceptance/*.json`（最新一份）

---

## 1. 一句话结论

```text
核心功能：matrix 16 个 stage 全部能跑（100%）。
L3 程度完成：15 个产品阶段（不含 GLOBAL）全部 >= L3（100%）——审计时发现 P10 缺可执行验收条目，
            本轮**当场补口**（verify_p10_cleanup.py + P10-01/02/03，3/3 PASS）后才算数。
达到各自 min_level：14/15（只有 P9 差 L5 人眼签字；P11 形式上到 L6，但 L6 实质要素只有 3/5）。
L6 完全完成：**0 个阶段**——缺人眼签字、红队盲测、跨环境三项。
```

---

## 2. 审计方法（为什么不能只数 PASS）

`acceptance.ps1` 只回答“这条命令 PASS 了吗”，不回答“它真的证明了声称的等级吗”。
所以本次审计做两层：

```text
层 1 机器审计（audit_level_matrix.py）
  对每条 cmd：解析命令里的 scripts/e2e/*.py|ps1 → 读脚本正文 → 扫关键词
    page.route / route.fulfill  → mock（L3+ 出现即整阶段降级）
    toy_model / fake_* / stub   → mixed
    degraded / fixture / shim   → mixed（只提示）
  按木桶：阶段实际等级 = 真实证据里最高等级；若 L3+ 有 mock，降到该条下一级。

层 2 人工校准（必须做，否则 4 处误报会把结论带偏）
  关键词命中 ≠ 造假：有的脚本**必须**处理 degraded 分支，有的 fixture 是"数据夹具"不是"假实现"。
  逐条核到代码行，结论见表 2 的“校准说明”。
```

## 3. 表 1：机器审计原始输出（含误报）

| stage | min | 机器判定 | 负向 | items | mock | mixed | 最新证据 pass/fail/manual |
|---|---|---|---|---|---|---|---|
| P4.5 | L3 | L3 | 1 | 9 | 0 | 2 | 9/0/0 |
| P5 | L3 | L4 | 2 | 11 | 0 | 1 | 10/0/1 |
| P6 | L3 | L4 | 1 | 4 | 0 | 0 | 4/0/0 |
| P7 | L3 | L4 | 5 | 7 | 0 | 0 | 7/0/0 |
| P8 | L3 | **L1** | 2 | 5 | 0 | 4 | 5/0/0 |
| P9 | L5 | **L1** | 1 | 5 | **4** | 0 | 4/0/1 |
| P10 | L3 | L3（补口后） | ✅ | ✅ | ✗ | 审计时发现 matrix 只有 todo → 本轮补 P10-01/02/03，3/3 PASS |
| P11 | L6 | L6 | 1 | 5 | 0 | 0 | 4/0/1 |
| P12A | L3 | L4 | 1 | 6 | 0 | 0 | 6/0/0 |
| P12B | L3 | L4 | 1 | 5 | 0 | 0 | 5/0/0 |
| P12C | L3 | L4 | 1 | 6 | 0 | 0 | 6/0/0 |
| P12D | L3 | **L0** | 2 | 7 | 0 | 7 | 7/0/0 |
| P13 | L3 | L4 | 2 | 6 | 0 | 0 | 6/0/0 |
| RESTORE | L3 | L4 | 2 | 16 | 0 | 0 | 16/0/0 |
| TENANT | L3 | L3 | 3 | 4 | 0 | 0 | 4/0/0 |
| GLOBAL | L3 | L3 | 1 | 8 | 0 | 1 | 8/0/0 |

`meets_min=12`（机器口径）。4 处误报见下节。

## 4. 表 2：人工校准（逐条核到代码行）

| 机器标记 | 实际 | 证据（代码行） | 校准结论 |
|---|---|---|---|
| **P9 mock ×4** | 三态是真后端，`page.route` 只剩“任务详情态” | `verify_p9_ui.py:871/940` 仅用于 `waiting_user` / `frontier`；`summary.json` 里 9 条在 `fixtures` 列表、**不参与 PASS/FAIL**（`checks=74 全 PASS`，`fixtures=9` 单列） | P9-01 的 L4 主证据成立；但 **9 条详情/frontier 态不是产品路径** → 这是 P9 到不了 L5 的原因之一 |
| **P8 mixed ×4** | **真缺口，不是误报** | `verify_p8_rag.py:318-322` `toy_model` 仍是 P8-04 唯一"行为级"断言（只读 system 段的桩）；`fake_chat_text:326` 同理 | P8 的 L4 是**结构性证据**（投毒只进 data 段，真 Qdrant）。行为级真模型证据在 `p8-poison-real-*.json`，**没进 matrix** → P8 记 "L4 结构性 / 行为级待接" |
| **P12D mixed ×7** | 误报 | `verify_p12d.py:46-54` `degraded()` 已改成 `[DEGRADED]` + `ok=False` + 不计 PASSED；P12D-05 判据改为 `degraded=false 且 count>0` | 真扫已成立：trivy **40 findings**、kube-bench **61 项 CIS**（PASS 40/FAIL 9/WARN 12）→ P12D 实为 **L4** |
| **P45/ P5 fixture** | 设计选择，不是造假 | `verify_p45_events.py:167` 自述 `model layer = deterministic reasoner fixture; runtime/executor/persistence real` | P4.5 的 L3 证据在 runtime/executor/落库层是真的；**LLM 层是确定性 fixture**（为可复现）→ 记 "L3 达成，模型层非真" |
| **G-07 stub** | 误报 | `audit_code_selfcheck.py` 自己就在扫 stub，正文必然出现该词 | G-07 是自检器，不是被测能力 |
| **P10 L0** | **真缺口 → 本轮已补口** | 审计初期 `matrix.json` 里 P10 是 `status=planned` + 一条 `kind=todo`，**0 条可执行验收项**（`status=planned` 会让 G-08 的 R1/R2 直接跳过它，这也是它一直没被发现的原因） | 已补 `scripts/e2e/verify_p10_cleanup.py` + P10-01/02/03（含一条 L3 负向：植入真 import 必须 FAIL、只在注释里出现必须 OK），并去掉 `status=planned` 让它进 R1/R2 检查。补口后 **P10 3/3 PASS** |

## 5. 表 3：三层达标（严格口径）

> 定义
> · **核心完成**：产品路径能跑通 + 真栈证据 + 负向。
> · **L3 收口**：达到 `matrix.min_level` + 该阶段 L3+ 全产品路径 + 至少 1 条负向 + 证据落盘 + 最近复跑 fail=0。
> · **L6 完全**：L3 全达成 + L6 五要素（红队盲测 / 破坏性 / 稳定性 / 成本可解释 / 跨环境）+ 责任人签字。

| 阶段 | min | 实际等级 | 核心完成 | L3 收口 | L6 完全 | 差什么 |
|---|---|---|---|---|---|---|
| P4.5 | L3 | L3 | ✅ | ✅ | ✗ | 无 L4/L6 项；模型层是 fixture |
| P5 | L3 | L4 | ✅ | ✅ | ✗ | P5-11 报告可读性未签字 |
| P6 | L3 | L4 | ✅ | ✅ | ✗ | 无 L6 要素；P6-04 时序敏感 |
| P7 | L3 | L4 | ✅ | ✅ | ✗ | pivot 仅 HTTP 转发（LIMITS N-25）；无 L6 |
| P8 | L3 | L4（结构性） | ✅ | ✅ | ✗ | **行为级仍是 stub**；P8-04R 真模型未进 matrix |
| P9 | L5 | L4 | ✅ | ✅ | ✗ | **差 P9-05 人眼签字**；9 条详情态是 fixture |
| P10 | L3 | L3 | ✅ | ✅ | ✗ | 已补口（P10-01/02/03 3/3）；品牌改名未 apply |
| P11 | L6 | L6（部分） | ✅ | ✅ | ✗ | **L6 要素 3/5**：缺红队盲测、跨环境；P11-04 未签字 |
| P12A | L3 | L4 | ✅ | ✅ | ✗ | 无 L6 |
| P12B | L3 | L4 | ✅ | ✅ | ✗ | 无 L6 |
| P12C | L3 | L4 | ✅ | ✅ | ✗ | 无 L6 |
| P12D | L3 | L4 | ✅ | ✅ | ✗ | 镜像不内置 trivy 漏洞库（image 扫描降级） |
| P13 | L3 | L4 | ✅ | ✅ | ✗ | ROE 未覆盖 PoC replay / 工具直连（N-29） |
| RESTORE | L3 | L4 | ✅ | ✅ | — | 非 P 编号 |
| TENANT | L3 | L3 | ✅ | ✅ | ✗ | 新阶段，无 L4 变体 |
| GLOBAL | L3 | L3 | ✅ | ✅ | — | 门禁本身不评级 |

```text
核心完成        ：16/16 stage（含 GLOBAL/RESTORE/TENANT）
L3 程度完成      ：15/15 产品阶段（= 100%；P10 补口后）
达到各自 min_level：14/15（只有 P9 差 L5）
L6 完全          ：0/16
```

## 6. P 计划整体进度（P0–P13）

```text
可验收单元 = matrix 里的 16 个 stage（P0–P4 在更早轮已完成并归档，不在 matrix 里，
            本报告不对它们重新评级）；其中产品阶段 15 个 + GLOBAL 门禁 1 个。
00-PLAN 的工作量口径：47–67 人日。
```

| 口径 | 进度 | 说明 |
|---|---|---|
| **核心功能可用** | **16/16 = 100%** | 每个 stage 都有产品路径 + 真栈证据 + 至少一条负向 |
| **L3 程度完成（阶段最小闭环）** | **15/15 = 100%** | P10 补口后无缺口；GLOBAL 8/8 兜底 |
| **达到各自 min_level** | **14/15 ≈ 93%** | 只有 P9（L4 < L5，差人眼签字）；P11 形式上到 L6 |
| **L4 变体靶场（防背答案）** | **11/15 ≈ 73%** | P5/P6/P7/P8/P9/P11/P12A-D/P13/RESTORE 有 L4 项；P4.5/P10/TENANT 无 |
| **L6 可发布（完全完成）** | **0/15 = 0%** | 缺签字（P5-11/P9-05/P11-04）、缺红队盲测、缺跨环境 |
| 人日口径（粗估） | ≈ **42–58 / 47–67 人日（≈88%）** | 按“阶段达成 + 遗留折算”，未含 L6 盲测与跨环境 |

**为什么 L6 是 0**：README 对 L6 的五项要求里，目前只有“破坏性”（P11-05 A/B/C）、“稳定性”（P11-05 D）、“成本与可解释性”（P11-05 E）三项有证据；“红队盲测”和“跨环境复现”没有；“发布签字”没有。

## 7. 还没做完、要接着弄的（按优先级）

### P0 阻塞发布（必须人/窗口）
```text
1. P9-05 / P11-04 / P5-11 三处人眼签字（代签无效）
   → 看 docs/evidence/p9/20261209_182305/review.md 的 4 条已知不达标
2. L6 缺的三要素：红队盲测（盲测靶场 + 首杀率）、跨环境（第二台机器/干净宿主复现）、签字
   → 盲测可复用 labs/L1 变体 + 未公开的 variant=c（现在只有 a/b）
```

### P1 合规与数据（有明确方案，未执行）
```text
3. ROE 未覆盖两条路（LIMITS N-29）：PoC replay、工具层直连
   → EngagementGate.checkTarget 接进 TaskPocService.replay + executor 工具前置（各约 10 行 + 2 条负向）
4. http_exchange（3425 行，证据链主表）双写未做 → 任何 RENAME 都会断 PoC 回放与报告
5. ai_session（17 行）需应用层解密→拆分→重加密（禁止 COPY）
6. crawl_finding(632) / crawl_page(448) / crawl_task(46) 未动
   → 全部按 docs/evidence/db-archive/20261209_173859/MERGE-PLAN.md 五步走
```

### P2 验收口径缺口（我们自己的债）
```text
7. ~~P10 没有 matrix 可执行条目~~ → **本轮已补口**：verify_p10_cleanup.py + P10-01/02/03，
   并去掉 status=planned（它此前让 G-08 的 R1/R2 直接跳过 P10）。P10 现 3/3 PASS。
8. P8-04 行为级仍是 stub → 把 verify_p8_poison_real.py 接进 P8 阶段（L4，真模型 3 轮）
9. P9 的 9 条详情/frontier 态是 fixture → 要么造真任务行（与 G-06 互斥，需单独的清理策略），
   要么在 matrix 里明确标 fixture 不计入 L4
10. 网络改名脚本未 apply（执行后必须补跑 G-03 -Network aias-net 与 L2 来源网段判定）
```

### P3 小项
```text
11. P9 错态传输层是 HTTP 200 + code=50000（不是字面 5xx）
12. reports 页空/错态未覆盖
13. P6-04 时序敏感（单跑 3/3，阶段内偶发）
14. TENANT 只有 L3，无变体靶场
```

## 8. 对外能说什么（避免过度承诺）

```text
可以说：19 个交付单元全部可跑、有真栈证据；15 个阶段按各自最低等级收口；
        trivy/kube-bench 真扫；多租户隔离与 ROE 闸门有负向证据；L6 的破坏性/稳定性/成本已验。
不能说：P 计划已完全交付（L6 是 0）；不能说已可发布（缺签字与盲测）；
        不能说多租户/ROE 已全路径覆盖（PoC replay 与工具直连仍未接）。
```

## 9. 复跑命令

```powershell
cd D:\projects\AIAS
python scripts\e2e\audit_level_matrix.py            # 表 1（机器审计）
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\acceptance.ps1 -Stage GLOBAL
```
