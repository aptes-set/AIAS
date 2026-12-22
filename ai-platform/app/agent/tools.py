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
# 4. M4 新工具：可编程请求 / 会话 / 证据
# =====================================================

TOOL_HTTP_REQUEST = {
    "type": "function",
    "function": {
        "name": "http_request",
        "description": (
            "Send a fully programmable HTTP request: any method, headers, cookies, "
            "body, HTTP version, TLS toggle, and optional session binding. "
            "Use this for gateway bypass, header injection, method override, "
            "and any probe that crawl_website cannot express. "
            "Each execution is automatically persisted to http_exchange (evidence)."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "method": {"type": "string", "enum": ["GET","POST","PUT","PATCH","DELETE","HEAD","OPTIONS"]},
                "url": {"type": "string"},
                "headers": {"type": "object"},
                "cookies": {"type": "object"},
                "body": {"type": "string"},
                "bodyEncoding": {"type": "string", "enum": ["json","form","raw","multipart"]},
                "httpVersion": {"type": "string", "enum": ["1.0","1.1","2"]},
                "followRedirects": {"type": "boolean"},
                "timeout": {"type": "number"},
                "proxy": {"type": "string", "description": "Optional proxy URL (currently ignored; reserved for M7)"},
                "verifyTls": {"type": "boolean"},
                "sessionId": {"type": "string", "description": "Bind to a named session; defaults to current session"},
                "label": {"type": "string", "description": "Human-readable label stored with evidence"},
                "tags": {"type": "array", "items": {"type": "string"}}
            },
            "required": ["method", "url"]
        }
    }
}

TOOL_SESSION_CREATE = {
    "type": "function",
    "function": {
        "name": "session_create",
        "description": (
            "Create a named session for multi-identity testing. Provide username/password "
            "for auto-login, or empty for anonymous. Cookies obtained during login are "
            "stored encrypted in the backend and cached in memory."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "sessionId": {"type": "string"},
                "label": {"type": "string"},
                "roleTag": {"type": "string", "enum": ["anonymous","user","admin","custom"]},
                "username": {"type": "string"},
                "password": {"type": "string"},
                "loginUrl": {"type": "string"},
                "loginPayload": {"type": "object"},
                "autoLogin": {"type": "boolean"}
            },
            "required": ["sessionId", "label"]
        }
    }
}

TOOL_CREDENTIAL_USE = {
    "type": "function",
    "function": {
        "name": "credential_use",
        "description": (
            "Resolve a stored credential by principal(label)/kind inside the platform "
            "(plaintext never returned to the model or sandbox) and log in to the target. "
            "Creates a named session so later http_request calls reuse the cookies."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "principal": {"type": "string", "description": "credential label, e.g. alice"},
                "kind": {"type": "string",
                         "enum": ["basic", "bearer", "cookie", "ssh", "aws_key", "api_key"]},
                "loginUrl": {"type": "string"},
                "loginPayload": {"type": "object"},
                "sessionId": {"type": "string"},
                "roleTag": {"type": "string", "enum": ["anonymous", "user", "admin", "custom"]}
            },
            "required": ["principal", "loginUrl"]
        }
    }
}

TOOL_SESSION_SWITCH = {
    "type": "function",
    "function": {
        "name": "session_switch",
        "description": (
            "Switch the active session for subsequent http_request calls. "
            "Pass an empty string to switch back to anonymous."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "sessionId": {"type": "string"}
            },
            "required": ["sessionId"]
        }
    }
}

TOOL_EVIDENCE_GET = {
    "type": "function",
    "function": {
        "name": "evidence_get",
        "description": (
            "Retrieve raw evidence (request/response) by exchange ID. "
            "Every http_request result already includes an exchangeId. "
            "Note: label/taskId queries are not supported yet (backend internal API pending)."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "exchangeId": {"type": "integer"},
                "label": {"type": "string", "description": "Reserved; not supported yet"},
                "taskId": {"type": "integer", "description": "Reserved; not supported yet"}
            }
        }
    }
}


TOOL_CAPTCHA_SUBMIT = {
    "type": "function",
    "function": {
        "name": "captcha_submit",
        "description": (
            "Submit a captcha code to resume a paused task. ONLY call this when the task "
            "is currently paused for captcha (you will see a pause event). "
            "The code is typically provided by the human operator via the UI."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "taskId": {"type": "string", "description": "Paused task ID"},
                "captchaCode": {"type": "string", "description": "Human-provided captcha code"}
            },
            "required": ["taskId", "captchaCode"]
        }
    }
}


TOOL_FINDING_CREATE = {
    "type": "function",
    "function": {
        "name": "finding_create",
        "description": (
            "Persist a finding for this task into task_finding. A finding with "
            "status=confirmed MUST carry evidenceIds from this task; otherwise it is "
            "stored as candidate. For a finding backed by a conclusion tool "
            "(authz_compare / jwt_inspect), the runtime binds the tool's server-side "
            "EvidenceProof to its evidenceIds and automatically runs the independent "
            "Verifier - no verify=true or evidence_group argument is needed or trusted. "
            "Only verdict=confirmed is posted as confirmed; anything else is downgraded "
            "to candidate. Caller-supplied evidence_group/verdict/confidence are ignored."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "title": {"type": "string"},
                "vulnType": {"type": "string"},
                "severity": {"type": "string", "enum": ["low", "medium", "high", "critical"]},
                "confidence": {"type": "number"},
                "locationUrl": {"type": "string"},
                "locationMethod": {"type": "string"},
                "locationParam": {"type": "string"},
                "description": {"type": "string"},
                "pocCurl": {"type": "string"},
                "fixSuggestion": {"type": "string"},
                "evidenceIds": {"type": "array", "items": {"type": "string"}},
                "attackChain": {"type": "array", "items": {"type": "object"}},
                "hypothesisId": {"type": "string"},
                "status": {"type": "string", "enum": ["candidate", "confirmed", "rejected"]},
                "verification_proof_id": {
                    "type": "string",
                    "description": (
                        "Optional server proof id emitted by a conclusion tool. Usually "
                        "omitted: runtime resolves the proof from evidenceIds automatically."
                    )
                }
            },
            "required": ["title", "vulnType", "severity"]
        }
    }
}


TOOL_BROWSER_CAPTURE = {
    "type": "function",
    "function": {
        "name": "browser_capture",
        "description": (
            "Render a page in a real browser (Chromium), capture HAR, JS files, "
            "XHR/Fetch, WebSocket frames, console logs, and a screenshot. "
            "Use this for JS-heavy targets, anti-bot pages, or SPA routes that "
            "crawl_website / http_request cannot reach. Each capture is persisted "
            "as evidence with artifactPath pointing to the on-disk artifacts."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "url": {"type": "string"},
                "waitUntil": {"type": "string", "enum": ["load", "domcontentloaded", "networkidle"]},
                "captureHar": {"type": "boolean"},
                "captureJs": {"type": "boolean"},
                "captureScreenshot": {"type": "boolean"},
                "timeout": {"type": "number", "description": "Seconds, default 60"},
                "sessionId": {"type": "string", "description": "Bind cookies from a named session"},
                "proxy": {"type": "string", "description": "Optional proxy URL"},
                "label": {"type": "string"},
                "evaluate": {"type": "string", "description": "Optional JS expression to execute in the page after load (game/SPA state); dialog() calls are captured"} 
            },
            "required": ["url"]
        }
    }
}


TOOL_MUTATE_COMPARE = {
    "type": "function",
    "function": {
        "name": "mutate_compare",
        "description": (
            "Send a baseline request plus a list of mutations, then return a diff table. "
            "Each mutation is (dimension, value) where dimension is one of "
            "host/method/path/ua/cookie/protocol/contentType/referer and value is the "
            "label listed by the mutation matrix (e.g. 'X-Forwarded-Host', 'POST', '//prefix'). "
            "Every request is persisted as http_exchange and returned with exchangeId. "
            "Rows with interesting=true include a `curl` field for the agent to reproduce."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "baseline": {
                    "type": "object",
                    "description": "RequestSpec dict: method/url/headers/cookies/body/httpVersion/...",
                },
                "mutations": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "dimension": {
                                "type": "string",
                                "enum": ["host", "method", "path", "ua", "cookie",
                                         "protocol", "contentType", "referer"],
                            },
                            "value": {"type": "string"},
                        },
                        "required": ["dimension", "value"],
                    },
                },
                "label": {"type": "string", "description": "Optional label prefix for evidence"},
                "sessionId": {"type": "string", "description": "Bind cookies from a named session"},
            },
            "required": ["baseline", "mutations"],
        },
    },
}

# =====================================================
# 5. 外部武器库（engine-tools REST, 8081）
# =====================================================

TOOL_NUCLEI_SCAN = {
    "type": "function",
    "function": {
        "name": "nuclei_scan",
        "description": "Run ProjectDiscovery Nuclei against target URL. Covers CVEs, misconfigs, default creds, info disclosure. Returns findings with template-id, severity, matched-at URL.",
        "parameters": {
            "type": "object",
            "properties": {
                "url": {"type": "string"},
                "severity": {"type": "array", "items": {"type": "string",
                    "enum": ["info","low","medium","high","critical","unknown"]}},
                "templates": {"type": "array", "items": {"type": "string"}},
                "timeout": {"type": "integer"}
            },
            "required": ["url"]
        }
    }
}

TOOL_SQLMAP_SCAN = {
    "type": "function",
    "function": {
        "name": "sqlmap_scan",
        "description": "Run sqlmap against URL/parameter to detect SQL injection. Returns injectable flag, DBMS, technique. Slow (30s-5min): only after manual evidence suggests SQL sink.",
        "parameters": {
            "type": "object",
            "properties": {
                "url": {"type": "string"},
                "method": {"type": "string", "enum": ["GET","POST"]},
                "data": {"type": "string"},
                "cookie": {"type": "string"},
                "headers": {"type": "object"},
                "params": {"type": "array", "items": {"type": "string"},
                    "description": "parameter names to test (-p), e.g. [\"id\"]"},
                "timeout": {"type": "integer"}
            },
            "required": ["url"]
        }
    }
}

TOOL_NIKTO_SCAN = {
    "type": "function",
    "function": {
        "name": "nikto_scan",
        "description": "Run Nikto web server scanner (CGI misconfig, dangerous files, outdated server, missing headers). Fast (10-60s). Returns findings[]. Use for protocol/server-layer posture, not business logic.",
        "parameters": {
            "type": "object",
            "properties": {
                "url": {"type": "string"},
                "timeout": {"type": "integer"}
            },
            "required": ["url"]
        }
    }
}

TOOL_PROTOCOL_PROBE = {
    "type": "function",
    "function": {
        "name": "protocol_probe",
        "description": "Probe network protocols without extra binaries: memcached (unauth stats), SNMP (default community sysDescr), RDP (NLA/negotiation), MSSQL (TDS prelogin version), LDAP (anonymous bind), SMB2 (dialect). Returns results[] with vulnerable flag + evidence; capability is detect_only.",
        "parameters": {
            "type": "object",
            "properties": {
                "host": {"type": "string", "description": "IP or hostname"},
                "protocols": {"type": "array", "items": {"type": "string",
                    "enum": ["memcached", "snmp", "rdp", "mssql", "ldap", "smb", "portscan", "winrm"]}},
                "ports": {"type": "object", "description": "optional port overrides per protocol"},
                "auth": {"type": "object",
                    "description": "optional single credential for auth probes (winrm/smb/mssql); caller must rate-limit",
                    "properties": {
                        "username": {"type": "string"},
                        "password": {"type": "string"},
                        "domain": {"type": "string"}
                    }},
                "timeout": {"type": "integer"}
            },
            "required": ["host"]
        }
    }
}

# =====================================================
# CP-2.3: JS 逆向 + 业务状态机
# =====================================================

TOOL_JS_EXTRACT_APIS = {
    "type": "function",
    "function": {
        "name": "js_extract_apis",
        "description": "DEPRECATED, use js_api_extract (js_api_extract(js_text, mode=apis) has the same behaviour and also supports url/mode). Extract API endpoints and business entities (order/user/payment/product/cart/coupon/inventory/balance/address/invoice/admin) from JavaScript source. Returns apis[] and entities[].",
        "parameters": {
            "type": "object",
            "properties": {
                "js_text": {"type": "string", "description": "Raw JS source"},
                "source": {"type": "string", "description": "Source file label (optional)"}
            },
            "required": ["js_text"]
        }
    }
}

TOOL_INFER_STATE_MACHINE = {
    "type": "function",
    "function": {
        "name": "infer_state_machine",
        "description": "Given business entities from js_extract_apis, infer each entity's state machine (states, transitions with API paths) and generate abuse hypotheses (state_bypass, idor, amount_tamper, race_condition, idempotency_bypass, etc.). Returns structured entities[].",
        "parameters": {
            "type": "object",
            "properties": {
                "entities": {"type": "array", "items": {"type": "object"}}
            },
            "required": ["entities"]
        }
    }
}

# =====================================================
# 注册表
# =====================================================

TOOL_EXECUTE_CODE = {
    "type": "function",
    "function": {
        "name": "execute_code",
        "description": (
            "【强制】在沙箱中执行代码。任何涉及以下内容的任务，必须调用本工具，"
            "禁止在回复中手工演算：\n"
            "- 加密/解密/哈希/编码转换（RC4、AES、Base64、URL、Hex、JWT 等）\n"
            "- 进制转换、位运算、大数运算\n"
            "- 循环、遍历、批量请求、字典生成\n"
            "- 正则提取、字符串变换、数据清洗\n"
            "- 任何步骤数 > 3 的机械过程\n\n"
            "禁止行为（出现即视为失败）：逐步列出 i=0,i=1... 的中间状态、手动 swap 数组、"
            "\"让我一步步计算\"、没有调用工具却给出计算结果。\n\n"
            "可用语言：python（预装 pycryptodome/requests/bs4/lxml/pyjwt/dnspython/pyyaml/pysocks/cryptography）、"
            "bash（curl/jq/grep/awk 等）。默认超时 60s，最大 300s，单次输出上限 8000 字符。\n"
            "任务级沙箱里可以直接装工具（apt-get/pip），装完在同一任务内持续可用；"
            "需要联网时显式传 network=true。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "language": {"type": "string",
                             "enum": ["python", "bash", "php", "node", "java"],
                             "description": "python / bash / php / node / java（P4.5 沙箱多语言）"},
                "code": {"type": "string", "description": "完整可执行代码，必须自包含所有输入数据"},
                "timeout": {"type": "integer", "default": 60, "description": "秒，默认 60，最大 300"},
                "stdin": {"type": "string", "default": "", "description": "可选，喂给脚本的标准输入"},
                "network": {
                    "type": "boolean",
                    "default": False,
                    "description": "需要联网装包/拉数据时置 true（任务级沙箱；受 egress 策略约束）",
                },
                "profile": {
                    "type": "string",
                    "enum": ["standard", "deep", "aggressive", "custom"],
                    "default": "standard",
                    "description": "资源档位（P4-5）：standard/deep/aggressive/custom",
                },
                "snapshot_before": {
                    "type": "string",
                    "enum": ["none", "work", "root", "all"],
                    "description": "执行前回滚点范围；缺省由沙箱配置决定（默认 work）",
                },
            },
            "required": ["language", "code"],
        },
    },
}



TOOL_RAW_HTTP = {
    "type": "function",
    "function": {
        "name": "raw_http",
        "description": (
            "Send raw bytes to an explicitly authorized TCP service for "
            "protocol testing. Payload supports literal backslash-r "
            "backslash-n and backslash-x-HH escapes."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "host": {"type": "string"},
                "port": {"type": "integer"},
                "payload": {"type": "string"},
                "tls": {"type": "boolean", "default": False},
                "timeout": {"type": "number", "default": 5},
                "max_bytes": {"type": "integer", "default": 65536}
            },
            "required": ["host", "port", "payload"]
        }
    }
}


TOOL_FORGE = {
    "type": "function",
    "function": {
        "name": "forge_tool",
        "description": (
            "【P4-4 ToolForge】把一个临时脚本注册成新工具。脚本文本通过 stdin 接收 JSON 入参，"
            "把结果写 stdout。必须提供至少 1 个回归用例（stdin + 期望输出），"
            "**全部通过才会注册**；注册后本任务内可直接调用该工具。\n"
            "名字必须以 forge_ 开头（如 forge_sum）。脚本在任务沙箱里执行，默认断网。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "工具名，^forge_[a-z][a-z0-9_]{2,40}$"},
                "description": {"type": "string", "description": "给 LLM 看的一句话说明"},
                "language": {"type": "string", "enum": ["python", "bash"], "default": "python"},
                "code": {"type": "string", "description": "完整脚本（读 stdin JSON、写 stdout）"},
                "timeout": {"type": "integer", "default": 60},
                "cases": {
                    "type": "array",
                    "description": "回归用例（≥1）",
                    "items": {
                        "type": "object",
                        "properties": {
                            "name": {"type": "string"},
                            "stdin": {"type": "string"},
                            "expect_exit": {"type": "integer", "default": 0},
                            "expect_stdout_contains": {"type": "string"},
                            "expect_stdout_regex": {"type": "string"},
                        },
                        "required": ["stdin", "expect_stdout_contains"],
                    },
                },
            },
            "required": ["name", "code", "cases"],
        },
    },
}


TOOL_SANDBOX_HTTP = {
    "type": "function",
    "function": {
        "name": "sandbox_http",
        "description": (
            "【P4-6】在**任务沙箱里**发 HTTP 请求（与 http_request 同形，但出网走任务代理、"
            "cookie 落在任务工作区）。自动链实现器默认用它；需要原始报文/异常特性时仍用 http_request。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "method": {"type": "string", "enum": ["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"]},
                "url": {"type": "string"},
                "headers": {"type": "object"},
                "body": {"type": "string"},
                "timeout": {"type": "number", "default": 30},
            },
            "required": ["method", "url"],
        },
    },
}


ALL_TOOLS = [
    TOOL_EXECUTE_CODE,  # P0: 强制计算走代码
    TOOL_FORGE,
    TOOL_SANDBOX_HTTP,
    TOOL_CRAWL_WEBSITE,
    TOOL_FETCH_JS,
    TOOL_ANALYZE_JS,
    TOOL_ANALYZE_CRYPTO,
    TOOL_ANALYZE_DEV_MINDSET,
    TOOL_ANALYZE_PSYCHOLOGY,
    TOOL_ANALYZE_DATAFLOW,
    TOOL_SEARCH_KNOWLEDGE,
    TOOL_HTTP_REQUEST,
    TOOL_SESSION_CREATE,
    TOOL_CREDENTIAL_USE,
    TOOL_SESSION_SWITCH,
    TOOL_EVIDENCE_GET,
    TOOL_CAPTCHA_SUBMIT,
    TOOL_FINDING_CREATE,
    TOOL_BROWSER_CAPTURE,
    TOOL_MUTATE_COMPARE,
    TOOL_NUCLEI_SCAN,
    TOOL_SQLMAP_SCAN,
    TOOL_NIKTO_SCAN,
    TOOL_PROTOCOL_PROBE,
    TOOL_RAW_HTTP,
    TOOL_JS_EXTRACT_APIS,
    TOOL_INFER_STATE_MACHINE,
]

from app.agent.utility_tools import UTILITY_TOOL_SCHEMAS
from app.agent.ctf_tools import CTF_TOOL_SCHEMAS
from app.agent.web_tools import WEB_TOOL_SCHEMAS
from app.agent.binary_tools import BINARY_TOOL_SCHEMAS
from app.agent.forensics_tools import FORENSICS_TOOL_SCHEMAS
from app.agent.cloud_tools import CLOUD_TOOL_SCHEMAS
from app.agent.crypto_tools import CRYPTO_TOOL_SCHEMAS
from app.agent.network_tools import NETWORK_TOOL_SCHEMAS
from app.agent.web3_tools import WEB3_TOOL_SCHEMAS
from app.agent.ics_tools import ICS_TOOL_SCHEMAS
from app.agent.ad_endpoint_tools import AD_TOOL_SCHEMAS, ENDPOINT_TOOL_SCHEMAS
from app.agent.privacy_tools import PRIVACY_TOOL_SCHEMAS

ALL_TOOLS.extend(UTILITY_TOOL_SCHEMAS)
ALL_TOOLS.extend(CTF_TOOL_SCHEMAS)
ALL_TOOLS.extend(WEB_TOOL_SCHEMAS)
ALL_TOOLS.extend(BINARY_TOOL_SCHEMAS)
ALL_TOOLS.extend(FORENSICS_TOOL_SCHEMAS)
ALL_TOOLS.extend(CLOUD_TOOL_SCHEMAS)
ALL_TOOLS.extend(CRYPTO_TOOL_SCHEMAS)
ALL_TOOLS.extend(NETWORK_TOOL_SCHEMAS)
ALL_TOOLS.extend(WEB3_TOOL_SCHEMAS)
ALL_TOOLS.extend(ICS_TOOL_SCHEMAS)
ALL_TOOLS.extend(AD_TOOL_SCHEMAS)
ALL_TOOLS.extend(ENDPOINT_TOOL_SCHEMAS)
ALL_TOOLS.extend(PRIVACY_TOOL_SCHEMAS)

# P6：OOB 回连（oob_probe / oob_poll）
from app.agent.oob_tools import OOB_TOOL_SCHEMAS

ALL_TOOLS.extend(OOB_TOOL_SCHEMAS)

# P12-A：认证/授权感知工具（GraphQL / JWT / OAuth / JS 端点提取）
from app.agent.authz_tools import AUTHZ_TOOL_SCHEMAS

ALL_TOOLS.extend(AUTHZ_TOOL_SCHEMAS)

# P5：报告九段 / PoC（report_finalize / poc_create）
from app.agent.report_tools import REPORT_TOOL_SCHEMAS

ALL_TOOLS.extend(REPORT_TOOL_SCHEMAS)

# P12-B：构造类工具（upload 绕过 / LFI·traversal / 反序列化）
from app.agent.construct_tools import CONSTRUCT_TOOL_SCHEMAS

ALL_TOOLS.extend(CONSTRUCT_TOOL_SCHEMAS)

# P12-C：验证类工具（状态空间 / 竞态 / 金额篡改 / 幂等）
from app.agent.logic_tools import LOGIC_TOOL_SCHEMAS

ALL_TOOLS.extend(LOGIC_TOOL_SCHEMAS)

# P12-D：机制库 + 平台（trivy / kube-bench / MCP）
from app.agent.mechanism_tools import MECHANISM_TOOL_SCHEMAS
from app.agent.platform_tools import PLATFORM_TOOL_SCHEMAS

ALL_TOOLS.extend(MECHANISM_TOOL_SCHEMAS)
ALL_TOOLS.extend(PLATFORM_TOOL_SCHEMAS)

# P7：内网 pivot 通道 + 资产图（依赖 auth_session，越界硬拒）
from app.agent.pivot_tools import PIVOT_TOOL_SCHEMAS
from app.agent.login_handoff_tool import LOGIN_HANDOFF_TOOL_SCHEMAS

ALL_TOOLS.extend(PIVOT_TOOL_SCHEMAS)
ALL_TOOLS.extend(LOGIN_HANDOFF_TOOL_SCHEMAS)

# S1-06：对象级越权对比（authz_compare，ROE 族 = authz）
#
# 与 jwt_inspect 同构的登记：schema 由 authz_tools 拥有，本文件负责三件事 ——
#   1. 挂进 LLM 可见列表（ALL_TOOLS → TOOL_NAMES）；
#   2. 绑 handler（TOOL_HANDLERS）；
#   3. 注册进内核注册表（invoke_tool 可执行，TOOL_NAMES 与注册表保持一致，
#      见 tests/test_kernel.py::test_registry_matches_tool_names）。
# 单独立表而不塞进 AUTHZ_HANDLERS：P12-A 的 schema/handler 集合被
# tests/test_authz_tools.py 的 CONTRACT_NAMES 冻结为 5 个工具，是契约，不改。
from app.agent.authz_tools import (
    AUTHZ_COMPARE_SCHEMA as TOOL_AUTHZ_COMPARE,
    authz_compare as _authz_compare_handler,
    authz_compare_spec as _authz_compare_spec,
)

#: 工具自描述（参数 / 必填 / 证据类型 / 判定取值域），注册与前端渲染共用
TOOL_AUTHZ_COMPARE_SPEC = _authz_compare_spec()

#: name -> handler（与 AUTHZ_HANDLERS 同口径）
TOOL_HANDLERS = {"authz_compare": _authz_compare_handler}

if not any((item.get("function") or {}).get("name") == "authz_compare" for item in ALL_TOOLS):
    ALL_TOOLS.append(TOOL_AUTHZ_COMPARE)

TOOL_NAMES = {t["function"]["name"] for t in ALL_TOOLS}

# AI-native task/session facilities are registered by the kernel executor and
# are first-class tools in the unified catalogue, so the canonical name set
# must include them as well.
TOOL_NAMES |= {
    "tool_schema", "say_to_user", "ask_user", "end_turn",
    "task_state_get", "task_transition", "evidence_query",
    "asset_query", "asset_upsert", "exploration_get",
    "exploration_update", "report_draft", "attack_matrix_get",
    "session_history_get", "finish_task", "spawn_agent", "wait_agent",
    "send_agent_message", "cancel_agent", "list_agents",
}

# 内核注册：executor._TOOL_SPECS 里没有这个工具，而 registry.ensure_builtins()
# 只重放 executor 的规格，所以注册动作必须落在本模块（导入即注册，幂等）。
from app.kernel.registry import register as _kernel_register
from app.kernel.types import ToolSpec as _KernelToolSpec

_kernel_register(_KernelToolSpec(
    "authz_compare",
    _authz_compare_handler,
    extra=("user_id", "task_id"),
    side_effects="read",
    risk="medium",
    domains=("web", "authz"),
    description=TOOL_AUTHZ_COMPARE["function"]["description"],
))
