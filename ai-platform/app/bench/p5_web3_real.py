"""P5 Web3 真实本地区块链 lab：anvil + 只读 JSON-RPC。

启动方式（宿主机）：
  docker run -d --name sx-anvil --network sentinel-net \
    -v <foundry>:/foundry:ro debian:bookworm-slim \
    sh -c "cp /foundry/anvil /tmp/anvil && chmod +x /tmp/anvil && /tmp/anvil --host 0.0.0.0"
运行：
  ALLOW_INTERNAL_TARGETS=1 WEB3_RPC_URL=http://sx-anvil:8545 python -m ...
"""
from __future__ import annotations

import os

from app.bench.runner import BenchmarkCase, run_suite

RPC_URL = os.getenv("WEB3_RPC_URL", "http://sx-anvil:8545")
EOA = "0x0000000000000000000000000000000000000001"


def _case(id_, desc, method, params, check):
    async def _run():
        from app.agent.web3_tools import web3_rpc

        return {"value": await web3_rpc({"rpcUrl": RPC_URL, "method": method,
                                         "params": params})}

    def _score(result, check=check):
        return 1.0 if check(result["value"]) else 0.0

    return BenchmarkCase(id_, desc, _run, _score)


def web3_cases():
    return [
        _case("web3-01", "eth_chainId", "eth_chainId", [],
              lambda v: v.get("ok") and str(v.get("result", "")).startswith("0x")),
        _case("web3-02", "eth_blockNumber", "eth_blockNumber", [],
              lambda v: v.get("ok") and str(v.get("result", "")).startswith("0x")),
        _case("web3-03", "eth_getBalance", "eth_getBalance", [EOA, "latest"],
              lambda v: v.get("ok") and str(v.get("result", "")).startswith("0x")),
        _case("web3-04", "eth_getCode EOA", "eth_getCode", [EOA, "latest"],
              lambda v: v.get("ok") and v.get("result") == "0x"),
        _case("web3-05", "写方法拒绝", "eth_sendTransaction", [{}],
              lambda v: "read-only" in str(v.get("error", ""))),
    ]


async def run_web3_real_lab():
    return await run_suite("P5-Web3-Real", web3_cases(), timeout_s=15)
