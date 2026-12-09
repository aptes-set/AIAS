# 1B 追问数据 · 2026-12-10

- 范围：① ③ 的自主性复核（A/B 各 3 次）② ④ 的 hint 来源分类 ③ ⑤ 的熔断作用域
- **不改产品代码**，只跑数据；原始输出在 `docs/evidence/audit-20261210/c1..c7*`
- 结论要点：**③ 只能在"2 端点口径"下达标，3 条合格证据需要人工提示（DEV-01）**；
  ④ 在"自主模式"下成立（扣除 user_instruction 后 60 条 / 3 端点），
  在"喂答案"那次成立数为 **0**；⑤ 熔断是任务级、跨任务自动恢复、但**模型看不到原因**

---

## 1. ③ 自主发现能力（A/B 各 3 次，同一目标 auth-lab，都**不喂** user_instruction）

命令：

```bash
# A：默认能力（只 recon.http + auth.login）
python /tmp/fu.py --mode auto --runs 3 --steps 10 --caps http,login
# B：允许浏览器/爬取/链接提取类能力（仍不喂任何提示）
python /tmp/fu.py --mode auto --runs 3 --steps 10 --caps http,browser,js,login
```

### 1.1 A（默认能力）

| run | 端点数（path 归一化） | path 列表 | 合格条数（status+headers+body≥200B） |
|---|---|---|---|
| 1 | 2 | `/auth-lab/captcha`, `/auth-lab/login` | 1（captcha） |
| 2 | 2 | `/auth-lab/captcha`, `/auth-lab/login` | 1（captcha） |
| 3 | 3 | `/auth-lab/captcha`, `/auth-lab/login`, `/auth-lab/send-code` | 1（captcha） |

```text
端点数量分布 [2, 2, 3]（min=2 max=3）   合格条数分布 [1, 1, 1]（min=1 max=1）
```

### 1.2 B（允许 browser / crawl / 链接提取）

| run | 端点数 | path 列表 | 合格条数 |
|---|---|---|---|
| 1 | 1 | `/auth-lab/login` | 0 |
| 2 | 3 | `/auth-lab/captcha`, `/auth-lab/login`, `/auth-lab/send-code` | 2 |
| 3 | 3 | `/auth-lab/captcha`, `/auth-lab/login`, `/auth-lab/send-code` | 1 |

```text
端点数量分布 [1, 3, 3]（min=1 max=3）   合格条数分布 [0, 2, 1]（min=0 max=2）
工具实际使用：http_request / js_api_extract / pivot_exec / graphql_schema_dump
             —— 6 次里**没有一次**选中 browser_capture 或 crawl_website
```

### 1.3 结论（按用户给的 C 分支执行）

- 端点数：**5/6 次 ≥2**（A 稳定在 2~3；B 没有提升，1/3/3）。
- 合格条数：**从未达到 3**（A 恒 1；B 0/2/1）。
- 因此按 C：判据改 **≥2（端点数量口径）**，并如实写明：

```text
"多端点发现能力受限于工具集（无链接/资源提取的自动跟进），不是参数通道问题"
1B 结论改写为：③ 在 2 端点口径下达标；4 端点 / 3 条合格证据需人工提示。
**不写成"1B 达标"。**
```

补充一个实测细节（比"缺链接提取"更具体）：无提示时模型会把步数花在
**登录/发码的 POST 尝试**上（`/auth-lab/login`、`/auth-lab/send-code` 返回 30~110 字节的错误 JSON），
所以"端点数"能到 3，但"合格（body≥200B）"只剩验证码那 1 条。
这属于模型行为 + 工具集共同限制，与参数编译通道无关（同一批工具在有提示时能产出 3 条合格证据）。

---

## 2. ④ 的 hint 来源分类

### 2.1 喂了 user_instruction 的那次（12 步任务的同配置复跑，10 步）

```text
from_decision_frame        0
from_user_instruction     10   （/auth-lab/login、/auth-lab/captcha、/api/captcha、/actuator/health 及其 ts 变体）
from_other                 0
合计 10 条；扣除 from_user_instruction 后 = 0
```

**结论：喂答案那次的 from_hint 全部是模型复述 user_instruction 的 URL，扣除后为 0，
不能作为 ④ 的证据。**（这印证了你的判断：那次是"人能指路"，不是"系统能自证"。）

### 2.2 自主模式（A/B 六次，无 user_instruction）

```text
per-run sources: from_hint 13~28 / from_next_action 0~1 / from_target 2~7
④ 命中（source ∈ {from_hint, from_next_action} 且 url 出现在同一步 next_action）：
   60 条 compiled_args，去重 url = 6，去重端点 = 3
   /auth-lab/login、/auth-lab/captcha（含 ?ts=1/2/1700000001 变体）、/auth-lab/send-code
扣除 user_instruction 后：60 条（本来就没有 user_instruction）
```

**结论：④ 在自主模式下成立**（参数确实来自模型自己的计划，而不是 target 兜底）；
在"喂答案"口径下扣除后为 0。报告里两个数都要写，不能只写前者。

---

## 3. ⑤ 熔断作用域（任务 A → 新建任务 B）

```text
A disabled_tools = ['pivot_exec']   （3 次 invalid_args 后）
B disabled_tools = []               （新任务的 context 为空）
pivot_exec 在 A 的路由表: False / 在 B 的路由表: True
A 的 tool_route.excluded_by_circuit = ['pivot_exec']
A 的 tool_route 排除原因样例 = [{'tool': 'pivot_exec', 'reason': 'disabled_after_invalid_args'}]
模型 prompt 里能看到 disabled 原因: False
```

| 问题 | 答案 |
|---|---|
| ① 本任务内还是全局 | **本任务内**（存于 `task_context.disabled_tools`，不是进程/全局状态） |
| ② 下一任务是否自动恢复 | **是**（B 的 context 为空，`pivot_exec` 回到路由表；无继承） |
| ③ tool_route 是否写明原因、模型能否看见 | 事件里写了：`excluded_by_circuit` + `filtered_reasons: disabled_after_invalid_args`；**但模型 prompt 里看不到**（`build_prompt_payload` 不投影这个字段），模型只能感知"这个工具不再出现" |
| ④ 3 次就永久失去是否过于激进 | **偏激进，但方向对**。理由与建议见下 |

### 3.1 判断与依据

依据：
- `invalid_args` 是**结构性失败**（工具根本调不起来），与业务失败不同，连续 3 次基本等于"这个工具在这条任务线上现在没有可用输入"；
- 但"任务内永久"会误伤后半段：典型场景是 **pivot_exec 缺 channel_id** —— 前 3 步还没建通道，
  第 6 步 `pivot_open` 成功之后 `channel_id` 就有了，此时工具本该恢复可用，却被永久禁用；
- 实测也印证：B 任务自动恢复靠的是"新任务新 context"，而不是"条件满足后 re-arm"。

建议（下一批可做，不在 1B 范围）：
1. **条件 re-arm**：当该工具的必填参数在 `available` 里新出现时（例如新的 `channel_id`/`sessionId`），
   清零它的 streak 并解禁，写 `tool_reenabled` 事件；
2. **把禁用列表投影给模型**（`build_prompt_payload` 加一段 `disabled_tools`），
   否则模型会反复"想用但用不了"，只能从候选消失间接猜；
3. 保留"3 次"阈值与"任务级"作用域（全局禁用会把一次坏任务的影响扩散到所有任务）。

---

## 4. 新增登记

```text
DEV-01  人工提示依赖（已知限制，不是验收证据）
        无 user_instruction 时：端点 1~3 个、合格证据 0~2 条；喂入具体端点后 10 步可达 4 端点/2 合格、
        12 步 4 端点/3 合格。③ 只在"2 端点口径"下可作为 1B 结论；3 条合格证据需要人工指路。

DEV-02  无提示时不会主动使用 browser/crawl（B 组允许了也没选中），
        多端点发现上限受工具选择行为限制；与参数通道无关。
```

---

## 5. 复跑方式

```powershell
docker cp docs\evidence\audit-20261210\verify_1b_followups.py aias-ai:/tmp/fu.py
docker cp docs\evidence\audit-20261210\c3-intent.txt aias-ai:/tmp/intent.txt
# A / B
docker exec -w /app -e PYTHONPATH=/app aias-ai python /tmp/fu.py --mode auto --runs 3 --steps 10 --caps http,login
docker exec -w /app -e PYTHONPATH=/app aias-ai python /tmp/fu.py --mode auto --runs 3 --steps 10 --caps http,browser,js,login
# ④ 分类（对某个带 intent 的任务）
docker exec -w /app -e PYTHONPATH=/app aias-ai python /tmp/fu.py --mode hint-sources --task <TASK_ID> --intent-file /tmp/intent.txt
# ⑤ 作用域
docker exec -w /app -e PYTHONPATH=/app aias-ai python /tmp/fu.py --mode circuit-scope
```
