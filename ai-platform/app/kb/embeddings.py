"""
V4 Embedding Service

职责:

1. KnowledgeDocument向量化
2. OpenAI兼容Embedding
3. 本地hash embedding fallback
4. embedding签名隔离
5. 提供统一接口给Qdrant


"""

from __future__ import annotations


import hashlib
import math
import os
import re


from typing import Any



from app.config import settings



# =====================================================
# Embedding Signature
# =====================================================


def embedding_signature() -> str:

    """
    当前embedding空间签名

    用于:

    不同模型之间隔离vector空间

    """

    model = settings.embedding_model


    return hashlib.sha256(

        model.encode()

    ).hexdigest()[:16]





# =====================================================
# Local Hash Embedding
# =====================================================


class LocalHashEmbedding:



    DIMENSION = 384



    @property
    def signature(self) -> str:

        """
        当前嵌入空间签名（与 embedding_signature 一致）。
        """

        return embedding_signature()



    def embed(
            self,
            texts:list[str]
    )->list[list[float]]:

        """
        批量嵌入接口：逐条复用本地 hash encode 逻辑。
        """

        return [
            self.encode(text)
            for text in texts
        ]



    def encode(
            self,
            text:str
    )->list[float]:


        vector=[

            0.0

        ] * self.DIMENSION



        tokens=tokenize(text)



        for token in tokens:


            index=int(

                hashlib.md5(
                    token.encode(), usedforsecurity=False
                ).hexdigest(),

                16

            ) % self.DIMENSION



            vector[index]+=1



        return self.normalize(

            vector

        )




    def normalize(
            self,
            vector:list[float]
    ):


        length=math.sqrt(

            sum(

                x*x

                for x in vector

            )

        )



        if length==0:

            return vector



        return [

            round(

                x/length,

                6

            )

            for x in vector

        ]





# =====================================================
# OpenAI Compatible Embedding
# =====================================================


class OpenAIEmbedding:



    def __init__(self):


        self.client=None


        self.model=settings.embedding_model



    @property
    def signature(self) -> str:

        """
        OpenAI 嵌入签名 = 模型名。
        """

        return self.model


    def embed(
            self,
            texts:list[str]
    )->list[list[float]]:

        """
        批量嵌入：未配置客户端时抛错（retriever 捕获后回退 BM25）。
        """

        if not self.client:

            raise RuntimeError(
                "embedding client unavailable"
            )


        result = self.client.embeddings.create(
            model=self.model,
            input=texts
        )


        return [item.embedding for item in result.data]



    async def encode(
            self,
            text:str
    )->list[float]:


        if not self.client:

            raise RuntimeError(

                "embedding client unavailable"

            )



        result = await self.client.embeddings.create(

            model=self.model,

            input=text

        )


        return result.data[0].embedding





# =====================================================
# Unified Embedding Service
# =====================================================


class EmbeddingService:



    def __init__(self):


        self.local = LocalHashEmbedding()


        self.remote = OpenAIEmbedding()



    # -------------------------------------------------
    # single encode
    # -------------------------------------------------

    async def encode(
            self,
            text:str
    )->list[float]:


        try:


            if os.getenv(

                "OPENAI_API_KEY"

            ):


                return await self.remote.encode(

                    text

                )


        except Exception:


            pass



        return self.local.encode(

            text

        )





    # -------------------------------------------------
    # batch encode
    # -------------------------------------------------

    async def encode_documents(
            self,
            documents:list[Any]
    ):


        results=[]



        for doc in documents:


            vector = await self.encode(

                doc.content

            )



            results.append(

                {

                    "id":

                        doc.id,


                    "chunk_id":

                        doc.chunk_id,


                    "embedding":

                        vector,


                    "signature":

                        embedding_signature(),


                    "document":

                        {


                            "content":

                                doc.content,


                            "metadata":

                                doc.metadata,


                            "category":

                                doc.category

                        }

                }

            )



        return results





    # -------------------------------------------------
    # query embedding
    # -------------------------------------------------

    async def encode_query(
            self,
            query:str
    ):


        return await self.encode(

            query

        )





# =====================================================
# singleton
# =====================================================


embedding_service = EmbeddingService()
# =====================================================
# Compatibility Layer
# V3 test compatibility
# =====================================================


# 旧版本名称兼容
LocalHashingEmbeddingProvider = LocalHashEmbedding
EmbeddingProvider = LocalHashEmbedding


def tokenize(text: str):

    """
    混合分词：ASCII 词保留原样，CJK 连续段拆成 bigram。

    例：tokenize("SQL注入 sqli_test")
        -> ["sql", "注入", "sqli_test"]
    """

    tokens: list[str] = []

    for raw in re.findall(r"\w+", text.lower()):

        for seg in re.findall(r"[a-z0-9_]+|[\u4e00-\u9fff]+", raw):

            if re.search(r"[\u4e00-\u9fff]", seg):

                # 中文段：bigram（单字保留）
                if len(seg) == 1:
                    tokens.append(seg)
                else:
                    tokens.extend(seg[i:i + 2] for i in range(len(seg) - 1))

            else:
                tokens.append(seg)

    return tokens

# ===============================
# V3 compatibility
# ===============================

def get_embedding_provider():
    """
    V3 compatibility wrapper.

    V4 uses EmbeddingProvider alias internally.
    Keep old service imports working.
    """
    return EmbeddingProvider()