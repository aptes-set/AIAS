"""Patch-diff vulnerability mining tests."""
import os

from app.research.patchdiff import analyze_diff, analyze_trees

FIX_DIFF = """--- a/app.py
+++ b/app.py
@@ -1,3 +1,4 @@
 def get(uid):
-    return db.execute("SELECT * FROM u WHERE id=" + uid)
+    uid = int(uid)
+    return db.execute("SELECT * FROM u WHERE id = ?", (uid,))
"""

INTRO_DIFF = """--- a/app.py
+++ b/app.py
@@ -1,2 +1,3 @@
 def run(x):
+    return eval(x)
     return None
"""

HARDEN_DIFF = """--- a/app.py
+++ b/app.py
@@ -1,2 +1,3 @@
 def get(uid):
+    if not uid.isdigit():
+        raise ValueError
     return lookup(uid)
"""

REMOVE_GUARD_DIFF = """--- a/app.py
+++ b/app.py
@@ -1,3 +1,2 @@
 def get(uid):
-    if not current_user.is_admin:
-        raise PermissionError
     return lookup(uid)
"""


def test_fixed_vulnerability_detected():
    r = analyze_diff(FIX_DIFF)
    assert r["summary"]["fixed_vuln"] >= 1
    c = r["candidates"][0]
    assert c["cwe"] == "CWE-89"
    assert c["kind"] == "fixed_vuln"
    assert c["confidence"] >= 70
    assert c["probe"]


def test_introduced_risk_detected():
    r = analyze_diff(INTRO_DIFF)
    assert any(c["kind"] == "introduced_risk" for c in r["candidates"])
    assert any(c["cwe"] in ("CWE-95", "CWE-94") for c in r["candidates"])


def test_hardening_detected_with_lower_confidence():
    r = analyze_diff(HARDEN_DIFF)
    assert any(c["kind"] == "hardening" for c in r["candidates"])
    assert all(c["confidence"] < 70 for c in r["candidates"] if c["kind"] == "hardening")


def test_removed_guard_detected():
    r = analyze_diff(REMOVE_GUARD_DIFF)
    assert any(c["kind"] == "removed_guard" for c in r["candidates"])


def test_cve_reference_extracted():
    r = analyze_diff(FIX_DIFF, message="fix CVE-2025-12345 and CVE-2024-9999")
    assert r["summary"]["cve_refs"] == ["CVE-2024-9999", "CVE-2025-12345"]


def test_empty_diff():
    r = analyze_diff("")
    assert r["candidates"] == []
    assert r["summary"]["candidates"] == 0


def test_tree_diff(tmp_path):
    old = tmp_path / "old"
    new = tmp_path / "new"
    old.mkdir()
    new.mkdir()
    (old / "app.py").write_text(
        'def get(uid):\n    return db.execute("SELECT * FROM u WHERE id=" + uid)\n',
        encoding="utf-8")
    (new / "app.py").write_text(
        'def get(uid):\n    uid = int(uid)\n    return db.execute("SELECT * FROM u WHERE id = ?", (uid,))\n',
        encoding="utf-8")
    r = analyze_trees(str(old), str(new))
    assert r["summary"]["files_compared"] == 1
    assert r["summary"]["fixed_vuln"] >= 1


def test_tree_diff_rejects_missing_dirs():
    r = analyze_trees("Z:/does/not/exist", "Z:/also/missing")
    assert "error" in r
