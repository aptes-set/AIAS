"""P5 AD/终端域工具：LDAP 过滤器、ADCS、Windows/Linux 持久化。"""
from __future__ import annotations

import pytest

from app.agent.ad_endpoint_tools import (
    analyze_adcs,
    analyze_ldap_filter,
    ldap_escape,
    scan_linux_persistence,
    scan_windows_persistence,
)
from app.agent.executor import TOOL_NAMES


def test_ldap_escape_and_injection():
    assert ldap_escape("a*(b)") == "a\\2a\\28b\\29"
    out = analyze_ldap_filter("(&(uid=*)(userPassword=*))", user_input="*)(uid=*")
    assert out["risk"] == "high"
    assert any(f["rule"] == "ldap.filter_breakout" for f in out["findings"])
    assert out["escaped"] == "\\2a\\29\\28uid=\\2a"


def test_adcs_web_exposure():
    out = analyze_adcs(200, "Certificate Services <a href='/certsrv/certfnsh.asp'>Request a certificate</a>")
    assert {f["rule"] for f in out["findings"]} == {"adcs.web_enrollment", "adcs.enrollment_form"}
    assert analyze_adcs(401, "auth")["findings"][0]["risk"] == "info"


def test_windows_persistence_rules():
    text = r"""
    [HKCU\Software\Microsoft\Windows\CurrentVersion\Run]
    Updater = C:\Users\a\updater.exe
    [HKLM\SYSTEM\CurrentControlSet\Services\evil]
    ImagePath = C:\evil.exe
    schtasks /create /tn x /tr evil.exe
    """
    out = scan_windows_persistence(text)
    rules = {f["rule"] for f in out["findings"]}
    assert {"persistence.run_key", "persistence.services",
            "persistence.imagepath", "persistence.scheduled_task"} <= rules
    assert out["risk"] == "high"


def test_linux_persistence_rules():
    text = """
    @reboot /tmp/x
    */5 * * * * root /tmp/y
    /etc/systemd/system/backdoor.service
    echo x >> /root/.ssh/authorized_keys
    LD_PRELOAD=/tmp/x.so
    """
    out = scan_linux_persistence(text)
    rules = {f["rule"] for f in out["findings"]}
    assert {"persistence.cron", "persistence.systemd",
            "persistence.authorized_keys", "persistence.ld_preload"} <= rules


def test_tools_registered():
    assert {"ldap_filter_check", "adcs_web_check",
            "windows_persistence_scan", "linux_persistence_scan"} <= TOOL_NAMES

@pytest.mark.asyncio
async def test_ldap_search_requires_host_and_base():
    from app.agent.ad_endpoint_tools import ldap_search

    out = await ldap_search({"host": "", "baseDn": ""})
    assert "host and baseDn" in out["error"]


def test_ldap_search_registered():
    assert "ldap_search" in TOOL_NAMES
