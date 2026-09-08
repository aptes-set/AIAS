import sys
import os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import asyncio
import pytest
from unittest.mock import AsyncMock, patch, MagicMock
from core.subdomain.takeover_detector import TakeoverDetector, SERVICE_FINGERPRINTS


@pytest.fixture
def detector():
    return TakeoverDetector(timeout=1.0)


@pytest.mark.asyncio
async def test_resolve_cname(detector):
    """测试 CNAME 解析"""
    with patch('dns.asyncresolver.Resolver.resolve', new_callable=AsyncMock) as mock_resolve:
        mock_resolve.return_value = [MagicMock(target=MagicMock(__str__=lambda self: "test.github.io."))]
        result = await detector.resolve_cname("test.example.com")
        assert result == "test.github.io"


@pytest.mark.asyncio
async def test_service_matching(detector):
    """测试服务匹配（使用 _match_service 方法）"""
    # GitHub Pages
    assert detector._match_service("test.github.io") == "GitHub Pages"
    # S3
    assert detector._match_service("bucket.s3.amazonaws.com") == "Amazon S3"
    # Heroku
    assert detector._match_service("app.herokuapp.com") == "Heroku"
    # 未知服务
    assert detector._match_service("unknown.com") is None


@pytest.mark.asyncio
async def test_takeover_detection_github_pages(detector):
    """测试 GitHub Pages 接管检测（使用 async with 创建 session）"""
    subdomain = "test.example.com"
    cname = "test.github.io"

    async with detector as d:
        with patch.object(d, 'resolve_cname', return_value=cname):
            with patch.object(d, '_do_check') as mock_do_check:
                mock_do_check.return_value = {
                    "subdomain": subdomain,
                    "service": "GitHub Pages",
                    "takeover_possible": True,
                    "evidence": "HTTP 404, response contains 'There isn't a GitHub Pages site here'",
                    "confidence": 0.85
                }
                result = await d.check_takeover(subdomain, cname)
                assert result is not None
                assert result["subdomain"] == subdomain
                assert result["service"] == "GitHub Pages"
                assert result["takeover_possible"] is True
                assert result["confidence"] == 0.85


@pytest.mark.asyncio
async def test_takeover_detection_s3(detector):
    """测试 S3 接管检测"""
    subdomain = "test.example.com"
    cname = "bucket.s3.amazonaws.com"

    async with detector as d:
        with patch.object(d, 'resolve_cname', return_value=cname):
            with patch.object(d, '_do_check') as mock_do_check:
                mock_do_check.return_value = {
                    "subdomain": subdomain,
                    "service": "Amazon S3",
                    "takeover_possible": True,
                    "evidence": "HTTP 404, response contains 'NoSuchBucket'",
                    "confidence": 0.9
                }
                result = await d.check_takeover(subdomain, cname)
                assert result is not None
                assert result["service"] == "Amazon S3"
                assert result["takeover_possible"] is True


@pytest.mark.asyncio
async def test_takeover_detection_not_takeover(detector):
    """测试非接管情况（正常响应）"""
    subdomain = "test.example.com"
    cname = "test.github.io"

    async with detector as d:
        with patch.object(d, 'resolve_cname', return_value=cname):
            with patch.object(d, '_do_check') as mock_do_check:
                mock_do_check.return_value = None
                result = await d.check_takeover(subdomain, cname)
                assert result is None


@pytest.mark.asyncio
async def test_scan_domains(detector):
    """批量扫描测试"""
    domains = ["a.example.com", "b.example.com"]

    async with detector as d:
        with patch.object(d, 'resolve_cname') as mock_resolve:
            mock_resolve.side_effect = ["a.github.io", None]
            with patch.object(d, 'check_takeover') as mock_check:
                mock_check.return_value = {"subdomain": "a.example.com", "takeover_possible": True}
                results = await d.scan_domains(domains)
                assert len(results) == 1
                assert results[0]["subdomain"] == "a.example.com"


def test_service_fingerprints_count():
    """测试服务指纹数量 >= 10"""
    assert len(SERVICE_FINGERPRINTS) >= 10


def test_takeoverable_services():
    """测试可接管服务数量 >= 5"""
    takeoverable = [s for s, fp in SERVICE_FINGERPRINTS.items() if fp.get("confidence", 0) >= 0.7]
    assert len(takeoverable) >= 5