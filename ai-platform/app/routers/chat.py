"""POST /api/v1/chat —— RAG 知识库问答（含 ``@`` 引用快照与附件上传）。

BYOK：请求头 X-User-Provider / X-User-Api-Key / X-User-Model / X-User-Base-Url
由 backend 转发时注入；未提供时回落到服务端 env 全局凭据。

A8-01/S8-06 起本路由多了三件事，且**只增不改**原有 ``POST /api/v1/chat`` 行为：

* ``POST /api/v1/chat``：请求里带 ``@[漏洞#123 登录绕过]`` 这类 token 时，先用
  :mod:`app.sidequestion.chat_mentions` 解析 + 把引用快照**追加**在问题后面再交给
  ``answer``。没有 token 时 ``question`` 逐字不变（回归口径）。
  解析不到（默认 registry 是空的）→ 400 + 稳定 code，**绝不静默丢掉引用**。
* ``GET /api/v1/chat/mentions``：按 kind 搜索引用候选，返回 ``{"items": [...]}``。
  未知 kind → 400；该 kind 没注册 searcher → 200 + 空列表（不是 500）。
* ``POST /api/v1/chat/upload``：raw body（``await request.body()``）+ ``X-Filename``
  头落盘，返回 ``{"attachments": [...]}``。**不引入 python-multipart**。
  非法 scope/id/文件名 → 400；超过单文件/累计配额 → 413。

落盘根目录：``AIAS_CHAT_UPLOAD_DIR``，未设置时用 ``data/chat_uploads``。
"""
from __future__ import annotations

import logging
import os
import threading
from pathlib import Path
from typing import Any, Callable, Iterable

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field

from app.services.chat import answer
from app.providers.context import UserCredentials, use as use_user_creds
from app.sidequestion import chat_mentions, chat_upload

router = APIRouter()

logger = logging.getLogger(__name__)

#: 上传根目录的环境变量名与默认值（相对当前工作目录）。
CHAT_UPLOAD_DIR_ENV = "AIAS_CHAT_UPLOAD_DIR"
DEFAULT_CHAT_UPLOAD_DIR = os.path.join("data", "chat_uploads")

#: 配额的环境变量（可选；不设就用 chat_upload 模块默认的 128MiB / 256MiB）。
CHAT_UPLOAD_MAX_BYTES_ENV = "AIAS_CHAT_UPLOAD_MAX_BYTES"
CHAT_UPLOAD_TOTAL_BYTES_ENV = "AIAS_CHAT_UPLOAD_TOTAL_BYTES"


# ---------------------------------------------------------------- 提及注册表
#
# 默认 registry 不是空表：资产类引用走进程内 AssetGraph，finding/company 走各自的
# 只读查询（每次打开连接、查完即关；坏库/空库都按"查不到"处理，不抛 500）。
# 仍保留 register_mention / set_mention_registry 给测试与租户级数据源注入。
_MENTION_LOCK = threading.RLock()


def _asset_kind_matches(kind: str, asset: Any) -> bool:
    if kind == "asset":
        return True
    allowed = {
        "endpoint": {"endpoint"},
        "ip": {"ip"},
        "app": {"app"},
        "root_domain": {"root_domain"},
        "subdomain": {"subdomain"},
        "service": {"http_service", "other_service"},
    }.get(kind, set())
    return str(getattr(asset, "type", "") or "") in allowed


def _asset_name(asset: Any) -> str:
    for attr in ("page_title", "url", "domain", "app_name", "service_name", "ip"):
        value = str(getattr(asset, attr, "") or "").strip()
        if value:
            return value
    ref = getattr(asset, "ref", None)
    if callable(ref):
        try:
            return str(ref())
        except Exception:  # noqa: BLE001 - 展示名失败不影响解析
            pass
    return f"asset#{getattr(asset, 'id', '')}"


def _asset_resolver(kind: str, ref: chat_mentions.ChatMentionRef) -> Any | None:
    from app.runtime.asset_service import get_asset_graph

    try:
        asset = get_asset_graph().get(int(ref.id))
    except Exception as exc:  # noqa: BLE001 - 图不可用时按"查不到"返回
        logger.warning("chat mention asset lookup failed: %s", exc)
        return None
    if asset is None or not _asset_kind_matches(kind, asset):
        return None
    data = asset.as_dict() if hasattr(asset, "as_dict") else {"id": asset.id}
    if getattr(asset, "company_id", None):
        data["company_id"] = asset.company_id
    return {"asset": data, "ref": kind}


def _asset_search(kind: str, q: str, limit: int) -> list[dict[str, Any]]:
    from app.runtime.asset_service import get_asset_graph

    needle = str(q or "").strip().lower()
    out: list[dict[str, Any]] = []
    try:
        assets = get_asset_graph().iter_assets()
    except Exception as exc:  # noqa: BLE001
        logger.warning("chat mention asset search failed: %s", exc)
        return out
    for asset in assets:
        if not _asset_kind_matches(kind, asset):
            continue
        name = _asset_name(asset)
        haystack = " ".join((name, str(getattr(asset, "ref", lambda: "")() or ""),
                             str(getattr(asset, "url", "") or ""),
                             str(getattr(asset, "domain", "") or ""))).lower()
        if needle and needle not in haystack:
            continue
        out.append({"id": int(getattr(asset, "id", 0) or 0), "name": name})
        if len(out) >= limit:
            break
    return out


def _finding_resolver(ref: chat_mentions.ChatMentionRef) -> Any | None:
    try:
        from app.findings.service import FindingsService

        service = FindingsService.open()
        try:
            finding = service.get(int(ref.id))
            return {"finding": finding.to_dict()} if finding is not None else None
        finally:
            service.close()
    except Exception as exc:  # noqa: BLE001 - 空库/未迁移库按查不到处理
        logger.info("chat mention finding lookup unavailable: %s", exc)
        return None


def _finding_search(kind: str, q: str, limit: int) -> list[dict[str, Any]]:
    try:
        from app.findings.models import FindingFilter
        from app.findings.service import FindingsService

        service = FindingsService.open()
        try:
            rows, _ = service.list_page(FindingFilter(q=(q or None), page=1, page_size=limit))
            return [{"id": int(row.id), "name": str(row.title or row.vulnclass or f"finding#{row.id}")}
                    for row in rows]
        finally:
            service.close()
    except Exception as exc:  # noqa: BLE001
        logger.info("chat mention finding search unavailable: %s", exc)
        return []


def _company_resolver(ref: chat_mentions.ChatMentionRef) -> Any | None:
    try:
        from app.company.store import CompanyStore
        from app.db import open_db

        conn = open_db()
        try:
            store = CompanyStore(conn)
            company = store.get_company(int(ref.id))
            if company is None:
                return None
            scope = store.get_scope(int(ref.id))
            return {"company": company.to_dict(),
                    "scope": [rule.to_dict() for rule in scope]}
        finally:
            with_close = getattr(conn, "close", None)
            if callable(with_close):
                with_close()
    except Exception as exc:  # noqa: BLE001
        logger.info("chat mention company lookup unavailable: %s", exc)
        return None


def _company_search(kind: str, q: str, limit: int) -> list[dict[str, Any]]:
    try:
        from app.company.store import CompanyStore
        from app.db import open_db

        conn = open_db()
        try:
            needle = str(q or "").strip().lower()
            rows = CompanyStore(conn).list_companies()
            out = [{"id": int(row.company.id), "name": str(row.company.name)}
                   for row in rows if not needle or needle in str(row.company.name).lower()]
            return out[:limit]
        finally:
            with_close = getattr(conn, "close", None)
            if callable(with_close):
                with_close()
    except Exception as exc:  # noqa: BLE001
        logger.info("chat mention company search unavailable: %s", exc)
        return []


def _default_mention_registry() -> chat_mentions.MentionRegistry:
    registry = chat_mentions.default_mention_registry()
    for kind in ("asset", "endpoint", "ip", "app", "root_domain", "subdomain", "service"):
        registry.register(kind, resolver=lambda ref, _kind=kind: _asset_resolver(_kind, ref),
                          searcher=lambda _kind, q, limit, _k=kind: _asset_search(_k, q, limit))
    registry.register("finding", resolver=_finding_resolver, searcher=_finding_search)
    registry.register("company", resolver=_company_resolver, searcher=_company_search)
    return registry


_MENTION_REGISTRY: chat_mentions.MentionRegistry = _default_mention_registry()


def get_mention_registry() -> chat_mentions.MentionRegistry:
    """当前进程的引用注册表（默认接资产图 + finding/company 只读查询）。"""
    with _MENTION_LOCK:
        return _MENTION_REGISTRY


def set_mention_registry(registry: chat_mentions.MentionRegistry | None) -> chat_mentions.MentionRegistry:
    """整体替换注册表（依赖注入）；传 ``None`` 等价于恢复默认数据源。"""
    global _MENTION_REGISTRY
    replacement = registry if registry is not None else _default_mention_registry()
    with _MENTION_LOCK:
        _MENTION_REGISTRY = replacement
    return replacement


def reset_mention_registry() -> chat_mentions.MentionRegistry:
    """恢复默认数据源（测试/租户切换用）。"""
    return set_mention_registry(None)


def register_mention(
    kind: str,
    resolver: Callable[[chat_mentions.ChatMentionRef], Any] | None = None,
    searcher: Callable[[str, str, int], Iterable[Any]] | None = None,
) -> chat_mentions.MentionRegistry:
    """给当前注册表挂一个 kind 的 resolver / searcher。"""
    registry = get_mention_registry()
    return registry.register(kind, resolver=resolver, searcher=searcher)


def _mention_resolver(ref: chat_mentions.ChatMentionRef) -> Any | None:
    """``compose`` 用的 resolver：按 kind 取注册的实现；没注册就返回 ``None``。

    返回 ``None`` 在 ``compose_chat_mention_message`` 里等价于"解析不到" → 400，
    所以"没接数据源"不会被当成"引用成功了但内容是空"。
    """
    resolver = get_mention_registry().resolver_for(ref.kind)
    if resolver is None:
        return None
    return resolver(ref)


# ---------------------------------------------------------------- 错误映射


def _fail(code: str, message: str, status: int = 400) -> HTTPException:
    return HTTPException(status_code=status, detail={"code": code, "message": message})


def _mention_error(exc: chat_mentions.ChatMentionError) -> HTTPException:
    status = getattr(exc, "status_code", 400) or 400
    return _fail(getattr(exc, "code", "chat_mention_error"), str(exc), status)


def _upload_error(exc: chat_upload.ChatUploadError) -> HTTPException:
    status = getattr(exc, "status_code", 400) or 400
    return _fail(getattr(exc, "code", "chat_upload_error"), str(exc), status)


# ---------------------------------------------------------------- 请求/响应模型


class ChatRequest(BaseModel):
    question: str = Field(..., min_length=1, max_length=4000, description="用户问题")
    history: list[dict] | None = Field(default=None, description="历史对话")
    provider: str | None = Field(default=None, description="AI 提供方")
    model: str | None = Field(default=None, description="模型标识")


class ChatSource(BaseModel):
    title: str = ""
    source: str = ""
    category: str = ""
    score: float = 0.0


class ChatUsage(BaseModel):
    prompt_tokens: int = 0
    completion_tokens: int = 0


class ChatResponse(BaseModel):
    answer: str
    sources: list[ChatSource] = []
    model: str
    provider: str = "openai"
    usage: ChatUsage = ChatUsage()
    fallback: bool = False


def _extract_user_creds(request: Request) -> UserCredentials:
    """从 HTTP 头提取用户凭据（backend 转发时注入 X-User-*）"""
    return UserCredentials(
        provider=request.headers.get("X-User-Provider") or None,
        api_key=request.headers.get("X-User-Api-Key") or None,
        base_url=request.headers.get("X-User-Base-Url") or None,
        model=request.headers.get("X-User-Model") or None,
    )


def _compose_question(question: str) -> str:
    """带 ``@[类型#ID]`` 时拼引用快照；没有引用时**逐字原样**返回 question。"""
    try:
        refs = chat_mentions.parse_chat_mentions(question)
        if not refs:
            return question
        return chat_mentions.compose_chat_mention_message(question, refs, _mention_resolver)
    except chat_mentions.ChatMentionError as exc:
        raise _mention_error(exc) from exc


# ---------------------------------------------------------------- 路由


@router.post("/api/v1/chat", response_model=ChatResponse)
async def chat(req: ChatRequest, request: Request) -> ChatResponse:
    creds = _extract_user_creds(request)
    question = _compose_question(req.question)
    with use_user_creds(creds):
        result = await answer(
            question,
            history=req.history,
            provider=req.provider or creds.provider,
            model=req.model or creds.model,
        )
    return ChatResponse(**result)


@router.get("/api/v1/chat/mentions")
async def chat_mention_search(
    kind: str = Query("", description="引用类型：漏洞/资产/企业/接口/IP/应用/域名/子域名/服务"),
    q: str = Query("", description="搜索词（空 = 最近记录）"),
    limit: int = Query(
        chat_mentions.CHAT_MENTION_SEARCH_DEFAULT,
        description=f"返回条数，默认 {chat_mentions.CHAT_MENTION_SEARCH_DEFAULT}，"
                    f"上限 {chat_mentions.CHAT_MENTION_SEARCH_MAX}",
    ),
) -> dict:
    """按 kind 搜引用候选；未知 kind 400，未注册 searcher 的已知 kind 返回空列表。"""
    try:
        items = get_mention_registry().search(kind, q, limit)
    except chat_mentions.ChatMentionKindError as exc:
        raise _mention_error(exc) from exc
    return {"items": items}


def _upload_root() -> Path:
    """上传根目录：``AIAS_CHAT_UPLOAD_DIR`` 优先，否则 ``data/chat_uploads``。"""
    raw = os.environ.get(CHAT_UPLOAD_DIR_ENV) or DEFAULT_CHAT_UPLOAD_DIR
    return Path(raw).expanduser()


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        return default
    return value if value > 0 else default


def _upload_store() -> chat_upload.ChatUploadStore:
    """每次请求现建仓（测试/运维换 env 即刻生效，无隐藏单例状态）。"""
    return chat_upload.ChatUploadStore(
        _upload_root(),
        max_bytes=_env_int(CHAT_UPLOAD_MAX_BYTES_ENV, chat_upload.MAX_CHAT_UPLOAD),
        max_total_bytes=_env_int(
            CHAT_UPLOAD_TOTAL_BYTES_ENV, chat_upload.MAX_CHAT_UPLOAD_TOTAL
        ),
    )


def _too_large(size: int, limit: int) -> HTTPException:
    return _fail(
        "chat_upload_too_large",
        f"单个附件过大：{chat_upload.human_bytes(size)}，上限 {chat_upload.human_bytes(limit)}",
        413,
    )


async def _read_upload_body(request: Request, limit: int) -> bytes:
    """读 raw body 并按 ``limit`` 封顶：超限立刻 413，不把整个大文件先读进内存。

    已有缓存（上游中间件调过 ``request.body()``）就直接用缓存；否则按块累积，
    越过上限即中止——真实部署里 128MiB 的硬上限得在内存里挡住，而不是读完再说。
    """
    cached = getattr(request, "_body", None)
    if cached is not None:
        if len(cached) > limit:
            raise _too_large(len(cached), limit)
        return cached

    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        if not chunk:
            continue
        total += len(chunk)
        if total > limit:
            raise _too_large(total, limit)
        chunks.append(chunk)
    return b"".join(chunks)


@router.post("/api/v1/chat/upload")
async def chat_upload_attachment(
    request: Request,
    scope: str = Query("task", description="上传归属：task / session / staging"),
    id: str = Query("", description="归属对象 id（字母、数字、下划线、短横线）"),
) -> dict:
    """raw body 上传（不是 multipart）：文件名走 ``X-Filename`` 头。"""
    store = _upload_store()
    declared = request.headers.get("content-length")
    if declared:
        try:
            declared_size = int(declared)
        except ValueError:
            declared_size = -1
        if declared_size > store.max_bytes:
            raise _too_large(declared_size, store.max_bytes)
    data = await _read_upload_body(request, store.max_bytes)
    filename = request.headers.get("X-Filename") or request.headers.get("x-filename") or ""
    try:
        attachment = store.save_upload(scope, id, filename, data)
    except chat_upload.ChatUploadError as exc:
        raise _upload_error(exc) from exc
    return {"attachments": [attachment]}
