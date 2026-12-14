# test-generation · 从探索记录批量生成用例

本文回答一个问题：手上有一份「探索记录」（快照、网络清单、命令序列），怎样把它变成
一组**可维护、可判读、不 flaky** 的测试。这不是「让 AI 写测试」的玄学，
而是一条有固定输入、固定中间产物、固定验收标准的流水线。

生成测试的成本不在「写」，在**维护**。所以整套流程的第一原则是：**能少生成就少生成**。
一条覆盖三个断言的用例，比三条各覆盖一个断言、但定位器各不相同的用例，维护成本低一半。

---

## 第一部分 · 输入

### 1.1 必需的四种输入

| 输入 | 形状 | 从哪来 | 缺了会怎样 |
|---|---|---|---|
| 快照序列 | `snap-01.txt` … `snap-NN.txt` | `playwright-cli snapshot` | 定位器只能靠猜 |
| 网络清单 | `net.json` | `playwright-cli network --json` | 无法断言「请求发没发」 |
| 操作序列 | `actions.txt`（一行一命令） | 探索时的命令记录 | 步骤顺序靠回忆，必错 |
| 身份状态 | `state-*.json` | `storage-state export` | 每个用例都要现登录 |

四样缺一样就别开始生成。用猜测补输入，是「生成出来的测试跑不过、也没人愿意修」的根因。

### 1.2 `actions.txt` 的格式

```text
goto BASE_URL/orders --wait-for networkidle
snapshot interactive-only
fill "搜索订单" 'AB-1001'
click "查询"
wait-for response /api/v1/orders
snapshot interactive-only
click "详情"
assert text "订单详情"
```

两列语法：`<动作> <目标> [参数...]`。目标写**语义名称**（快照里的 `name`）而不是 ref，
因为 ref 只在当次快照有效（`FM-PW1`）。

### 1.3 清洗输入

生成前先跑一遍清洗，把「探索期的临时决定」剔掉：

| 探索期残留 | 清洗规则 |
|---|---|
| `sleep 3` | 删掉，改成 `wait-for` 锚点 |
| `--force` | 删掉，标 `TODO: 定位需收窄` |
| `css=...` 选择器 | 尽量替换成语义定位器；替换不了则保留并标注 |
| `--headful` | 删掉（测试默认无头） |
| 调试用 `eval` | 删掉，或改成断言 |
| 重复的 `snapshot` | 只保留「操作后」的那一次 |

清洗后的产物叫 `flow.jsonl`，一行一步，是生成器的唯一输入。

---

## 第二部分 · 定位器合成

### 2.1 决策顺序

对每一个目标元素，按下面顺序尝试，**第一个能唯一定位的就用它，不再往下试**：

| 优先级 | 形式 | 条件 | 例 |
|---|---|---|---|
| 1 | `getByTestId('x')` | 元素有 `data-testid` | `getByTestId('row-1001-detail')` |
| 2 | `getByRole(role, { name })` | 快照里 `role` 与 `name` 都非空且唯一 | `getByRole('button', { name: '查询' })` |
| 3 | `getByLabel(text)` | 表单字段有关联 label | `getByLabel('搜索订单')` |
| 4 | `getByPlaceholder(text)` | 输入框有 placeholder | `getByPlaceholder('请输入订单号')` |
| 5 | `容器 + 角色` 组合 | 同一名称在列表里重复 | `row.filter({ hasText: '1001' }).getByRole('link', { name: '详情' })` |
| 6 | `locator('css=...')` | 以上全失败 | `locator('canvas#chart')` |

### 2.2 唯一性校验

合成后必须验证「在当前快照里命中 1 个」。规则化的检查方法：

```bash
# 只看目标名称出现几次
grep -c 'button "查询"' "$OUTDIR/snap-01.txt"
```

- 等于 1：可以用优先 2。
- 大于 1：**降级到优先 5**（容器 + 角色），并记录容器定位依据。
- 等于 0：说明名称来自 `--interactive-only` 之外的层级，回全量快照重找。

### 2.3 列表场景的合成规则

列表是生成质量的分水岭。三条规则：

1. **锚点取业务唯一值**：订单号、邮箱、时间戳。不要取行号（`nth(0)`）。
2. **锚点写进用例名**：`test('订单 1001 可以打开详情')`，失败时读得懂。
3. **不生成「遍历全部行」的用例**：那是循环断言，一条就够，不要生成 50 条。

```ts
// 生成目标形态
const row = page.getByRole('row').filter({ hasText: '1001' });
await row.getByRole('link', { name: '详情' }).click();
```

### 2.4 反例：不要生成的定位器

| 反例 | 为什么 |
|---|---|
| `page.locator('div > div:nth-child(3) > span')` | 结构一改就断 |
| `page.locator('.ant-btn-primary')` | 设计系统类名会批量改 |
| `page.locator('#\\:r1\\:')` | 框架生成的 id 每次都变 |
| `page.locator('text=提交')` 无作用域 | 可能命中页脚的另一处「提交」 |
| `page.getByText('', { exact: true })` | 空字符串命中一切 |

---

## 第三部分 · 断言合成

### 3.1 从「操作目的」推断言

每个动作在探索时都有一个隐含目的，断言就是把目的写成可观测信号：

| 动作 | 隐含目的 | 推荐断言 |
|---|---|---|
| `click 查询` | 列表被筛选 | `expect(row).toHaveCount(N)` 或 `expect(cell).toBeVisible()` |
| `click 提交` | 数据被创建 | `waitForResponse(POST)` + `expect(status).toBe(201)` |
| `fill + submit` | 校验生效 | `expect(错误文本).toBeVisible()` 且 `expect(请求).not.toBeSent()` |
| `click 删除` | 弹确认框 | `expect(dialog).toBeVisible()`（**不点确认**） |
| `click 详情` | 跳转 | `expect(page).toHaveURL(/\/orders\/\d+/)` |
| `select 状态` | 选项生效 | `expect(combobox).toHaveValue('待发货')` |
| `hover 菜单` | 子菜单展开 | `expect(子菜单).toBeVisible()` |

### 3.2 一个用例的断言数量

**1～3 条**。超过 3 条就拆：一条断言失败时，你要能立刻知道是哪个行为坏了。
低于 1 条（只有动作没有断言）不是用例，是脚本。

### 3.3 负向断言的价值

正向断言证明「应该发生的事发生了」，负向断言证明「不该发生的事没发生」。后者更容易漏，
也更能发现缺陷：

```ts
// 提交非法邮箱：请求不该发出
const requests: string[] = [];
page.on('request', (r) => { if (r.method() === 'POST') requests.push(r.url()); });
await page.getByRole('button', { name: '注册' }).click();
await expect(page.getByText('邮箱格式不正确')).toBeVisible();
expect(requests).toHaveLength(0);
```

这一类断言对应 `playwright-cli` 的 `FM-PW4`（点击成功但业务没发生）——它是「看见成功」
与「真的成功」之间的那条线。

### 3.4 时间与顺序

| 想断言的事 | 写法 | 避坑 |
|---|---|---|
| 请求在点击之后发出 | 先建 promise 再 click | 反了会漏 |
| 请求数量恰好为 1 | `toHaveLength(1)` | 轮询型页面会 >1，先确认业务是否轮询 |
| 元素在 N 秒内出现 | `toBeVisible({ timeout: N })` | 不要用 `waitForTimeout(N)` |
| 元素始终不出现 | `toBeHidden()` + 等一个「确定完成」的信号 | 只 `toBeHidden` 会在加载前就通过 |

最后一行最容易写错：`toBeHidden()` 在页面还没渲染时就成立，断言「假通过」。
正确做法是先等「加载完成」再断言隐藏。

---

## 第四部分 · 生成器

### 4.1 输入输出契约

```text
flow.jsonl  ──►  gen_tests.py  ──►  tests/<module>/<flow>.spec.ts
                                   tests/<module>/<flow>.data.ts   （参数化数据）
                                   gen-report.md                   （生成摘要与 TODO）
```

生成器只做**机械转换**，不做判断。判断留给「第五部分 人工复核」。

### 4.2 参考实现（骨架）

```python
"""flow.jsonl → Playwright 测试骨架（只做机械转换，不做业务判断）。"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable


@dataclass
class Step:
    action: str
    target: str = ""
    args: dict[str, str] | None = None


LOCATOR_TEMPLATES: dict[str, str] = {
    "testid": "page.getByTestId('{value}')",
    "role": "page.getByRole('{role}', {{ name: '{name}' }})",
    "label": "page.getByLabel('{value}')",
    "placeholder": "page.getByPlaceholder('{value}')",
}


def load_flow(path: Path) -> list[Step]:
    steps: list[Step] = []
    for line in path.read_text("utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        steps.append(Step(action=parts[0], target=" ".join(parts[1:2])))
    return steps


def emit_test(name: str, steps: Iterable[Step], locator_map: dict[str, str]) -> str:
    body: list[str] = [f"test('{name}', async ({{ page }}) => {{"]
    for step in steps:
        locator = locator_map.get(step.target, "")
        if step.action == "goto":
            body.append(f"  await page.goto('{step.target}', {{ waitUntil: 'networkidle' }});")
        elif step.action == "click" and locator:
            body.append(f"  await {locator}.click();")
        elif step.action == "fill" and locator:
            body.append(f"  await {locator}.fill(VALUE_PLACEHOLDER);")
        else:
            body.append(f"  // TODO: 无法机械转换 {step.action} {step.target}")
    body.append("});")
    return "\n".join(body)
```

注意最后那个 `TODO` 分支：**生成器必须显式标注它转换不了的东西**，而不是静默丢掉。
一条静默丢掉的步骤，会让整个用例「跑得过但没验证任何东西」。

### 4.3 生成摘要

```markdown
# gen-report

- flow: orders-filter（7 步）
- 生成用例: 1
- 定位器: testid×2 / role×3 / 容器+角色×1 / css×1（TODO 收窄）
- 断言: 3（正向 2 / 负向 1）
- 未转换: 1（wait-for response → 需手工补 promise）
- 待补: 参数化数据 orders-filter.data.ts
```

摘要进 `notes.md` 的「生成」段。它是后续维护者唯一的入口文档。

---

## 第五部分 · 人工复核

生成完必须过一遍这张表，逐条打勾，**不打完不进 CI**。

### 5.1 定位器复核

- [ ] 每个定位器在当前快照里唯一命中（`2.2`）。
- [ ] 没有 class 选择器、没有框架生成 id。
- [ ] 列表场景有业务锚点，不是 `nth(0)`。
- [ ] `css=` 的出现次数 ≤1，且已在报告里标注原因。

### 5.2 断言复核

- [ ] 每个用例 1～3 条断言。
- [ ] 至少一条负向断言（或说明为什么不需要）。
- [ ] 没有 `waitForTimeout`。
- [ ] 「元素不出现」类断言前有「加载完成」锚点。

### 5.3 数据复核

- [ ] 所有输入值来自占位符或 fixture，不写真实个人信息。
- [ ] 参数化数据外置到 `.data.ts`，不散落在用例里。
- [ ] 会写数据的用例标了 `test.describe.serial` 或独立 fixture。

### 5.4 副作用复核

- [ ] 没有任何用例点「删除/支付/发布」的最终确认按钮。
- [ ] 有 `route --abort` 的用例已确认不会影响同 context 的其他用例。
- [ ] 每个用例能独立跑（`--grep` 单独执行通过）。

---

## 第六部分 · 命名与目录

### 6.1 目录

```text
tests/
  fixtures/
    auth.ts
  orders/
    filter.spec.ts
    detail.spec.ts
    filter.data.ts
  shared/
    locators.ts
  generated/
    _README.md          # 说明本目录由生成器产出，改动会被覆盖
```

生成的用例放 `generated/` 或与手写用例同目录但**文件头加标记**：

```ts
// @generated by skills/playwright-cli test-generation from flow.jsonl
// 手工修改会被下次生成覆盖；要改请改 flow.jsonl 或把它移出 generated/
```

### 6.2 用例名

格式：`<业务对象> <行为> [<条件>]`

| 好 | 差 |
|---|---|
| `订单列表 按状态筛选 返回匹配行` | `test1` |
| `订单 1001 打开详情 显示金额` | `点击详情按钮` |
| `注册 非法邮箱 前端拦截且不发请求` | `表单校验` |

判据：**失败信息里只看用例名，就能知道坏的是哪个业务行为**。

---

## 第七部分 · 一个完整例子

### 7.1 探索记录

```text
goto BASE_URL/orders --wait-for networkidle
snapshot interactive-only
fill "搜索订单" 'AB-1001'
click "查询"
wait-for response /api/v1/orders
snapshot interactive-only
click "详情"
assert text "订单详情"
```

### 7.2 中间产物

```json
{"steps":[
  {"action":"goto","url":"BASE_URL/orders"},
  {"action":"fill","locator":"getByLabel('搜索订单')","value":"AB-1001"},
  {"action":"click","locator":"getByRole('button',{name:'查询'})"},
  {"action":"wait","kind":"response","pattern":"/api/v1/orders"},
  {"action":"assert","kind":"text","value":"订单详情"}
]}
```

### 7.3 生成结果

```ts
import { test, expect } from '@playwright/test';

test('订单列表 按单号筛选 并打开详情', async ({ page }) => {
  await page.goto('BASE_URL/orders', { waitUntil: 'networkidle' });

  const responsePromise = page.waitForResponse((r) => r.url().includes('/api/v1/orders'));
  await page.getByLabel('搜索订单').fill('AB-1001');
  await page.getByRole('button', { name: '查询' }).click();
  const response = await responsePromise;
  expect(response.status()).toBe(200);

  const row = page.getByRole('row').filter({ hasText: 'AB-1001' });
  await expect(row).toHaveCount(1);
  await row.getByRole('link', { name: '详情' }).click();
  await expect(page.getByText('订单详情')).toBeVisible();
});
```

生成的这个用例满足：定位全部语义化、等待全部基于条件、断言 3 条（状态码 / 行数 / 文本）、
列表用业务锚点、无固定睡眠。

### 7.4 复核记录

```text
locators: label×1 role×2 row-filter×1   css×0
asserts: 3 (正向3 负向0)   timeout: 0
todo: 无
副作用: 只读（查询 + 点详情）
```

---

## 第八部分 · 维护

### 8.1 什么时候重新生成

| 触发 | 做法 |
|---|---|
| 页面结构改了（快照 diff 大） | 重跑探索 → 重新生成 → diff 生成的 spec |
| 只改文案 | 手改定位器名称即可，不必重新生成 |
| 新增一个筛选条件 | 改 `flow.jsonl` 加一步，局部重生成 |
| 接口路径变了 | 改断言里的 pattern，重新生成 |

### 8.2 生成的代码可以手改吗

可以，但必须**同时改 `flow.jsonl`**，否则下次生成会把你的修改冲掉。更稳的做法：
把要长期维护的用例从 `generated/` 挪出去，之后按普通测试维护。

### 8.3 flaky 的归因流程

```text
失败 → 本地跑 10 次 → 失败率
  ≤10% → 看失败点：
      等异步 → 改断言
      定位命中多个/零个 → 改定位器
      环境差异 → 固定 locale/timezone/viewport
  >10% → 用例本身设计有问题，重写而不是加重试
```

任何情况下都不要用「提高重试次数」收尾。重试是为了吸收环境抖动，不是为了掩盖设计缺陷。

---

## 第九部分 · 反模式

| 反模式 | 现象 | 修正 |
|---|---|---|
| 一步一用例 | 50 个用例，每个 1 个动作 | 按业务流合并，1 用例 1～3 断言 |
| 生成即提交 | CI 里一片红，没人敢动 | 先过第五部分复核表 |
| 用 `nth()` 定位行 | 数据一变就点错行 | 业务锚点 + `filter` |
| 断言「页面没报错」 | 加载前就通过（假绿） | 先等加载锚点再断言 |
| `waitForTimeout(2000)` 遍布 | 套件跑 20 分钟且仍 flaky | 条件等待 |
| 生成器静默跳过步骤 | 用例跑过但没验证 | 必须输出 TODO 并在摘要里计数 |
| 真实个人信息进数据文件 | 泄露 | 占位符 + fixture |

---

## 第十部分 · 交付清单

生成任务收尾，交付这五样：

1. `tests/generated/<flow>.spec.ts`（含 `@generated` 标记）。
2. `tests/generated/<flow>.data.ts`（参数化数据，全占位符）。
3. `gen-report.md`（摘要：定位器分布、断言数、TODO 数）。
4. `notes.md` 的「生成」段（指向上面三份 + 复核结论）。
5. 一次本地全绿的运行记录（命令 + 输出摘要，不进上下文，只引行号）。

验收判据（与 `playwright-cli` 的判据对齐）：

- [ ] PW-01 页面加载完成：每个用例第一步有确定的 `waitUntil`。
- [ ] PW-02 元素可交互：所有定位器唯一命中且非 disabled。
- [ ] PW-03 状态变化：每个用例 1～3 条自动轮询断言。
- [ ] PW-04 无副作用外溢：只用只读动作，或已标注 serial。
- [ ] PW-05 无致命前端错误：可选用例收集 `console error` 并断言为空。
- [ ] PW-06 身份正确：fixture 里有一次身份断言。
- [ ] PW-07 证据可重放：`trace: retain-on-failure` 已开。
- [ ] PW-08 无头/有头一致：抽查一条用例两种模式结果一致。

八条全绿才能进 CI。**生成测试这件事的交付物不是「代码」，是「可以长期跑的代码」**——
省掉复核换来的代码量，会在第一次改版时全部还回来。
