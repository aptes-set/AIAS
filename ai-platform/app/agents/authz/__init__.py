"""CP-4 认证授权类漏洞验证能力（IDOR / JWT / OAuth / GraphQL）。

设计口径（与项目既有约定一致）：
- 纯标准库实现，不引入新依赖，可离线单测；
- 只生成"验证请求"与"机械判定规则"，不做破坏性利用；
- 判定失败（缺 evidence / 服务端行为不明）一律降级 uncertain，交给 BranchIntegrator
  fail-closed 处理，绝不伪造 confirmed。
"""
