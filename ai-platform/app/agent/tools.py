"""
Agent 工具注册表（OpenAI Function Calling schema）。

所有 Tool 分两类：
- LOCAL：直接 import ai-platform 内的 service 函数（零 HTTP 开销）
- HTTP：调用 backend 的 REST 接口（跨进程）

Tool 命名规范：
- 全小写下划线，语义清晰（crawl_website / analyze_js / ...）
- description 用英文（LLM 训练语料以英文为主，效果更好）
- 参数用英文，但业务含义中文描述字段可保留（LLM 双语都懂）
"""

from __future__ import annotations


# =====================================================
# 1. 爬虫（HTTP 调 backend）
# =====================================================

TOOL_CRAWL_WEBSITE = {
    "type": "function",
    "function": {
        "name": "crawl_website",
        "description": (
            "Recursively crawl the target website. Returns structured data: "
            "discovered URLs, JS file URLs, HTML forms (action/method/inputs), "
            "API routes (extracted from JS), sensitive paths (admin/.git/.env/...). "
            "Call this FIRST to understand the attack surface."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "url": {
                    "type": "string",
                    "description": "Target URL, e.g. http://example.com",
                },
                "max_depth": {
                    "type": "integer",
                    "description": "Max recursion depth (default 3)",
                },
                "max_urls": {
                    "type": "integer",
                    "description": "Max URLs to crawl (default 200)",
                },
            },
            "required": ["url"],
        },
    },
}


TOOL_FETCH_JS = {
    "type": "function",
    "function": {
        "name": "fetch_js_content",
        "description": (
            "Download the raw text content of a JavaScript file (max 500KB). "
            "Use after crawl_website to get the actual JS code for analyze_js "
            "and analyze_crypto."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "url": {
                    "type": "string",
                    "description": "Full JS file URL, e.g. http://example.com/main.js",
                },
            },
            "required": ["url"],
        },
    },
}


# =====================================================
# 2. 五维分析（LOCAL 直接 import service）
# =====================================================

TOOL_ANALYZE_JS = {
    "type": "function",
    "function": {
        "name": "analyze_js",
        "description": (
            "Analyze a JavaScript code snippet for business-logic vulnerabilities "
            "(IDOR, privilege escalation, auth bypass, etc.). Returns risk_type, "
            "confidence, explanation, fix_suggestion. Requires a code snippet — "
            "get it via fetch_js_content or crawl_website first."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "code_snippet": {
                    "type": "string",
                    "description": "JS code snippet to analyze",
                },
                "file_path": {
                    "type": "string",
                    "description": "Source file path (optional, for context)",
                },
                "line_number": {
                    "type": "integer",
                    "description": "Starting line number (optional)",
                },
                "context": {
                    "type": "string",
                    "description": "Extra context: vuln name, description, etc. (optional)",
                },
            },
            "required": ["code_snippet"],
        },
    },
}


TOOL_ANALYZE_CRYPTO = {
    "type": "function",
    "function": {
        "name": "analyze_crypto",
        "description": (
            "Audit JavaScript cryptography usage. Detects hardcoded keys, fixed IVs, "
            "weak algorithms (DES/RC4/MD5/SHA1), ECB mode, and Math.random in key "
            "material. Returns algorithm, risk_level (high/medium/low), and findings."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "code_snippet": {
                    "type": "string",
                    "description": "JS code snippet to audit",
                },
                "file_path": {
                    "type": "string",
                    "description": "Source file path (optional)",
                },
            },
            "required": ["code_snippet"],
        },
    },
}


TOOL_ANALYZE_DEV_MINDSET = {
    "type": "function",
    "function": {
        "name": "analyze_dev_mindset",
        "description": (
            "Match developer mindset patterns from code features / API patterns / "
            "framework hints. Predicts likely vulnerability types from a developer's "
            "coding habits. Useful for hypothesis generation."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "code_features": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "List of code feature descriptions, e.g. "
                                   "'Controller directly queries DB without @PreAuthorize'",
                },
                "api_patterns": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "List of API patterns, e.g. 'GET /api/order/detail?id=123'",
                },
                "framework_hints": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Framework hints, e.g. 'Spring Boot', 'Vue3 SPA'",
                },
            },
            "required": ["code_features"],
        },
    },
}


TOOL_ANALYZE_PSYCHOLOGY = {
    "type": "function",
    "function": {
        "name": "analyze_psychology",
        "description": (
            "Analyze developer psychology from code snippets. Estimates AI-generated "
            "code ratio, confidence, and behavioral signals. Helps identify "
            "AI-assisted insecure patterns."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "code_snippets": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "List of code snippets (up to 50)",
                },
                "repo_metadata": {
                    "type": "object",
                    "description": "Optional repo metadata: test_ratio, hotfix_ratio, "
                                   "commit_stability, commit_frequency",
                },
            },
            "required": ["code_snippets"],
        },
    },
}


TOOL_ANALYZE_DATAFLOW = {
    "type": "function",
    "function": {
        "name": "analyze_dataflow",
        "description": (
            "Trace data flow from page/JS/API and find privilege-escalation risks. "
            "Combine with extract_keywords output for best results."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "nodes": {
                    "type": "array",
                    "items": {"type": "object"},
                    "description": "Dataflow graph nodes",
                },
                "requests": {
                    "type": "array",
                    "items": {"type": "object"},
                    "description": "Captured HTTP requests",
                },
                "keywords": {
                    "type": "array",
                    "items": {"type": "object"},
                    "description": "Semantic keywords from extract_keywords",
                },
            },
            "required": [],
        },
    },
}


# =====================================================
# 3. 知识库检索（LOCAL）
# =====================================================

TOOL_SEARCH_KNOWLEDGE = {
    "type": "function",
    "function": {
        "name": "search_knowledge",
        "description": (
            "Search the security knowledge base (RAG) for background info: "
            "vulnerability principles, exploitation conditions, mitigation, CVE details. "
            "Use this to support analysis with authoritative references."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Search query, e.g. 'SSTI Jinja2 sandbox bypass'",
                },
                "top_k": {
                    "type": "integer",
                    "description": "Top K results (default 5, max 20)",
                },
            },
            "required": ["query"],
        },
    },
}


# =====================================================
# 注册表
# =====================================================

ALL_TOOLS = [
    TOOL_CRAWL_WEBSITE,
    TOOL_FETCH_JS,
    TOOL_ANALYZE_JS,
    TOOL_ANALYZE_CRYPTO,
    TOOL_ANALYZE_DEV_MINDSET,
    TOOL_ANALYZE_PSYCHOLOGY,
    TOOL_ANALYZE_DATAFLOW,
    TOOL_SEARCH_KNOWLEDGE,
]

TOOL_NAMES = {t["function"]["name"] for t in ALL_TOOLS}
