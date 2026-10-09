import asyncio
from unittest.mock import AsyncMock, patch
from core.vuln_engine.sql_injection_engine import SQLInjectionEngine
from plugins.sql_injection_plugin import SQLInjectionPlugin

def test_sql_extract_params():
    e = SQLInjectionEngine()
    assert e._extract_params("http://mock/item?id=1&name=alice") == {"id": "1", "name": "alice"}

def test_sql_replace_param_encodes_value():
    e = SQLInjectionEngine()
    u = e._replace_param("http://mock/item?id=1", "id", "a b")
    assert "id=a+b" in u

def test_sql_replace_param_raw_preserves_payload():
    e = SQLInjectionEngine()
    u = e._replace_param_raw("http://mock/item?id=1", "id", "' OR 1=1--")
    assert "' OR 1=1--" in u

def test_sql_norm_text_collapses_whitespace():
    e = SQLInjectionEngine()
    assert e._norm_text("a\n  b\tc") == "a b c"

def test_sql_db_error_mysql():
    e = SQLInjectionEngine()
    assert e._looks_like_db_error("You have an error in your SQL syntax; MySQL") is True

def test_sql_db_error_postgresql():
    e = SQLInjectionEngine()
    assert e._looks_like_db_error("PostgreSQL ERROR: syntax error") is True

def test_sql_db_error_normal_page():
    e = SQLInjectionEngine()
    assert e._looks_like_db_error("Welcome to the product page") is False

def test_sql_plugin_delegates_to_engine():
    async def run():
        fake = {"vuln_name": "SQL Injection", "confidence": 0.9}
        with patch("plugins.sql_injection_plugin.SQLInjectionEngine") as cls:
            cls.return_value.scan = AsyncMock(return_value=fake)
            result = await SQLInjectionPlugin().run("http://mock/item?id=1")
            assert result == fake
            cls.return_value.scan.assert_awaited_once()
    asyncio.run(run())

def test_sql_plugin_passes_options():
    async def run():
        with patch("plugins.sql_injection_plugin.SQLInjectionEngine") as cls:
            cls.return_value.scan = AsyncMock(return_value={"confidence": 0})
            opts = {"timeout": 1, "DBMS": "mysql"}
            await SQLInjectionPlugin().run("http://mock/item?id=1", opts)
            cls.return_value.scan.assert_awaited_once_with("http://mock/item?id=1", opts)
    asyncio.run(run())

def test_sql_plugin_normal_target_no_finding():
    async def run():
        with patch("plugins.sql_injection_plugin.SQLInjectionEngine") as cls:
            cls.return_value.scan = AsyncMock(return_value={"evidence": None, "confidence": 0, "detail": "未发现"})
            result = await SQLInjectionPlugin().run("http://mock/normal?id=1")
            assert result["evidence"] is None
            assert result["confidence"] == 0
    asyncio.run(run())
