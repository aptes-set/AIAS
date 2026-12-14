"""工区的 HTTP 入口（S8-06 接线）。

四条路由全部**真的穿过** ``app.workspace`` 的实现，不是只 import：

    GET    /workspace/{task_id}/files            列目录 + 用量
    GET    /workspace/{task_id}/files/{path}     读一个文件（二进制/超限只回元信息）
    PUT    /workspace/{task_id}/files/{path}     写一个文件（原子替换）
    DELETE /workspace/{task_id}/files/{path}     删一个文件

与 ARTEX ``server/workspace.go`` 的对应关系：``wsList`` / ``wsRead`` / ``wsWrite`` /
``wsDelete``。差异有两点，都是「按任务隔离」带来的：

* 路径的第一段不再是一个全局根，而是 ``task_id``，所以**跨任务访问必须靠声明**。
  实现方式是 ``X-Task-Id`` 请求头：网关把「调用方属于哪个任务」写进头里，
  路由把它作为 ``expected_task_id`` 传给存储层，与路径里的 task_id 不一致就 403。
  没有这个头时退化成「路由里的 task_id 就是身份」——单租户/本地场景够用。
* 上传/下载没有单独路由：工区是 agent 的产物目录，``PUT`` 一个 base64 正文
  就能存二进制；下载同理用 ``GET`` + ``?encoding=base64``。少两条路由，
  少两处「大小限制写在哪儿」的分歧。

依赖注入与 ``app/routers/notify_api.py`` 同款：``configure(store=...)`` 换存储，
``AIAS_WORKSPACE_DIR`` 指定磁盘根目录（不设则内存实现，与生产 compose 无关）。
"""

from __future__ import annotations

import base64
import binascii
import logging
import os
import threading
from typing import Any

from fastapi import APIRouter, Header, HTTPException, Query
from pydantic import BaseModel, Field

from app.workspace.workspace_models import (
    PathRejected,
    QuotaExceeded,
    QuotaPolicy,
    TaskIsolationError,
    WorkspaceError,
    WorkspaceFileMissing,
)
from app.workspace.workspace_store import WorkspaceStore, open_store

router = APIRouter()

logger = logging.getLogger(__name__)

#: 工区磁盘根目录（不设则内存实现；生产应指向共享卷）。
WORKSPACE_DIR_ENV = "AIAS_WORKSPACE_DIR"
#: 单文件 / 总量 / 文件数配额（配置了才覆盖默认值）。
QUOTA_FILES_ENV = "AIAS_WORKSPACE_MAX_FILES"
QUOTA_BYTES_ENV = "AIAS_WORKSPACE_MAX_BYTES"


# --------------------------------------------------------------------- 依赖注入
_LOCK = threading.RLock()
_STORE: WorkspaceStore | None = None


def _quota_from_env() -> QuotaPolicy:
    """按环境变量覆盖配额；非法值忽略（不让一个错配置把工区锁死）。"""
    quota = QuotaPolicy()
    raw_files = (os.getenv(QUOTA_FILES_ENV) or "").strip()
    if raw_files.isdigit() and int(raw_files) > 0:
        quota.max_files = int(raw_files)
    raw_bytes = (os.getenv(QUOTA_BYTES_ENV) or "").strip()
    if raw_bytes.isdigit() and int(raw_bytes) > 0:
        quota.max_bytes = int(raw_bytes)
    return quota


def _default_store() -> WorkspaceStore:
    """``AIAS_WORKSPACE_DIR`` 有值 → 磁盘工区，否则进程内工区。"""
    path = (os.getenv(WORKSPACE_DIR_ENV) or "").strip()
    return open_store(path or None, quota=_quota_from_env())


def configure(*, store: WorkspaceStore | None = None) -> WorkspaceStore:
    """注入工区存储（测试/灰度）。"""
    global _STORE
    with _LOCK:
        _STORE = store if store is not None else _default_store()
        return _STORE


def get_store() -> WorkspaceStore:
    """取当前工区存储（惰性建）。"""
    global _STORE
    with _LOCK:
        if _STORE is None:
            _STORE = _default_store()
        return _STORE


def reset_store() -> None:
    """丢弃当前存储（下一个请求重新惰性建）。"""
    global _STORE
    with _LOCK:
        _STORE = None


# --------------------------------------------------------------------- 错误映射


def _http_error(exc: Exception) -> HTTPException:
    """把存储层异常翻译成 HTTP 状态码。

    映射写在函数里而不是 try/except 里逐条 catch：路由多了以后，
    漏掉一个异常就会变成 500，而 500 对调用方等于「不知道怎么办」。
    """
    if isinstance(exc, WorkspaceFileMissing):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, TaskIsolationError):
        return HTTPException(status_code=403, detail=str(exc))
    if isinstance(exc, QuotaExceeded):
        return HTTPException(status_code=413, detail=str(exc))
    if isinstance(exc, PathRejected):
        return HTTPException(status_code=400, detail=str(exc))
    if isinstance(exc, WorkspaceError):
        return HTTPException(status_code=400, detail=str(exc))
    return HTTPException(status_code=500, detail=f"工区操作失败：{exc}")


def _scope(task_id: str, declared: str | None) -> str | None:
    """``X-Task-Id`` 头 → ``expected_task_id``（None 表示不校验）。"""
    text = (declared or "").strip()
    return text or None


# --------------------------------------------------------------------- 请求模型


class FileIn(BaseModel):
    """写入一个文件。``encoding=base64`` 时 ``content`` 是 base64 字节流。"""

    content: str = Field("", description="文件内容；encoding=base64 时为 base64 串")
    encoding: str = Field("utf-8", description="utf-8 | base64")
    expected_task_id: str = Field("", description="声明调用方所属任务（可选）")


# --------------------------------------------------------------------- 路由


@router.get(
    "/workspace/{task_id}/files",
    tags=["workspace"],
    summary="列出一个任务工区的文件（含用量与配额）",
    responses={400: {"description": "task_id 非法"}, 403: {"description": "跨任务访问"}},
)
def list_files(
    task_id: str,
    prefix: str = Query("", description="目录前缀，例如 evidence"),
    x_task_id: str | None = Header(default=None, alias="X-Task-Id"),
) -> dict[str, Any]:
    store = get_store()
    try:
        entries = store.list_files(task_id, prefix, expected_task_id=_scope(task_id, x_task_id))
        usage = store.usage(task_id)
    except Exception as exc:  # noqa: BLE001 - 统一映射
        raise _http_error(exc) from exc
    return {
        "task_id": task_id,
        "prefix": prefix,
        "entries": [item.to_dict() for item in entries],
        "count": len(entries),
        "directories": store.directories(task_id) if not prefix else [],
        "usage": usage.to_dict(),
    }


@router.get(
    "/workspace/{task_id}/files/{path:path}",
    tags=["workspace"],
    summary="读一个工区文件（二进制或超限只回元信息）",
    responses={
        400: {"description": "路径非法"},
        403: {"description": "跨任务访问"},
        404: {"description": "文件不存在"},
    },
)
def read_file(
    task_id: str,
    path: str,
    encoding: str = Query("text", description="text | base64"),
    x_task_id: str | None = Header(default=None, alias="X-Task-Id"),
) -> dict[str, Any]:
    store = get_store()
    try:
        meta = store.read_file(task_id, path, expected_task_id=_scope(task_id, x_task_id))
    except Exception as exc:  # noqa: BLE001
        raise _http_error(exc) from exc
    body: dict[str, Any] = {"task_id": task_id, "file": meta.to_dict(include_content=False)}
    if encoding == "base64":
        # 二进制/超限文件走 base64 下载：读原文，不做文本判定的截断。
        try:
            raw = store.read_bytes(task_id, path)
        except Exception as exc:  # noqa: BLE001
            raise _http_error(exc) from exc
        body["content"] = base64.b64encode(raw).decode("ascii")
        body["encoding"] = "base64"
    else:
        body["content"] = meta.content
        body["encoding"] = "text"
        body["binary"] = meta.is_binary
    return body


@router.put(
    "/workspace/{task_id}/files/{path:path}",
    tags=["workspace"],
    summary="写入一个工区文件（原子替换）",
    responses={
        400: {"description": "路径非法"},
        403: {"description": "跨任务访问"},
        413: {"description": "超出配额"},
    },
)
def write_file(
    task_id: str,
    path: str,
    body: FileIn,
    x_task_id: str | None = Header(default=None, alias="X-Task-Id"),
) -> dict[str, Any]:
    store = get_store()
    encoding = (body.encoding or "utf-8").strip().lower()
    if encoding == "base64":
        try:
            payload: bytes = base64.b64decode(body.content or "", validate=True)
        except (binascii.Error, ValueError) as exc:
            raise HTTPException(status_code=400, detail=f"base64 解码失败：{exc}") from exc
    elif encoding in ("utf-8", "utf8", "text"):
        payload = (body.content or "").encode("utf-8")
    else:
        raise HTTPException(status_code=400, detail=f"未知 encoding：{body.encoding!r}")
    declared = _scope(task_id, body.expected_task_id) or _scope(task_id, x_task_id)
    try:
        meta = store.write_file(task_id, path, payload, expected_task_id=declared)
    except Exception as exc:  # noqa: BLE001
        raise _http_error(exc) from exc
    logger.info("工区写入 task=%s path=%s size=%s", task_id, meta.path, meta.size)
    return {"task_id": task_id, "ok": True, "file": meta.to_dict(include_content=False)}


@router.delete(
    "/workspace/{task_id}/files/{path:path}",
    tags=["workspace"],
    summary="删除一个工区文件",
    responses={
        400: {"description": "路径非法或目标是目录"},
        403: {"description": "跨任务访问"},
        404: {"description": "文件不存在"},
    },
)
def delete_file(
    task_id: str,
    path: str,
    x_task_id: str | None = Header(default=None, alias="X-Task-Id"),
) -> dict[str, Any]:
    store = get_store()
    try:
        removed = store.delete_file(task_id, path,
                                    expected_task_id=_scope(task_id, x_task_id))
    except Exception as exc:  # noqa: BLE001
        raise _http_error(exc) from exc
    if not removed:
        raise HTTPException(status_code=404, detail=f"工区里没有文件：{task_id}/{path}")
    return {"task_id": task_id, "ok": True, "deleted": path}
