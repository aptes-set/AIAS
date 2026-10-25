"""
Finding 持久化适配器（6.0 阶段 0 · 0.3）

把 Python 侧 Finding 数据类同步到 backend /api/internal/finding/*。
与 DagPersister 同模式：httpx + X-User-Id + X-Internal-Token。
"""
from __future__ import annotations

import os
from dataclasses import asdict, is_dataclass
from typing import Any, Optional

import httpx

from app.agents.event_bus import EventBus, NoOpEventBus
from app.agents.persister import ConflictError, NotFoundError, PersisterError


class FindingPersister:
    """与 backend /api/internal/finding 对接"""

    def __init__(
        self,
        task_id: int,
        user_id: int,
        *,
        backend_url: Optional[str] = None,
        internal_token: Optional[str] = None,
        timeout: float = 10.0,
        event_bus: Optional[EventBus] = None,
    ) -> None:
        if task_id <= 0:
            raise ValueError("task_id 必须为正整数")
        if user_id <= 0:
            raise ValueError("user_id 必须为正整数")
        self.task_id = task_id
        self.user_id = user_id
        self.backend_url = (backend_url or os.getenv("BACKEND_URL", "http://backend:8080")).rstrip("/")
        self.internal_token = internal_token or os.getenv("INTERNAL_API_TOKEN", "")
        if not self.internal_token:
            raise ValueError("INTERNAL_API_TOKEN 未配置")
        self._timeout = timeout
        self._client: Optional[httpx.AsyncClient] = None
        self._event_bus: EventBus = event_bus or NoOpEventBus()

    async def __aenter__(self) -> "FindingPersister":
        self._client = httpx.AsyncClient(
            base_url=self.backend_url,
            headers={
                "X-User-Id": str(self.user_id),
                "X-Internal-Token": self.internal_token,
                "Content-Type": "application/json",
            },
            timeout=self._timeout,
        )
        return self

    async def __aexit__(self, *exc) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    def _c(self) -> httpx.AsyncClient:
        if self._client is None:
            raise PersisterError("FindingPersister 未初始化，请用 async with")
        return self._client

    async def _call(self, method: str, path: str, *, json: Any = None) -> Any:
        try:
            r = await self._c().request(method, path, json=json)
        except httpx.HTTPError as e:
            raise PersisterError(f"HTTP 错误 {method} {path}: {e}") from e

        if r.status_code == 409:
            raise ConflictError(self._extract_msg(r))
        if r.status_code == 404:
            raise NotFoundError(self._extract_msg(r))
        if r.status_code >= 400:
            raise PersisterError(f"{method} {path} -> {r.status_code}: {self._extract_msg(r)}")

        try:
            body = r.json()
        except Exception as e:
            raise PersisterError(f"响应非 JSON: {r.text[:200]}") from e
        if body.get("code") != 200:
            raise PersisterError(f"业务错误 code={body.get('code')} msg={body.get('message')}")
        return body.get("data")

    @staticmethod
    def _extract_msg(r: httpx.Response) -> str:
        try:
            return r.json().get("message", r.text)
        except Exception:
            return r.text[:200]

    @staticmethod
    def _to_jsonable(v: Any) -> Any:
        """把 dataclass / Enum / list[dataclass] 转成可 json 序列化的 dict"""
        if v is None:
            return None
        if is_dataclass(v):
            return FindingPersister._to_jsonable(asdict(v))
        if isinstance(v, dict):
            return {k: FindingPersister._to_jsonable(val) for k, val in v.items()}
        if isinstance(v, (list, tuple)):
            return [FindingPersister._to_jsonable(x) for x in v]
        if hasattr(v, "value"):  # Enum
            return v.value
        return v

    def _finding_to_payload(self, f: Any) -> dict[str, Any]:
        """把 models.Finding（dataclass）或 dict 转成 backend FindingCreateDTO"""
        raw = self._to_jsonable(f) if not isinstance(f, dict) else f
        return {
            "intentId": raw.get("intent_id"),
            "reportId": raw.get("report_id"),
            "vulnType": raw.get("vuln_type"),
            "severity": raw.get("severity"),
            "confidence": raw.get("confidence"),
            "locationUrl": raw.get("location_url"),
            "locationMethod": raw.get("location_method"),
            "locationParam": raw.get("location_param"),
            "injectionPoint": raw.get("injection_point"),
            "title": raw.get("title"),
            "description": raw.get("description"),
            "attackChain": raw.get("attack_chain") or [],
            "evidenceIds": raw.get("evidence_ids") or [],
            "pocCurl": raw.get("poc_curl"),
            "fixSuggestion": raw.get("fix_suggestion"),
            "referenceUrls": raw.get("reference_urls") or [],
            "fingerprint": raw.get("fingerprint") or None,
        }

    async def create(self, finding: Any) -> dict[str, Any]:
        """幂等创建：同 fingerprint 返回已有行。成功后 emit finding_created。"""
        payload = self._finding_to_payload(finding)
        result = await self._call("POST", f"/api/internal/finding/{self.task_id}", json=payload)
        try:
            self._event_bus.emit({
                "type": "finding_created",
                "task_id": self.task_id,
                "finding": result,
            })
        except Exception:
            pass
        return result

    async def get(self, finding_id: int) -> Optional[dict[str, Any]]:
        try:
            return await self._call("GET", f"/api/internal/finding/{self.task_id}/{finding_id}")
        except NotFoundError:
            return None

    async def list(
        self,
        *,
        severity: Optional[str] = None,
        status: Optional[str] = None,
        vuln_type: Optional[str] = None,
    ) -> list[dict[str, Any]]:
        params: dict[str, str] = {}
        if severity:
            params["severity"] = severity
        if status:
            params["status"] = status
        if vuln_type:
            params["vulnType"] = vuln_type
        qs = ""
        if params:
            from urllib.parse import urlencode
            qs = "?" + urlencode(params)
        data = await self._call("GET", f"/api/internal/finding/{self.task_id}{qs}")
        return data or []

    async def patch(self, finding_id: int, **fields) -> dict[str, Any]:
        """字段用 snake_case 调用，内部转 camelCase"""
        mapping = {
            "severity": "severity",
            "confidence": "confidence",
            "title": "title",
            "description": "description",
            "attack_chain": "attackChain",
            "evidence_ids": "evidenceIds",
            "poc_curl": "pocCurl",
            "fix_suggestion": "fixSuggestion",
            "reference_urls": "referenceUrls",
            "injection_point": "injectionPoint",
        }
        payload: dict[str, Any] = {}
        for k, v in fields.items():
            if k not in mapping:
                raise ValueError(f"patch 不支持字段: {k}")
            if v is not None:
                payload[mapping[k]] = self._to_jsonable(v)
        return await self._call(
            "PATCH", f"/api/internal/finding/{self.task_id}/{finding_id}", json=payload
        )

    async def transition(
        self,
        finding_id: int,
        to_status: str,
        *,
        from_status: Optional[str] = None,
        verified_by: Optional[str] = None,
    ) -> dict[str, Any]:
        payload = {"toStatus": to_status}
        if from_status:
            payload["fromStatus"] = from_status
        if verified_by:
            payload["verifiedBy"] = verified_by
        result = await self._call(
            "POST",
            f"/api/internal/finding/{self.task_id}/{finding_id}/transition",
            json=payload,
        )
        try:
            self._event_bus.emit({
                "type": "finding_transitioned",
                "task_id": self.task_id,
                "finding_id": finding_id,
                "to_status": to_status,
                "finding": result,
            })
        except Exception:
            pass
        return result

    async def upsert(self, finding: Any) -> dict[str, Any]:
        """create 语义已是幂等（fingerprint 唯一），等价于 upsert"""
        return await self.create(finding)