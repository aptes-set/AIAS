"""数据流图构建器（模块三：AI 黑盒数据流追踪）。

把捕获的浏览器请求构建为有向图，模拟"人脑追踪参数传递路径"：

  节点：页面（trigger_page）与接口（URL 路径）
  边  ：请求（含参数、响应摘要、状态码）

支持的查询（把渗透测试工程师的口头追问变成可计算操作）：
  - keyword_requests(keyword)：某个关键词/参数出现在哪些请求中；
  - endpoints_receiving_resource_ids()：哪些接口接收了资源型 ID；
  - keyword_flow(keyword)：参数从哪个页面出发、流经哪些接口（有向路径）。

最终经 to_ai_payload() 输出 AI 中台 /api/v1/analyze-dataflow 要求的
{nodes, requests, keywords} 结构，由 AI 推理越权风险与测试建议。
"""
from __future__ import annotations

import re
from collections import defaultdict
from typing import Any, Dict, List, Optional, Set
from urllib.parse import urlparse

from core.dataflow_capture import normalize_request
from utils.logger import get_logger

logger = get_logger(__name__)

# 资源型 ID 的常见参数名（与 AI 中台 extract-keywords 的类型标注口径一致）
_RESOURCE_ID_PARAM_HINTS = re.compile(
    r"(?i)(^|_)(id|uid|user_?id|order_?id|bill_?no|record_?id|account_?id|no|sn|code)$"
)
# 路径尾部的数字/UUID 段同样视为资源 ID
_PATH_ID_SEGMENT = re.compile(r"/\d{1,12}(/[?#].*)?$")
_UUID_SEGMENT = re.compile(
    r"/[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}(/[?#].*)?$"
)


class DataflowGraph:
    """有向数据流图：页面/接口节点 + 请求边，支持关键词与资源 ID 追踪"""

    def __init__(self, requests: Optional[List[Dict[str, Any]]] = None):
        # 统一规整请求（脱敏 + 参数提取），容忍调用方传入原始记录
        self.requests: List[Dict[str, Any]] = [normalize_request(r) for r in (requests or [])]
        self._nodes: Dict[str, Dict[str, Any]] = {}
        self._edges: List[Dict[str, Any]] = []
        self._build()

    # ------------------------------------------------------------------
    # 图构建
    # ------------------------------------------------------------------
    def _build(self) -> None:
        """节点 = 页面路径 + 接口路径；边 = 请求（source 页面 → target 接口）"""
        for req in self.requests:
            parsed = urlparse(req["url"])
            page = req.get("trigger_page") or parsed.path or "/"
            endpoint = parsed.path or "/"
            source = f"page:{page}"
            target = f"api:{req['method']} {endpoint}"
            self._add_node(source, "page", page)
            self._add_node(target, "endpoint", endpoint, method=req["method"])
            self._edges.append({
                "source": source,
                "target": target,
                "request_id": req["request_id"],
                "method": req["method"],
                "url": req["url"],
                "params": req.get("params") or {},
                "response_status": req.get("response_status", 0),
                "response_sample": (req.get("response_body_sample") or "")[:500],
            })

    def _add_node(self, node_id: str, kind: str, label: str, **extra: Any) -> None:
        if node_id not in self._nodes:
            self._nodes[node_id] = {"id": node_id, "type": kind, "label": label, **extra}

    # ------------------------------------------------------------------
    # 查询能力
    # ------------------------------------------------------------------
    def keyword_requests(self, keyword: str) -> List[Dict[str, Any]]:
        """关键词出现在哪些请求中（URL / 参数名 / 参数值 / 响应样例均参与匹配）"""
        kw = (keyword or "").lower()
        if not kw:
            return []
        hits: List[Dict[str, Any]] = []
        for req in self.requests:
            haystack = " ".join([
                req["url"],
                " ".join(f"{k}={v}" for k, v in (req.get("params") or {}).items()),
                req.get("response_body_sample") or "",
            ]).lower()
            if kw in haystack:
                hits.append(req)
        return hits

    def endpoints_receiving_resource_ids(self) -> List[Dict[str, Any]]:
        """哪些接口接收了资源型 ID（查询串参数名命中 / 路径尾部数字或 UUID 段）"""
        out: List[Dict[str, Any]] = []
        seen: Set[str] = set()
        for req in self.requests:
            parsed = urlparse(req["url"])
            endpoint = f"{req['method']} {parsed.path}"
            id_params = [k for k in (req.get("params") or {})
                         if _RESOURCE_ID_PARAM_HINTS.match(str(k))
                         or str(req["params"][k]).isdigit()]
            path_id = bool(_PATH_ID_SEGMENT.search(parsed.path) or _UUID_SEGMENT.search(parsed.path))
            if (id_params or path_id) and endpoint not in seen:
                seen.add(endpoint)
                out.append({
                    "endpoint": endpoint,
                    "id_params": id_params,
                    "path_resource_id": path_id,
                    "url": req["url"],
                    "trigger_page": req.get("trigger_page", ""),
                })
        return out

    def keyword_flow(self, keyword: str) -> List[Dict[str, Any]]:
        """关键词的数据流路径：从哪个页面出发（source）流经哪些接口（target）"""
        kw_hits = {r["request_id"] for r in self.keyword_requests(keyword)}
        flows: List[Dict[str, Any]] = []
        for edge in self._edges:
            if edge["request_id"] in kw_hits:
                flows.append({
                    "from": self._nodes.get(edge["source"], {}).get("label", edge["source"]),
                    "to": f"{edge['method']} {urlparse(edge['url']).path}",
                    "params": edge["params"],
                    "response_status": edge["response_status"],
                })
        return flows

    def stats(self) -> Dict[str, Any]:
        """图规模统计（页面数 / 接口数 / 请求数）"""
        pages = [n for n in self._nodes.values() if n["type"] == "page"]
        endpoints = [n for n in self._nodes.values() if n["type"] == "endpoint"]
        return {"pages": len(pages), "endpoints": len(endpoints),
                "requests": len(self.requests), "edges": len(self._edges)}

    # ------------------------------------------------------------------
    # AI 中台载荷
    # ------------------------------------------------------------------
    def to_ai_payload(self, keywords: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
        """输出 /api/v1/analyze-dataflow 请求体：{nodes, requests, keywords}"""
        return {
            "nodes": list(self._nodes.values()),
            "requests": [
                {
                    "request_id": r["request_id"],
                    "url": r["url"],
                    "method": r["method"],
                    "headers": r["headers"],
                    "params": r.get("params"),
                    "response_status": r["response_status"],
                    "response_body_sample": r.get("response_body_sample") or "",
                    "trigger_page": r.get("trigger_page") or "",
                    "source_node": r.get("trigger_page") or "",
                    "target_node": f"api:{r['method']} {urlparse(r['url']).path}",
                }
                for r in self.requests
            ],
            "keywords": keywords or [],
        }

    def summary(self) -> str:
        """人可读摘要（供日志 / 前端数据流分析标签页顶部展示）"""
        s = self.stats()
        endpoints = self.endpoints_receiving_resource_ids()
        lines = [f"数据流图：{s['pages']} 个页面 / {s['endpoints']} 个接口 / {s['requests']} 个请求",
                 f"接收资源型 ID 的接口 {len(endpoints)} 个：" +
                 ("、".join(e["endpoint"] for e in endpoints[:10]) or "无")]
        return "\n".join(lines)
