"""One-shot: add the Phase-4 stages (TRIVY / MCP / PIVOT / PROTO).

Item definitions come from docs/work/phase4.md (the agent verified each needle
against its own run logs). TRIVY items share one 3-4 minute script run; PIVOT and
MCP run inside the aias-ai container because they need real backend/redis/mysql
service names.
"""
from __future__ import annotations

import json
import pathlib

MATRIX = pathlib.Path("docs/acceptance/matrix.json")

PIVOT_CMD = ("docker exec -w /app -e PYTHONPATH=/app -e ALLOW_INTERNAL_TARGETS=1 aias-ai "
             "python scripts/e2e/verify_pivot.py")

STAGES = [
    {
        "name": "TRIVY",
        "title": "trivy 漏洞库（N-20）：真 CVE / 缺库 degraded / 过期 warning / 结束后还原",
        "min_level": "L3",
        "items": [
            {"id": "TRIVY-01", "title": "镜像扫描用内置离线库返回真 CVE（含编号与严重度）", "level": "L3",
             "kind": "cmd", "cwd": ".", "command": "python scripts/e2e/verify_trivy_db.py",
             "expect": {"exit": 0, "contains": ["TRIVY-01", "CVE-"]}},
            {"id": "TRIVY-02", "title": "负向：库缺失必须 tool_degraded + 给出 download-db-only 提示，不许报 0 漏洞",
             "level": "L3", "kind": "cmd", "cwd": ".", "command": "python scripts/e2e/verify_trivy_db.py",
             "expect": {"exit": 0, "contains": ["TRIVY-02", "tool_degraded", "download-db-only"]}},
            {"id": "TRIVY-03", "title": "库过期（>7 天）仍出结果但带 db_age_days + warning", "level": "L3",
             "kind": "cmd", "cwd": ".", "command": "python scripts/e2e/verify_trivy_db.py",
             "expect": {"exit": 0, "contains": ["TRIVY-03", "db_age_days"]}},
            {"id": "TRIVY-04", "title": "跑完还原库状态且复扫仍有 CVE", "level": "L3", "kind": "cmd", "cwd": ".",
             "command": "python scripts/e2e/verify_trivy_db.py",
             "expect": {"exit": 0, "contains": ["TRIVY-04", "restore", "PASS=7 FAIL=0"]}},
        ],
    },
    {
        "name": "MCP",
        "title": "MCP 三层（N-21）：内置清单 / engagement 授权 / 沙箱审计 / fail-closed",
        "min_level": "L3",
        "items": [
            {"id": "MCP-01", "title": "负向：默认未启用必须拒绝并给出启用命令", "level": "L3", "kind": "cmd", "cwd": ".",
             "command": "docker exec -w /app -e PYTHONPATH=/app aias-ai python scripts/e2e/verify_mcp.py",
             "expect": {"exit": 0, "contains": ["MCP-01", "mcp_disabled", "app.mcp.enable"]}},
            {"id": "MCP-02", "title": "启用只读 server：读通、写被 engagement_required 拒", "level": "L3",
             "kind": "cmd", "cwd": ".",
             "command": "docker exec -w /app -e PYTHONPATH=/app aias-ai python scripts/e2e/verify_mcp.py",
             "expect": {"exit": 0, "contains": ["MCP-02", "engagement_required", "read_ok"]}},
            {"id": "MCP-03", "title": "无 engagement 调写型 server 被拒且写 mcp_denied 事件", "level": "L3",
             "kind": "cmd", "cwd": ".",
             "command": "docker exec -w /app -e PYTHONPATH=/app aias-ai python scripts/e2e/verify_mcp.py",
             "expect": {"exit": 0, "contains": ["MCP-03", "denied_events"]}},
            {"id": "MCP-04", "title": "每次调用写 task_event(mcp_call) 含 args_hash/latency_ms", "level": "L3",
             "kind": "cmd", "cwd": ".",
             "command": "docker exec -w /app -e PYTHONPATH=/app aias-ai python scripts/e2e/verify_mcp.py",
             "expect": {"exit": 0, "contains": ["MCP-04", "args_hash", "latency_ms"]}},
            {"id": "MCP-05", "title": "负向：清单外 server 拒绝连接（fail-closed 不变）", "level": "L3",
             "kind": "cmd", "cwd": ".",
             "command": "docker exec -w /app -e PYTHONPATH=/app aias-ai python scripts/e2e/verify_mcp.py",
             "expect": {"exit": 0, "contains": ["MCP-05", "policy_denied"]}},
        ],
    },
    {
        "name": "PIVOT",
        "title": "pivot 写方法（N-25 前半）：POST/PUT/PATCH 通、破坏性动词仍拒",
        "min_level": "L3",
        "items": [
            {"id": "PIVOT-01", "title": "POST 通过通道打到回显靶场并回显 body", "level": "L3", "kind": "cmd",
             "cwd": ".", "command": PIVOT_CMD,
             "expect": {"exit": 0, "contains": ["PIVOT-01", "POST"]}},
            {"id": "PIVOT-02", "title": "PUT + json body 同样通", "level": "L3", "kind": "cmd", "cwd": ".",
             "command": PIVOT_CMD, "expect": {"exit": 0, "contains": ["PIVOT-02", "json"]}},
            {"id": "PIVOT-03", "title": "负向：DELETE 仍被拒（destructive=true，请求一个都不许发出去）", "level": "L3",
             "kind": "cmd", "cwd": ".", "command": PIVOT_CMD,
             "expect": {"exit": 0, "contains": ["PIVOT-03", "destructive"]}},
            {"id": "PIVOT-04", "title": "负向：无 channel 调 pivot_exec 仍报 channel_id_required", "level": "L3",
             "kind": "cmd", "cwd": ".", "command": PIVOT_CMD,
             "expect": {"exit": 0, "contains": ["PIVOT-04", "channel_id_required"]}},
        ],
    },
    {
        "name": "PROTO",
        "title": "pivot 第二层（N-25 后半）：单次协议请求 gopher/redis/mysql，不建隧道",
        "min_level": "L3",
        "items": [
            {"id": "PROTO-01", "title": "gopher 单次写入 redis key，redis-cli 核对存在", "level": "L3",
             "kind": "cmd", "cwd": ".", "command": "python scripts/e2e/verify_proto.py",
             "expect": {"exit": 0, "contains": ["gopher-ok", "redis-cli"]}},
            {"id": "PROTO-02", "title": "mysql_read_file 单连接读到已知内容", "level": "L3", "kind": "cmd",
             "cwd": ".", "command": "python scripts/e2e/verify_proto.py",
             "expect": {"exit": 0, "contains": ["PROTO", "mysql"]}},
            {"id": "PROTO-03", "title": "负向：同一单次连接上的第二次请求必须失败（不建持久隧道）", "level": "L3",
             "kind": "cmd", "cwd": ".", "command": "python scripts/e2e/verify_proto.py",
             "expect": {"exit": 0, "contains": ["session_closed"]}},
            {"id": "PROTO-04", "title": "负向：目标无服务时快速失败（拒绝/超时），不挂住", "level": "L3",
             "kind": "cmd", "cwd": ".", "command": "python scripts/e2e/verify_proto.py",
             "expect": {"exit": 0, "contains": ["PASS=3 FAIL=0"]}},
        ],
    },
]


def main() -> int:
    data = json.loads(MATRIX.read_text(encoding="utf-8"))
    names = {stage["name"]: index for index, stage in enumerate(data["stages"])}
    for stage in STAGES:
        if stage["name"] in names:
            data["stages"][names[stage["name"]]] = stage
            print(f"replaced {stage['name']}")
        else:
            data["stages"].append(stage)
            print(f"added {stage['name']}")
    data["updated_at"] = "2026-12-10"
    MATRIX.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"stages={len(data['stages'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
