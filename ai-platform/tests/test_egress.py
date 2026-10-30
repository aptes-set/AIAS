"""Egress policy tests: metadata always blocked, private only with scope."""
import pytest

from app.security import egress


def test_metadata_always_blocked(monkeypatch):
    monkeypatch.setenv("ALLOW_INTERNAL_TARGETS", "1")
    with pytest.raises(egress.EgressBlocked):
        egress.check_egress("169.254.169.254", 80)
    with pytest.raises(egress.EgressBlocked):
        egress.check_egress("100.100.100.200", 80)


def test_private_blocked_by_default(monkeypatch):
    monkeypatch.setenv("ALLOW_INTERNAL_TARGETS", "0")
    for host in ("127.0.0.1", "10.0.0.5", "192.168.1.1", "172.16.0.1", "::1"):
        with pytest.raises(egress.EgressBlocked):
            egress.check_egress(host, 80)


def test_docker_service_name_blocked_by_default(monkeypatch):
    monkeypatch.setenv("ALLOW_INTERNAL_TARGETS", "0")
    with pytest.raises(egress.EgressBlocked):
        egress.check_egress("cp2-sqli-target", 80)
    with pytest.raises(egress.EgressBlocked):
        egress.check_egress("redis", 6379)


def test_task_target_is_allowed(monkeypatch):
    monkeypatch.setenv("ALLOW_INTERNAL_TARGETS", "0")
    token = egress.set_task_targets(["http://127.0.0.1:8000"])
    try:
        egress.check_egress("127.0.0.1", 8000)
    finally:
        egress.reset_task_targets(token)


def test_public_ip_allowed(monkeypatch):
    monkeypatch.setenv("ALLOW_INTERNAL_TARGETS", "0")
    egress.check_egress("93.184.216.34", 80)


def test_check_url_rejects_non_http():
    with pytest.raises(egress.EgressBlocked):
        egress.check_url("file:///etc/passwd")
    with pytest.raises(egress.EgressBlocked):
        egress.check_url("gopher://127.0.0.1:6379/_PING")


def test_task_targets_contextmanager(monkeypatch):
    monkeypatch.setenv("ALLOW_INTERNAL_TARGETS", "0")
    with egress.task_targets(["http://10.1.2.3/"]):
        egress.check_egress("10.1.2.3", 80)
    with pytest.raises(egress.EgressBlocked):
        egress.check_egress("10.1.2.3", 80)


def test_resolve_target_placeholder(monkeypatch):
    monkeypatch.setenv("ALLOW_INTERNAL_TARGETS", "0")
    token = egress.set_task_targets(["http://ctf.example.com/base/"])
    try:
        assert egress.resolve_target_url("target") == "http://ctf.example.com/base"
        assert egress.resolve_target_url("/flag") == "http://ctf.example.com/base/flag"
        # LLM 常见的 http://target/... 也必须换成真实 host，保留 path/query
        assert egress.resolve_target_url("http://target/upload?id=1") == \
            "http://ctf.example.com/upload?id=1"
        egress.check_egress("target", 80)
    finally:
        egress._task_hosts.reset(token)
