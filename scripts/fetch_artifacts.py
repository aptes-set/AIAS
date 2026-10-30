#!/usr/bin/env python3
"""离线资产一次性抓取（P5 前置 / P4 漏洞补测用）。

为什么单独一个脚本：
- 本机到 GitHub / Docker Hub / PyPI 的直连时好时坏（实测 github.com 会 TLS EOF，
  换 VPN 后又正常）；所以把"要什么、从哪拿、怎么校验"固定下来，一次抓全、离线复用。
- 抓到的文件统一放 ``artifacts/``（不入库），并写 ``MANIFEST.json``（url/size/sha256），
  后续构建镜像或任务沙箱可以按清单校验后使用。

用法（在可联网的容器里跑，artifacts 目录挂进来）::

    docker run --rm --user 0:0 -v D:\\projects\\sentinel\\artifacts:/artifacts \\
        sentinel-x/ai-platform:4.0 python /scripts/fetch_artifacts.py --root /artifacts

分组（默认全开）：``--groups ghidra,tools,wheels,wordlists``；已存在且大小一致的文件会跳过。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

UA = {"User-Agent": "Mozilla/5.0 (compatible; sentinel-artifacts/1.0)"}


def log(msg: str) -> None:
    print(time.strftime("%H:%M:%S"), msg, flush=True)


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            block = fh.read(1024 * 1024)
            if not block:
                break
            h.update(block)
    return h.hexdigest()


def download(url: str, dest: Path, *, retries: int = 4, timeout: int = 90) -> Path:
    """可续传下载；先写 .part，成功后原子改名。"""
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    last_error = ""
    for attempt in range(1, retries + 1):
        have = part.stat().st_size if part.exists() else 0
        headers = dict(UA)
        if have:
            headers["Range"] = f"bytes={have}-"
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                mode = "ab" if have and resp.status == 206 else "wb"
                if mode == "wb":
                    have = 0
                with open(part, mode) as fh:
                    while True:
                        chunk = resp.read(1024 * 1024)
                        if not chunk:
                            break
                        fh.write(chunk)
                        have += len(chunk)
            part.replace(dest)
            return dest
        except Exception as exc:  # noqa: BLE001  网络抖动要重试
            last_error = f"{type(exc).__name__}: {exc}"
            log(f"  ! attempt {attempt}/{retries} {dest.name}: {last_error}")
            time.sleep(min(5 * attempt, 20))
    raise RuntimeError(f"download failed: {url} ({last_error})")


def latest_asset(repo: str, pattern: str) -> tuple[str, str]:
    """GitHub 'latest release' 的某个资产：走重定向 + expanded_assets，避开 API 限流。"""
    url = f"https://github.com/{repo}/releases/latest"
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=30) as resp:
        final = resp.geturl()
    tag = final.rstrip("/").split("/")[-1]
    frag_url = f"https://github.com/{repo}/releases/expanded_assets/{tag}"
    frag = urllib.request.urlopen(urllib.request.Request(frag_url, headers=UA), timeout=30).read().decode("utf-8", "replace")
    links = sorted(set(re.findall(r'href="(/' + re.escape(repo) + r'/releases/download/[^"]+)"', frag)))
    for link in links:
        name = link.rsplit("/", 1)[-1]
        if re.search(pattern, name):
            return "https://github.com" + link, tag
    raise RuntimeError(f"{repo}: no asset matching {pattern!r} in {tag} ({len(links)} links)")


GH_ASSETS = [
    # group, repo, asset regex, 目标子目录
    ("ghidra", "NationalSecurityAgency/ghidra", r"ghidra_.*_PUBLIC_.*\.zip$", "ghidra"),
    ("tools", "rizinorg/rizin", r"rizin-v[\d.]+-static-x86_64\.tar\.xz$", "tools/rizin"),
    ("tools", "foundry-rs/foundry", r"foundry_v[\d.]+_linux_amd64\.tar\.gz$", "tools/foundry"),
    ("tools", "skylot/jadx", r"jadx-[\d.]+\.zip$", "tools/jadx"),
    ("tools", "iBotPeaches/Apktool", r"apktool_[\d.]+\.jar$", "tools/apktool"),
    # P5 供应链 / 移动 / 取证补充
    ("extra", "gitleaks/gitleaks", r"gitleaks_[\d.]+_linux_x64\.tar\.gz$", "tools/gitleaks"),
    ("extra", "google/osv-scanner", r"osv-scanner_linux_amd64$", "tools/osv-scanner"),
    ("extra", "frida/frida", r"frida-server-[\d.]+-android-x86_64\.xz$", "tools/frida"),
]

DIRECT = [
    ("wordlists", "https://github.com/brannondorsey/naive-hashcat/releases/download/data/rockyou.txt", "wordlists/rockyou.txt"),
    ("tools", "https://codeload.github.com/projectdiscovery/nuclei-templates/zip/refs/heads/main", "tools/nuclei-templates.zip"),
    ("tools", "https://codeload.github.com/RsaCtfTool/RsaCtfTool/zip/refs/heads/master", "tools/RsaCtfTool.zip"),
    ("extra", "https://codeload.github.com/danielmiessler/SecLists/zip/refs/heads/master", "wordlists/SecLists.zip"),
    ("extra", "https://codeload.github.com/swisskyrepo/PayloadsAllTheThings/zip/refs/heads/master", "wordlists/PayloadsAllTheThings.zip"),
    # Ghidra 12.x 要求 JDK 25（21 会报 unsupported java version，实测）；存一份 Temurin 25 离线用
    ("jdk", "https://api.adoptium.net/v3/binary/latest/25/ga/linux/x64/jdk/hotspot/normal/eclipse?project=jdk",
     "jdk/temurin25-jdk-linux-x64.tar.gz"),
]

WHEEL_REQ = """\
pwntools
ropper
capstone
keystone-engine
unicorn
angr
z3-solver
frida-tools
volatility3
impacket
certipy-ad
bloodhound
slither-analyzer
web3
py-solc-x
eth-abi
semgrep
pycryptodome
requests
dnspython
scapy
python-nmap
"""

WHEEL_REQ_EXTRA = """\
awscli
boto3
scoutsuite
pacu
mythril
gmpy2
sympy
bandit
pip-audit
"""

DOCKER_IMAGES = [
    "kalilinux/kali-rolling:latest",
    "debian:bookworm-slim",
    "ubuntu:24.04",
]


def load_manifest(root: Path) -> dict:
    path = root / "MANIFEST.json"
    if path.is_file():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            pass
    return {"generated_at": time.time(), "files": {}}


def save_manifest(root: Path, manifest: dict) -> None:
    manifest["generated_at"] = time.time()
    path = root / "MANIFEST.json"
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)


def record(root: Path, manifest: dict, dest: Path, url: str) -> None:
    rel = str(dest.relative_to(root))
    manifest["files"][rel] = {
        "url": url,
        "bytes": dest.stat().st_size,
        "sha256": sha256_of(dest),
        "fetched_at": time.time(),
    }
    save_manifest(root, manifest)


def fetch_gh(root: Path, manifest: dict, groups: set[str]) -> None:
    for group, repo, pattern, subdir in GH_ASSETS:
        if group not in groups:
            continue
        try:
            url, tag = latest_asset(repo, pattern)
        except Exception as exc:  # noqa: BLE001
            log(f"[{repo}] 解析失败：{exc}")
            continue
        dest = root / subdir / url.rsplit("/", 1)[-1]
        if dest.is_file() and dest.stat().st_size > 0:
            log(f"[{repo}] 已存在 {dest.relative_to(root)} ({dest.stat().st_size} bytes)，跳过")
            continue
        log(f"[{repo}] {tag} -> {dest.relative_to(root)}")
        download(url, dest)
        record(root, manifest, dest, url)


def fetch_direct(root: Path, manifest: dict, groups: set[str]) -> None:
    for group, url, rel in DIRECT:
        if group not in groups:
            continue
        dest = root / rel
        if dest.is_file() and dest.stat().st_size > 0:
            log(f"[direct] 已存在 {rel}，跳过")
            continue
        log(f"[direct] {url}")
        download(url, dest)
        record(root, manifest, dest, url)


def _pip_download(req_text: str, dest: Path, label: str) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    req = dest / f"requirements-{label}.txt"
    req.write_text(req_text, encoding="utf-8")
    log(f"[wheels:{label}] pip download（首次可能几分钟）")
    cmd = [sys.executable, "-m", "pip", "download", "-r", str(req), "-d", str(dest),
           "--disable-pip-version-check", "--retries", "5", "--timeout", "60"]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        log(f"[wheels:{label}] pip download 失败（部分包可能没有当前平台 wheel）")
        log((proc.stderr or proc.stdout or "")[-1500:])
    else:
        log(f"[wheels:{label}] 完成：{len(list(dest.glob('*')))} 个文件")


def fetch_wheels(root: Path, groups: set[str]) -> None:
    wheels = root / "wheels"
    if "wheels" in groups:
        _pip_download(WHEEL_REQ, wheels, "base")
    if "wheels-extra" in groups:
        _pip_download(WHEEL_REQ_EXTRA, wheels, "extra")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", default="/artifacts")
    parser.add_argument("--groups", default="ghidra,tools,wheels,wordlists")
    args = parser.parse_args()

    root = Path(args.root)
    root.mkdir(parents=True, exist_ok=True)
    groups = {g.strip() for g in args.groups.split(",") if g.strip()}
    manifest = load_manifest(root)

    # 连通性预检：没有 VPN 时明确失败，不要假装在下载
    try:
        urllib.request.urlopen(urllib.request.Request("https://github.com", headers=UA), timeout=15).read(100)
        log("github.com 可达，开始抓取")
    except Exception as exc:  # noqa: BLE001
        log(f"无法访问 github.com（{type(exc).__name__}: {exc}）——请先开梯子再运行")
        return 2

    fetch_gh(root, manifest, groups)
    fetch_direct(root, manifest, groups)
    fetch_wheels(root, groups)
    log("抓取结束；清单见 MANIFEST.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
