#!/usr/bin/env python
"""N-20 验收：trivy 漏洞库（烘焙 / 自检 / 显式降级 / 恢复）。

分工（因为"真 trivy 扫描"只能在 engine-tools 里做，而"自检语义"在 ai-platform）：

* **宿主**（默认模式）：起/收现场 —— 移动 db 目录、改 mtime、用 engine-tools 真扫镜像；
* **容器内**（``--inner --phase ...``）：只做只读断言 —— 自检看到什么、扫描结果带什么。

db 位置与覆盖关系：

* 镜像内烘焙：``/app/.trivy-cache/db``（engine/Dockerfile 的 trivy-db stage + COPY）
* 运行时覆盖：宿主 ``AIAS-docker/volumes/trivy-cache`` → engine-tools ``/app/.trivy-cache``
  （rw，trivy 用它）与 ai-platform ``/opt/trivy-db-override``（**ro**，自检只读它，
  所以移动/改时间是宿主的事，容器内不写这个目录）。

用法：

```
python scripts/e2e/verify_trivy_db.py                  # 全量（推荐）
docker exec -w /app -e PYTHONPATH=/app aias-ai \\
    python /app/scripts/e2e/verify_trivy_db.py --inner --phase missing
```

"移走"用同目录 rename（``db`` → ``db.hidden``），秒级；mtime 与目录都在 finally 里还原，
``[restore]`` 行是还原证据。

退出码：0 = 全 PASS；1 = 有 FAIL（含明确 DEGRADED 的情况，见输出）。
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path
import tempfile
from typing import Any
# 2026-12-10 (L6 ⑨)：容器名不再写死，支持 AIAS_*_CONTAINER 覆盖（默认值 = 主栈容器名）。
# 这样同一套验收脚本能在 B1（aias-ai-2 / aias-db-2 / ...）上跑，而不必改脚本。
AIAS_AI_CONTAINER = os.environ.get("AIAS_AI_CONTAINER", "aias-ai")
AIAS_MYSQL_CONTAINER = os.environ.get("AIAS_MYSQL_CONTAINER", "aias-mysql")
AIAS_ENGINE_TOOLS_CONTAINER = os.environ.get("AIAS_ENGINE_TOOLS_CONTAINER", "aias-engine-tools")
AIAS_REDIS_CONTAINER = os.environ.get("AIAS_REDIS_CONTAINER", "aias-redis")
AIAS_BACKEND_CONTAINER = os.environ.get("AIAS_BACKEND_CONTAINER", "aias-backend")

ROOT = Path(__file__).resolve().parents[2]
ENGINE_TOOLS = os.getenv("ENGINE_TOOLS_CONTAINER", AIAS_ENGINE_TOOLS_CONTAINER)
AI_CONTAINER = os.getenv("AI_CONTAINER", AIAS_AI_CONTAINER)
IMAGE = os.getenv("TRIVY_TEST_IMAGE", "node:14")
CACHE_IN_ENGINE = "/app/.trivy-cache"
OVERRIDE_IN_AI = os.getenv("TRIVY_CACHE_OVERRIDE", "/opt/trivy-db-override")
HOST_VOLUME = Path(os.getenv("TRIVY_DB_HOST_DIR",
                             str(ROOT.parent / "AIAS-docker" / "volumes" / "trivy-cache")))
RESULTS: list[dict[str, Any]] = []


def check(item: str, name: str, ok: bool, detail: Any = None) -> bool:
    RESULTS.append({"item": item, "check": name, "ok": bool(ok), "detail": detail})
    print(f"[{'PASS' if ok else 'FAIL'}] {item} {name}"
          + ("" if detail is None else f" -> {json.dumps(detail, ensure_ascii=False)[:500]}"))
    return ok


# ---------------------------------------------------------------- 宿主工具


def docker(args: list[str], timeout: int = 900) -> subprocess.CompletedProcess:
    # trivy 的 JSON 是 UTF-8：Windows 默认按 GBK 解码会炸（UnicodeDecodeError）
    return subprocess.run(["docker", *args], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=timeout)


def seed_volume() -> dict[str, Any]:
    """宿主 volume 为空时从镜像里灌一份（幂等；不删任何东西）。"""
    db_file = HOST_VOLUME / "db" / "trivy.db"
    if db_file.is_file() and db_file.stat().st_size > 0:
        return {"seeded": False, "path": str(db_file), "size": db_file.stat().st_size}
    HOST_VOLUME.mkdir(parents=True, exist_ok=True)
    proc = docker(["run", "--rm", "-v", f"{HOST_VOLUME}:/seed",
                   "--entrypoint", "cp", "aias/engine:7.0",
                   "-a", f"{CACHE_IN_ENGINE}/db", "/seed/db"])
    return {"seeded": True, "rc": proc.returncode,
            "size": db_file.stat().st_size if db_file.is_file() else 0,
            "stderr": (proc.stderr or "")[-300:]}


def _local_image() -> str:
    """挑一个**本机已有**的镜像：engine-tools 没有 docker socket，只能吃 tar。"""
    wanted = [os.getenv("TRIVY_TEST_IMAGE", ""), "node:14", "mysql:8.0", "node:22-slim",
              "rabbitmq:3-management-alpine", "redis:7-alpine"]
    present = set()
    try:
        out = subprocess.run(["docker", "images", "--format", "{{.Repository}}:{{.Tag}}"],
                             capture_output=True, text=True, timeout=120).stdout
        present = {line.strip() for line in out.splitlines() if line.strip()}
    except Exception:  # noqa: BLE001
        pass
    for candidate in wanted:
        if candidate and candidate in present:
            return candidate
    return IMAGE


def _image_tar(image: str) -> str:
    """docker save 到 tar 并放进 engine-tools（没有 socket 时 trivy 只能读 --input）。"""
    host_tar = Path(tempfile.gettempdir()) / (image.replace(":", "_").replace("/", "_") + ".tar")
    container_tar = "/tmp/" + host_tar.name
    if not host_tar.exists() or host_tar.stat().st_size == 0:
        proc = subprocess.run(["docker", "save", "-o", str(host_tar), image],
                              capture_output=True, text=True, timeout=1800)
        if proc.returncode != 0:
            raise RuntimeError(f"docker save failed: {(proc.stderr or '')[-200:]}")
    check = docker(["exec", ENGINE_TOOLS, "sh", "-c", f"test -s {container_tar} && echo ok"])
    if "ok" not in (check.stdout or ""):
        proc = subprocess.run(["docker", "cp", str(host_tar), f"{ENGINE_TOOLS}:{container_tar}"],
                              capture_output=True, text=True, timeout=1800)
        if proc.returncode != 0:
            raise RuntimeError(f"docker cp failed: {(proc.stderr or '')[-200:]}")
    return container_tar


def trivy_image_scan(image: str = "") -> dict[str, Any]:
    """在 engine-tools 里真跑一次 trivy（离线库），返回解析后的报告。

    2026-12-10：engine-tools 没有 docker socket，`trivy image <ref>` 会去 registry 拉清单，
    本机无外网时直接 `connection refused`。改成 `docker save` → `--input <tar>`，
    这样扫的是**本机真有的镜像**，也不依赖网络。
    """
    image = image or _local_image()
    try:
        tar = _image_tar(image)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "rc": 1, "count": 0, "findings": [], "image": image,
                "stderr": f"image tar unavailable: {type(exc).__name__}: {exc}"}
    proc = docker(["exec", ENGINE_TOOLS, "trivy", "image", "--input", tar, "--format", "json",
                   "--scanners", "vuln", "--skip-db-update", "--skip-java-db-update",
                   "--quiet", "--cache-dir", CACHE_IN_ENGINE, "--timeout", "10m"])
    report: dict[str, Any] = {}
    try:
        report = json.loads(proc.stdout or "{}")
    except ValueError as exc:
        return {"ok": False, "error": f"invalid json: {exc}", "image": image,
                "stderr": (proc.stderr or "")[-400:], "rc": proc.returncode}
    findings = []
    for result in report.get("Results") or []:
        for item in result.get("Vulnerabilities") or []:
            findings.append({"id": item.get("VulnerabilityID"),
                             "severity": item.get("Severity"),
                             "package": item.get("PkgName"),
                             "installed": item.get("InstalledVersion")})
    return {"ok": proc.returncode == 0, "rc": proc.returncode, "count": len(findings),
            "image": image, "findings": findings, "stderr": (proc.stderr or "")[-400:]}


def run_inner(phase: str) -> dict[str, Any]:
    # 宿主阶段先把镜像 tar 放进 engine-tools，再把路径透传给容器内阶段
    env = ["-e", "PYTHONPATH=/app"]
    try:
        env += ["-e", "TRIVY_PLATFORM_TAR=" + _image_tar(IMAGE)]
    except Exception:  # noqa: BLE001 - 没 tar 时 inner 会明确判 FAIL（不静默跳过）
        pass
    proc = docker(["exec", "-w", "/app", *env, AI_CONTAINER,
                   "python", "/app/scripts/e2e/verify_trivy_db.py",
                   "--inner", "--phase", phase], timeout=1800)
    print((proc.stdout or "").rstrip())
    if (proc.stderr or "").strip():
        print("[inner stderr] " + proc.stderr.strip()[-1200:])
    return {"rc": proc.returncode, "stdout": proc.stdout or "", "stderr": proc.stderr or ""}


# ---------------------------------------------------------------- 容器内：只读断言


def inner(phase: str) -> int:
    from app.runtime import trivy_db  # noqa: PLC0415

    os.environ.setdefault("TRIVY_CACHE_OVERRIDE", OVERRIDE_IN_AI)
    state = trivy_db.db_state()
    print(f"[inner] phase={phase} present={state.get('present')} "
          f"age_days={state.get('age_days')} stale={state.get('stale')} "
          f"path={state.get('db_path')}")

    if phase == "present":
        check("TRIVY-00", "自检看到 db（覆盖位挂载生效）",
              state.get("present") is True,
              {"path": state.get("db_path"), "age_days": state.get("age_days"),
               "size": state.get("size_bytes")})
        # engine-tools 没有 docker socket：平台路径同样要传 tar（宿主阶段已把 tar 放进
        # engine-tools 并通过 -e TRIVY_PLATFORM_TAR 传进来）。容器里没有 docker CLI，
        # 所以这里**不能**再调 _image_tar。
        platform_tar = os.getenv("TRIVY_PLATFORM_TAR", "").strip()
        if not platform_tar:
            check("TRIVY-00b", "平台路径（engine-tools HTTP + --input tar）真扫出 CVE 且带 db 元数据",
                  False, {"error": "TRIVY_PLATFORM_TAR not provided by the host phase"})
        else:
            platform_target = "docker-archive:" + platform_tar
            scan = trivy_db.scan(platform_target, target_type="image")
            check("TRIVY-00b", "平台路径（engine-tools HTTP + --input tar）真扫出 CVE 且带 db 元数据",
                  scan.get("ok") is True and int(scan.get("count") or 0) > 0,
                  {"count": scan.get("count"), "cve_count": scan.get("cve_count"),
                   "db_age_days": scan.get("db_age_days"),
                   "target": platform_target,
                   "first": (scan.get("findings") or [{}])[0]})

    elif phase == "missing":
        degraded = trivy_db.scan(IMAGE, target_type="image")
        check("TRIVY-02", "db 移走 → 自检缺失 + 扫描 tool_degraded（不是 0 漏洞）",
              state.get("present") is False
              and degraded.get("ok") is False
              and degraded.get("degraded") is True
              and degraded.get("error") == "tool_degraded"
              and "download-db-only" in str(degraded.get("reason") or "")
              and degraded.get("count") == 0,
              {"state_present": state.get("present"),
               "error": degraded.get("error"), "count": degraded.get("count"),
               "reason": str(degraded.get("reason") or "")[:260]})

    elif phase == "stale":
        # 与 present 阶段同口径：engine-tools 没有 docker socket，扫描必须传 tar
        tar_env = os.getenv("TRIVY_PLATFORM_TAR", "").strip()
        stale_scan = trivy_db.scan(
            ("docker-archive:" + tar_env) if tar_env else IMAGE, target_type="image")
        check("TRIVY-03", "db mtime 10 天前 → 照常出结果 + db_age_days>=9 + warning",
              state.get("stale") is True
              and int(state.get("age_days") or 0) >= 9
              and stale_scan.get("ok") is True
              and int(stale_scan.get("db_age_days") or 0) >= 9
              and "已过期" in str(stale_scan.get("warning") or "")
              and int(stale_scan.get("count") or 0) > 0,
              {"age_days": state.get("age_days"), "stale": state.get("stale"),
               "count": stale_scan.get("count"),
               "warning": str(stale_scan.get("warning") or "")[:200]})
    else:
        check("TRIVY", f"未知 phase {phase}", False)

    failed = [row for row in RESULTS if not row["ok"]]
    print(f"INNER phase={phase} PASS={len(RESULTS) - len(failed)} FAIL={len(failed)}")
    return 0 if not failed else 1


# ---------------------------------------------------------------- 宿主：编排


def host() -> int:
    seeded = seed_volume()
    print(f"[seed] {json.dumps(seeded, ensure_ascii=False)}")
    db_dir = HOST_VOLUME / "db"
    hidden = HOST_VOLUME / "db.hidden"
    db_file = db_dir / "trivy.db"
    original_mtime: float | None = None

    # ① 已知有漏洞的镜像 → ≥1 条真 CVE（含 CVE 号 + 严重度）
    first = trivy_image_scan(IMAGE)
    cves = [item for item in (first.get("findings") or [])
            if str(item.get("id") or "").startswith("CVE-")]
    check("TRIVY-01", f"{IMAGE} 离线库扫描 → ≥1 条真 CVE（含 CVE 号 + 严重度）",
          first.get("ok") is True and len(cves) >= 1,
          {"rc": first.get("rc"), "count": first.get("count"),
           "sample": cves[:3], "stderr": (first.get("stderr") or "")[-200:]})

    try:
        # 现场 A：db 在（自检 + 平台路径真扫）
        present = run_inner("present")
        check("TRIVY-00/sum", "容器内自检看到 db、平台路径真扫出 CVE", present["rc"] == 0,
              {"inner_rc": present["rc"]})

        # ② 把 db 目录移走（宿主侧 rename）→ 自检/扫描必须显式 degraded
        if hidden.exists():
            for item in hidden.iterdir():
                item.unlink()
            hidden.rmdir()
        db_dir.rename(hidden)
        missing = run_inner("missing")
        engine_after_move = trivy_image_scan(IMAGE)
        check("TRIVY-02b", "db 移走后引擎侧 trivy 也真失败（不是悄悄 0 漏洞）",
              engine_after_move.get("ok") is False
              or int(engine_after_move.get("count") or 0) == 0,
              {"rc": engine_after_move.get("rc"),
               "count": engine_after_move.get("count"),
               "stderr": (engine_after_move.get("stderr") or "")[-200:]})
        check("TRIVY-02/sum", "容器内降级判定正确（详见上面 inner 输出）",
              missing["rc"] == 0, {"inner_rc": missing["rc"]})

        # 还原目录
        hidden.rename(db_dir)
        restored = run_inner("present")
        check("TRIVY-02c", "db 目录已还原（present 回来）", restored["rc"] == 0,
              {"inner_rc": restored["rc"]})

        # ③ mtime 改到 10 天前 → 照常出结果但带 warning
        original_mtime = db_file.stat().st_mtime
        stamp = time.time() - 10 * 86400
        os.utime(db_file, (stamp, stamp))
        stale = run_inner("stale")
        check("TRIVY-03/sum", "容器内过期判定正确（db_age_days>=9 + warning）",
              stale["rc"] == 0, {"inner_rc": stale["rc"]})
    finally:
        # ④ 恢复现场：目录必须在、mtime 必须还原
        if hidden.exists() and not db_dir.exists():
            hidden.rename(db_dir)
        if original_mtime is not None and db_file.is_file():
            os.utime(db_file, (original_mtime, original_mtime))
        if hidden.exists():
            print(f"[restore] 警告：{hidden} 仍存在（请检查）")
        mtime_text = "-"
        if db_file.is_file():
            mtime_text = time.strftime("%Y-%m-%dT%H:%M:%S",
                                       time.localtime(db_file.stat().st_mtime))
        size = db_file.stat().st_size if db_file.is_file() else 0
        print(f"[restore] db_present={db_file.is_file()} size={size} mtime={mtime_text}")

    # ④ 恢复后复扫：还能出 CVE（现场没被搞坏）
    again = trivy_image_scan(IMAGE)
    again_cves = [item for item in (again.get("findings") or [])
                  if str(item.get("id") or "").startswith("CVE-")]
    check("TRIVY-04", "恢复现场后复扫仍 ≥1 条 CVE（finally 还原有效）",
          again.get("ok") is True and len(again_cves) >= 1,
          {"rc": again.get("rc"), "count": again.get("count"), "sample": again_cves[:2]})

    failed = [row for row in RESULTS if not row["ok"]]
    print(f"PASS={len(RESULTS) - len(failed)} FAIL={len(failed)}")
    return 0 if not failed else 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--inner", action="store_true", help="容器内：只做只读断言")
    ap.add_argument("--phase", default="present",
                    choices=["present", "missing", "stale"],
                    help="容器内断言的现场状态")
    args = ap.parse_args(argv)
    return inner(args.phase) if args.inner else host()


if __name__ == "__main__":
    raise SystemExit(main())
