# playwright-tests · 把探索固化成可跑的测试

命令行探索出来的路径，最终要变成能重复跑的测试，否则第二次就得重来。本文只讲
「怎样把一次成功的操作序列变成一条不会 flaky 的测试」——不展开 Playwright 的全量 API。

## 一、最小骨架

```ts
import { test, expect } from '@playwright/test';

test('订单列表可以按状态筛选', async ({ page }) => {
  await page.goto('BASE_URL/orders', { waitUntil: 'networkidle' });
  await expect(page.getByRole('heading', { name: '订单列表' })).toBeVisible();

  await page.getByRole('combobox', { name: '状态' }).selectOption('待发货');
  await page.getByRole('button', { name: '查询' }).click();

  await expect(page.getByRole('cell', { name: '待发货' }).first()).toBeVisible();
});
```

四条硬约束：

1. **定位器只用 `getByRole` / `getByTestId` / `getByText`**。CSS 与 XPath 留给 `canvas` 这类例外。
2. **断言只用 `expect(locator).toBeVisible()` 这类自动轮询的断言**，不用 `expect(await locator.count()) === 1`
   ——后者是「取一次就判」，必 flaky。
3. **不写 `waitForTimeout`**。需要等就用 `expect(...).toBeVisible({ timeout })`，它内部轮询。
4. **每个测试自带前置**（`goto` 或 `storageState`），不依赖上一个测试留下的状态。

## 二、断言选型

| 想断言的事 | 写法 | 备注 |
|---|---|---|
| 元素出现 | `await expect(locator).toBeVisible()` | 默认 5s 轮询 |
| 元素消失 | `await expect(locator).toBeHidden()` | 遮罩消失用它 |
| 文本包含 | `await expect(locator).toContainText('已保存')` | 优于 `innerText()` 相等 |
| 属性值 | `await expect(locator).toHaveAttribute('aria-expanded', 'true')` | 属性断言不触发重排 |
| 数量 | `await expect(locator).toHaveCount(3)` | 会轮询到稳定值 |
| 输入值 | `await expect(input).toHaveValue('abc')` | 用于 `fill` 后校验 |
| URL | `await expect(page).toHaveURL(/\/orders\/\d+/)` | 正则优于全等 |
| 接口被调用 | `page.waitForResponse(r => r.url().includes('/api/orders'))` | 与点击并发启动 |

最后一条要注意顺序：**先起 `waitForResponse` 的 promise，再点击**，否则响应可能早于监听。

```ts
const responsePromise = page.waitForResponse(
  (r) => r.url().includes('/api/v1/orders') && r.request().method() === 'POST'
);
await page.getByRole('button', { name: '提交' }).click();
const response = await responsePromise;
expect(response.status()).toBe(201);
```

## 三、fixture 与状态隔离

```ts
import { test as base } from '@playwright/test';

export const test = base.extend<{ authedPage: Page }>({
  authedPage: async ({ browser }, use) => {
    const context = await browser.newContext({
      storageState: 'STATE_PATH.json',
      locale: 'zh-CN',
      timezoneId: 'Asia/Shanghai',
      viewport: { width: 1440, height: 900 },
    });
    const page = await context.newPage();
    await use(page);
    await context.close();
  },
});
```

口径：

- **context 级隔离**：每个 fixture 一个新 `context`，避免 cookie 串（对应 `FM-PW3`）。
- **`storageState` 文件来自一次真实登录**，不要手写 JSON（结构容易缺字段）。
- **`locale` / `timezoneId` / `viewport` 写死**：这三项不同，同一断言可能在不同机器上结果不同。

## 四、参数化

```ts
const cases = [
  { status: '待发货', expectVisible: true },
  { status: '已完成', expectVisible: true },
  { status: '不存在的状态', expectVisible: false },
];

for (const item of cases) {
  test(`筛选 ${item.status}`, async ({ page }) => {
    await page.goto('BASE_URL/orders', { waitUntil: 'networkidle' });
    await page.getByRole('combobox', { name: '状态' }).selectOption(item.status);
    await page.getByRole('button', { name: '查询' }).click();
    const cell = page.getByRole('cell', { name: item.status });
    if (item.expectVisible) {
      await expect(cell).toBeVisible();
    } else {
      // 反向用例用 toBeHidden：断言「不存在」比断言「空列表文案」稳定
      await expect(cell).toBeHidden();
    }
  });
}
```

参数化的边界：**同一断言逻辑、不同输入**才能参数化。逻辑不同（例如一个断言列表、一个断言弹窗）
就拆成两个测试，否则失败信息会指向错误的用例。

## 五、失败信息的可读性

默认报错只给「超时 5000ms」。加三个东西让它可读：

1. `test.info().attach('snapshot', { body: await page.locator('main').innerText(), contentType: 'text/plain' })`
2. `trace: 'retain-on-failure'`（配置项）——失败时自动留轨迹。
3. 断言消息里带业务上下文：`toBeVisible()` 前先 `expect.soft()` 记录前置状态。

## 六、重试与 flaky 的处置

```ts
export default {
  retries: process.env.CI ? 2 : 0,
  use: { trace: 'retain-on-failure', video: 'retain-on-failure' },
};
```

重试只掩盖问题，不解决问题。判定 flaky 的三步：

1. 本地跑 10 次，记录失败率与失败点。
2. 失败点若集中在「等异步」→ 改断言（第三节）。
3. 失败点若集中在「定位器命中多个/零个」→ 改定位（`element-attributes.md` 第七节）。

重试次数 >2 或失败率 >10%，该测试应从套件里摘出来重写，而不是继续加重试。

## 七、从命令行到测试的映射表

| 探索时用的命令 | 测试里的写法 |
|---|---|
| `goto BASE_URL/x --wait-for networkidle` | `await page.goto(url, { waitUntil: 'networkidle' })` |
| `snapshot` 找到 `button "查询" [ref=e13]` | `page.getByRole('button', { name: '查询' })` |
| `click e13` | `await locator.click()` |
| `fill e12 'abc'` | `await locator.fill('abc')` |
| `wait-for --response '/api/x'` | `page.waitForResponse(r => r.url().includes('/api/x'))` |
| `console --level error` | 测试里加 `page.on('console', ...)` 收集并断言为空 |
| `screenshot --path x.png` | `await page.screenshot({ path: 'x.png', fullPage: true })` |
| `storage-state export --path s.json` | `storageState: 's.json'`（context 选项） |

## 八、目录与命名

```text
tests/
  fixtures/auth.ts          # 角色登录态 fixture
  orders/list.spec.ts       # 按「模块/页面」分文件
  orders/detail.spec.ts
  shared/locators.ts        # 跨文件复用的定位器工厂
```

命名口径：`<模块>/<场景>.spec.ts`，测试名写**业务行为**（「按状态筛选」）而不是实现
（「点击 combobox 后请求 orders」）。后者一改实现就得改名字。

## 九、检查清单

- [ ] 没有 `waitForTimeout`。
- [ ] 每个断言都是自动轮询的 `expect(locator)`。
- [ ] 定位器不含 class、不含框架生成的 `id`。
- [ ] 每个测试独立建 context（或至少独立 `goto`）。
- [ ] 失败时能拿到 trace 或附件。
- [ ] 重试次数为 0 或 ≤2，且失败率已记录。
- [ ] 测试名描述业务行为，不描述实现细节。
