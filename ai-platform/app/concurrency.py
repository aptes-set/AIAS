"""
Sentinel-X AI Platform V4

Concurrency Controller.

统一管理:

- LLM分析并发
- Chat并发
- Batch任务并发
- Fusion链路并发

避免:

- LLM请求洪峰
- CPU占满
- 服务雪崩
"""


import asyncio
import logging
from contextlib import asynccontextmanager


from app.config import settings



logger = logging.getLogger(__name__)




class ConcurrencyLimiter:
    """
    通用异步信号量管理器。
    """


    def __init__(
            self,
            name: str,
            limit: int
    ):

        self.name = name

        self.limit = limit

        self.semaphore = asyncio.Semaphore(
            limit
        )


        self.active = 0



    @asynccontextmanager
    async def acquire(self):

        await self.semaphore.acquire()


        self.active += 1


        try:

            yield


        finally:

            self.active -= 1

            self.semaphore.release()



    async def __aenter__(self):

        # 与 acquire() 语义一致：先取信号量再计数
        await self.semaphore.acquire()

        self.active += 1

        return self


    async def __aexit__(self, exc_type, exc, tb):

        # 无条件释放
        self.active -= 1

        self.semaphore.release()



    def status(self):

        return {

            "name":
                self.name,

            "limit":
                self.limit,

            "active":
                self.active,

            "available":
                self.limit - self.active

        }





def _get_limit(
        name: str,
        default: int
):


    return getattr(

        settings,

        name,

        default

    )





#
# AI分析链
#

analyze_semaphore = ConcurrencyLimiter(

    "analyze",

    _get_limit(

        "analyze_concurrency",

        10

    )

)



#
# Chat链
#

chat_semaphore = ConcurrencyLimiter(

    "chat",

    _get_limit(

        "chat_concurrency",

        5

    )

)



#
# Batch任务
#

batch_semaphore = ConcurrencyLimiter(

    "batch",

    _get_limit(

        "batch_concurrency",

        3

    )

)



#
# Evidence Fusion
#

fusion_semaphore = ConcurrencyLimiter(

    "fusion",

    _get_limit(

        "fusion_concurrency",

        10

    )

)






ALL_LIMITERS = [

    analyze_semaphore,

    chat_semaphore,

    batch_semaphore,

    fusion_semaphore

]





def concurrency_status():

    """
    返回当前并发状态。

    给:

    /metrics

    使用。
    """

    return [

        limiter.status()

        for limiter

        in ALL_LIMITERS

    ]





@asynccontextmanager
async def analyze_context():

    async with analyze_semaphore.acquire():

        yield





@asynccontextmanager
async def chat_context():

    async with chat_semaphore.acquire():

        yield





@asynccontextmanager
async def batch_context():

    async with batch_semaphore.acquire():

        yield





@asynccontextmanager
async def fusion_context():

    async with fusion_semaphore.acquire():

        yield




# =====================================================
# V3 compatibility aliases
# =====================================================

insight_semaphore = fusion_semaphore

dataflow_semaphore = analyze_semaphore