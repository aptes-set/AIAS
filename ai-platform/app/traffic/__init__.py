"""S5.5-01 流量录制代理包（对齐 ARTEX ``traffic/``）。

四个模块各管一件事，互相只靠数据类耦合：

* :mod:`app.traffic.traffic_ca` —— 自签根 CA + 按 SNI 动态签 leaf 证书（带缓存、
  可 PEM 落盘复用），以及「只信本 CA」的校验上下文；
* :mod:`app.traffic.traffic_record` —— ``HttpExchange`` 录制模型、归一化（去时间戳/
  随机数）、同端点合并、按 task 隔离的 ``TrafficStore``（内存 + 可选 sqlite3）；
* :mod:`app.traffic.traffic_proxy` —— asyncio HTTP(S) 正向代理：明文转发、
  ``CONNECT`` 隧道、TLS MITM（Python 3.10 上手工 ``start_tls``）、上游异常回 502；
* :mod:`app.traffic.traffic_extract` —— 从录制推导 endpoint 资产（method + 归一化
  path + 参数位置/样例值），并 ``upsert`` 进 ``app.runtime.asset_graph.AssetGraph``，
  provenance 固定 ``task_source=traffic``。

最短可用路径::

    from app.runtime.asset_graph import AssetGraph
    from app.traffic import CertificateAuthority, TrafficProxy, TrafficStore

    ca = CertificateAuthority()
    store = TrafficStore()
    graph = AssetGraph()
    proxy = TrafficProxy(ca=ca, store=store, task_id=7, graph=graph, port=0)
    port = await proxy.start()          # 真实端口（port=0 时由内核分配）
    # 客户端把 http(s)_proxy 指到 127.0.0.1:port，并信任 ca.ca_cert_path
    ...
    await proxy.stop()
    store.list(7)                       # 录下来的交换
    endpoints_task7(graph)              # 已自动 upsert 的 endpoint 资产
"""

from .traffic_ca import CertificateAuthority, CertificateError, LeafCertificate
from .traffic_record import (
    CrossTaskAccessError,
    HttpExchange,
    TrafficStore,
    group_exchanges,
    normalize_query,
)
from .traffic_extract import (
    EndpointCandidate,
    TrafficAssetPublisher,
    derive_endpoints,
    endpoints_for_task,
    extract_params,
    publish_exchange,
    sync_task,
    upsert_endpoint,
)
from .traffic_proxy import ProxyConfig, ProxyError, TrafficProxy, UpstreamError

TASK_SOURCE = "traffic"

__all__ = [
    "CertificateAuthority",
    "CertificateError",
    "LeafCertificate",
    "HttpExchange",
    "TrafficStore",
    "CrossTaskAccessError",
    "group_exchanges",
    "normalize_query",
    "TrafficProxy",
    "ProxyConfig",
    "ProxyError",
    "UpstreamError",
    "EndpointCandidate",
    "TrafficAssetPublisher",
    "derive_endpoints",
    "extract_params",
    "upsert_endpoint",
    "publish_exchange",
    "sync_task",
    "endpoints_for_task",
    "TASK_SOURCE",
]


def build_stack(*, task_id: int = 1, graph=None, db_path: str | None = None, **proxy_kwargs):
    """一行组装 (ca, store, proxy)：脚本/工具入口用它，测试也是同一个组合。"""
    ca = CertificateAuthority()
    store = TrafficStore(db_path=db_path)
    proxy = TrafficProxy(ca=ca, store=store, task_id=task_id, graph=graph, **proxy_kwargs)
    return ca, store, proxy
