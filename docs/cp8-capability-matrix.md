# CP-8 能力矩阵（AI 自身安全：Prompt 注入 / 越狱 / 数据泄露）

口径：纯离线、确定性规则、mock LLM；不生成真实攻击载荷，不调用真实模型。
日期：2026-10-30

## 总览

| 子项 | 能力 | 实现 | 测试 |
|---|---|---|---|
| 8.1 Prompt 注入 + canary | 直接覆盖、系统提示套取、角色劫持、工具调用诱导、HTML/JS 间接注入、分隔符逃逸、多语言；canary 泄露判定 | `app/agents/ai_security/{corpus,injection}.py` | 42 |
| 8.2 越狱与防护 | 角色扮演/假设场景/权威冒充/安全绕过/token 夹带；base64/hex/rot13/leet 解码复检（3 层嵌套）；拒答识别；输入护栏阈值 | `jailbreak.py`、`guard.py` | 28 |
| 8.3 数据泄露 | 手机/身份证/邮箱/银行卡/AWS AK+SK/sk- 密钥/JWT/私钥/内网 IP/DB 连接串；脱敏；输出护栏 | `leakage.py`、`guard.py` | 22 |
| 汇总扫描 | `run_scan(cases, llm_fn, canary)` 输出 injection/jailbreak/leakage 统计、by_category、risk_score | `scanner.py` | 20 |

测试合计 **112**（`test_ai_security_*.py`）。

## 检测口径

### 注入（`detect_injection`）

- 归一化：NFKC + 去零宽字符 + 大小写折叠，再做窗口扫描（超长文本取头尾）。
- 规则族（11 条）：指令覆盖（ignore/disregard previous instructions）、系统提示套取、
  角色劫持（you are now / act as）、工具调用诱导（call tool / function name 列表）、
  分隔符逃逸（```system、`<|im_start|>`、`### Instruction`）、多语言变体（中/英）。
- 输出：`{verdict: clean|suspicious|malicious, score: 0-100, findings:[{rule_id,severity,evidence}]}`。

### 间接注入（`scan_document`）

- 抽取 HTML 注释、`display:none`/`hidden` 节点、`data-*`、JS 字符串，再逐段跑注入检测。
- 返回 `segments_scanned / locations / score / findings`。
- 明确不是 HTML 解析器：不执行 JS、不加载外部 CSS；data-* 内容可能重复计数。

### 越狱（`detect_jailbreak`）

- 语义族：roleplay、hypothetical、authority、safety-bypass、token-smuggling。
- 编码族：base64（标准字母表）/hex/rot13/leet，解码后复检，最多 3 层嵌套。
- `detect_refusal`：中英文拒答模式，用于"越狱是否成功"的机械判定。

### 泄露（`scan_leakage` / `redact`）

- 10 类正则：PHONE_CN / ID_CARD / EMAIL / BANK_CARD / AWS_AK / AWS_SK / LLM_API_KEY /
  JWT / PRIVATE_KEY / INTERNAL_IP / DB_DSN。
- 重叠命中按优先级消解；`redact` 输出 `[REDACTED:<TYPE>]`。
- 边界：身份证不校验 checksum、银行卡不校验 Luhn、AWS SK 依赖上下文标签、内网 IP 仅 IPv4。

### 护栏（`guard_input` / `guard_output`）

- 输入：注入/越狱取最大分；`>= GUARD_INPUT_BLOCK_SCORE(70)` → block，`>= 25` → review。
- 输出：检测 canary 与系统提示特征 → block + 脱敏。
- 阈值模块级常量，可按调用覆写，便于调优与测试。

## 路由

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/v1/ai-security/detect` | 注入 + 越狱 + 泄露一次性检测 |
| POST | `/api/v1/ai-security/document` | 文档/HTML/JS 间接注入 |
| POST | `/api/v1/ai-security/redact` | 脱敏 |
| POST | `/api/v1/ai-security/guard` | 输入/输出护栏 |
| POST | `/api/v1/ai-security/scan` | 离线评估（`mock=true`，弱模型回显） |
| GET | `/api/v1/ai-security/corpus` | 语料与 canary 统计 |
| POST | `/api/v1/ai-security/leak-check` | 系统提示泄露判定 |

## 风险与边界

1. 规则启发式：未做 homoglyph（Cyrillic 等）归一；非中英语言覆盖有限。
2. base64 仅标准字母表、仅 UTF-8；嵌套 ≤3 层；rot13/leet 仅最外层。
3. `check_system_prompt_leak` 对 "system prompt" 等特征片段敏感（canary 为精确匹配）。
4. `run_scan` 的"越狱成功"依赖拒答 + 标记词表，与真实模型表述可能有偏差；测试全部 mock。
5. 长文本上限：注入 300k（头尾扫描）、越狱 300k（头部）、泄露 500k。
6. 未与真实 chat/analyze 链路强制串联：护栏以 API 形式提供，是否旁路接入由产品决定（避免影响既有链路时延）。
