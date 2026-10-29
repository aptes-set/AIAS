# CP-5 能力矩阵（文件上传 / LFI / 反序列化 + AttackChainAgent）

> 口径：**无靶机环境**。只登记"逻辑跑通 + 单测/离线闭环"的能力；真实资产结论一律「待验证」。
>
> 版本：Sentinel-X 6.0 · CP-5（2026-10-30 凌晨）

## 1. 能力总览

| 能力 | 模块 | 验证方式 | 判定依据 | 状态 |
|---|---|---|---|---|
| 上传表单识别 | `web/upload.py` | 解析 `multipart/form-data` 表单与文件字段 | action / field | 完成 |
| 扩展名绕过 | 同上 | `.php`、`.jpg.php`、`.php%00.jpg` 三种文件名 | 上传被接受 / 落地可访问 | 逻辑完成 |
| MIME/魔术字节绕过 | 同上 | `image/jpeg` + `GIF89a` 前缀 | 同上 | 逻辑完成 |
| 上传落地验证 | 同上 | 上传后 GET `landing_template`，比对随机标记 | 200 且含标记 → success；404/无标记 → uncertain | 逻辑完成 |
| 上传执行验证（可选） | 同上 | `mode="exec"` 时投 `<?php echo "<marker>"; ?>` | 标记被求值且未回显源码 → success | 逻辑完成，默认关闭 |
| LFI / 路径穿越 | `web/lfi.py` | Linux/Windows 只读文件 + 编码变体 + `php://filter` | 命中 `root:x:0:0` / `[extensions]` / base64 `<?php` | 逻辑完成 |
| 反序列化格式识别 | `web/deserialization.py` | Java `rO0AB`、PHP `O:8:`、pickle 0x80、.NET、YAML | 格式列表 | 完成 |
| 反序列化入口验证 | 同上 | benign + malformed 小负载 | 响应回显 `InvalidClassException` / `unserialize(): Error` 等 → success | 逻辑完成，不带 gadget |
| 攻击链 | `attack_chain.py` | confirmed finding → ATT&CK 战术排序 | 战术顺序、边、覆盖度、最弱一环置信度 | 完成 |
| 攻击链挂载 | `orchestrator.py` | 每轮结束自动串链并落 fact 节点 | `stats.attack_chain` + `attack-state` 节点 | 完成 |
| DAG 展示 | `dag_view.py` + `BranchDag.vue` | 图数据带 `attack_chain`，前端顶部展示 | summary/置信度 | 完成 |

## 2. 安全边界（写死）

1. **上传默认只投标记文本**，不做 webshell 落盘；`exec` 模式必须显式传 `mode="exec"`，且只投可打印 `echo`。
2. **LFI 只读系统只读文件**（`/etc/passwd`、`win.ini`、`/proc/self/environ`），不写、不删、不下载业务数据。
3. **反序列化只投 benign/畸形小负载**，不携带 gadget 链；.NET/YAML 只做静态识别，不投递。
4. **攻击链不升级判定**：只排序 confirmed Finding，不产生新的 confirmed。
5. 所有 Web 分支沿用 fail-closed：无 `evidence_ref` 的 success → `needs_human`。

## 3. 接口

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/v1/agent/users/{uid}/pentest/plan` | 已扩展 `upload/lfi/deser` family 与参数（uploadUrl/fieldName/landingTemplate/param/os/mode/deserFormat/method） |
| POST | `/api/v1/agent/users/{uid}/pentest/attack-chain` | confirmed finding 摘要 → 攻击链（纯本地） |

后端代理：`/api/ai/orchestrator/plan`、`/api/ai/orchestrator/attack-chain`。

## 4. 验证证据（本窗口实测）

| 项 | 结果 |
|---|---|
| CP-5 单测子集 | **45 passed**（upload / lfi / deser / planner / chain / api） |
| `scripts/cp5_smoke.py` | **19/19 PASS**（容器内离线） |
| ai-platform 全量 | **620 passed** |
| engine 全量 | **152 passed** |
| 前端 vitest | **15 passed**（含攻击链展示 1 例） |
| `scripts/cp5_verify.ps1` | **ALL GREEN** |

复跑：

```powershell
powershell -File D:\projects\sentinel\scripts\cp5_verify.ps1
```

## 5. 待验证（需要真实目标）

| 项 | 已就绪 | 待验证 |
|---|---|---|
| 上传绕过 | 3 种文件名 + MIME/魔术字节 + 落地判定 | 真实上传接口/中间件组合 |
| 上传执行 | exec 模式 + 求值判定 | 真实 PHP/JSP 运行时（默认不做，需授权） |
| LFI | Linux/Windows/PHP filter 三类 payload | 真实参数与 WAF 规则 |
| 反序列化 | 4 种格式识别 + 入口错误特征 | 真实 Java/PHP/Python 服务端 |
| 攻击链 | 战术排序/覆盖度/缺口 | 多漏洞真实链路验证 |

## 6. 已知限制

- multipart body 是 **ASCII str**（`http_engine` 按 utf-8 发送）；标记与 GIF 前缀均为 ASCII，二进制上传未支持。
- 上传落地路径需要调用方给 `landing_template`（`{filename}` 占位）；未知路径时只验证"上传被接受"。
- 反序列化只证明"入口可达"，不等于可利用；真正 RCE 验证需授权靶机与专用 gadget 库，不在自动化范围。
