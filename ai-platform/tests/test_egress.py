"""Outbound destination policy removed: only syntax validation remains."""
from urllib.parse import urlparse

import pytest

from app.security import egress


def test_all_hosts_allowed_without_env(monkeypatch):
    """No host/IP allow-list, including metadata/private/loopback/Docker names."""
    monkeypatch.delenv("ALLOW_INTERNAL_TARGETS", raising=False)
    for host in ("169.254.169.254", "100.100.100.200", "127.0.0.1",
                 "10.0.0.5", "192.168.1.1", "172.16.0.1", "::1",
                 "cp2-sqli-target", "redis", "example.com"):
        egress.check_egress(host, 80)


def test_check_url_accepts_http_and_https():
    assert egress.check_url("http://10.1.2.3:8080/a") == "10.1.2.3"
    assert egress.check_url("https://169.254.169.254/latest/meta-data") == "169.254.169.254"


def test_check_url_rejects_non_http_syntax():
    with pytest.raises(egress.EgressBlocked):
        egress.check_url("file:///etc/passwd")
    with pytest.raises(egress.EgressBlocked):
        egress.check_url("gopher://127.0.0.1:6379/_PING")


def test_task_targets_contextmanager_is_compatibility_only():
    with egress.task_targets(["http://10.1.2.3/"]):
        egress.check_egress("10.1.2.3", 80)
    egress.check_egress("10.1.2.3", 80)


def test_empty_host_still_rejected_as_invalid_syntax():
    with pytest.raises(egress.EgressBlocked):
        egress.check_egress("", 80)


def test_resolve_target_placeholder():
    token = egress.set_task_targets(["http://ctf.example.com/base/"])
    try:
        assert egress.resolve_target_url("target") == "http://ctf.example.com/base"
        assert egress.resolve_target_url("/flag") == "http://ctf.example.com/base/flag"
        assert egress.resolve_target_url("http://target/upload?id=1") == \
            "http://ctf.example.com/upload?id=1"
        assert egress.resolve_target_host("target") == "ctf.example.com"
    finally:
        egress.reset_task_targets(token)
