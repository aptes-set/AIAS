"""P5 Container 真实本地 HTTP lab：S3/K8s/Registry 服务 + 工具真实请求。"""
from __future__ import annotations

import os

from app.bench.p5_real_labs import _Server, cloud_cases
from app.bench.runner import run_suite


async def run_container_real_lab():
    old = os.environ.get("ALLOW_INTERNAL_TARGETS")
    os.environ["ALLOW_INTERNAL_TARGETS"] = "1"
    try:
        with _Server() as srv:
            return await run_suite("P5-Container-Real", cloud_cases(srv.base), timeout_s=30)
    finally:
        if old is None:
            os.environ.pop("ALLOW_INTERNAL_TARGETS", None)
        else:
            os.environ["ALLOW_INTERNAL_TARGETS"] = old
