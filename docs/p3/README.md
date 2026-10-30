# P3 · 原语图与链搜索（第一波）

> 状态：**三条基准链跑通**（文件读→凭据→后台 / 上传→写→反序列化→RCE / SSRF→元数据→云凭据）
> 对应 ADR-001（模型 C）与 ADR-003（四层收敛）；验收口径见 `03-BENCHMARKS.md` B02/B03。

## 1. 做了什么

```text
app/planner/
  graph.py      Fact（谓词+参数，* 为通配）；Graph 提供 applicable / producers / missing
                参数匹配支持三种写法：$var 变量绑定、* 通配、a|b 枚举
  grounding.py  观测 → 事实的确定性规则（passwd 结构、uid=、DB/JWT 密钥、云元数据、
                SQL 报错、参数回显），每条都带证据片段
  search.py     前向 BFS/束搜索（默认束宽 24、深度 ≤6），返回
                {found, path, next, cost, blocked}
```

API：`POST /api/v1/plan/next`（facts 或 observations + goal → 下一步/路径/缺什么）。

## 2. 输出契约（ADR-003 §3.4）

```jsonc
{
  "found": true,
  "next": {"primitive": "cloud.metadata", "name": "云元数据获取",
           "risk": "critical", "expected_evidence": {"signal": "body_regex", "control_required": true},
           "why": "执行它可以产出 can_cloud_metadata, has_credential"},
  "path": [{"primitive": "cloud.metadata", "produces": [...], "cost": 1}],
  "cost": 1,
  "blocked": []
}
```

找不到路径时不是只说"失败"，而是给 **`blocked` 列表**：哪个原语、还缺哪个前置。

## 3. 三条基准链（测试）

| 链 | 输入事实 | 目标 | 结果 |
|---|---|---|---|
| 1 文件读→后台 | `can_control_input(path)` + `can_read_file(.env)` + `has_secret(jwt_secret)` | `has_session(admin)` | `auth.session_forge`，信号 `session_diff` |
| 2 上传→RCE | `can_control_input(file/path)` + `can_upload(/uploads)` + `can_deserialize(php)` | `can_exec_cmd` | `http.write_file → deser.php` |
| 3 SSRF→云 | `can_control_input(url)` + `can_ssrf(169.254.169.254)` | `has_credential(cloud)` | `cloud.metadata`（risk=critical） |

实测：`/api/v1/plan/next` 返回 `found=true, next=cloud.metadata`；
缺前置时返回 `found=false` + 4 条 `blocked` 提示。
`pytest tests/test_chain_search.py -> 15 passed`。

## 4. 还没做（P3 第二波）

| # | 项 | 说明 |
|---|---|---|
| 1 | **接入主循环** | 现在链搜索是"可调用"，编排器还没用它选下一步（要等 grounding 接 HTTP 观测） |
| 2 | Gadget 目录 | `attack_catalog` 支持 `kind='gadget'`，但还没种子（Java/PHP/.NET/Node 链） |
| 3 | 失败负经验 | 原语失败 → 写 `negated` 事实，避免重复踩坑 |
| 4 | 反向规划（从目标倒推） | `producers()` 已具备，尚未做"预算感知的反向选择" |
| 5 | 每边验证（ADR-005 三元组） | 边目前只有 `verification.signal` 声明，未强制 control/probe 落库 |
