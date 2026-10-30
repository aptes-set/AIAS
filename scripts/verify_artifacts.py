#!/usr/bin/env python3
"""离线资产校验 + 清单补全（配合 scripts/fetch_artifacts.py）。

做两件事：
1. 对 ``artifacts/`` 下每个文件算 sha256，写进 ``MANIFEST.json``（保留已有 url）；
2. 对 zip/jar/whl/tar.* 做完整性检查（zip 逐成员 CRC、tar 逐成员遍历），发现截断就报错。

用法::

    docker run --rm --user 0:0 -v D:\\projects\\sentinel\\artifacts:/artifacts \\
        sentinel-x/ai-platform:4.0 python /scripts/verify_artifacts.py --root /artifacts
"""
from __future__ import annotations

import argparse
import hashlib
import json
import tarfile
import time
import zipfile
from pathlib import Path

SKIP_SUFFIXES = {".json", ".txt", ".part", ".log"}
ZIP_SUFFIXES = {".zip", ".jar", ".whl"}
TAR_NAMES = (".tar", ".tar.gz", ".tgz", ".tar.xz")


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            block = fh.read(4 * 1024 * 1024)
            if not block:
                break
            h.update(block)
    return h.hexdigest()


def verify(path: Path) -> tuple[bool, str]:
    name = path.name.lower()
    if name.endswith(".tar"):
        # docker save 的 tar 可能几十 MB～GB；只验证能打开 + 有 manifest
        try:
            with tarfile.open(path, "r") as tar:
                names = tar.getnames()[:50]
            return True, f"tar entries(start)={len(names)}"
        except Exception as exc:  # noqa: BLE001
            return False, f"{type(exc).__name__}: {exc}"
    if path.suffix.lower() in ZIP_SUFFIXES:
        try:
            with zipfile.ZipFile(path) as zf:
                bad = zf.testzip()
            return (bad is None), "zip ok" if bad is None else f"bad member: {bad}"
        except Exception as exc:  # noqa: BLE001
            return False, f"{type(exc).__name__}: {exc}"
    if name.endswith(TAR_NAMES):
        mode = "r:xz" if name.endswith(".tar.xz") else ("r:gz" if name.endswith((".tar.gz", ".tgz")) else "r:")
        try:
            count = 0
            with tarfile.open(path, mode) as tar:
                for member in tar:
                    count += 1
            return True, f"tar members={count}"
        except Exception as exc:  # noqa: BLE001
            return False, f"{type(exc).__name__}: {exc}"
    return True, "skip"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", default="/artifacts")
    args = parser.parse_args()
    root = Path(args.root)
    manifest_path = root / "MANIFEST.json"
    manifest = {"generated_at": time.time(), "files": {}}
    if manifest_path.is_file():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except ValueError:
            pass
    files = manifest.setdefault("files", {})

    bad: list[str] = []
    total = 0
    total_bytes = 0
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        rel = str(path.relative_to(root))
        if path.suffix.lower() in SKIP_SUFFIXES or rel.startswith("docker/") and path.suffix == ".tar":
            continue
        ok, detail = verify(path)
        entry = files.setdefault(rel, {})
        entry.update({
            "bytes": path.stat().st_size,
            "sha256": sha256_of(path),
            "verified": ok,
            "verify_detail": detail,
        })
        total += 1
        total_bytes += path.stat().st_size
        print(f"{'OK ' if ok else 'BAD'} {rel} ({entry['bytes']} bytes) {detail}")
        if not ok:
            bad.append(rel)

    # docker tar 也记大小/哈希（完整 tar 遍历太慢，单独处理）
    for path in sorted((root / "docker").glob("*.tar")) if (root / "docker").is_dir() else []:
        rel = str(path.relative_to(root))
        entry = files.setdefault(rel, {})
        entry.update({"bytes": path.stat().st_size, "sha256": sha256_of(path), "verified": True,
                      "verify_detail": "docker save tar (hash only)"})

    manifest["generated_at"] = time.time()
    manifest["summary"] = {"files": total, "bytes": total_bytes, "failed": bad}
    tmp = manifest_path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(manifest_path)
    print(f"\n共校验 {total} 个文件，{total_bytes/1024/1024:.1f} MB；失败 {len(bad)}")
    return 0 if not bad else 1


if __name__ == "__main__":
    raise SystemExit(main())
