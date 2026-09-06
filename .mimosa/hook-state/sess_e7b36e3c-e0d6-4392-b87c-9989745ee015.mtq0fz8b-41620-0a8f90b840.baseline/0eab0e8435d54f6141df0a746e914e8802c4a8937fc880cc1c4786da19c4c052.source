"""JS 静态特征提取（模块十·清单 #10：AST 提取）。

使用 esprima 将 JS 片段解析为真实 AST，提取与业务逻辑安全相关的结构化特征：
- 函数声明/表达式名称（调用链上下文）
- API 调用（fetch/axios/XHR 及其 URL 字面量）
- 危险汇点（eval、innerHTML、document.write、child_process 等）
- 客户端数据源（localStorage、location、URL 参数读取）
- 资源 ID 标识符（userId/orderId 等拼接口）
解析失败（如片段非完整 JS）时返回 features_error 标记，调用方继续走原有规则匹配，
保证鲁棒性。提取结果注入 analyze-js / analyze-crypto 的提示词上下文。
"""
from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

try:
    import esprima  # type: ignore

    _HAS_ESPRIMA = True
except ImportError:  # 依赖缺失时降级为无 AST 特征
    _HAS_ESPRIMA = False

# 危险汇点（成员表达式后缀）
_DANGEROUS_SINKS = {
    "eval", "Function", "innerHTML", "outerHTML", "document.write", "execScript",
    "setTimeout", "setInterval",
}
# 客户端可控数据源
_CLIENT_SOURCES = {
    "localStorage", "sessionStorage", "location", "referrer", "cookie", "history",
}
# 网络 API 调用
_NETWORK_APIS = {"fetch", "axios", "ajax", "xhr", "open", "send", "get", "post", "put", "delete", "request"}
# 资源 ID 参数名特征
_ID_PARAM_RE = None  # 延迟编译（见 _is_id_like）

import re

_ID_PARAM_RE = re.compile(r"(?:^|_)(id|uid|no|num)$|(userId|orderId|assetId|accountId|fileId|docId)", re.IGNORECASE)
_URL_RE = re.compile(r"/[A-Za-z0-9_\-./{}$]+")
_MAX_ITEMS = 40


class _ASTVisitor:
    """esprima AST 轻量遍历：收集安全相关特征（不递归 eval 代码，仅结构信息）。"""

    def __init__(self) -> None:
        self.functions: list[str] = []
        self.calls: list[str] = []
        self.urls: list[str] = []
        self.sinks: list[str] = []
        self.sources: list[str] = []
        self.id_params: list[str] = []

    def _member_path(self, node) -> str | None:
        """将成员表达式折叠为 a.b.c 形式（最多 4 层，防止深链开销）。"""
        parts: list[str] = []
        cur = node
        depth = 0
        while cur is not None and depth < 5:
            if cur.type == "MemberExpression":
                prop = getattr(cur, "property", None)
                name = getattr(prop, "name", None) or (getattr(prop, "value", None) if prop and prop.type == "Literal" else None)
                if not isinstance(name, str):
                    return None
                parts.append(name)
                cur = cur.object
                depth += 1
            elif cur.type == "Identifier":
                parts.append(cur.name)
                break
            elif cur.type == "ThisExpression":
                parts.append("this")
                break
            else:
                return None
        if not parts:
            return None
        return ".".join(reversed(parts))

    def visit(self, node) -> None:
        if node is None or len(self.calls) >= _MAX_ITEMS:
            return
        ntype = getattr(node, "type", None)

        if ntype == "CallExpression":
            callee = node.callee
            path = self._member_path(callee)
            if path is None and getattr(callee, "type", "") == "Identifier":
                path = callee.name
            if path:
                self.calls.append(path)
                base = path.split(".")[-1]
                # 网络 API + 字符串参数 → 视为接口调用，提取 URL 字面量
                if base.lower() in _NETWORK_APIS and node.arguments:
                    for arg in node.arguments[:3]:
                        if getattr(arg, "type", "") == "Literal" and isinstance(arg.value, str):
                            for u in _URL_RE.findall(arg.value):
                                self.urls.append(u)
                        elif getattr(arg, "type", "") == "TemplateLiteral" and arg.quasis:
                            for el in arg.quasis[:2]:
                                # esprima 的 TemplateElement.value 为属性对象（cooked/raw），dict 形态兜底
                                val = getattr(el, "value", None)
                                cooked = getattr(val, "cooked", None)
                                if cooked is None and isinstance(val, dict):
                                    cooked = val.get("cooked")
                                for u in _URL_RE.findall(cooked or ""):
                                    self.urls.append(u)
                if path in _DANGEROUS_SINKS or base in _DANGEROUS_SINKS:
                    self.sinks.append(path)
        elif ntype == "MemberExpression":
            path = self._member_path(node)
            if path:
                base = path.split(".")[-1]
                head = path.split(".")[0]
                if path in _DANGEROUS_SINKS or base in _DANGEROUS_SINKS:
                    if path not in self.sinks:
                        self.sinks.append(path)
                # 客户端数据源：路径头部命中（如 localStorage.getItem）
                if head in _CLIENT_SOURCES and path not in self.sources:
                    self.sources.append(path)
                if _ID_PARAM_RE.search(base):
                    if base not in self.id_params:
                        self.id_params.append(base)
        elif ntype in ("FunctionDeclaration", "ArrowFunctionExpression", "FunctionExpression"):
            name = getattr(node, "id", None)
            if name is not None and getattr(name, "name", None):
                self.functions.append(name.name)

        # 递归子节点（esprima 节点兼容对象与 dict 两种形态）
        for _key, value in _child_nodes(node):
            self.visit(value)


def _child_nodes(node):
    """遍历 esprima 节点的子节点（兼容对象与 dict 两种形态）。"""
    if isinstance(node, dict):
        items = node.items()
    else:
        items = vars(node).items() if hasattr(node, "__dict__") else []
    for key, value in items:
        if key.startswith("_") or key in ("type", "loc", "range"):
            continue
        if isinstance(value, (list, tuple)):
            for item in value:
                if hasattr(item, "type") or isinstance(item, dict):
                    yield key, item
        elif hasattr(value, "type") or isinstance(value, dict):
            yield key, value


def extract_js_features(code: str) -> dict:
    """AST 特征提取主入口：返回结构化特征（解析失败时带 features_error）。"""
    result: dict = {
        "functions": [], "network_calls": [], "urls": [],
        "dangerous_sinks": [], "client_sources": [], "id_params": [],
        "ast_parsed": False,
    }
    if not _HAS_ESPRIMA or not code or len(code) > 20000:
        if not _HAS_ESPRIMA:
            result["features_error"] = "esprima 不可用"
        else:
            result["features_error"] = "片段为空或超长"
        return result

    visitor = _ASTVisitor()
    try:
        # module 模式容忍 import/export；解析失败再尝试 script 模式
        try:
            tree = esprima.parseModule(code, tolerant=True)
        except Exception:
            tree = esprima.parseScript(code, tolerant=True)
        visitor.visit(tree)
        result["ast_parsed"] = True
    except Exception as exc:  # 语法不可解析（常见于片段截断）
        result["features_error"] = f"AST 解析失败：{type(exc).__name__}"
        return result

    seen = set()
    # 输出字段名 → visitor 属性名映射
    mapping = {
        "functions": "functions", "network_calls": "calls", "urls": "urls",
        "dangerous_sinks": "sinks", "client_sources": "sources", "id_params": "id_params",
    }
    try:
        for out_key, attr in mapping.items():
            uniq = []
            for item in getattr(visitor, attr):
                if item and item not in seen:
                    seen.add(item)
                    uniq.append(item[:80])
            result[out_key] = uniq[:_MAX_ITEMS]
    except Exception as exc:  # 遍历异常时降级为无特征，不阻塞分析主流程
        result["features_error"] = f"特征遍历失败：{type(exc).__name__}"
    return result


def format_features_for_prompt(features: dict) -> str:
    """将 AST 特征格式化为提示词上下文（紧凑单行）。"""
    if not features.get("ast_parsed"):
        return f"AST 特征提取：不可用（{features.get('features_error', '未知原因')}）"
    parts = [
        f"函数: {', '.join(features['functions'][:8]) or '无'}",
        f"网络调用: {', '.join(features['network_calls'][:10]) or '无'}",
        f"接口路径: {', '.join(features['urls'][:10]) or '无'}",
        f"危险汇点: {', '.join(features['dangerous_sinks'][:8]) or '无'}",
        f"客户端数据源: {', '.join(features['client_sources'][:8]) or '无'}",
        f"资源ID参数: {', '.join(features['id_params'][:8]) or '无'}",
    ]
    return "AST 特征提取（esprima 解析成功）：" + "；".join(parts)
