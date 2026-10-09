import sys
import os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import asyncio
import pytest
from unittest.mock import AsyncMock, patch, MagicMock
from plugins.alive_detect_plugin import AliveDetectPlugin
from plugins.os_fingerprint_plugin import OSFingerprintPlugin


@pytest.fixture
def alive_plugin():
    return AliveDetectPlugin()


@pytest.fixture
def os_plugin():
    return OSFingerprintPlugin()


# ========== 存活探测测试 ==========

@pytest.mark.asyncio
async def test_icmp_ping_windows(alive_plugin):
    """测试 Windows 平台 ICMP Ping"""
    with patch('platform.system', return_value='Windows'):
        with patch('asyncio.create_subprocess_exec') as mock_exec:
            mock_process = AsyncMock()
            mock_process.returncode = 0
            mock_process.communicate = AsyncMock(return_value=(b'Reply from 192.168.1.1: TTL=64', b''))
            mock_exec.return_value = mock_process

            result = await alive_plugin._icmp_ping("192.168.1.1", 2)
            assert result is True


@pytest.mark.asyncio
async def test_icmp_ping_linux(alive_plugin):
    """测试 Linux 平台 ICMP Ping"""
    with patch('platform.system', return_value='Linux'):
        with patch('asyncio.create_subprocess_exec') as mock_exec:
            mock_process = AsyncMock()
            mock_process.returncode = 0
            mock_process.communicate = AsyncMock(return_value=(b'1 packets received', b''))
            mock_exec.return_value = mock_process

            result = await alive_plugin._icmp_ping("192.168.1.1", 2)
            assert result is True


@pytest.mark.asyncio
async def test_icmp_ping_fail(alive_plugin):
    """测试 Ping 失败"""
    with patch('platform.system', return_value='Windows'):
        with patch('asyncio.create_subprocess_exec') as mock_exec:
            mock_process = AsyncMock()
            mock_process.returncode = 1
            mock_process.communicate = AsyncMock(return_value=(b'Request timed out', b''))
            mock_exec.return_value = mock_process

            result = await alive_plugin._icmp_ping("192.168.1.1", 2)
            assert result is False


@pytest.mark.asyncio
async def test_tcp_scan(alive_plugin):
    """测试 TCP 端口扫描"""
    with patch('asyncio.open_connection', new_callable=AsyncMock) as mock_conn:
        async def mock_open_connection(host, port, *args, **kwargs):
            if port == 80:
                return (MagicMock(), MagicMock())
            raise Exception("Connection refused")
        mock_conn.side_effect = mock_open_connection

        sem = asyncio.Semaphore(10)
        result = await alive_plugin._tcp_scan("192.168.1.1", [80, 443], 1, sem)
        assert 80 in result
        assert 443 not in result


@pytest.mark.asyncio
async def test_parse_targets_cidr(alive_plugin):
    """测试 CIDR 格式解析"""
    targets = alive_plugin._parse_targets("192.168.1.0/30")
    assert len(targets) == 2
    assert "192.168.1.1" in targets
    assert "192.168.1.2" in targets


@pytest.mark.asyncio
async def test_parse_targets_single(alive_plugin):
    """测试单个 IP 解析"""
    targets = alive_plugin._parse_targets("192.168.1.1")
    assert targets == ["192.168.1.1"]


@pytest.mark.asyncio
async def test_parse_targets_large_cidr(alive_plugin):
    """测试大网段截断（/8 只取前 65536 个）"""
    with patch('ipaddress.ip_network') as mock_network:
        mock_net = MagicMock()
        mock_net.prefixlen = 8
        # 模拟 hosts 返回 100000 个
        mock_net.hosts.return_value = [f"10.0.0.{i}" for i in range(100000)]
        mock_network.return_value = mock_net

        targets = alive_plugin._parse_targets("10.0.0.0/8")
        assert len(targets) == 65536  # 被截断


# ========== OS 指纹测试 ==========

def test_os_determine_linux_by_ttl(os_plugin):
    """测试通过 TTL 判断 Linux"""
    result = os_plugin._determine_os(ttl=64, ports=[22, 80, 443])
    assert result["os_guess"] == "Linux/Unix"
    assert result["confidence"] >= 0.7


def test_os_determine_windows_by_ttl(os_plugin):
    """测试通过 TTL 判断 Windows"""
    result = os_plugin._determine_os(ttl=128, ports=[135, 139, 445])
    assert result["os_guess"] == "Windows"
    assert result["confidence"] >= 0.7


def test_os_determine_network_device(os_plugin):
    """测试通过 TTL 判断网络设备"""
    result = os_plugin._determine_os(ttl=255, ports=[80, 161])
    assert result["os_guess"] == "网络设备"
    assert result["confidence"] >= 0.5


def test_os_determine_ports_only(os_plugin):
    """测试仅通过端口组合判断（无 TTL）"""
    result = os_plugin._determine_os(ttl=None, ports=[135, 139, 445, 3389])
    assert result["os_guess"] == "Windows"
    assert result["confidence"] >= 0.5  # 修复：无 TTL 时置信度较低


def test_os_determine_ports_only_linux(os_plugin):
    """测试仅通过端口组合判断 Linux"""
    result = os_plugin._determine_os(ttl=None, ports=[22, 3306, 5432])
    assert result["os_guess"] == "Linux/Unix"
    assert result["confidence"] >= 0.5


def test_os_confidence_boost(os_plugin):
    """测试 TTL + 端口组合一致时置信度提升"""
    result = os_plugin._determine_os(ttl=64, ports=[22, 80, 443])
    assert result["confidence"] >= 0.75


def test_os_unknown(os_plugin):
    """测试无法识别的情况"""
    result = os_plugin._determine_os(ttl=None, ports=[])
    assert result["os_guess"] == "Unknown"
    assert result["confidence"] == 0.0


@pytest.mark.asyncio
async def test_os_fingerprint_run(os_plugin):
    """测试 OS 指纹插件整体运行"""
    with patch.object(os_plugin, '_quick_port_scan', new_callable=AsyncMock) as mock_scan:
        mock_scan.return_value = [22, 80, 443]
        with patch.object(os_plugin, '_get_ttl_from_syn', new_callable=AsyncMock) as mock_ttl:
            mock_ttl.return_value = 64
            result = await os_plugin.run("192.168.1.1")
            assert result["os_guess"] == "Linux/Unix"
            assert "target" in result


# ========== 额外测试：端口组合规则覆盖 ==========

def test_os_port_rule_windows_smb(os_plugin):
    """测试 Windows NetBIOS/SMB 端口组合"""
    result = os_plugin._determine_os(ttl=None, ports=[135, 139, 445])
    assert result["os_guess"] == "Windows"
    assert result["confidence"] >= 0.4


def test_os_port_rule_network_device(os_plugin):
    """测试网络设备端口组合"""
    result = os_plugin._determine_os(ttl=None, ports=[80, 443, 161])
    assert result["os_guess"] == "网络设备"
    assert result["confidence"] >= 0.4