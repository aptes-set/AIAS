"""One-shot: append the P-series defects found on 2026-12-10 to 00-DEFECTS.md."""
from __future__ import annotations

import pathlib

BLOCK = """
---

## P 系列收口会话（2026-12-10）新登记缺陷

| 编号 | 严重度 | 现象（可复现） | 根因 | 状态 |
|---|---|---|---|---|
| DEF-01 | 高（能力谎报） | `python scripts/e2e/verify_byok.py --all` → `[DEGRADED] BYOK-04 got=state=running`。错 key（`sk-invalid-…`）跑一步后任务仍是 `running`，还产出 evidence | provider 侧把 LLM 401 吞掉并回落成确定性推理，异常冒不到 worker；worker 的 `except` 只记日志 | 部分：worker 级兜底已加（`_is_llm_auth_error` + `_handoff_invalid_credentials`，12 条单测），真栈仍 DEGRADED → 真修在 provider/runner 边界 |
| DEF-02 | 中（工具入口不可达） | `pivot_exec(mode="proto")` 从工具入口报参数不存在（能力只在 `runtime.pivot.exec_channel` 上） | `app/agent/pivot_tools.py` 没转发 mode/proto/body | 已修（本轮补 12 行转发 + `mode=proto` 不再要求 channel_id） |
| DEF-03 | 低（元数据缺失） | agent 工具的 `container_image_scan` 结果里没有 `db_age_days` / `warning` | 没调用 `trivy_db.decorate()` | 已修 |
| DEF-04 | 中（假阳性风险） | 判定器首版在"字节完全相同"时把 alice 读自己的资源误判成 confirmed | 只比较响应差异，缺"B 的身份出现在 A 的响应里"这一条 | 已修（DECISIONS D-007），并有 false-positive guard 条目 AUTHZ-05 |
| DEF-05 | 中（测试假绿风险） | httpx cookie jar 是 host 级不是 port 级：同一 client 上两个端口的 sid 会互相覆盖 | 测试脚本共用 client | 已修（登录/探测各用一次性 client），LAB-IDOR-03 实测 401/401/own=200 |

### 复现命令（"修之前"的证据）

```text
DEF-01  python scripts/e2e/verify_byok.py --all          # 输出 [DEGRADED] BYOK-04
DEF-02  python -m pytest tests/test_pivot_post.py -q     # 修前：参数 schema 里没有 mode/proto
DEF-04  python scripts/e2e/verify_authz.py --case 5      # 修前：guard=own_resource:confirmed
DEF-05  python scripts/e2e/verify_lab_idor.py --case 3   # 修前：200/401/own=401
```
"""


def main() -> int:
    path = pathlib.Path("docs/00-DEFECTS.md")
    text = path.read_text(encoding="utf-8")
    if "DEF-01" in text:
        print("already appended")
        return 0
    path.write_text(text + BLOCK, encoding="utf-8")
    print("appended DEF-01..DEF-05")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
