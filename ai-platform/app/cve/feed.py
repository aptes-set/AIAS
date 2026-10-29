"""NVD 2.0 数据源读取（CP-7.1）。

支持两种本地文件：
- CVE feed：``nvdcve-2.0-YYYY.json.gz``（含 ``vulnerabilities`` 数组）
- CPE 字典：``nvdcpe-2.0-chunk-XXXXX.json``（含 ``products`` 数组）

同时提供把 NVD 原始记录压平成入库结构的小函数，便于 store 层与单测复用。
"""

from __future__ import annotations

import gzip
import json
import os
from typing import Iterable, Iterator


def open_text(path: str):
    """按扩展名打开 .gz 或普通 JSON（返回文本文件对象）。"""
    if path.endswith(".gz"):
        return gzip.open(path, "rt", encoding="utf-8")
    return open(path, "r", encoding="utf-8")


def load_json(path: str) -> dict:
    """整文件读取（NVD 单文件最大 ~500MB，构建脚本在宿主执行，内存可控）。"""
    with open_text(path) as fh:
        return json.load(fh)


def iter_cve_records(path: str) -> Iterator[dict]:
    """迭代 CVE feed 中的单条 vulnerability。"""
    data = load_json(path)
    for item in data.get("vulnerabilities") or []:
        cve = item.get("cve") if isinstance(item, dict) else None
        if isinstance(cve, dict) and cve.get("id"):
            yield cve


def iter_cpe_products(path: str) -> Iterator[dict]:
    """迭代 CPE 字典中的单个 product。"""
    data = load_json(path)
    for item in data.get("products") or []:
        cpe = item.get("cpe") if isinstance(item, dict) else None
        if isinstance(cpe, dict) and cpe.get("cpeName"):
            yield cpe


def list_feed_files(directory: str) -> list[str]:
    """列出目录下的 CVE feed（排除 .meta / .part）。"""
    if not os.path.isdir(directory):
        return []
    out = []
    for name in sorted(os.listdir(directory)):
        if not name.endswith(".json.gz"):
            continue
        out.append(os.path.join(directory, name))
    return out


def list_cpe_chunk_files(directory: str) -> list[str]:
    """列出 CPE 字典分块（支持传入解包目录或其 chunks 子目录）。"""
    if not os.path.isdir(directory):
        return []
    candidates = [directory]
    chunks = os.path.join(directory, "nvdcpe-2.0-chunks")
    if os.path.isdir(chunks):
        candidates.insert(0, chunks)
    out: list[str] = []
    for root in candidates:
        for name in sorted(os.listdir(root)):
            if name.startswith("nvdcpe-2.0-chunk-") and name.endswith(".json"):
                out.append(os.path.join(root, name))
        if out:
            break
    return out


# ---------------------------------------------------------------------------
# 记录压平
# ---------------------------------------------------------------------------

def pick_description(cve: dict) -> str:
    descs = cve.get("descriptions") or []
    for d in descs:
        if d.get("lang") == "en":
            return (d.get("value") or "").strip()
    return (descs[0].get("value") if descs else "") or ""


def _metric_score(metrics: dict) -> tuple[float | None, str | None, str]:
    """取 CVSS 分数。优先 v3.1 > v4.0 > v3.0 > v2。返回 (score, severity, version)。"""
    for key, ver in (
        ("cvssMetricV31", "3.1"),
        ("cvssMetricV40", "4.0"),
        ("cvssMetricV30", "3.0"),
        ("cvssMetricV2", "2.0"),
    ):
        items = metrics.get(key) or []
        if not items:
            continue
        # 优先 Primary
        items = sorted(items, key=lambda m: 0 if m.get("type") == "Primary" else 1)
        for item in items:
            data = item.get("cvssData") or {}
            score = data.get("baseScore")
            if score is None:
                continue
            severity = data.get("baseSeverity") or item.get("baseSeverity")
            return float(score), (severity or "").upper() or None, ver
    return None, None, ""


def pick_cvss(cve: dict) -> tuple[float | None, str | None, str]:
    return _metric_score(cve.get("metrics") or {})


def pick_cwes(cve: dict) -> list[str]:
    out: list[str] = []
    for w in cve.get("weaknesses") or []:
        for d in w.get("description") or []:
            v = (d.get("value") or "").strip()
            if v.upper().startswith("CWE-") and v not in out:
                out.append(v.upper())
    return out


def iter_cpe_matches(cve: dict) -> Iterator[dict]:
    """展开 configurations[].nodes[].cpeMatch[]（只保留 vulnerable=true 的条目）。"""
    for conf in cve.get("configurations") or []:
        for node in conf.get("nodes") or []:
            for m in node.get("cpeMatch") or []:
                criteria = (m.get("criteria") or "").strip()
                if not criteria:
                    continue
                if m.get("vulnerable") is False:
                    continue
                yield {
                    "criteria": criteria,
                    "vulnerable": 1 if m.get("vulnerable") else 0,
                    "version_start_including": m.get("versionStartIncluding"),
                    "version_start_excluding": m.get("versionStartExcluding"),
                    "version_end_including": m.get("versionEndIncluding"),
                    "version_end_excluding": m.get("versionEndExcluding"),
                    "match_criteria_id": m.get("matchCriteriaId"),
                }


def flatten_cve(cve: dict) -> dict:
    score, severity, cvss_version = pick_cvss(cve)
    return {
        "cve_id": cve.get("id"),
        "published": cve.get("published"),
        "last_modified": cve.get("lastModified"),
        "status": cve.get("vulnStatus"),
        "description": pick_description(cve),
        "cvss_score": score,
        "cvss_severity": severity,
        "cvss_version": cvss_version,
        "cwe": ",".join(pick_cwes(cve)),
    }
