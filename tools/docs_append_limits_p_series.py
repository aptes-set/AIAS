"""One-shot: append N-37..N-43 to docs/00-LIMITS-AND-EXCLUSIONS.md.

Chinese text must be written by a file (not by a PowerShell command line) — the
console code page mangles CJK on the way in.
"""
from __future__ import annotations

import pathlib

BLOCK = """
## 3.6 P 系列收口新增：N-37..N-43（2026-12-10 实测登记）

```text
N-37  trivy 漏洞库解压后 1.98GB（不是任务书估的 200-300MB，那是压缩传输量），
      aias/engine:7.0 镜像从 1.01GB 涨到 3.35GB。要瘦身：删掉 engine/Dockerfile 的
      trivy-db stage + COPY，只保留宿主 volume，缺库时走显式 degraded。
N-38  phar / cmdi 靶场是**模拟**：phar 靶场用 python 复现"元数据被反序列化 → 副作用"，
      不跑 PHP；cmdi 靶场用确定性命令模拟器，不调真 /bin/sh。判据与真实场景一致，
      但不构成真实 RCE 证据（真实利用仍需目标侧 gadget 链 / 真 shell）。
N-39  跨步骤占位符的 observation 历史是**进程内**最近 20 步（service._step_history）：
      aias-ai 重启后 {{stepN.x}} 会显式报 placeholder_undefined（不会给出错值）。
      要跨重启就必须落表；本轮不为此新增表。
N-40  BYOK 错 key 仍停在 running（DEF-01）：provider 侧把 401 吞掉并回落成确定性推理，
      异常冒不到 worker。已加 worker 级兜底（_is_llm_auth_error → waiting_user，
      12 条单测）但真栈实测仍 DEGRADED。真修点在 provider/runner 边界。
N-41  Phase 3 的 4 个测试文件在容器内会 skip 21 条（它们需要 labs/ 靶场树，容器只挂
      app/tests/data/knowledge）。宿主跑 0 skip。用 skipif 条件跳过，没有塞 known-red。
N-42  探索偏置（EXP-01..03）是**离线回放**：把 observation 序列喂给 projection，证明
      "上下文里有覆盖度提示/未探测候选/停滞提示"，不证明"真模型一定换面"（后者要真
      LLM 预算与长跑，见 Phase 7 的 BLOCKED 说明）。
N-43  Phase 5 的 24h 观察窗口（sentinel 用户降只读、http_exchange 双写、读切 v2）在单会话内
      不可能完成，一律登记 BLOCKED-BY-TIME，不写成 PASS（DECISIONS D-010）。
```
"""


def main() -> int:
    path = pathlib.Path("docs/00-LIMITS-AND-EXCLUSIONS.md")
    text = path.read_text(encoding="utf-8")
    if "N-37" in text:
        print("already appended")
        return 0
    anchor = "## 4. 已知风险与缓解"
    if anchor not in text:
        path.write_text(text + BLOCK, encoding="utf-8")
    else:
        text = text.replace(anchor, BLOCK.strip() + "\n\n" + anchor, 1)
        path.write_text(text, encoding="utf-8")
    print("appended N-37..N-43")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
