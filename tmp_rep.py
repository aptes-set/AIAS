import io
p = "docs/REPORT-2026-12-09-P-SERIES-REVIEW.md"
s = io.open(p, encoding="utf-8").read()
old = """### C7 视觉签字包
见 §5。"""
new = """### C7 视觉签字包 ✅（签字仍 PENDING-HUMAN）

```text
三态改为真后端故障注入（已删掉全部 page.route 三态分支）：
  载态  docker pause aias-backend —— 实录 paused_ms=3062，unpause rc=0，骨架屏可见，恢复耗时 15ms
  错态  RENAME TABLE task -> task_p9fault —— 实录 657ms，页面文案「服务器内部错误 / 重试」，
        期间 stale_rows=0，还原后 task 表存在且 0 行
  空态  真 0 行数据（admin 名下 total=0）
护栏：脚本自带 require_gate_clear()（.gate_running 存在时拒绝任何 pause/rename）+ 全部 try/finally
证据：docs/evidence/p9/20261209_182305/ —— 54 张截图 + summary.json + review.md + run.log
      shim_true_checks=0；P9-01 52 项全 PASS
新增真栈检查：不存在的任务 → 后端 code=40401 → 页面「任务不存在或没有权限」
仍存在的边界（写进 review.md §5 与 LIMITS N-28）：
  ① 错态传输层是 HTTP 200 + code=50000（后端把未捕获异常包成业务错误码），不是字面 5xx
  ② reports 页空/错态未覆盖（report 有真数据，清库会毁其它阶段证据）
  ③ 任务详情部分态仍是 fixture（需要真任务行，与 G-06 的 task=0 互斥），已标注不参与 PASS/FAIL
  ④ 新发现的 UI 观感问题：错态下错误横幅与「还没有任务」空态块同时渲染 → 交 P9-05 人眼判定
```"""
assert old in s
s = s.replace(old, new, 1)

old2 = """```text
1) C7（P9 真后端三态 + 截图 + review.md）：见 §5.1（收口时按 p9ui 的结果补）
2) LIMITS N-28：P9 的 shim 若未能替换，如实登记为"不是 L4 证据"
3) LIMITS N-29"""
new2 = """```text
1) P9-05 / P11-04 仍为 PENDING-HUMAN（签字未做，代签无效）。review.md 里 4 条已知不达标项待责任人确认
2) LIMITS N-28 的两点边界：错态传输层不是字面 5xx（后端错误码包装）；reports 页空/错态未覆盖
3) LIMITS N-29"""
assert old2 in s
s = s.replace(old2, new2, 1)

old3 = """```text
GLOBAL：见 §6.1
宿主全量 AI：见 §6.1（known-red baseline 已按实测更新为三数）
后端：mvn -B test 279 tests / BUILD SUCCESS
引擎：trivy 40 findings / kube-bench 61 CIS（真扫）
```"""
new3 = """```text
GLOBAL：8/8 PASS（G-01..G-08）→ docs/evidence/acceptance/GLOBAL-20261209_183633.json
        G-04: failed=0 unexpected=0 collect_errors=0 | counts passed=1473 skipped=36
               baseline(passed=1473 skipped=36 xfailed=0)
宿主全量 AI：1473 passed / 0 failed / 36 skipped（known-red baseline 就按这个数写死）
后端：mvn -B test 279 tests / 0 failed / BUILD SUCCESS
前端：npm test + npm run build 绿（G-05）
引擎：trivy 40 findings / kube-bench 61 CIS（真扫，非降级）
单阶段（本轮最终）：P4.5 9/9、P5 10/10+PENDING、P6 4/4、P7 7/7、P8 5/5、P9 4/4+PENDING、
        P11 4/4+PENDING、P12B 5/5、P12C 6/6、P12D 7/7、P13 6/6、RESTORE 16/16、TENANT 4/4
```"""
assert old3 in s
s = s.replace(old3, new3, 1)
io.open(p, "w", encoding="utf-8", newline="\n").write(s)
print("report updated")
