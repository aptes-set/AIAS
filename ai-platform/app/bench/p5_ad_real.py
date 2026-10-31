"""P5 AD 真实本机 LDAP lab：OpenLDAP 容器 + ldap_search 只读查询。

启动（宿主机）：
  docker run -d --name sx-openldap --network sentinel-net \
    -e LDAP_ORGANISATION=Sentinel -e LDAP_DOMAIN=sentinel.test \
    -e LDAP_ADMIN_PASSWORD=admin osixia/openldap:1.5.0
运行：
  WEB3_RPC_URL 不适用；AD_HOST=sx-openldap python -m ...
"""
from __future__ import annotations

import os

from app.bench.runner import BenchmarkCase, run_suite

HOST = os.getenv("AD_HOST", "sx-openldap")
BASE = "dc=sentinel,dc=test"


def _case(id_, desc, password, filter_, check):
    async def _run():
        from app.agent.ad_endpoint_tools import ldap_search

        return {"value": await ldap_search({
            "host": HOST, "port": 389,
            "bindDn": "cn=admin," + BASE, "password": password,
            "baseDn": BASE, "filter": filter_,
            "attributes": ["cn", "objectClass"], "limit": 10,
        })}

    def _score(result, check=check):
        return 1.0 if check(result["value"]) else 0.0

    return BenchmarkCase(id_, desc, _run, _score)


def ad_cases():
    return [
        _case("adr-01", "管理员绑定+根搜索", "admin", "(objectClass=*)",
              lambda v: v.get("ok") is True and v.get("count", 0) >= 1),
        _case("adr-02", "organization 过滤", "admin", "(objectClass=organization)",
              lambda v: any("organization" in e.get("objectClass", []) for e in v.get("entries", []))),
        _case("adr-03", "dcObject 过滤", "admin", "(objectClass=dcObject)",
              lambda v: v.get("count") == 1),
        _case("adr-04", "错误口令", "wrong", "(objectClass=*)",
              lambda v: "error" in v),
        _case("adr-05", "不存在的 cn", "admin", "(cn=definitely-missing)",
              lambda v: v.get("count") == 0),
    ]


async def run_ad_real_lab():
    return await run_suite("P5-AD-Real", ad_cases(), timeout_s=15)
