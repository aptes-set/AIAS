"""One-shot: PHASE-7 §4.5 refresh — matrix rerouted through in_ai.ps1, and the password-rotation bug."""
from __future__ import annotations

import pathlib

PHASE7 = pathlib.Path("docs/REPORT-2026-12-10-PHASE-7.md")

NEW = """### 4.5 matrix 的容器名也扫掉了（48 条）+ 抓到我自己引入的一个 bug

上一轮说"matrix 里 MCP/PIVOT/PROTO 的 command 仍写死 aias-ai"。这轮把它们（以及 P4.5/P6/P12A/
P12B/P12C/P12D/TENANT/P7/P8/P3B 里所有 `docker exec ... aias-ai`）统一改走一个 wrapper：

```text
tools/matrix_route_ai_container.py（幂等）
  docker exec -w /app -e PYTHONPATH=/app [-e K=V] aias-ai <inner>
-> powershell -File scripts/e2e/in_ai.ps1 -Command '<inner>' [-Env 'K=V,...']
结果：48 条 item 改写；check-matrix-rules 仍 PASS=7 FAIL=0；expect 断言一个字没动。
```

主栈回归：

```text
MCP 5/5   PIVOT 4/4   PROTO 4/4
P6 3/4（P6-01/02/04 走 wrapper 全绿；P6-03 见下）
```

### 4.6 我自己引入的 bug：改密轮转把其它 40+ 脚本打挂了

`_lab_auth` 为了让空栈能登录，会把管理员口令轮转成 `Sentinel@Test2026b` 并**留在那里**；
结果所有写死默认口令的脚本（几十个，P6-03 就是第一个撞上的）全部 `20002 用户名或密码错误`：

```text
[FAIL] P6-03 ... RuntimeError: login failed: {'code': 20002, ... '用户名或密码错误'}
```

修法：`_restore_default_password()` —— 清掉 `must_change_password` 之后**立刻把口令改回默认值**
再重新登录。实测：

```text
login_with_bootstrap -> token True password_now Sentinel@Test2026 is_default True
```

### 4.7 P6-03 仍然红（与本轮改动无关，按事实记录）

清掉口令问题后 P6-03 换成另一个失败：`evidence_type=oob_callback -> 0`、`{'count': 0}`
（盲 SSRF 的回连没被 OOB 侧收到）。P6-03 的 command 本轮**没有被改写**（它不走 docker exec），
同 stage 里被改写的 P6-01/02/04 都是 PASS，所以这不是 wrapper 引起的。
按事实记：**P6 阶段 3/4，P6-03 因 OOB 回连缺失失败**，属 17 个历史阶段里尚未收口的一条，
下一轮要查 OOB 监听（容器重建后 `OOB_DNS_ENABLED` / 5353 端口）。

"""


def main() -> int:
    text = PHASE7.read_text(encoding="utf-8")
    anchor = "## 5. 下一步"
    if anchor not in text:
        print("anchor missing")
        return 1
    text = text.replace(anchor, NEW + "\n" + anchor, 1)
    PHASE7.write_text(text, encoding="utf-8")
    print("phase7 4.5-4.7 added")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
