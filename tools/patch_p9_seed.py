"""One-shot: seed a real report before the P9 report-drawer check.

Why: on a clean stack (`down -v`) there are no reports, so `/reports` has no rows and
`wait_for_selector("tbody tr")` times out -> P9-01's "report drawer renders paper reader"
check fails. That is a data dependency, not a UI defect. The fix seeds a **real** report
through the product API (task -> POST /report) and deletes it afterwards (G-06: task=0).
"""
from __future__ import annotations

import pathlib

PATH = pathlib.Path("scripts/e2e/verify_p9_ui.py")

HELPER = '''
def seed_report() -> str:
    """建一条真任务并生成报告（P9 的 reports 抽屉检查需要真数据），返回 task_id。"""
    try:
        import httpx  # noqa: PLC0415

        from _lab_auth import login_with_bootstrap  # noqa: PLC0415

        with httpx.Client(base_url=BACKEND, timeout=40, trust_env=False) as client:
            token, _pw = login_with_bootstrap(client)
            if not token:
                return ""
            headers = {"Authorization": f"Bearer {token}"}
            created = client.post("/api/v1/tasks", headers=headers, json={
                "target": "http://lab-l1:18100/healthz",
                "mode": "recon",
                "scope": {"allow_hosts": ["lab-l1", "lab-l1:18100"], "e2e": "AIAS-P9"},
            }).json()
            task_id = str(((created.get("data") or {}).get("taskId")) or "")
            if not task_id:
                return ""
            client.post(f"/api/v1/tasks/{task_id}/report", headers=headers,
                        json={"reason": "p9 drawer seed"})
            SEEDED_TASKS.append(task_id)
            return task_id
    except Exception:  # noqa: BLE001 造数据失败就按原样跑（检查会如实 FAIL）
        return ""


def cleanup_seeded() -> None:
    if not SEEDED_TASKS:
        return
    try:
        import httpx  # noqa: PLC0415

        from _lab_auth import login_with_bootstrap  # noqa: PLC0415

        with httpx.Client(base_url=BACKEND, timeout=40, trust_env=False) as client:
            token, _pw = login_with_bootstrap(client)
            headers = {"Authorization": f"Bearer {token}"}
            for task_id in SEEDED_TASKS:
                client.delete(f"/api/v1/tasks/{task_id}", headers=headers)
    except Exception:  # noqa: BLE001
        pass


'''

CALL_OLD = """    # --- 真实报告阅读器（真实数据，非 shim）---------------------------------
    try:"""
CALL_NEW = """    # --- 真实报告阅读器（真实数据，非 shim）---------------------------------
    # 干净栈上没有报告行 -> 先按产品路径造一条（任务 + /report），跑完删掉（G-06）。
    seed_report()
    try:"""


def main() -> int:
    text = PATH.read_text(encoding="utf-8")
    if "def seed_report()" in text:
        print("already patched")
        return 0
    anchor = "def record(item_id: str"
    if anchor not in text:
        print("anchor missing")
        return 1
    text = text.replace(anchor, HELPER.lstrip("\n") + "\n" + anchor, 1)
    text = text.replace("SEEDED_TASKS_PLACEHOLDER", "")
    if CALL_OLD in text:
        text = text.replace(CALL_OLD, CALL_NEW, 1)
    else:
        print("call site not found (helper added anyway)")
    # declare the list next to the module-level lists
    decl_anchor = "RESULTS: list[dict[str, Any]] = []"
    if decl_anchor in text and "SEEDED_TASKS: list[str]" not in text:
        text = text.replace(decl_anchor, decl_anchor + "\nSEEDED_TASKS: list[str] = []", 1)
    PATH.write_text(text, encoding="utf-8")
    print("seed_report installed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
