"""抓一份真报告 markdown，构造与 backend 相同的 JSON body，供 Java 探针复现 400。"""
import json
import os
import subprocess
import sys

import httpx

BASE = "http://127.0.0.1:18082"
ENV = r"D:\projects\AIAS-docker\.env"


def env_value(key, default=""):
    for line in open(ENV, encoding="utf-8", errors="ignore"):
        line = line.strip()
        if line.startswith(f"{key}="):
            return line.split("=", 1)[1].strip()
    return default


def mysql(sql):
    out = subprocess.run(
        ["docker", "exec", "aias-mysql", "mysql", "-uroot", "-plocal_root_123",
         "-D", "aias", "-N", "-B", "-e", sql],
        capture_output=True, encoding="utf-8", errors="replace", timeout=60)
    return (out.stdout or "").strip()


c = httpx.Client(base_url=BASE, timeout=60, trust_env=False)
cap = c.get("/api/captcha").json()["captchaId"]
code = subprocess.run(["docker", "exec", "aias-redis", "redis-cli", "-a",
                       env_value("REDIS_PASSWORD", "local_redis_123"), "--no-auth-warning",
                       "GET", f"captcha:{cap}"],
                      capture_output=True, encoding="utf-8", errors="replace").stdout.strip()
body = c.post("/api/auth/login", json={"username": env_value("ADMIN_USERNAME", "admin"),
                                       "password": env_value("ADMIN_PASSWORD"),
                                       "captchaId": cap, "captchaCode": code}).json()
token = body["data"]["accessToken"]
h = {"Authorization": f"Bearer {token}"}
resp = c.post("/api/v1/tasks", headers=h, json={
    "target": "http://lab-l1:18100/healthz", "mode": "recon",
    "scope": {"allow_hosts": ["lab-l1", "lab-l1:18100"], "e2e": "PDFPROBE"}})
task_id = resp.json()["data"]["taskId"]
print("task", task_id)
c.post(f"/api/v1/tasks/{task_id}/report", headers=h, json={"reason": "probe"})
rep = c.get(f"/api/v1/tasks/{task_id}/report", headers=h).json()["data"]
markdown = rep.get("markdown") or rep.get("content") or ""
print("markdown chars", len(markdown), "kind", rep.get("kind"))
payload = {"task_id": task_id, "title": "渗透测试报告", "markdown": markdown}
open("artifacts/body.json", "w", encoding="utf-8").write(
    json.dumps(payload, ensure_ascii=False))
print("body.json bytes", os.path.getsize("artifacts/body.json"))
for table in ["task_evidence", "task_attempt", "task_tree", "task_finding", "task_poc",
              "task_claim", "task_experiment", "task_report", "task_event",
              "task_transition", "task_scope", "task_context", "task"]:
    mysql(f"DELETE FROM {table} WHERE {'id' if table == 'task' else 'task_id'}='{task_id}';")
print("cleaned")
