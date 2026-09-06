"""向量化提供者。

优先使用 OpenAI 兼容 embeddings 接口；未配置 API Key 时降级为本地确定性
哈希嵌入（词级 + 中文 bigram 词袋哈希），保证离线环境可完成导入与检索测试。

注意：导入与查询必须使用同一 provider（signature 一致），否则向量空间不可比，
retriever 会拒绝混用并回退 BM25。
"""
from __future__ import annotations

import hashlib
import math
import re
from abc import ABC, abstractmethod

from app.config import settings

_TOKEN_RE = re.compile(r"[a-zA-Z0-9_]+|[\u4e00-\u9fff]+")
_LOCAL_DIM = 256


def tokenize(text: str) -> list[str]:
    """BM25 与本地嵌入共用的分词器：英文/数字按词，中文按连续片段生成 bigram + 单字。"""
    tokens: list[str] = []
    for m in _TOKEN_RE.finditer(text.lower()):
        tok = m.group(0)
        if tok.isascii():
            tokens.append(tok)
        else:
            # 连续中文片段：bigram 保留词组语义，单字兜底短查询匹配
            tokens.extend(tok[i:i + 2] for i in range(len(tok) - 1))
            tokens.extend(tok)
    return tokens


class EmbeddingProvider(ABC):
    """向量嵌入抽象：signature 用于防止不同向量空间混用。"""

    signature: str

    @abstractmethod
    def embed(self, texts: list[str]) -> list[list[float]]:
        ...


class OpenAIEmbeddingProvider(EmbeddingProvider):
    """OpenAI 兼容 embeddings 接口（openai SDK 自带超时与重试）。"""

    def __init__(self) -> None:
        from openai import OpenAI

        self.signature = f"openai:{settings.embedding_model}"
        self._client = OpenAI(
            api_key=settings.openai_api_key,
            base_url=settings.openai_base_url,
            timeout=settings.llm_timeout_seconds,
            max_retries=settings.llm_max_retries,
        )

    def embed(self, texts: list[str]) -> list[list[float]]:
        resp = self._client.embeddings.create(
            model=settings.embedding_model,
            input=[t[:8000] for t in texts],
        )
        return [item.embedding for item in resp.data]


class LocalHashingEmbeddingProvider(EmbeddingProvider):
    """本地确定性哈希嵌入（TF 加权 + L2 归一化），无网络依赖，用于降级与测试。"""

    def __init__(self) -> None:
        self.signature = f"local-hash:{_LOCAL_DIM}"

    def embed(self, texts: list[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for text in texts:
            vec = [0.0] * _LOCAL_DIM
            for tok in tokenize(text):
                # 特征哈希（hashing trick）：将词映射到固定维度（SHA-256 截断，非加密用途）
                digest = hashlib.sha256(tok.encode("utf-8")).digest()
                idx = int.from_bytes(digest[:4], "little") % _LOCAL_DIM
                sign = 1 if digest[4] % 2 == 0 else -1
                vec[idx] += sign * 1.0
            norm = math.sqrt(sum(v * v for v in vec)) or 1.0
            vectors.append([v / norm for v in vec])
        return vectors


def get_embedding_provider() -> EmbeddingProvider:
    """按配置选择嵌入提供者：配置了 API Key 则用 OpenAI，否则本地哈希降级。"""
    if settings.openai_api_key:
        try:
            return OpenAIEmbeddingProvider()
        except Exception:
            # SDK 初始化失败（如依赖异常）时退回本地实现，保证服务可用
            pass
    return LocalHashingEmbeddingProvider()
