import sys
import os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import pytest
from unittest.mock import AsyncMock, patch
from core.vuln_engine.path_traversal_engine import PathTraversalEngine
from core.payload_transformer import PayloadLibrary


@pytest.fixture
def engine():
    return PathTraversalEngine()


@pytest.mark.asyncio
async def test_traversal_linux_detection(engine):
    """Linux 路径穿越检测：/etc/passwd 特征"""
    target = "http://example.com/index.php?file=test"
    with patch.object(engine, '_fetch', new_callable=AsyncMock) as mock_fetch:
        async def side_effect(session, url, *args, **kwargs):
            if url == target:
                return ("", 200)
            return ("root:x:0:0:root:/root:/bin/bash\n", 200)
        mock_fetch.side_effect = side_effect
        with patch.object(PayloadLibrary, 'payloads') as mock_payloads:
            mock_payloads.return_value = [{"payload": "../../etc/passwd", "platform": "linux"}]
            with patch.object(engine.transformer, 'generate_variants', return_value=["../../etc/passwd"]):
                result = await engine.scan(target)
                assert result["evidence"] is not None
                assert "路径穿越成功" in result["detail"]
                assert result["evidence"]["platform"] == "linux"


@pytest.mark.asyncio
async def test_traversal_windows_detection(engine):
    """Windows 路径穿越检测：win.ini 特征"""
    target = "http://example.com/index.php?file=test"
    with patch.object(engine, '_fetch', new_callable=AsyncMock) as mock_fetch:
        async def side_effect(session, url, *args, **kwargs):
            if url == target:
                return ("", 200)
            return ("[fonts]\r\n", 200)
        mock_fetch.side_effect = side_effect
        with patch.object(PayloadLibrary, 'payloads') as mock_payloads:
            mock_payloads.return_value = [{"payload": "..\\..\\windows\\win.ini", "platform": "windows"}]
            with patch.object(engine.transformer, 'generate_variants', return_value=["..\\..\\windows\\win.ini"]):
                result = await engine.scan(target)
                assert result["evidence"] is not None
                assert "路径穿越成功" in result["detail"]
                assert result["evidence"]["platform"] == "windows"


@pytest.mark.asyncio
async def test_no_false_positive(engine):
    """防误报：基线已有特征不应报告"""
    target = "http://example.com/index.php?file=test"
    with patch.object(engine, '_fetch', new_callable=AsyncMock) as mock_fetch:
        mock_fetch.return_value = ("root:x:0:0:root:/root:/bin/bash\n", 200)
        with patch.object(PayloadLibrary, 'payloads') as mock_payloads:
            mock_payloads.return_value = [{"payload": "../../etc/passwd", "platform": "linux"}]
            with patch.object(engine.transformer, 'generate_variants', return_value=["../../etc/passwd"]):
                result = await engine.scan(target)
                assert result["evidence"] is None
                assert "未发现" in result["detail"]


@pytest.mark.asyncio
async def test_404_filter(engine):
    """404 页面过滤"""
    target = "http://example.com/index.php?file=test"
    with patch.object(engine, '_fetch', new_callable=AsyncMock) as mock_fetch:
        async def side_effect(session, url, *args, **kwargs):
            if url == target:
                return ("", 200)
            return ("404 Not Found", 404)
        mock_fetch.side_effect = side_effect
        with patch.object(PayloadLibrary, 'payloads') as mock_payloads:
            mock_payloads.return_value = [{"payload": "../../etc/passwd", "platform": "linux"}]
            with patch.object(engine.transformer, 'generate_variants', return_value=["../../etc/passwd"]):
                result = await engine.scan(target)
                assert result["evidence"] is None
                assert "未发现" in result["detail"]


@pytest.mark.asyncio
async def test_encoded_payload(engine):
    """编码绕过：URL 编码 payload"""
    target = "http://example.com/index.php?file=test"
    with patch.object(engine, '_fetch', new_callable=AsyncMock) as mock_fetch:
        async def side_effect(session, url, *args, **kwargs):
            if url == target:
                return ("", 200)
            return ("root:x:0:0:root:/root:/bin/bash\n", 200)
        mock_fetch.side_effect = side_effect
        with patch.object(PayloadLibrary, 'payloads') as mock_payloads:
            mock_payloads.return_value = [{"payload": "..%2fetc%2fpasswd", "platform": "linux"}]
            with patch.object(engine.transformer, 'generate_variants', return_value=["..%2fetc%2fpasswd"]):
                result = await engine.scan(target)
                assert result["evidence"] is not None
                assert "路径穿越成功" in result["detail"]


@pytest.mark.asyncio
async def test_no_params(engine):
    """无参数时返回未发现"""
    target = "http://example.com/index.html"
    result = await engine.scan(target)
    assert result["evidence"] is None
    assert "未发现可测试参数" in result["detail"]


@pytest.mark.asyncio
async def test_platform_filter(engine):
    """
    平台过滤测试：platform='linux' 时只测试 Linux payload，
    应正确检测 Linux 漏洞，且 Windows payload 不被尝试
    """
    target = "http://example.com/index.php?file=test"
    mock_fetch = AsyncMock()
    called_urls = []

    async def side_effect(session, url, *args, **kwargs):
        called_urls.append(url)
        if url == target:
            return ("", 200)
        # 所有非基线请求都返回 Linux 特征（因为 Windows payload 不会被尝试）
        return ("root:x:0:0:root:/root:/bin/bash\n", 200)

    mock_fetch.side_effect = side_effect

    with patch.object(engine, '_fetch', mock_fetch):
        with patch.object(PayloadLibrary, 'payloads') as mock_payloads:
            mock_payloads.return_value = [
                {"payload": "../../etc/passwd", "platform": "linux"},
                {"payload": "..\\..\\windows\\win.ini", "platform": "windows"},
            ]
            with patch.object(engine.transformer, 'generate_variants',
                              side_effect=lambda p, **kw: [p]):
                result = await engine.scan(target, {"platform": "linux"})

    # 应检测到 Linux 漏洞
    assert result["evidence"] is not None
    assert result["evidence"]["platform"] == "linux"
    assert "路径穿越成功" in result["detail"]

    # 验证：Windows payload 没有被尝试（URL 中不应包含 win.ini 的编码形式）
    # 因为 URL 编码，win.ini 可能变成 win%2Eini 或 windows%2Fwin.ini 等
    # 我们检查是否包含 'win' 和 'ini' 组合，或者 'windows'
    for url in called_urls:
        assert "win" not in url.lower() or "ini" not in url.lower(), f"Windows payload 被意外尝试: {url}"
        assert "windows" not in url.lower(), f"Windows payload 被意外尝试: {url}"