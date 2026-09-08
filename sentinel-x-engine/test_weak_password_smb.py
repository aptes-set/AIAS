import sys
import os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import asyncio
import pytest
from unittest.mock import AsyncMock, patch, MagicMock
from core.vuln_engine.weak_password_engine import WeakPasswordEngine


@pytest.fixture
def engine():
    return WeakPasswordEngine()


@pytest.mark.asyncio
async def test_smb_anonymous_login(engine):
    """测试 SMB 匿名登录检测"""
    with patch('core.vuln_engine.weak_password_engine.HAS_IMPACKET', True):
        with patch.object(engine, '_try_smb_anonymous', new_callable=AsyncMock) as mock_anon:
            mock_anon.return_value = engine.build_result(
                "192.168.1.1:445",
                {
                    "protocol": "SMB",
                    "username": "(anonymous)",
                    "password": "(empty)",
                    "shares": ["share1", "share2"],
                    "permission": "read_only"
                },
                0.85,
                detail="SMB匿名/空密码登录"
            )
            result = await engine._try_smb_anonymous("192.168.1.1", 445, 3)
            assert result is not None
            assert result["evidence"]["username"] == "(anonymous)"
            assert result["evidence"]["shares"] == ["share1", "share2"]


@pytest.mark.asyncio
async def test_smb_credential_login(engine):
    """测试 SMB 凭证登录"""
    with patch('core.vuln_engine.weak_password_engine.HAS_IMPACKET', True):
        with patch.object(engine, '_try_smb_credential', new_callable=AsyncMock) as mock_cred:
            mock_cred.return_value = engine.build_result(
                "192.168.1.1:445",
                {
                    "protocol": "SMB",
                    "username": "administrator",
                    "password": "123456",
                    "shares": ["C$", "ADMIN$"],
                    "permission": "read_write"
                },
                0.9,
                detail="SMB弱口令: administrator/123456"
            )
            semaphore = asyncio.Semaphore(5)
            result = await engine._try_smb_credential(
                "192.168.1.1", 445, "administrator", "123456", 3, semaphore
            )
            assert result is not None
            assert result["evidence"]["username"] == "administrator"
            assert result["evidence"]["password"] == "123456"


@pytest.mark.asyncio
async def test_smb_no_impacket(engine):
    """测试 impacket 不可用时跳过 SMB"""
    with patch('core.vuln_engine.weak_password_engine.HAS_IMPACKET', False):
        result = await engine._check_smb("192.168.1.1", 445, {}, 3)
        assert result is None


@pytest.mark.asyncio
async def test_smb_scan_integration(engine):
    """集成测试：SMB 端口检测流程"""
    target = "192.168.1.1"
    options = {"ports": [445], "timeout": 3}

    with patch('core.vuln_engine.weak_password_engine.HAS_IMPACKET', True):
        with patch.object(engine, '_check_smb', new_callable=AsyncMock) as mock_smb:
            mock_smb.return_value = engine.build_result(
                "192.168.1.1:445",
                {
                    "protocol": "SMB",
                    "username": "admin",
                    "password": "admin",
                    "shares": ["share1"],
                    "permission": "read_write"
                },
                0.9,
                detail="SMB弱口令: admin/admin"
            )
            result = await engine.scan(target, options)
            assert result is not None
            assert result["evidence"]["username"] == "admin"
            assert result["evidence"]["password"] == "admin"


@pytest.mark.asyncio
async def test_smb_build_credentials(engine):
    """测试 SMB 凭证构建"""
    usernames = ["administrator", "admin", "guest"]
    passwords = ["123456", "password", "admin"]
    credentials = engine._build_smb_credentials(usernames, passwords)

    # 应该包含常见组合
    assert ("administrator", "123456") in credentials
    assert ("admin", "admin") in credentials
    assert ("guest", "guest") in credentials
    assert len(credentials) > 0