"""P5 域包离线 lab 检查（AD / endpoint / web3 / ICS）。

这些是**确定性离线 lab**：用固定样本验证域工具/解析器行为，不替代真实靶场；
每个域 5 条，报告可直接作为 P5 域包覆盖证据。
"""
from __future__ import annotations

import struct

from app.agent.ad_endpoint_tools import (
    analyze_adcs, analyze_ldap_filter, ldap_escape,
    scan_linux_persistence, scan_windows_persistence,
)
from app.agent.ics_tools import build_modbus_read, parse_modbus_read
from app.agent.web3_tools import scan_solidity
from app.bench.runner import BenchmarkCase, run_suite


def _case(id_, desc, fn, expected):
    async def _run(fn=fn):
        return {"value": fn()}

    def _score(result, expected=expected):
        return 1.0 if expected(result["value"]) else 0.0

    return BenchmarkCase(id_, desc, _run, _score)


def ad_cases() -> list[BenchmarkCase]:
    return [
        _case("ad-01", "LDAP * 转义", lambda: ldap_escape("a*b"), lambda v: v == "a\\2ab"),
        _case("ad-02", "LDAP filter breakout", lambda: analyze_ldap_filter("(&(uid=*)(x=*))", user_input="*)(uid=*"),
              lambda v: v["risk"] == "high" and any(f["rule"] == "ldap.filter_breakout" for f in v["findings"])),
        _case("ad-03", "ADCS 报名表单", lambda: analyze_adcs(200, "certsrv request a certificate"),
              lambda v: any(f["rule"] == "adcs.enrollment_form" for f in v["findings"])),
        _case("ad-04", "ADCS 认证挑战", lambda: analyze_adcs(401, "auth"),
              lambda v: v["findings"] and v["findings"][0]["risk"] == "info"),
        _case("ad-05", "LDAP 通配 admin", lambda: analyze_ldap_filter("(sAMAccountName=admin*)"),
              lambda v: any(f["rule"] == "ldap.wildcard_admin" for f in v["findings"])),
    ]


def endpoint_cases() -> list[BenchmarkCase]:
    return [
        _case("ep-01", "Windows Run 键", lambda: scan_windows_persistence(r"HKCU\...\CurrentVersion\Run\nx"),
              lambda v: any(f["rule"] == "persistence.run_key" for f in v["findings"])),
        _case("ep-02", "Windows 服务", lambda: scan_windows_persistence(r"HKLM\SYSTEM\CurrentControlSet\Services\x"),
              lambda v: any(f["rule"] == "persistence.services" for f in v["findings"])),
        _case("ep-03", "Windows AppInit", lambda: scan_windows_persistence("AppInit_DLLs=x.dll"),
              lambda v: any(f["rule"] == "persistence.appinit" for f in v["findings"])),
        _case("ep-04", "Linux cron", lambda: scan_linux_persistence("@reboot /tmp/x"),
              lambda v: any(f["rule"] == "persistence.cron" for f in v["findings"])),
        _case("ep-05", "Linux LD_PRELOAD", lambda: scan_linux_persistence("LD_PRELOAD=/tmp/x.so"),
              lambda v: any(f["rule"] == "persistence.ld_preload" for f in v["findings"])),
    ]


def web3_cases() -> list[BenchmarkCase]:
    return [
        _case("w3-01", "tx.origin 授权", lambda: scan_solidity("require(tx.origin == owner);"),
              lambda v: any(f["rule"] == "solidity.tx_origin_auth" for f in v["findings"])),
        _case("w3-02", "delegatecall", lambda: scan_solidity("target.delegatecall(data);"),
              lambda v: any(f["rule"] == "solidity.delegatecall" for f in v["findings"])),
        _case("w3-03", "selfdestruct", lambda: scan_solidity("selfdestruct(payable(msg.sender));"),
              lambda v: any(f["rule"] == "solidity.selfdestruct" for f in v["findings"])),
        _case("w3-04", "unchecked", lambda: scan_solidity("unchecked { x += 1; }"),
              lambda v: any(f["rule"] == "solidity.unchecked" for f in v["findings"])),
        _case("w3-05", "干净合约", lambda: scan_solidity("contract A { uint x; }"),
              lambda v: v["count"] == 0),
    ]


def ics_cases() -> list[BenchmarkCase]:
    return [
        _case("ics-01", "构建读请求", lambda: build_modbus_read(1, 0, 2, 3),
              lambda v: v[7] == 3 and len(v) == 12),
        _case("ics-02", "解析寄存器", lambda: parse_modbus_read(
            struct.pack(">HHHBB", 1, 0, 7, 1, 3) + bytes([4, 0, 10, 0, 20])),
              lambda v: v["values"] == [10, 20]),
        _case("ics-03", "解析异常", lambda: parse_modbus_read(
            struct.pack(">HHHBBB", 1, 0, 3, 1, 0x83, 2)),
              lambda v: v["error"] == "modbus exception" and v["exception"] == 2),
        _case("ics-04", "短响应", lambda: parse_modbus_read(b"\x00"), lambda v: "error" in v),
        _case("ics-05", "功能码 4", lambda: build_modbus_read(1, 10, 1, 4),
              lambda v: v[7] == 4),
    ]


async def run_p5_labs():
    return {
        "AD": await run_suite("P5-AD", ad_cases()),
        "Endpoint": await run_suite("P5-Endpoint", endpoint_cases()),
        "Web3": await run_suite("P5-Web3", web3_cases()),
        "ICS": await run_suite("P5-ICS", ics_cases()),
    }
