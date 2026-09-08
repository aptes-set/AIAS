from core.vuln_engine.weak_password_engine import WeakPasswordEngine

def test_weak_protocol_redis():
    assert WeakPasswordEngine()._get_protocol_name(6379) == "redis"

def test_weak_protocol_smb():
    assert WeakPasswordEngine()._get_protocol_name(445) == "smb"

def test_weak_protocol_unknown():
    assert WeakPasswordEngine()._get_protocol_name(9999) == "unknown"

def test_weak_smb_credentials_include_common_pairs():
    e = WeakPasswordEngine()
    pairs = e._build_smb_credentials(["administrator", "admin", "guest"], ["123456", "password"])
    assert ("admin", "admin") in pairs
    assert ("guest", "guest") in pairs
