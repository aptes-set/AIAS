"""CP-5 离线冒烟：文件上传 / LFI / 反序列化 / 攻击链（容器内运行，不访问目标）。

    docker cp scripts/cp5_smoke.py sentinel-ai:/tmp/cp5_smoke.py
    docker exec -e PYTHONPATH=/app -w /app sentinel-ai python /tmp/cp5_smoke.py

退出码 0 = 全 PASS。
"""
from __future__ import annotations

import asyncio
import base64
import json
import sys

FAILS: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(("[PASS] " if ok else "[FAIL] ") + name + (f"  {detail}" if detail else ""))
    if not ok:
        FAILS.append(name)


def main() -> int:
    from app.agents import planning
    from app.agents.attack_chain import AttackChainAgent, build_chain
    from app.agents.dag_view import build_graph
    from app.agents.verdicts import judge_steps
    from app.agents.web import deserialization as D
    from app.agents.web import lfi as L
    from app.agents.web import upload as U

    # 1) 上传：扩展名绕过 + multipart 结构 + 落地判定
    up = U.plan("POST https://t.example/upload.php multipart", marker="SMOKE",
                landing_template="https://t.example/files/{filename}")
    check("upload_plan", up.get("ok") and len(up.get("branches") or []) == 3,
          f"branches={len(up.get('branches') or [])}")
    b = up["branches"][0]
    check("upload_multipart", "multipart/form-data" in b.args["headers"]["Content-Type"]
          and 'filename="sntl_SMOKE.php"' in b.args["body"])
    check("upload_two_steps", len(b.steps) == 2 and b.judge["kind"] == "upload_stored")
    v, conf, _ = U.judge_stored({"status": 200}, {"status": 200, "body": "SMOKE"}, "SMOKE")
    check("upload_stored_judge", v == "success" and conf >= 0.9)

    # 2) 上传 exec 模式（显式开启）
    ex = U.plan("POST https://t.example/upload.php", marker="SMOKE", mode="exec",
                landing_template="https://t.example/f/{filename}")
    check("upload_exec_plan", "<?php echo" in ex["branches"][0].args["body"]
          and ex["branches"][0].judge["kind"] == "upload_exec")

    # 3) LFI：payload、判定、base64 源码
    lfi = L.plan("http://t.example/download?file=report.pdf 目录穿越", max_branches=4)
    check("lfi_plan", lfi.get("ok") and len(lfi.get("branches") or []) == 4)
    v2, c2, _ = L.judge({"status": 200, "body": "root:x:0:0:root:/root:/bin/bash"})
    check("lfi_passwd_judge", v2 == "success" and c2 >= 0.9)
    b64 = base64.b64encode(b"<?php echo 1; ?>").decode()
    check("lfi_php_b64", L.classify_body(b64) == "php_source_b64")

    # 4) 反序列化：格式识别 + 入口判定 + 安全拒绝
    det = D.detect("token=rO0ABXQABHRlc3Q= data=O:8:\"stdClass\":1:{}")
    check("deser_detect", "java" in det and "php" in det, f"detected={det}")
    de = D.plan("http://t.example/api?token=rO0ABXQABHRlc3Q= java serialized")
    check("deser_plan", de.get("ok") and len(de.get("branches") or []) == 2
          and de.get("format") == "java")
    v3, _, _ = D.judge({"status": 500, "body": "java.io.StreamCorruptedException"},
                       {"format": "java", "variant": "malformed"})
    check("deser_error_judge", v3 == "success")
    check("deser_refuses_dotnet", D.plan("AAEAAAD///// BinaryFormatter")["ok"] is False)

    # 5) 统一门面：family 分派 + judge 分派
    check("planning_upload", planning.plan("multipart 文件上传")["family"] == "upload")
    check("planning_lfi", planning.plan("../../etc/passwd")["family"] == "lfi")
    check("verdict_web", judge_steps({"kind": "lfi"},
                                     [{"status": 200, "body": "root:x:0:0"}])[0] == "success")

    # 6) 攻击链
    chain = build_chain([
        {"vuln_type": "business_logic", "finding_id": 1, "confidence": 0.8},
        {"vuln_type": "sqli", "finding_id": 2, "confidence": 0.9},
        {"vuln_type": "file_upload", "finding_id": 3, "confidence": 0.7},
    ], target="http://t")
    check("attack_chain_order", [s.vuln_type for s in chain.steps]
          == ["sqli", "file_upload", "business_logic"])
    check("attack_chain_meta", chain.confidence == 0.7 and len(chain.edges) == 2
          and chain.entry_tactic == "initial-access")

    graph = build_graph([{
        "nodeId": "c1", "nodeType": "fact", "parentIds": [], "status": "pending",
        "content": json.dumps({"attack_chain": chain.to_dict()}),
    }])
    check("dag_attack_chain", graph.get("attack_chain", {}).get("summary") == chain.summary)

    # 7) AttackChainAgent 事件
    events = []

    class Bus:
        def emit(self, ev):
            events.append(ev)

    asyncio.run(AttackChainAgent(Bus()).run(chain.steps and [
        {"vuln_type": s.vuln_type, "confidence": s.confidence} for s in chain.steps
    ] or []))
    check("attack_chain_event", bool(events) and events[0]["type"] == "attack_chain_built")

    return 0 if not FAILS else 1


if __name__ == "__main__":
    sys.exit(main())
