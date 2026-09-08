import sys
import os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import json
import pytest
from unittest.mock import AsyncMock, patch, MagicMock
from core.dir_scan_engine import DirScanEngine


@pytest.fixture
def engine():
    return DirScanEngine(enable_api_doc_parsing=True)


@pytest.mark.asyncio
async def test_swagger_v2_parsing(engine):
    """测试 Swagger v2 文档解析"""
    swagger_v2_doc = {
        "swagger": "2.0",
        "info": {"title": "Test API", "version": "1.0"},
        "basePath": "/api/v1",
        "paths": {
            "/users": {
                "get": {
                    "summary": "Get users",
                    "parameters": [{"name": "page", "in": "query", "type": "integer"}],
                    "security": [{"apiKey": []}]
                },
                "post": {
                    "summary": "Create user",
                    "security": [{"apiKey": []}]
                }
            },
            "/admin": {
                "get": {
                    "summary": "Admin panel",
                    "security": [{"apiKey": []}]
                }
            }
        }
    }
    text = json.dumps(swagger_v2_doc)
    parsed = engine._parse_api_document(text, "http://example.com/swagger.json")
    assert parsed is not None
    assert parsed["version"] == "swagger/2.0"
    assert len(parsed["paths"]) == 2
    assert parsed["paths"][0]["path"] == "/api/v1/users"
    assert "GET" in parsed["paths"][0]["methods"]
    assert "POST" in parsed["paths"][0]["methods"]
    assert parsed["paths"][0]["auth_required"] is True


@pytest.mark.asyncio
async def test_openapi_v3_parsing(engine):
    """测试 OpenAPI v3 文档解析"""
    openapi_v3_doc = {
        "openapi": "3.0.0",
        "info": {"title": "Test API", "version": "1.0"},
        "paths": {
            "/api/users": {
                "get": {
                    "summary": "Get users",
                    "parameters": [{"name": "limit", "in": "query", "schema": {"type": "integer"}}]
                }
            },
            "/api/admin": {
                "post": {
                    "summary": "Admin action",
                    "security": [{"bearerAuth": []}]
                }
            }
        }
    }
    text = json.dumps(openapi_v3_doc)
    parsed = engine._parse_api_document(text, "http://example.com/openapi.json")
    assert parsed is not None
    assert parsed["version"].startswith("openapi")
    assert len(parsed["paths"]) == 2
    assert parsed["paths"][0]["path"] == "/api/users"
    assert "GET" in parsed["paths"][0]["methods"]


@pytest.mark.asyncio
async def test_extract_api_routes(engine):
    """测试从 API 文档提取路由"""
    doc = {
        "version": "swagger/2.0",
        "paths": [
            {"path": "/api/users", "methods": ["GET", "POST"], "auth_required": False},
            {"path": "/api/admin", "methods": ["POST"], "auth_required": True},
        ]
    }
    engine._extract_api_routes_from_doc(doc, "http://example.com/swagger.json")
    assert len(engine.extracted_api_routes) == 2
    assert engine.extracted_api_routes[0]["path"] == "/api/users"
    assert engine.extracted_api_routes[1]["path"] == "/api/admin"
    assert engine.extracted_api_routes[1]["sensitive"] is True


@pytest.mark.asyncio
async def test_graphql_introspection(engine):
    """测试 GraphQL 内省查询解析"""
    schema_response = {
        "data": {
            "__schema": {
                "queryType": {"name": "Query"},
                "mutationType": {"name": "Mutation"},
                "types": [
                    {
                        "name": "Query",
                        "fields": [
                            {"name": "users", "type": {"name": "[User]"}},
                            {"name": "user", "type": {"name": "User"}},
                        ]
                    },
                    {
                        "name": "Mutation",
                        "fields": [
                            {"name": "createUser", "type": {"name": "User"}},
                            {"name": "deleteUser", "type": {"name": "Boolean"}},
                            {"name": "adminAction", "type": {"name": "Boolean"}},
                        ]
                    }
                ]
            }
        }
    }
    engine._extract_graphql_operations(schema_response["data"], "http://example.com/graphql")
    assert engine.graphql_schema is not None
    operations = engine.graphql_schema["operations"]
    query_ops = [o for o in operations if o["type"] == "query"]
    mutation_ops = [o for o in operations if o["type"] == "mutation"]
    assert len(query_ops) == 2
    assert len(mutation_ops) == 3
    assert engine.graphql_schema["has_mutations"] is True


@pytest.mark.asyncio
async def test_sensitive_route_detection(engine):
    """测试敏感路由检测"""
    assert engine._is_sensitive_route("/admin/dashboard") is True
    assert engine._is_sensitive_route("/api/admin/users") is True
    assert engine._is_sensitive_route("/api/public") is False
    assert engine._is_sensitive_route("/auth/login") is True
    assert engine._is_sensitive_route("/config/settings") is True
    assert engine._is_sensitive_route("/static/css/style.css") is False


@pytest.mark.asyncio
async def test_swagger_paths_detection(engine):
    """测试 Swagger 路径列表"""
    assert "/swagger.json" in engine.SWAGGER_PATHS
    assert "/v2/api-docs" in engine.SWAGGER_PATHS
    assert "/openapi.json" in engine.SWAGGER_PATHS
    assert "/graphql" in engine.GRAPHQL_PATHS