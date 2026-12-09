import io
p = "docs/00-LIMITS-AND-EXCLUSIONS.md"
s = io.open(p, encoding="utf-8").read()
old_start = s.index("N-28  ")
old_end = s.index("N-29  ")
new = """N-28  【2026-12-09 复审 B1 已修】P9 的载/空/错三态已从 route shim 换成**真后端故障注入**：
      载态 = `docker pause aias-backend`（实录 paused_ms=3062，try/finally unpause）；
      错态 = `RENAME TABLE task -> task_p9fault` 制造真 SQL 故障（实录 657ms，还原后表在且 0 行）；
      空态 = 真 0 行数据。证据固定 `shim:false` + `fault_injection`，`shim_true_checks=0`。
      仍存在的两点边界：①错态的传输层是 `HTTP 200 + code=50000`（后端 GlobalExceptionHandler
      把未捕获异常统一包成业务错误码），页面错态由真故障驱动但不是字面 5xx；
      ②reports 页的空/错态未覆盖（report 有真数据，清库会毁其它阶段证据）。
      另有 UI 观感问题待 P9-05 人眼判定：错态下错误横幅与"还没有任务"空态块同时渲染。
"""
s = s[:old_start] + new + s[old_end:]
io.open(p, "w", encoding="utf-8", newline="\n").write(s)
print("N-28 updated")
