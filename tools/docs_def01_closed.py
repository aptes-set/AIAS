"""One-shot: DEF-01 closed (BYOK-04 DEGRADED -> PASS) + docs + defects table."""
from __future__ import annotations

import pathlib

DEFECTS = pathlib.Path("docs/00-DEFECTS.md")
FINAL = pathlib.Path("docs/REPORT-2026-12-10-FINAL.md")
STATE = pathlib.Path("docs/STATE-MASTER.md")

FINAL_SECTION = """### 四之补 11 · DEF-01 关闭：BYOK 错 key 不再假装在跑

**根因（这次是真根因）**：`reasoner._from_provider()` 用一句 `except Exception: return None`
把 provider 401 吞掉，回落成"确定性帧"，于是 `runtime.step()` **正常返回** —— worker 的
`except` 分支根本没机会跑，任务继续 `running` 还产出 evidence。上一轮加的 worker 级兜底
（`_is_llm_auth_error` + `_handoff_invalid_credentials`）之所以在真栈上不生效，就是因为异常
从来没冒到 worker 那一层。

修法（三处）：

```text
1) 新增 app/runtime/llm_errors.py
   - LLMCredentialsInvalid(RuntimeError)
   - is_credentials_error(exc)：认 401/403、SDK 错误类名、文本标记；**不认**网络/5xx/超时
2) reasoner._from_provider：凭据类错误 -> raise LLMCredentialsInvalid（不再回落）；
   其它异常保持原行为（记日志 + 确定性帧）
3) worker._handoff_invalid_credentials：先尝试 waiting_user；
   若状态机拒绝（planning 阶段不允许直接问用户，P2 合同），退化成 finalize 明确失败，
   事件里写清"Key 无效，请改 Key 后新建任务" —— 不许停在 planning/running 假装在跑
```

实测（改之前/之后都是同一条命令）：

```text
# 改之前
python scripts/e2e/verify_byok.py --case 4
[DEGRADED] BYOK-04 got=state=running,events=['evidence','target_model',...]
stderr: reasoner provider failed, using deterministic frame: ... 401 Unauthorized ...

# 改之后
python scripts/e2e/verify_byok.py --case 4
[PASS] BYOK-04 got=state=stopped,events=['state_changed','llm_credentials_invalid',
        'state_changed','report_finalized','state_changed']

python scripts/e2e/verify_byok.py --all      -> SUMMARY cases=4 failed=0
python scripts/e2e/l5_gate.py --stages BYOK  -> run1/run2 各 1 passed，negative PASS，level=L5
                                               signoff BYOK-l5-20261210_221722.json
```

新增单测 2 条（`tests/test_byok_invalid_key.py`，合计 14 passed）：
`test_reasoner_reraises_credentials_invalid_instead_of_falling_back`、
`test_reasoner_still_falls_back_on_transient_errors`（后者防"把 5xx 也当凭据错误"的过度修复）。

"""


def main() -> int:
    text = FINAL.read_text(encoding="utf-8")
    if "DEF-01 关闭" not in text:
        anchor = "## 五、已知限制与缺陷全表"
        text = text.replace(anchor, FINAL_SECTION + anchor, 1)
        FINAL.write_text(text, encoding="utf-8")
        print("final updated")

    defects = DEFECTS.read_text(encoding="utf-8")
    old_row_start = defects.find("| DEF-01 |")
    if old_row_start >= 0:
        row_end = defects.find("\n", old_row_start)
        new_row = ("| DEF-01 | 高（能力谎报） | `python scripts/e2e/verify_byok.py --case 4` "
                   "→ 改前 `[DEGRADED] got=state=running`，改后 `[PASS] got=state=stopped,"
                   "events=[...,'llm_credentials_invalid',...]`；`--all` → `SUMMARY cases=4 failed=0` "
                   "| reasoner 把 provider 401 吞掉并回落确定性帧，异常冒不到 worker；worker 的 except 只记日志 "
                   "| **关闭（2026-12-10）**：新增 `app/runtime/llm_errors.py`（`LLMCredentialsInvalid` + "
                   "`is_credentials_error`），reasoner 对凭据类错误改为抛出，worker 交还用户"
                   "（状态机拒绝 waiting_user 时退化成 finalize 明确失败）；单测 14 passed，"
                   "L5 四关 signoff `BYOK-l5-20261210_221722.json` |")
        defects = defects[:old_row_start] + new_row + defects[row_end:]
        DEFECTS.write_text(defects, encoding="utf-8")
        print("defects updated")

    state = STATE.read_text(encoding="utf-8")
    if "DEF-01 已关闭" not in state:
        state += ("\n## DEF-01（已关闭，2026-12-10 22:17）\n\n"
                  "- 根因：reasoner 把 provider 401 吞掉回落确定性帧 -> worker 看不到异常 -> 任务停在 running。\n"
                  "- 修法：`app/runtime/llm_errors.py` + reasoner 抛 `LLMCredentialsInvalid` + worker 交还用户\n"
                  "  （状态机拒绝 waiting_user 时退化成 finalize 明确失败）。\n"
                  "- 证据：BYOK-04 `[PASS] got=state=stopped`；`--all` cases=4 failed=0；"
                  "L5 signoff `BYOK-l5-20261210_221722.json`。\n")
        STATE.write_text(state, encoding="utf-8")
        print("state updated")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
