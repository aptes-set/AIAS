"""P5 ICS 真实本机网络 lab：本地 Modbus/TCP 模拟器 + modbus_read 真请求。

不是纯解析测试：起本地 TCP 服务，工具通过 socket 发 MBAP/PDU 并解析响应。
"""
from __future__ import annotations

import asyncio
import os
import struct

from app.bench.runner import BenchmarkCase, run_suite


class _ModbusServer:
    def __init__(self) -> None:
        self.server = None
        self.port = 0

    async def start(self):
        self.server = await asyncio.start_server(self._handle, "127.0.0.1", 0)
        self.port = self.server.sockets[0].getsockname()[1]

    async def _handle(self, reader, writer):
        try:
            head = await asyncio.wait_for(reader.readexactly(12), timeout=3)
        except (asyncio.IncompleteReadError, asyncio.TimeoutError):
            writer.close()
            return
        trans, proto, _length, unit = struct.unpack_from(">HHHB", head, 0)
        function, address, count = struct.unpack_from(">BHH", head, 7)
        if address >= 900:
            pdu = struct.pack(">BB", function | 0x80, 2)
        else:
            values = [address + i for i in range(min(count, 10))]
            payload = b"".join(struct.pack(">H", v & 0xFFFF) for v in values)
            pdu = struct.pack(">BB", function, len(payload)) + payload
        writer.write(struct.pack(">HHHB", trans, proto, len(pdu) + 1, unit) + pdu)
        await writer.drain()
        writer.close()

    def close(self):
        if self.server:
            self.server.close()


def _case(id_, desc, fn):
    async def _run(fn=fn):
        return {"value": await fn()}

    def _score(result):
        return 1.0 if result["value"].get("ok") else 0.0

    return BenchmarkCase(id_, desc, _run, _score)


async def run_ics_real_lab():
    from app.agent.ics_tools import modbus_read

    server = _ModbusServer()
    await server.start()
    old = os.environ.get("ALLOW_INTERNAL_TARGETS")
    os.environ["ALLOW_INTERNAL_TARGETS"] = "1"

    async def read_holding():
        out = await modbus_read({"host": "127.0.0.1", "port": server.port,
                                 "unit": 1, "address": 10, "count": 2, "function": 3})
        return {**out, "ok": out.get("values") == [10, 11]}

    async def read_input():
        out = await modbus_read({"host": "127.0.0.1", "port": server.port,
                                 "unit": 2, "address": 0, "count": 1, "function": 4})
        return {**out, "ok": out.get("values") == [0]}

    async def exception():
        out = await modbus_read({"host": "127.0.0.1", "port": server.port,
                                 "unit": 1, "address": 999, "count": 1})
        return {**out, "ok": out.get("error") == "modbus exception"}

    async def bad_function():
        out = await modbus_read({"host": "127.0.0.1", "port": server.port,
                                 "unit": 1, "address": 0, "function": 6})
        return {**out, "ok": "only read function" in str(out.get("error", ""))}

    async def closed_port():
        out = await modbus_read({"host": "127.0.0.1", "port": 1,
                                 "unit": 1, "address": 0, "count": 1})
        return {**out, "ok": "error" in out}

    cases = [
        _case("icsr-01", "读取保持寄存器", read_holding),
        _case("icsr-02", "读取输入寄存器", read_input),
        _case("icsr-03", "Modbus 异常", exception),
        _case("icsr-04", "拒绝写功能码", bad_function),
        _case("icsr-05", "关闭端口", closed_port),
    ]
    try:
        return await run_suite("P5-ICS-Real", cases, timeout_s=10)
    finally:
        server.close()
        if old is None:
            os.environ.pop("ALLOW_INTERNAL_TARGETS", None)
        else:
            os.environ["ALLOW_INTERNAL_TARGETS"] = old
