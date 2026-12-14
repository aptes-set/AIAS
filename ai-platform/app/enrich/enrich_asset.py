"""S5.5-02 · 资产补全编排（enrich）：DNS → 探测 → favicon → 技术栈 → 回写资产图。

一段补全的四个动作，顺序是有原因的：

1. **DNS 先跑**：先知道这个名字解析到哪个 IP，后面的探测才有"打的是谁"的落点；
   A/AAAA/CNAME/TXT/MX 分型落成 ``subdomain`` 行（自然键含 ``record_type``），主行
   ``record_value`` 收全量记录值——一个域名"解析成什么"从此是图里的事实。
2. **HTTP 探测**：状态码 / 标题 / Content-Length / ``Server`` / TLS CN 直接写
   ``http_service`` 行；``page_title`` 常常就是"这是哪套业务系统"的第一条线索。
3. **favicon mmh3**：一套前端一个指纹。同图里两个 URL 拿到同一指纹，就是"同一套系统
   挂了两个域名"，归并靠它。
4. **技术栈**：推断结果落 ``technologies[]``，证据落 ``extra["enrich"]["tech_evidence"]``
   ——报告里"为什么判它是 ThinkPHP"要能一句话说清。

**失败不毁数据**：任何一段失败都只记 ``extra["enrich_error"]``，已探测成功的字段保留，
没探测成功的字段**保持原值**（绝不置空）——补全的职责是"多知道一点"，不是"清空旧认知"。
编排层永不向上抛网络异常：一个站点打不开不该中断这一批资产。

全部 I/O 可注入：``resolver``（假 resolver）与 ``client``（127.0.0.1 / MockTransport），
测试零外网。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Iterable, Mapping, Sequence

from app.enrich.enrich_dns import (
    C_SEGMENT_DEFAULT_LIMIT,
    RECORD_TYPES,
    STATUS_EMPTY,
    STATUS_NXDOMAIN,
    STATUS_SKIPPED,
    STATUS_TIMEOUT,
    DnsResolution,
    c_segment_peers,
    dns_summary,
    resolve as resolve_dns,
)
from app.enrich.enrich_mmh3 import favicon_mmh3
from app.enrich.enrich_probe import (
    DEFAULT_TIMEOUT as PROBE_DEFAULT_TIMEOUT,
    ProbeResult,
    fetch_favicon,
    probe_http,
    tech_evidence,
    tech_names,
)
from app.runtime.asset_graph import Asset, AssetGraph, is_ip, parse_url_parts

__all__ = [
    "OUTCOME_OK", "OUTCOME_PARTIAL", "OUTCOME_FAILED", "OUTCOME_SKIPPED",
    "EnrichOutcome", "enrich_asset", "enrich_assets", "enrich_graph",
]

OUTCOME_OK = "ok"
OUTCOME_PARTIAL = "partial"
OUTCOME_FAILED = "failed"
OUTCOME_SKIPPED = "skipped"

# 一次补全会写的四个字段（报告与测试都以这四列为准）。
ENRICHED_FIELDS = ("record_value", "last_seen", "technologies", "favicon_mmh3")
_DEFAULT_PORTS = {"http": 80, "https": 443}


def _stamp(now: Any = None) -> str:
    """UTC、秒精度、带 ``Z`` 的时间戳（与 ``AssetGraph`` 的 ``last_seen`` 同格式）。"""
    if now is None:
        moment = datetime.now(timezone.utc)
    elif isinstance(now, datetime):
        moment = now if now.tzinfo is not None else now.replace(tzinfo=timezone.utc)
    elif isinstance(now, (int, float)):
        moment = datetime.fromtimestamp(float(now), tz=timezone.utc)
    else:
        return str(now)
    return moment.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _dedupe(items: Iterable[str]) -> list[str]:
    out: list[str] = []
    for item in items or ():
        text = str(item or "").strip()
        if text and text not in out:
            out.append(text)
    return out


def _host_of(asset: Asset) -> str:
    """补全的主机名：``domain`` → ``ip`` → URL 里的 host（三层都空就没得补）。"""
    if not isinstance(asset, Asset):
        return ""
    if asset.domain:
        return str(asset.domain).strip().lower()
    if asset.ip:
        return str(asset.ip).strip()
    if asset.url:
        return str(parse_url_parts(asset.url)[0] or "").strip().lower()
    return ""


def _probe_url(asset: Asset, host: str) -> str:
    """要探测的 URL：资产自带 URL 优先；否则按 service_name/port 拼一个（http 兜底）。"""
    url = str(getattr(asset, "url", "") or "").strip()
    if url:
        return url
    if not host:
        return ""
    scheme = str(getattr(asset, "service_name", "") or "").strip().lower()
    if scheme not in _DEFAULT_PORTS:
        scheme = "http"
    port = getattr(asset, "port", None)
    suffix = ""
    if isinstance(port, int) and port > 0 and port != _DEFAULT_PORTS[scheme]:
        suffix = f":{port}"
    return f"{scheme}://{host}{suffix}"


@dataclass
class EnrichOutcome:
    """一次补全的结果（成功/部分成功/失败都说清，不靠异常表达）。"""

    asset_id: int = 0
    asset_ref: str = ""
    status: str = OUTCOME_FAILED
    url: str = ""
    host: str = ""
    dns_status: str = ""
    probe_status: str = ""
    service_asset_id: int | None = None
    favicon_mmh3: int | None = None
    technologies: list[str] = field(default_factory=list)
    record_values: list[str] = field(default_factory=list)
    c_segment: list[str] = field(default_factory=list)
    last_seen: str = ""
    updated: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.status == OUTCOME_OK

    def as_dict(self) -> dict[str, Any]:
        return {
            "asset_id": self.asset_id, "asset_ref": self.asset_ref, "status": self.status,
            "url": self.url, "host": self.host, "dns_status": self.dns_status,
            "probe_status": self.probe_status, "service_asset_id": self.service_asset_id,
            "favicon_mmh3": self.favicon_mmh3, "technologies": list(self.technologies),
            "record_values": list(self.record_values), "c_segment": list(self.c_segment),
            "last_seen": self.last_seen, "updated": list(self.updated),
            "errors": list(self.errors),
        }


def _write_dns(graph: AssetGraph, host: str, resolution: DnsResolution, target: Asset,
               *, task_id: int | None, src: Mapping[str, Any]) -> list[str]:
    """DNS 结果落库：每种类型一行 ``subdomain``（自然键含 record_type），主行收全量值。"""
    updated: list[str] = []
    for record_type in RECORD_TYPES:
        values = resolution.values(record_type)
        if not values:
            continue
        graph.upsert_subdomain(host, record_type=record_type, record_value=values,
                               task_id=task_id, src=src)
        updated.append(f"record_value[{record_type}]")
    merged = _dedupe([*target.record_value, *resolution.values()])
    if merged and merged != list(target.record_value):
        target.record_value = merged
        updated.append("record_value")
    return updated


def _write_probe(graph: AssetGraph, target: Asset, probe: ProbeResult, favicon: int | None,
                 *, task_id: int | None, src: Mapping[str, Any]) -> tuple[int, list[str]]:
    """探测结果落库：``http_service`` 行承载 status/length/title/tech/favicon，主行同步镜像。"""
    updated: list[str] = []
    tech = tech_names(probe.tech)
    url = probe.final_url or probe.url
    service_id = graph.upsert_http_service(
        url,
        technologies=tech,
        status_code=probe.status_code,
        content_length=probe.content_length,
        page_title=probe.page_title,
        favicon_mmh3=str(favicon) if favicon is not None else "",
        task_id=task_id,
        src=src,
    )
    if service_id != target.id:
        merged = _dedupe([*target.technologies, *tech])
        if merged != list(target.technologies):
            target.technologies = merged
            updated.append("technologies")
        if favicon is not None and target.favicon_mmh3 != str(favicon):
            target.favicon_mmh3 = str(favicon)
            updated.append("favicon_mmh3")
    else:
        if tech:
            updated.append("technologies")
        if favicon is not None:
            updated.append("favicon_mmh3")
    return service_id, updated


def enrich_asset(asset: Asset | int, graph: AssetGraph, enable_c_segment: bool = False,
                 now: Any = None, *, resolver: Any = None, client: Any = None,
                 timeout: float | None = None, task_id: int | None = None,
                 c_segment_limit: int = C_SEGMENT_DEFAULT_LIMIT) -> EnrichOutcome:
    """补全一条资产并回写资产图，返回 ``EnrichOutcome``（不抛网络异常）。

    ``asset`` 可以是 ``Asset`` 对象或 ``asset_id``（批量时更常用 id）。``now`` 用来钉住
    ``last_seen``，测试与回放因此可复现。``enable_c_segment`` 默认关闭——开着也只生成
    同 /24 候选样本，不发起连接。
    """
    target = graph.get(int(asset)) if isinstance(asset, (int, str)) and not isinstance(
        asset, Asset) else asset
    if not isinstance(target, Asset):
        return EnrichOutcome(status=OUTCOME_FAILED, errors=["asset not found"])

    stamp = _stamp(now)
    dns_timeout = float(timeout or PROBE_DEFAULT_TIMEOUT)
    host = _host_of(target)
    outcome = EnrichOutcome(asset_id=int(target.id), asset_ref=target.ref(),
                            host=host, url=_probe_url(target, host), last_seen=stamp)
    original = {
        "record_value": list(target.record_value),
        "technologies": list(target.technologies),
        "favicon_mmh3": target.favicon_mmh3,
        "last_seen": target.last_seen,
    }
    dns_ok = probe_ok = False

    # ---------------- 1. DNS ----------------
    resolution: DnsResolution | None = None
    if host and not is_ip(host):
        try:
            resolution = resolve_dns(host, resolver=resolver, timeout=dns_timeout)
        except Exception as exc:  # 解析器内部错也要折成状态
            outcome.errors.append(f"dns: {type(exc).__name__}: {exc}")
        if resolution is not None:
            outcome.dns_status = resolution.status
            if resolution.has_records:
                try:
                    target = graph.get(int(target.id)) or target
                    outcome.updated.extend(_write_dns(
                        graph, host, resolution, target, task_id=task_id,
                        src={"tool": "enrich", "stage": "dns", "task": task_id,
                             "summary": dns_summary(resolution)}))
                    target = graph.get(int(target.id)) or target
                    dns_ok = True
                except Exception as exc:
                    outcome.errors.append(f"dns-write: {type(exc).__name__}: {exc}")
            elif resolution.status in (STATUS_TIMEOUT, STATUS_NXDOMAIN):
                outcome.errors.append(f"dns:{resolution.status}")
    else:
        outcome.dns_status = STATUS_SKIPPED

    # ---------------- 2. HTTP 探测 ----------------
    probe: ProbeResult | None = None
    if outcome.url:
        try:
            probe = probe_http(outcome.url, client=client, timeout=dns_timeout)
        except Exception as exc:
            probe = ProbeResult(url=outcome.url, error=f"{type(exc).__name__}: {exc}")
        outcome.probe_status = "ok" if probe.ok else "error"
        if not probe.ok and probe.error:
            outcome.errors.append(f"probe: {probe.error}")
        if not probe.server and probe.ok is False and not probe.error:
            outcome.errors.append("probe: empty result")

    # ---------------- 3. favicon + 4. 技术栈 ----------------
    favicon: int | None = None
    if probe is not None and probe.ok:
        raw = b""
        try:
            raw = fetch_favicon(probe.final_url or probe.url, client=client, timeout=dns_timeout)
        except Exception as exc:
            outcome.errors.append(f"favicon: {type(exc).__name__}: {exc}")
        if raw:
            favicon = favicon_mmh3(raw)
        outcome.favicon_mmh3 = favicon
        outcome.technologies = tech_names(probe.tech)
        try:
            service_id, mirror = _write_probe(
                graph, target, probe, favicon, task_id=task_id,
                src={"tool": "enrich", "stage": "probe", "task": task_id,
                     "summary": (f"probe {probe.status_code} {probe.page_title[:40]} "
                                 f"tech={','.join(outcome.technologies) or '-'}")})
            outcome.service_asset_id = service_id
            outcome.updated.extend(mirror)
            probe_ok = True
            target = graph.get(int(target.id)) or target
        except Exception as exc:
            outcome.errors.append(f"probe-write: {type(exc).__name__}: {exc}")

    # ---------------- 5. C 段扩展（默认关；只出样本不扫描） ----------------
    if enable_c_segment and is_ip(host):
        outcome.c_segment = c_segment_peers(host, limit=c_segment_limit)

    # ---------------- 6. 回写与失败保护 ----------------
    target = graph.get(int(target.id)) or target
    if probe_ok or dns_ok:
        target.last_seen = stamp
        outcome.last_seen = target.last_seen
    if not probe_ok:
        # 探测没成功：技术栈与指纹保持原值（绝不置空），只记错误。
        target.technologies = original["technologies"]
        target.favicon_mmh3 = original["favicon_mmh3"]
    if not dns_ok:
        target.record_value = original["record_value"]
    if probe_ok and probe is not None:
        extra = dict(target.extra or {})
        extra["enrich"] = {
            "at": stamp, "url": probe.final_url or probe.url,
            "status_code": probe.status_code, "server": probe.server,
            "tls_cn": probe.tls_cn, "tech_evidence": tech_evidence(probe.tech),
        }
        target.extra = extra
    if outcome.errors:
        extra = dict(target.extra or {})
        extra["enrich_error"] = {"at": stamp, "errors": list(outcome.errors),
                                 "dns": outcome.dns_status, "probe": outcome.probe_status}
        target.extra = extra
    elif "enrich_error" in (target.extra or {}):
        extra = dict(target.extra or {})
        extra.pop("enrich_error", None)
        target.extra = extra
    if not (probe_ok or dns_ok):
        target.last_seen = original["last_seen"]
        outcome.last_seen = target.last_seen

    outcome.record_values = list(target.record_value)
    outcome.updated = _dedupe(outcome.updated)
    for name in ENRICHED_FIELDS:
        if name == "technologies":
            changed = list(target.technologies) != original["technologies"]
        elif name == "record_value":
            changed = list(target.record_value) != original["record_value"]
        else:
            changed = getattr(target, name) != original[name]
        if changed and name not in outcome.updated:
            outcome.updated.append(name)

    if probe_ok and (dns_ok or outcome.dns_status in (STATUS_SKIPPED, STATUS_EMPTY)):
        outcome.status = OUTCOME_OK
    elif probe_ok or dns_ok:
        outcome.status = OUTCOME_PARTIAL
    else:
        outcome.status = OUTCOME_FAILED
    return outcome


def enrich_assets(assets: Iterable[Asset | int], graph: AssetGraph,
                  enable_c_segment: bool = False, now: Any = None, *,
                  resolver: Any = None, client: Any = None, timeout: float | None = None,
                  task_id: int | None = None,
                  c_segment_limit: int = C_SEGMENT_DEFAULT_LIMIT) -> list[EnrichOutcome]:
    """批量补全：逐条隔离，单条炸掉不影响后面的资产。"""
    results: list[EnrichOutcome] = []
    for item in assets or ():
        try:
            results.append(enrich_asset(item, graph, enable_c_segment, now, resolver=resolver,
                                        client=client, timeout=timeout, task_id=task_id,
                                        c_segment_limit=c_segment_limit))
        except Exception as exc:  # 兜底：编排层对外永不抛
            aid = int(item) if isinstance(item, (int, str)) and not isinstance(item, Asset) else 0
            results.append(EnrichOutcome(asset_id=aid, status=OUTCOME_FAILED,
                                         errors=[f"enrich: {type(exc).__name__}: {exc}"]))
    if now is not None:
        # 批量里后面的资产 upsert 同 URL 服务行会把 last_seen 刷成图时钟；显式给了 now
        # 就以 now 为准（回放/测试要可复现），失败资产不在此列。
        stamp = _stamp(now)
        for outcome in results:
            if outcome.status in (OUTCOME_OK, OUTCOME_PARTIAL) and outcome.asset_id:
                asset = graph.get(int(outcome.asset_id))
                if asset is not None:
                    asset.last_seen = stamp
                    outcome.last_seen = stamp
    return results


def enrich_graph(graph: AssetGraph, *, types: Sequence[str] = ("http_service", "subdomain",
                                                               "ip"),
                 enable_c_segment: bool = False, now: Any = None, resolver: Any = None,
                 client: Any = None, timeout: float | None = None,
                 limit: int | None = None) -> dict[str, Any]:
    """整图补全一遍（"跑一次补齐"的入口）。

    返回 ``{"assets": n, "ok": n, "partial": n, "failed": n, "outcomes": [...]}``——
    数字是给验收看的，``outcomes`` 是给复盘看的。
    """
    picked: list[Asset] = []
    for asset in graph.iter_assets():
        if types and asset.type not in types:
            continue
        picked.append(asset)
        if limit is not None and len(picked) >= int(limit):
            break
    outcomes = enrich_assets(picked, graph, enable_c_segment, now, resolver=resolver,
                             client=client, timeout=timeout)
    summary = {"assets": len(outcomes), "ok": 0, "partial": 0, "failed": 0, "skipped": 0,
               "outcomes": [o.as_dict() for o in outcomes]}
    for outcome in outcomes:
        summary[outcome.status if outcome.status in summary else "failed"] += 1
    return summary
