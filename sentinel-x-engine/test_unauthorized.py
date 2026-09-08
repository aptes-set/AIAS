import sys
import os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import asyncio
import pytest
from unittest.mock import AsyncMock, patch, MagicMock
from core.vuln_engine.unauthorized_engine import UnauthorizedEngine


@pytest.fixture
def engine():
    return UnauthorizedEngine()


@pytest.mark.asyncio
async def test_redis_unauthorized(engine):
    """测试 Redis 未授权检测"""
    with patch('asyncio.open_connection', new_callable=AsyncMock) as mock_conn:
        mock_reader = AsyncMock()
        mock_reader.read = AsyncMock(return_value=b"+PONG\r\n")
        mock_writer = MagicMock()
        mock_writer.drain = AsyncMock()          # 关键修复：使 drain 可 await
        mock_conn.return_value = (mock_reader, mock_writer)

        result = await engine._check_tcp("127.0.0.1", 6379, {
            "name": "Redis未授权访问",
            "verification_type": "ping_info",
            "payload": "PING\r\n",
            "expect": "+PONG",
            "depth_payload": "INFO\r\n",
            "depth_expect": "redis_version",
            "level": "高危",
            "confidence": 0.9
        }, 3)
        assert result is not None
        assert "Redis" in result["vuln_name"]


@pytest.mark.asyncio
async def test_mongodb_unauthorized(engine):
    """测试 MongoDB 未授权检测"""
    with patch('asyncio.open_connection', new_callable=AsyncMock) as mock_conn:
        mock_reader = AsyncMock()
        # 构造一个长度 >= 36 字节且包含 ismaster 的模拟响应
        # 实际 MongoDB 响应头至少 16 字节 + 响应标志 4 字节 + 文档内容
        mock_data = b'\x00' * 36 + b'ok\x00\x01\x00\x00\x00ismaster\x00\x01'
        mock_reader.read = AsyncMock(return_value=mock_data)
        mock_writer = MagicMock()
        mock_writer.drain = AsyncMock()          # 同样避免潜在的 TypeError
        mock_conn.return_value = (mock_reader, mock_writer)

        result = await engine._check_mongodb("127.0.0.1", 27017, 3)
        assert result is not None
        assert "MongoDB" in result["vuln_name"]


@pytest.mark.asyncio
async def test_elasticsearch_unauthorized(engine):
    """测试 Elasticsearch 未授权检测"""
    with patch('aiohttp.ClientSession.request') as mock_request:
        mock_response = AsyncMock()
        mock_response.status = 200
        mock_response.text = AsyncMock(return_value='{"cluster_name":"test","status":"yellow"}')
        mock_response.headers = {"content-type": "application/json"}
        mock_request.return_value.__aenter__.return_value = mock_response

        result = await engine._check_http("127.0.0.1", 9200, {
            "name": "Elasticsearch未授权访问",
            "path": "/_cat/indices",
            "method": "GET",
            "verification_type": "http_body",
            "expect_status": 200,
            "expect_body": ["cluster_name", "status"],
            "level": "高危",
            "confidence": 0.85
        }, 5, True)
        assert result is not None
        assert "Elasticsearch" in result["vuln_name"]


@pytest.mark.asyncio
async def test_docker_api_unauthorized(engine):
    """测试 Docker API 未授权检测"""
    with patch('aiohttp.ClientSession.request') as mock_request:
        mock_response = AsyncMock()
        mock_response.status = 200
        mock_response.text = AsyncMock(return_value='{"ApiVersion":"1.41","Version":"20.10.12"}')
        mock_response.headers = {"content-type": "application/json"}
        mock_request.return_value.__aenter__.return_value = mock_response

        result = await engine._check_http("127.0.0.1", 2375, {
            "name": "Docker API未授权访问",
            "path": "/version",
            "method": "GET",
            "verification_type": "http_body",
            "expect_status": 200,
            "expect_body": ["ApiVersion", "Version"],
            "level": "严重",
            "confidence": 0.95
        }, 5, True)
        assert result is not None
        assert "Docker" in result["vuln_name"]


@pytest.mark.asyncio
async def test_kubernetes_api_unauthorized(engine):
    """测试 Kubernetes API 未授权检测"""
    with patch('aiohttp.ClientSession.request') as mock_request:
        mock_response = AsyncMock()
        mock_response.status = 200
        mock_response.text = AsyncMock(return_value='{"gitVersion":"v1.24.3"}')
        mock_response.headers = {"content-type": "application/json"}
        mock_request.return_value.__aenter__.return_value = mock_response

        result = await engine._check_http("127.0.0.1", 6443, {
            "name": "Kubernetes API未授权访问",
            "path": "/version",
            "method": "GET",
            "verification_type": "http_body",
            "expect_status": 200,
            "expect_body": ["gitVersion"],
            "level": "严重",
            "confidence": 0.95
        }, 5, True)
        assert result is not None
        assert "Kubernetes" in result["vuln_name"]


@pytest.mark.asyncio
async def test_actuator_unauthorized(engine):
    """测试 Spring Boot Actuator 未授权检测"""
    with patch('aiohttp.ClientSession.request') as mock_request:
        mock_response = AsyncMock()
        mock_response.status = 200
        mock_response.text = AsyncMock(return_value='{"propertySources":[{"name":"test"}]}')
        mock_response.headers = {"content-type": "application/json"}
        mock_request.return_value.__aenter__.return_value = mock_response

        result = await engine._check_http("127.0.0.1", 8080, {
            "name": "Spring Boot Actuator未授权",
            "path": "/actuator/env",
            "method": "GET",
            "verification_type": "http_body",
            "expect_status": 200,
            "expect_body": ["propertySources"],
            "level": "高危",
            "confidence": 0.9
        }, 5, True)
        assert result is not None
        assert "Actuator" in result["vuln_name"]


@pytest.mark.asyncio
async def test_unauthorized_engine_scan(engine):
    """测试引擎整体扫描"""
    target = "127.0.0.1:6379"
    with patch.object(engine, '_check_tcp', new_callable=AsyncMock) as mock_tcp:
        mock_tcp.return_value = engine.build_result(
            "127.0.0.1:6379",
            {"service": "Redis未授权访问", "depth": "deep"},
            0.9,
            vuln_name="Redis未授权访问",
            level="高危",
            detail="Redis 未授权"
        )
        result = await engine.scan(target)
        assert result is not None
        assert result["vuln_name"] == "Redis未授权访问"


@pytest.mark.asyncio
async def test_https_support(engine):
    """测试 HTTPS 支持"""
    # 确认 TLS 端口集合包含常见 TLS 端口
    assert 443 in engine.TLS_PORTS
    assert 8443 in engine.TLS_PORTS
    assert 6443 in engine.TLS_PORTS
    assert 2376 in engine.TLS_PORTS

    # 测试 Kubernetes API 使用 HTTPS
    with patch('aiohttp.ClientSession.request') as mock_request:
        mock_response = AsyncMock()
        mock_response.status = 200
        mock_response.text = AsyncMock(return_value='{"gitVersion":"v1.24.3"}')
        mock_response.headers = {"content-type": "application/json"}
        mock_request.return_value.__aenter__.return_value = mock_response

        result = await engine._check_http("127.0.0.1", 8443, {
            "name": "Kubernetes API未授权访问",
            "path": "/version",
            "method": "GET",
            "verification_type": "http_body",
            "expect_status": 200,
            "expect_body": ["gitVersion"],
            "level": "严重",
            "confidence": 0.95
        }, 5, True)
        assert result is not None
        assert "Kubernetes" in result["vuln_name"]


def test_service_count(engine):
    """测试服务数量 >= 68"""
    # 包含内置和自定义规则
    total_services = len(engine.builtin_checks)
    # 加上自定义规则（如果有）
    assert total_services >= 68, f"当前仅 {total_services} 个服务，需要 >= 68"


def test_each_service_has_depth_verification(engine):
    """测试每个服务都有深度验证"""
    deep_types = [
        "http_body", "http_header", "ping_info", "mongodb_ismaster",
        "zookeeper_ruok", "memcached_stats", "vnc_handshake",
        "amqp_handshake", "ldap_anonymous", "tls_handshake",
        "tcp_banner"  # ← 加上这一行
    ]
    for check in engine.builtin_checks:
        assert "verification_type" in check, f"{check['name']} 缺少 verification_type"
        has_depth = check["verification_type"] in deep_types or check.get("depth_payload") or check.get("depth_expect")
        assert has_depth, f"{check['name']} 没有深度验证配置 (type: {check.get('verification_type')})"


def test_confidence_values(engine):
    """测试所有服务都有置信度配置"""
    for check in engine.builtin_checks:
        assert "confidence" in check, f"{check['name']} 缺少 confidence"
        assert 0.5 <= check["confidence"] <= 1.0, f"{check['name']} confidence 超出范围"