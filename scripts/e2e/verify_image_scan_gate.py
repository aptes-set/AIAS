"""N-37 / A5-6 验收：镜像扫描的"有库 PASS / 无库 DEGRADED"判定点。

判据（engine `core/vuln_engine/trivy_scanner.py` 的库自检）：

* **有库**（宿主 volume 挂到 /app/.trivy-cache，`db/trivy.db` 存在且 >0）：
  image scan 正常跑出 CVE，`count > 0`、至少一条 `CVE-` 号 -> `[PASS]`；
* **无库**（默认构建 WITH_TRIVY_DB=0，且不挂 volume）：`ok=false`、
  `degraded=true`、`error=tool_degraded`、`count=0` -> `[DEGRADED]`，**不计通过**。

为什么要在容器里跑：判定点执行的是真 trivy 二进制 + 真 cache 目录，
宿主上没有 trivy。这里用 `docker run --entrypoint python <engine image>`，
把工作区的 `engine/core` 只读挂到 `/app/core`（保证验的是当前代码，而不是
镜像里烘焙的旧副本），被扫镜像先 `docker save` 成 tar（engine-tools 没有
docker socket，`trivy image` 只能吃 `--input`）。

用法：

```
python scripts/e2e/verify_image_scan_gate.py
python scripts/e2e/verify_image_scan_gate.py --image node:14 --engine-image aias/engine:7.0-slim-b5
```

退出码：0 = 两条都符合判据；1 = 有 FAIL。
"""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import time
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parents[2]
ENGINE_CORE = ROOT / "engine" / "core"
HOST_TRIVY_CACHE = pathlib.Path(
    os.getenv("TRIVY_DB_HOST_DIR", str(ROOT.parent / "AIAS-docker" / "volumes" / "trivy-cache")))
EVIDENCE_DIR = ROOT / "docs" / "evidence" / "repair" / "b5"
IN_CONTAINER_CACHE = "/app/.trivy-cache"
EMPTY_CACHE = "/tmp/no-db-cache"

SCAN_CODE = (
    "import json,sys;"
    "sys.path.insert(0,'/app');"
    "from core.vuln_engine import trivy_scanner as t;"
    "out=t.scan_image(sys.argv[1], cache_dir=sys.argv[2], timeout=600);"
    "print('__JSON__'+json.dumps(out, ensure_ascii=False, default=str))"
)

RESULTS: list[dict[str, Any]] = []


def check(item: str, ok: bool, detail: Any = None, label: str | None = None) -> bool:
    """label 显式控制行首标签：无库那条按验收口径打 [DEGRADED]（判定正确 = 不计通过）。"""
    tag = label or ("PASS" if ok else "FAIL")
    RESULTS.append({"item": item, "tag": tag, "ok": bool(ok), "detail": detail})
    print(f"[{tag}] {item} -> {json.dumps(detail or {}, ensure_ascii=False)[:600]}")
    return ok


def docker(args: list[str], timeout: int = 1800) -> subprocess.CompletedProcess:
    return subprocess.run(["docker", *args], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=timeout)


def ensure_tar(image: str, workdir: pathlib.Path) -> pathlib.Path:
    path = workdir / (image.replace(":", "_").replace("/", "_") + ".tar")
    if path.is_file() and path.stat().st_size > 0:
        return path
    proc = docker(["save", "-o", str(path), image])
    if proc.returncode != 0 or not path.is_file():
        raise RuntimeError(f"docker save {image} failed: {(proc.stderr or '')[-300:]}")
    return path


def run_scan(engine_image: str, tar: pathlib.Path, cache_dir: str,
             mount_cache: pathlib.Path | None) -> dict[str, Any]:
    args = ["run", "--rm", "--entrypoint", "python",
            "-v", f"{tar.parent}:/data:ro",
            "-v", f"{ENGINE_CORE}:/app/core:ro"]
    if mount_cache is not None:
        # 与 compose 同语义：宿主 volume -> /app/.trivy-cache（rw，trivy 会写 cache 子目录）
        args += ["-v", f"{mount_cache}:{IN_CONTAINER_CACHE}"]
    args += [engine_image, "-c", SCAN_CODE, f"/data/{tar.name}", cache_dir]
    proc = docker(args, timeout=1800)
    payload: dict[str, Any] = {}
    for line in (proc.stdout or "").splitlines():
        if line.startswith("__JSON__"):
            try:
                payload = json.loads(line[len("__JSON__"):])
            except ValueError:
                payload = {}
    if not payload:
        payload = {"error": "no JSON from container", "rc": proc.returncode,
                   "stdout_tail": (proc.stdout or "")[-600:],
                   "stderr_tail": (proc.stderr or "")[-600:]}
    payload["container_rc"] = proc.returncode
    return payload


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="N-37 image scan gate: db present -> PASS, db missing -> DEGRADED")
    ap.add_argument("--image", default=os.getenv("TRIVY_TEST_IMAGE", "node:14"))
    ap.add_argument("--engine-image", default="aias/engine:7.0-slim-b5")
    args = ap.parse_args(argv)

    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    db_file = HOST_TRIVY_CACHE / "db" / "trivy.db"
    has_db = db_file.is_file() and db_file.stat().st_size > 0
    print(f"[setup] engine_image={args.engine_image} scanned={args.image}")
    print(f"[setup] host_trivy_cache={HOST_TRIVY_CACHE} db_present={has_db} "
          f"size={db_file.stat().st_size if db_file.is_file() else 0}")

    with tempfile.TemporaryDirectory(prefix="trivy-gate-") as tmp:
        try:
            tar = ensure_tar(args.image, pathlib.Path(tmp))
        except Exception as exc:  # noqa: BLE001
            check("N37-00 image tar", False, {"error": f"{type(exc).__name__}: {exc}"})
            return 1
        print(f"[setup] tar={tar} size={tar.stat().st_size}")

        # ① 有库：挂宿主 volume（与 compose 一致）
        with_db = run_scan(args.engine_image, tar, IN_CONTAINER_CACHE,
                           HOST_TRIVY_CACHE if has_db else None)
        cves = [f for f in (with_db.get("findings") or [])
                if str(f.get("id") or "").startswith("CVE-")]
        ok_with = (with_db.get("container_rc") == 0
                   and with_db.get("exit_code") == 0
                   and int(with_db.get("count") or 0) > 0
                   and len(cves) >= 1)
        check("N37-01 有库 image scan -> 真 CVE（PASS）", ok_with,
              {"db_present": has_db, "count": with_db.get("count"),
               "cve_count": len(cves), "exit_code": with_db.get("exit_code"),
               "sample": cves[:3],
               "skipped": None if has_db else "宿主 volume 里没有 db：先 seed 再测这一半"})
        (EVIDENCE_DIR / f"image-scan-with-db-{stamp}.json").write_text(
            json.dumps(with_db, ensure_ascii=False, indent=2, default=str), encoding="utf-8")

        # ② 无库：不挂 volume，cache_dir 指向容器内空目录 -> 必须显式 degraded
        without_db = run_scan(args.engine_image, tar, EMPTY_CACHE, None)
        ok_without = (without_db.get("ok") is False
                      and without_db.get("degraded") is True
                      and without_db.get("error") == "tool_degraded"
                      and int(without_db.get("count") or 0) == 0
                      and not (without_db.get("findings") or []))
        check("N37-02 无库 image scan -> [DEGRADED] ok=false 不计通过", ok_without,
              {"ok": without_db.get("ok"), "degraded": without_db.get("degraded"),
               "error": without_db.get("error"), "count": without_db.get("count"),
               "reason": str(without_db.get("reason") or "")[:240],
               "container_rc": without_db.get("container_rc")},
              label="DEGRADED" if ok_without else None)
        (EVIDENCE_DIR / f"image-scan-degraded-{stamp}.json").write_text(
            json.dumps(without_db, ensure_ascii=False, indent=2, default=str), encoding="utf-8")

    failed = [row for row in RESULTS if not row["ok"]]
    summary = {"at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "engine_image": args.engine_image,
               "scanned_image": args.image, "results": RESULTS,
               "PASS": len(RESULTS) - len(failed), "FAIL": len(failed)}
    (EVIDENCE_DIR / f"image-scan-gate-{stamp}.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(f"PASS={len(RESULTS) - len(failed)} FAIL={len(failed)} evidence=image-scan-gate-{stamp}.json")
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())
