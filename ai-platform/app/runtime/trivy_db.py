"""N-20：trivy 漏洞库（db）自检 + 结果元数据。

背景：镜像里只装了 trivy 二进制、不带漏洞库；``trivy_scanner`` 运行时强制
``--skip-db-update``，所以 ``container_image_scan(target_type=image)`` 在没有 db 时
只能列层、给不出 CVE。以前这种"没库"会以 ``count=0``（= "0 漏洞"）的面目回到模型，
这是最危险的一类假信号：**缺库 ≠ 干净**。

本模块把"没有漏洞库"从"能力缺口"降级成"显式可检测"：

* :func:`db_state` —— 纯读盘自检：db 在哪、多大、多久没更新（mtime 口径）、是否过期；
* :func:`decorate` —— 把自检结论贴回扫描结果：
  - db 缺失 + 镜像扫描 → ``ok=false`` + ``error="tool_degraded"`` + 明确提示
    （``trivy image --download-db-only`` / 挂 volume），**绝不返回 "0 漏洞"**；
  - db 过期（mtime > ``TRIVY_DB_MAX_AGE_DAYS``，默认 7 天）→ 照常给结果，但带
    ``db_age_days`` + ``warning``；
  - ``fs`` / ``config`` 扫描不需要 db，只带 db 信息做可观测性。
* :func:`startup_check` —— 启动自检（幂等）：日志 + 落一份 state 文件，供运维/验收读取。

判据只看 ``db/trivy.db`` 这个真实文件（trivy 的 ``--cache-dir`` 语义：
``<cache-dir>/db/trivy.db`` + ``<cache-dir>/db/metadata.json``），不看环境变量"声称"。
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import threading
import time
from pathlib import Path
from typing import Any

import httpx

logger = logging.getLogger(__name__)

ENGINE_TOOLS_URL = os.getenv("ENGINE_TOOLS_URL", "http://engine-tools:8081").rstrip("/")
INTERNAL_TOKEN = os.getenv("INTERNAL_API_TOKEN", "")
DB_FILENAME = "trivy.db"
METADATA_FILENAME = "metadata.json"
MAX_AGE_DAYS = float(os.getenv("TRIVY_DB_MAX_AGE_DAYS", "7"))
STATE_FILE = os.getenv("TRIVY_DB_STATE_FILE", "data/trivy_db_state.json")
SCAN_TIMEOUT = float(os.getenv("TRIVY_SCAN_TIMEOUT", "300"))

#: 镜像内烘焙位置（engine/Dockerfile）+ 运行时 volume 覆盖位置 + trivy 默认位置。
#: 顺序 = 优先级：运维挂在 override 上的新库优先，其次是镜像内烘焙的那份。
CACHE_CANDIDATES = (
    os.getenv("TRIVY_CACHE_OVERRIDE", "/opt/trivy-db-override"),
    os.getenv("TRIVY_CACHE_DIR", "/app/.trivy-cache"),
    str(Path.home() / ".cache" / "trivy"),
    "/root/.cache/trivy",
    "/app/.trivy-cache",
)

HINT = (
    "trivy 漏洞库缺失：镜像扫描需要离线 db。修复方式二选一 —— "
    "(a) 在 engine 容器里跑 `trivy image --download-db-only`（库落到 "
    "`/app/.trivy-cache/db/trivy.db`）；"
    "(b) 把宿主上已下载好的目录挂到 TRIVY_CACHE_OVERRIDE（compose 的 "
    "`TRIVY_DB_OVERRIDE_DIR`）。db 未就绪前镜像扫描一律 tool_degraded，"
    "不会返回 `0 漏洞`。"
)

_STARTUP_LOCK = threading.Lock()
_STARTUP_DONE = False


# ---------------------------------------------------------------- 自检（纯读盘）


def cache_candidates() -> list[str]:
    seen: list[str] = []
    for item in CACHE_CANDIDATES:
        text = str(item or "").strip()
        if text and text not in seen:
            seen.append(text)
    return seen


def db_state(cache_dir: str | Path | None = None, *, now: float | None = None,
             max_age_days: float | None = None) -> dict[str, Any]:
    """检查漏洞库状态。返回结构化字典，永不抛异常。

    ``present`` 只认 ``<cache>/db/trivy.db`` 真实存在；``age_days`` 用 mtime 算
    （trivy 更新库会重写这个文件，mtime 就是"库有多旧"的最直接证据）。
    """
    limit = float(MAX_AGE_DAYS if max_age_days is None else max_age_days)
    stamp = time.time() if now is None else float(now)
    roots = [str(cache_dir)] if cache_dir else cache_candidates()
    checked: list[dict[str, Any]] = []
    for root in roots:
        db_path = Path(root) / "db" / DB_FILENAME
        meta_path = Path(root) / "db" / METADATA_FILENAME
        info: dict[str, Any] = {"cache_dir": root, "db_path": str(db_path),
                                "present": False}
        try:
            stat = db_path.stat()
        except OSError as exc:
            info["error"] = type(exc).__name__
            checked.append(info)
            continue
        age_seconds = max(0.0, stamp - stat.st_mtime)
        age_days = int(age_seconds // 86400)
        meta: dict[str, Any] = {}
        if meta_path.is_file():
            try:
                loaded = json.loads(meta_path.read_text(encoding="utf-8"))
                meta = loaded if isinstance(loaded, dict) else {}
            except (OSError, ValueError):
                meta = {}
        info.update({
            # 0 字节的 trivy.db 等于没库（下到一半被杀 / 挂载空目录）
            "present": int(stat.st_size) > 0,
            "empty": int(stat.st_size) == 0,
            "size_bytes": int(stat.st_size),
            "mtime": stat.st_mtime,
            "mtime_iso": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(stat.st_mtime)),
            "age_days": age_days,
            "age_hours": round(age_seconds / 3600, 1),
            "stale": age_days > limit,
            "metadata": {k: meta.get(k) for k in ("Version", "NextUpdate", "UpdatedAt")
                         if meta.get(k) is not None},
        })
        checked.append(info)
        if info["present"]:
            info["max_age_days"] = limit
            info["source"] = "override" if root == cache_candidates()[0] else "cache"
            return info
    best = next((item for item in checked if item.get("present")), None)
    out = best or (checked[0] if checked else {"cache_dir": "", "db_path": "",
                                               "present": False})
    out = dict(out)
    out.setdefault("present", False)
    out.update({
        "checks": checked,
        "max_age_days": limit,
        "reason": "trivy db 不存在（<cache-dir>/db/trivy.db 找不到）",
        "hint": HINT,
    })
    return out


def db_ready(cache_dir: str | Path | None = None) -> bool:
    return bool(db_state(cache_dir).get("present"))


def startup_check(*, force: bool = False, state_file: str | Path | None = None,
                  cache_dir: str | Path | None = None) -> dict[str, Any]:
    """启动自检（幂等）：db 缺失/过期都留痕；返回 db_state 并写 state 文件。"""
    global _STARTUP_DONE
    with _STARTUP_LOCK:
        if _STARTUP_DONE and not force:
            return db_state(cache_dir)
        state = db_state(cache_dir)
        if state.get("present"):
            level = logging.WARNING if state.get("stale") else logging.INFO
            logger.log(level, "trivy db 自检：present path=%s age=%sd stale=%s",
                       state.get("db_path"), state.get("age_days"), state.get("stale"))
        else:
            logger.warning("trivy db 自检：缺失（镜像扫描将 tool_degraded）。%s", HINT)
        payload = {"checked_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                   "pid": os.getpid(), "state": state}
        target = Path(state_file or STATE_FILE)
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(json.dumps(payload, ensure_ascii=False, indent=2),
                              encoding="utf-8")
        except OSError as exc:  # 自检落盘失败不影响主流程，但必须留痕
            logger.warning("trivy db 自检 state 落盘失败 %s: %s", target, exc)
        _STARTUP_DONE = True
        return state


# ---------------------------------------------------------------- 结果装饰


def _warning_for(state: dict[str, Any]) -> str:
    age = state.get("age_days")
    return (
        f"trivy 漏洞库已过期 {age} 天（阈值 {int(state.get('max_age_days') or MAX_AGE_DAYS)} 天，"
        f"mtime={state.get('mtime_iso')}）：结果可用但可能漏掉新 CVE，"
        "请更新 db（trivy image --download-db-only）"
    )


def decorate(result: dict[str, Any], *, target_type: str = "",
             cache_dir: str | Path | None = None) -> dict[str, Any]:
    """把 db 自检结论贴到扫描结果上。``target_type=image`` 时 db 是硬前提。"""
    state = db_state(cache_dir)
    out: dict[str, Any] = dict(result or {})
    kind = (target_type or str(out.get("target_type") or "") or "").lower()
    needs_db = kind in ("image", "container", "rootfs")
    count = int(out.get("count") or len(out.get("findings") or []))
    db_info = {
        "present": bool(state.get("present")),
        "path": state.get("db_path") or "",
        "cache_dir": state.get("cache_dir") or "",
        "age_days": state.get("age_days"),
        "stale": bool(state.get("stale")),
        "max_age_days": state.get("max_age_days"),
        "required": needs_db,
    }
    out["db"] = db_info
    out["db_age_days"] = state.get("age_days")

    if not state.get("present") and needs_db:
        out.update({
            "ok": False,
            "degraded": True,
            "error": "tool_degraded",
            "reason": "漏洞库缺失，无法给出 CVE；" + HINT,
            "warning": "db_missing",
            "findings": [],
            "count": 0,
            "cve_count": 0,
        })
        return out

    if out.get("error") and "not installed" in str(out.get("error")).lower():
        out.update({"ok": False, "degraded": True, "error": "tool_degraded",
                    "reason": f"trivy 二进制不可用：{out.get('error')}"})
        return out

    if state.get("stale"):
        out["warning"] = _warning_for(state)

    # 缺库/过期时"0 条发现"不能算干净：宁可 degraded，也不交假阴性
    if count == 0 and (not state.get("present") or state.get("stale")):
        out.update({
            "ok": False,
            "degraded": True,
            "error": "tool_degraded",
            "reason": (
                "无法确认 0 漏洞："
                + ("漏洞库缺失" if not state.get("present") else "漏洞库已过期 ")
                + "（缺库/过期时的空结果不算扫描结论）"
            ),
        })
        return out

    out.setdefault("ok", True)
    out.setdefault("degraded", False)
    if count:
        out["cve_count"] = sum(
            1 for item in (out.get("findings") or [])
            if str(item.get("id") or "").upper().startswith("CVE-")
        )
    return out


# ---------------------------------------------------------------- 扫描（走 engine-tools）


def _headers() -> dict[str, str]:
    return {"X-Internal-Token": INTERNAL_TOKEN} if INTERNAL_TOKEN else {}


def scan(target: str, *, target_type: str = "image", timeout: float | None = None,
         insecure: bool = False, cache_dir: str | Path | None = None,
         state_file: str | Path | None = None) -> dict[str, Any]:
    """经 engine-tools ``/internal/tool/trivy`` 扫一次，再 :func:`decorate`。

    db 缺失 + 镜像扫描时**不发请求**（省一次注定无意义的 300s），直接 degraded。
    """
    startup_check(cache_dir=cache_dir, state_file=state_file)
    body = {
        "target_type": (target_type or "image").lower(),
        "target": str(target or ""),
        "timeout": int(timeout or SCAN_TIMEOUT),
    }
    if body["target_type"] == "image" and insecure:
        body["insecure"] = True
    state = db_state(cache_dir)
    if body["target_type"] in ("image", "container", "rootfs") and not state.get("present"):
        return decorate({"error": "db_missing", "findings": [], "count": 0,
                         "target": target, "target_type": body["target_type"]},
                        target_type=body["target_type"], cache_dir=cache_dir)
    try:
        with httpx.Client(timeout=float(timeout or SCAN_TIMEOUT) + 10, trust_env=False) as client:
            resp = client.post(f"{ENGINE_TOOLS_URL}/internal/tool/trivy", json=body,
                               headers=_headers())
        payload = resp.json() if resp.content else {}
    except (httpx.HTTPError, ValueError) as exc:
        return decorate({"error": f"{type(exc).__name__}: {exc}", "findings": [], "count": 0,
                         "target": target, "target_type": body["target_type"],
                         "reason": "engine-tools 不可达"},
                        target_type=body["target_type"], cache_dir=cache_dir)
    payload = dict(payload or {})
    payload.setdefault("target", target)
    payload["target_type"] = body["target_type"]
    return decorate(payload, target_type=body["target_type"], cache_dir=cache_dir)


# ---------------------------------------------------------------- CLI


def _summary(payload: dict[str, Any]) -> dict[str, Any]:
    findings = payload.get("findings") or []
    return {
        "ok": payload.get("ok"),
        "degraded": payload.get("degraded"),
        "error": payload.get("error") or "",
        "reason": (payload.get("reason") or "")[:400],
        "warning": (payload.get("warning") or "")[:400],
        "count": payload.get("count"),
        "cve_count": payload.get("cve_count"),
        "by_severity": payload.get("by_severity") or {},
        "db": payload.get("db") or {},
        "db_age_days": payload.get("db_age_days"),
        "cves": [
            {"id": item.get("id"), "severity": item.get("severity"),
             "package": item.get("package"), "installed": item.get("installed") or item.get("installed_version")}
            for item in findings[:15]
        ],
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="trivy db 自检 / 镜像扫描（N-20）")
    ap.add_argument("--image", default="", help="镜像名，例如 node:14")
    ap.add_argument("--target-type", default="image")
    ap.add_argument("--cache-dir", default="")
    ap.add_argument("--timeout", type=float, default=SCAN_TIMEOUT)
    ap.add_argument("--state-only", action="store_true", help="只做自检，不扫描")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    cache = args.cache_dir or None

    if args.state_only or not args.image:
        state = startup_check(force=True, cache_dir=cache)
        print(json.dumps(state, ensure_ascii=False, indent=2, default=str))
        return 0 if state.get("present") else 3

    payload = scan(args.image, target_type=args.target_type, timeout=args.timeout, cache_dir=cache)
    summary = _summary(payload)
    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=2, default=str))
    else:
        print(f"image={args.image} ok={summary['ok']} degraded={summary['degraded']} "
              f"count={summary['count']} cve_count={summary['cve_count']} "
              f"severity={summary['by_severity']}")
        print(f"db={'present' if summary['db'].get('present') else 'MISSING'} "
              f"age_days={summary['db_age_days']} path={summary['db'].get('path')}")
        if summary["reason"]:
            print(f"reason={summary['reason']}")
        if summary["warning"]:
            print(f"warning={summary['warning']}")
        for item in summary["cves"][:10]:
            print(f"  - {item['id']} {item['severity']} {item['package']} {item['installed']}")
    return 0 if payload.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
