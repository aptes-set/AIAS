import sys
import os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import json
import pytest
from unittest.mock import AsyncMock, patch
from core.vuln_engine.info_leak_engine import InfoLeakEngine


@pytest.fixture
def engine():
    return InfoLeakEngine()


@pytest.mark.asyncio
async def test_git_leak_detection(engine):
    """Git 泄露检测"""
    target = "http://example.com"
    with patch.object(engine, '_fetch', new_callable=AsyncMock) as mock_fetch:
        async def side_effect(session, url, *args, **kwargs):
            if ".git/config" in url:
                return ("[core]\nrepositoryformatversion = 0\n", 200)
            return (None, 404)
        mock_fetch.side_effect = side_effect

        # 直接测试 _is_git_content 方法
        assert engine._is_git_content("[core]\nrepositoryformatversion = 0") is True
        assert engine._is_git_content("normal text") is False


@pytest.mark.asyncio
async def test_cloud_credentials_extraction(engine):
    """云凭证提取测试"""
    text = """
    AWS Access Key: AKIAIOSFODNN7EXAMPLE
    AWS Secret: wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY
    阿里云 Key: LTAI4FwvHt5sU7g9h
    腾讯云 Key: AKIDz8krbsJ5yKBZQpn74WFkmLPx3gnPhESA
    Google Key: GOOGABCDEFGHIJKLMNOPQRSTUVWXYZ
    """
    results = []
    engine._extract_cloud_credentials(text, results)
    types = [r["type"] for r in results]
    assert "aws_access_key" in types
    assert "aliyun_access_key" in types
    assert "tencent_access_key" in types
    assert "gcp_api_key" in types


@pytest.mark.asyncio
async def test_internal_data_extraction(engine):
    """内部数据提取测试"""
    text = """
    Email: test@example.com
    手机: 13800138000
    IP: 192.168.1.1
    IPv6: 2001:0db8:85a3:0000:0000:8a2e:0370:7334
    身份证: 110101199001011234
    银行卡: 6222021234567890123
    JWT: eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIxMjM0NTY3ODkwIiwibmFtZSI6IkpvaG4gRG9lIiwiaWF0IjoxNTE2MjM5MDIyfQ.SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c
    """
    results = []
    engine._extract_internal_data(text, results)
    types = [r["type"] for r in results]
    assert "emails" in types
    assert "phones" in types
    assert "ipv4" in types
    assert "ipv6" in types
    assert "id_card" in types
    assert "bank_card" in types
    assert "jwt" in types


@pytest.mark.asyncio
async def test_sensitive_file_validation(engine):
    """敏感文件验证测试"""
    env_content = "APP_KEY=base64:abc123\nDATABASE_URL=mysql://localhost/db"
    assert engine._validate_sensitive_file("/.env", env_content) == "env_file"

    git_content = "[core]\nrepositoryformatversion = 0"
    assert engine._validate_sensitive_file("/.git/config", git_content) == "git_file"

    ssh_content = "-----BEGIN RSA PRIVATE KEY-----\nMIIEpAIBAAKCAQEA..."
    assert engine._validate_sensitive_file("/id_rsa", ssh_content) == "ssh_key"

    sql_content = "CREATE TABLE users (id INT);\nINSERT INTO users VALUES (1);"
    assert engine._validate_sensitive_file("/backup.sql", sql_content) == "backup_file"

    phpinfo_content = "phpinfo()\nPHP Version 7.4.33"
    assert engine._validate_sensitive_file("/phpinfo.php", phpinfo_content) == "phpinfo"


@pytest.mark.asyncio
async def test_source_map_detection(engine):
    """Source Map 检测测试"""
    source_map_json = json.dumps({
        "version": 3,
        "sources": ["webpack:///src/app.js", "webpack:///src/admin.js"],
        "sourcesContent": ["const SECRET_KEY = 'abc123';\n", "const API_TOKEN = 'xyz789';\n"],
        "mappings": "AAAA"
    })

    with patch.object(engine, '_fetch', new_callable=AsyncMock) as mock_fetch:
        async def side_effect(session, url, *args, **kwargs):
            if ".js.map" in url:
                return (source_map_json, 200)
            return (None, 404)
        mock_fetch.side_effect = side_effect

        results = {"source_map": []}
        await engine._detect_source_map(None, "http://example.com", results)

        # 验证解析结果
        assert len(results["source_map"]) > 0
        details = results["source_map"][0]["details"]
        assert "sources" in details
        assert details["source_count"] >= 2


@pytest.mark.asyncio
async def test_no_false_positive(engine):
    """防误报测试：正常页面不应报告"""
    target = "http://example.com"

    with patch.object(engine, '_fetch', new_callable=AsyncMock) as mock_fetch:
        async def side_effect(session, url, *args, **kwargs):
            # 只有首页返回正常内容，其他全部返回 404
            if url == target or url == target + "/":
                return ("<html><body>Welcome to Example</body></html>", 200)
            return (None, 404)
        mock_fetch.side_effect = side_effect

        result = await engine.scan(target)
        assert result["evidence"] is None
        assert "未发现" in result["detail"]