#!/usr/bin/env python
"""Phase 5（B5）迁移自检：用真实密钥造 3 条"合成"数据走完整迁移链路，验完即删。

为什么需要它
------------
当前主库的 `ai_session` / `crawl_*` 在卷重建之后是 **0 行**（实测，见 B5 报告 §1），
"0 行 hash 全等"这种结论没有任何信息量。为了证明迁移逻辑真的能跑（而不是靠"没有数据"
蒙过验收），本脚本：

  1. 用**真实主密钥**按后端同一套 AES-256-GCM 格式，造 3 条 ai_session（含中文/JSON/cookie）
     和 3+3+3 条 crawl_*（合成靶场数据，user_id=999001 起，前缀 PHASE5-SELFTEST）；
  2. 调用 `phase5_migrate.py` 的同一份迁移函数（decrypt → split → re-encrypt / INSERT..SELECT）；
  3. 逐条比对解密后 hash、行数、抽样内容；
  4. **删掉全部合成数据**（v1 + v2 两套表），保证主库行数回到自检前。

判据：hash 全等 + 行数一致 + 抽样一致 + 清理后行数与自检前完全相同。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "migrate"))

import phase5_migrate as p5  # noqa: E402

USER_ID_BASE = 999001
LABEL = "PHASE5-SELFTEST"
SESSIONS = [
    {
        "username": "alice", "password": "P@ssw0rd-中文-01",
        "loginUrl": "https://lab.example/login",
        "loginPayload": '{"username":"alice","remember":true}',
        "cookies": [{"name": "sid", "value": "abc123", "domain": "lab.example"}],
        "headers": {"User-Agent": "aias-selftest/1.0", "X-Trace": "阶段五自检"},
        "autoLogin": True,
    },
    {
        "username": "bob", "password": "s3cr3t",
        "loginUrl": "https://lab.example/api/auth",
        "loginPayload": None,
        "cookies": [{"name": "jwt", "value": "eyJhbGciOiJIUzI1NiJ9.x.y"}],
        "headers": {},
        "autoLogin": False,
    },
    {
        "username": None, "password": None,
        "loginUrl": "https://lab.example/sso",
        "loginPayload": '{"grant_type":"client_credentials"}',
        "cookies": None, "headers": {"Accept": "application/json"},
        "autoLogin": False,
    },
]
CRAWL_TASKS = [
    {"id": 999001, "scan_task_id": 1, "task_name": "PHASE5-SELFTEST-A",
     "seed_url": "https://lab.example/", "target_domain": "lab.example",
     "max_depth": 2, "max_urls": 50, "status": "finished", "crawled_urls": 12,
     "api_count": 3, "js_count": 2, "sensitive_count": 0, "elapsed_seconds": 1.5,
     "user_id": USER_ID_BASE},
    {"id": 999002, "scan_task_id": 1, "task_name": "PHASE5-SELFTEST-B",
     "seed_url": "https://lab.example/admin", "target_domain": "lab.example",
     "max_depth": 1, "max_urls": 10, "status": "finished", "crawled_urls": 4,
     "api_count": 1, "js_count": 0, "sensitive_count": 1, "elapsed_seconds": 0.4,
     "user_id": USER_ID_BASE},
    {"id": 999003, "scan_task_id": 1, "task_name": "PHASE5-SELFTEST-C",
     "seed_url": "https://lab.example/api", "target_domain": "lab.example",
     "max_depth": 3, "max_urls": 100, "status": "finished", "crawled_urls": 20,
     "api_count": 8, "js_count": 5, "sensitive_count": 0, "elapsed_seconds": 3.2,
     "user_id": USER_ID_BASE},
]
CRAWL_PAGES = [
    {"id": 999001, "crawl_task_id": 999001, "url": "https://lab.example/", "depth": 0,
     "status": 200, "content_type": "text/html", "content_length": 1234,
     "title": "首页 PHASE5-SELFTEST", "elapsed": 0.12},
    {"id": 999002, "crawl_task_id": 999001, "url": "https://lab.example/login", "depth": 1,
     "status": 200, "content_type": "text/html", "content_length": 987,
     "title": "登录 PHASE5-SELFTEST", "elapsed": 0.08},
    {"id": 999003, "crawl_task_id": 999002, "url": "https://lab.example/admin", "depth": 1,
     "status": 403, "content_type": "text/html", "content_length": 120,
     "title": "禁止访问", "elapsed": 0.02},
]
CRAWL_FINDINGS = [
    {"id": 999001, "crawl_task_id": 999001, "finding_type": "api_endpoint",
     "value": "/api/users/1", "source_url": "https://lab.example/app.js",
     "risk_level": "low", "extra": '{"method":"GET"}'},
    {"id": 999002, "crawl_task_id": 999002, "finding_type": "sensitive_path",
     "value": "/admin", "source_url": "https://lab.example/",
     "risk_level": "medium", "extra": '{"status":403}'},
    {"id": 999003, "crawl_task_id": 999003, "finding_type": "js_file",
     "value": "/static/app.js", "source_url": "https://lab.example/",
     "risk_level": "info", "extra": None},
]


def _insert(ctx, table: str, item: dict) -> None:
    cols = ", ".join(f"`{k}`" for k in item)
    marks = ", ".join(["%s"] * len(item))
    with ctx.cursor() as cur:
        cur.execute(f"INSERT INTO `{table}` ({cols}) VALUES ({marks})", tuple(item.values()))


def _cleanup(ctx, table: str, ids: list[int]) -> None:
    with ctx.cursor() as cur:
        cur.execute(f"DELETE FROM `{table}` WHERE id IN ({','.join(['%s'] * len(ids))})", ids)
        cur.execute(f"DELETE FROM `{table}_v2` WHERE id IN ({','.join(['%s'] * len(ids))})", ids)


def main() -> int:
    key = p5.master_key()
    ctx = p5.connect(p5.DEFAULT_DB)
    before = {t: p5.scalar(ctx, f"SELECT COUNT(*) FROM {t}")
              for t in ("ai_session", "crawl_finding", "crawl_page", "crawl_task")}

    # ---- 1) 造合成数据（ai_session 用真实密钥加密，格式与后端一致）
    for index, payload in enumerate(SESSIONS):
        plain = json.dumps(payload, ensure_ascii=False)
        _insert(ctx, "ai_session", {
            "user_id": USER_ID_BASE + index, "session_id": f"{LABEL}-{index}",
            "label": f"{LABEL}-{index}", "role_tag": "lab",
            "encrypted_data": p5.encrypt(key, plain), "status": "active",
        })
    for item in CRAWL_TASKS:
        _insert(ctx, "crawl_task", item)
    for item in CRAWL_PAGES:
        _insert(ctx, "crawl_page", item)
    for item in CRAWL_FINDINGS:
        _insert(ctx, "crawl_finding", item)
    ctx.commit()

    # ---- 2) 跑同一份迁移函数
    session_rc = p5.migrate_ai_session(p5.DEFAULT_DB, dry_run=False)
    crawl_rc = p5.migrate_crawl(p5.DEFAULT_DB)

    # ---- 3) 逐条校验
    checks = []
    session_rows = p5.rows(ctx, "SELECT * FROM ai_session WHERE user_id >= %s", (USER_ID_BASE,))
    for row in session_rows:
        dst = p5.rows(ctx, "SELECT * FROM ai_session_v2 WHERE id=%s", (row["id"],))
        if not dst:
            checks.append({"id": row["id"], "ok": False, "why": "missing in v2"})
            continue
        original = json.loads(p5.decrypt(key, row["encrypted_data"]))
        rebuilt = {}
        for field, column in p5.AI_SESSION_FIELDS:
            text = p5.decrypt(key, dst[0].get(column))
            if text is None:
                continue
            try:
                rebuilt[field] = json.loads(text)
            except (ValueError, TypeError):
                rebuilt[field] = text
        if bool(dst[0].get("auto_login")):
            rebuilt["autoLogin"] = True
        dropped = {k for k in original if k not in {f for f, _ in p5.AI_SESSION_FIELDS}
                   and k != "autoLogin" and original.get(k) not in (None, "", [], {})}
        same = p5.digest(p5.canon(rebuilt)) == p5.digest(
            p5.canon({k: v for k, v in original.items() if k not in dropped}))
        checks.append({"id": row["id"], "ok": same,
                       "src_sha": p5.digest(p5.canon(original))[:16],
                       "dst_sha": p5.digest(p5.canon(rebuilt))[:16]})

    crawl_counts = {t: {"v1": p5.scalar(ctx, f"SELECT COUNT(*) FROM {t} WHERE id >= 999001"),
                        "v2": p5.scalar(ctx, f"SELECT COUNT(*) FROM {t}_v2 WHERE id >= 999001")}
                    for t in p5.CRAWL_TABLES}

    # ---- 4) 清理（v1 + v2），并确认回到自检前的行数
    _cleanup(ctx, "ai_session", [999001, 999002, 999003])
    _cleanup(ctx, "crawl_task", [999001, 999002, 999003])
    _cleanup(ctx, "crawl_page", [999001, 999002, 999003])
    _cleanup(ctx, "crawl_finding", [999001, 999002, 999003])
    ctx.commit()
    after = {t: p5.scalar(ctx, f"SELECT COUNT(*) FROM {t}")
             for t in ("ai_session", "crawl_finding", "crawl_page", "crawl_task")}
    ctx.close()

    ok = (all(item["ok"] for item in checks)
          and all(v["v1"] == v["v2"] == 3 for v in crawl_counts.values())
          and session_rc == 0 and crawl_rc == 0 and before == after)
    payload = {
        "ai_session_rows_checked": len(checks),
        "ai_session_hash_all_equal": all(item["ok"] for item in checks),
        "ai_session_checks": checks,
        "crawl_counts": crawl_counts,
        "rows_before_selftest": before,
        "rows_after_cleanup": after,
        "cleanup_ok": before == after,
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))
    print(f"[{'PASS' if ok else 'FAIL'}] Phase 5 迁移自检（合成数据，已清理）")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
