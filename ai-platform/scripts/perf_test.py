"""
Sentinel-X AI Platform V4

并发性能测试脚本

用途：

1. 验证 API 并发稳定性
2. 验证 Semaphore 限流
3. 验证 Redis / 本地缓存效果
4. 模拟生产扫描压力


使用:

python scripts/perf_test.py --concurrency 100

"""

import argparse
import asyncio
import statistics
import time

import httpx


DEFAULT_URL = "http://127.0.0.1:8100"


async def request_once(
        client: httpx.AsyncClient,
        url: str,
        payload: dict,
):
    """
    单次请求测试
    """

    start = time.perf_counter()

    try:

        response = await client.post(
            url,
            json=payload,
            timeout=60
        )

        cost = (
            time.perf_counter()
            -
            start
        )

        return {

            "success":
                response.status_code == 200,

            "status":
                response.status_code,

            "time":
                cost,

        }


    except Exception as e:

        return {

            "success":
                False,

            "status":
                str(e),

            "time":
                time.perf_counter()
                -
                start,

        }



async def worker(
        client,
        url,
        payload,
        count,
):

    tasks = []

    for _ in range(count):

        tasks.append(

            request_once(
                client,
                url,
                payload
            )

        )


    return await asyncio.gather(
        *tasks
    )



async def run(
        target,
        concurrency,
):

    print(
        f"""
================================
Sentinel-X AI V4 Perf Test

Target:
{target}

Concurrency:
{concurrency}

================================
"""
    )


    payload = {


        "task_id":
            "perf-test",


        "results":

            [

                {

                    "plugin":
                        "js_analysis",

                    "vuln_type":
                        "information_leak",

                    "confidence":
                        0.85,


                    "data":

                        "token=test"

                }

            ]

    }



    async with httpx.AsyncClient() as client:


        results = await worker(

            client,

            target,

            payload,

            concurrency

        )



    success = [

        r["time"]

        for r in results

        if r["success"]

    ]


    failed = [

        r

        for r in results

        if not r["success"]

    ]



    print(
        "\n========== RESULT =========="
    )


    print(
        "Total:",
        len(results)
    )


    print(
        "Success:",
        len(success)
    )


    print(
        "Failed:",
        len(failed)
    )


    if success:

        print(
            "Min:",
            round(
                min(success),
                4
            ),
            "s"
        )


        print(
            "Max:",
            round(
                max(success),
                4
            ),
            "s"
        )


        print(
            "Avg:",
            round(
                statistics.mean(success),
                4
            ),
            "s"
        )


        if len(success) >= 4:

            print(
                "P95:",
                round(
                    statistics.quantiles(
                        success,
                        n=20
                    )[18],
                    4
                ),
                "s"
            )


    if failed:

        print(
            "\nFailed Samples:"
        )


        for item in failed[:5]:

            print(
                item
            )



def main():

    parser = argparse.ArgumentParser()


    parser.add_argument(

        "--url",

        default=DEFAULT_URL,

        help="AI platform address"

    )


    parser.add_argument(

        "--concurrency",

        type=int,

        default=20,

        help="Concurrent requests"

    )


    args = parser.parse_args()


    target = (

        args.url

        +

        "/api/v1/fuse-evidence"

    )


    asyncio.run(

        run(

            target,

            args.concurrency

        )

    )



if __name__ == "__main__":

    main()