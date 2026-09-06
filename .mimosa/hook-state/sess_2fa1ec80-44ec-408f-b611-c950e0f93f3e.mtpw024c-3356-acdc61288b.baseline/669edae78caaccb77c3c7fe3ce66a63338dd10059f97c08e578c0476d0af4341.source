"""LLM 类接口并发限制（模块七）。

进程级 asyncio.Semaphore：限制同时进入 LLM 调用段的请求数，
超出并发的请求排队等待，防止上游突发流量击穿 LLM 配额或造成超时雪崩。
上限通过 ANALYZE_CONCURRENCY / CHAT_CONCURRENCY 环境变量调节。
"""
from __future__ import annotations

import asyncio

from app.config import settings

# analyze-js / analyze-vuln 类结构化分析共用一个信号量
analyze_semaphore = asyncio.Semaphore(settings.analyze_concurrency)
# chat / RAG 问答类共用一个信号量
chat_semaphore = asyncio.Semaphore(settings.chat_concurrency)
# 批量归纳：批间串行化程度较低，但每批 LLM 调用同样受限
batch_semaphore = asyncio.Semaphore(max(1, settings.analyze_concurrency // 2))
# 五维研判新接口（模块一/二/三/四/五）的 LLM 调用段信号量
insight_semaphore = asyncio.Semaphore(settings.insight_concurrency)
# 数据流分析（模块三）独立信号量，避免与 JS 分析互相挤占
dataflow_semaphore = asyncio.Semaphore(settings.dataflow_analyze_concurrency)
