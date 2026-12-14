# running-code · 在页面里跑代码的边界

`eval` 是绕过「快照里没有这个元素」的最后手段，也是把「页面状态」变成「结构化数据」的
最快通道。但它有三个硬边界：**序列化边界、执行时机边界、隔离边界**。踩中任何一条，
拿到的数字都是错的，而且不会报错。

## 一、序列化边界

`eval` 的返回值要经过一次序列化，只有 JSON 可表达的东西能过桥：

| 能过 | 过不去（变成 `{}` 或 `undefined`） |
|---|---|
| 字符串 / 数字 / 布尔 / null | `undefined`（对象里的键会被丢掉） |
| 数组、普通对象 | `Map` / `Set` / `Date`（`Date` 变字符串，`Map` 变 `{}`） |
| 嵌套的以上类型 | DOM 节点、函数、类实例、`Promise` |
| | `BigInt`、`Symbol`、循环引用 |

```bash
# 对：在页面里先规整成普通对象
playwright-cli eval 'Array.from(document.querySelectorAll("table tr")).slice(0,20).map(r => Array.from(r.cells).map(c => c.innerText.trim()))' --session SESSION

# 错：直接把 Map 传回来
playwright-cli eval 'new Map([["a",1]])' --session SESSION   # 返回 {}
```

修法：在脚本最后一步做 `Array.from(...)` / `Object.fromEntries(...)`，
`Date` 显式 `.toISOString()`，`undefined` 显式换成 `null`。

## 二、执行时机边界

`eval` 在**调用瞬间**执行一次。三种典型错位：

| 错位 | 现象 | 修法 |
|---|---|---|
| 早于渲染 | 拿到空数组 | 先 `wait-for --selector`，再 `eval` |
| 早于异步完成 | 拿到「加载中」文本 | 先 `wait-for --response`，再 `eval` |
| 晚于重渲染 | 拿到的节点已被替换 | 一次性把需要的数据全取回，不要在两次 `eval` 之间读同一个节点 |

```bash
playwright-cli wait-for --session SESSION --selector 'table tbody tr' --timeout 8000
playwright-cli eval 'document.querySelectorAll("table tbody tr").length' --session SESSION --json \
  | jq -r '.data'
```

## 三、隔离边界

`eval` 跑在页面主世界（main world），这意味着：

1. 它能读 `window`、`document`、`localStorage`——**读 cookie 也能**，但本 skill 禁止读
   `document.cookie`（凭据只经 `--storage-state` 传递，不进输出）。
2. 页面如果 monkey-patch 了 `Array.prototype`、`JSON.stringify`，你的脚本会跟着坏。
   对策：用最朴素的写法（`for` 循环、拼字符串），不依赖原型方法。
3. 页面可能有 CSP，`eval` 走的是 CDP 注入，一般不受 CSP 限制；但 `eval-file` 若被页面策略拦截，
   会在 `warnings` 里出现 `csp_violation`。

## 四、常用片段库

### 4.1 表格 → 二维数组

```bash
playwright-cli eval '(() => {
  const rows = Array.from(document.querySelectorAll("table tbody tr")).slice(0, 50);
  return rows.map(r => Array.from(r.cells).map(c => c.innerText.trim()));
})()' --session SESSION
```

### 4.2 表单字段快照（含类型与必填）

```bash
playwright-cli eval '(() => {
  return Array.from(document.querySelectorAll("input,select,textarea")).map(el => ({
    name: el.getAttribute("name"),
    type: el.getAttribute("type") || el.tagName.toLowerCase(),
    required: !!el.required,
    disabled: !!el.disabled,
    value_len: (el.value || "").length
  }));
})()' --session SESSION
```

注意 `value_len` 而不是 `value`：密码框的值不该进输出，长度足够判断「有没有填」。

### 4.3 滚动到底触发懒加载

```bash
playwright-cli eval 'window.scrollTo(0, document.body.scrollHeight)' --session SESSION
playwright-cli wait-for --session SESSION --selector '[data-loaded="true"]' --timeout 8000
```

### 4.4 读取渲染后的可见文本（避开隐藏节点）

```bash
playwright-cli eval 'Array.from(document.querySelectorAll("main *"))
  .filter(el => el.children.length === 0 && el.offsetParent !== null)
  .slice(0, 40).map(el => el.innerText.trim()).filter(Boolean)' --session SESSION
```

### 4.5 统计接口调用次数（配合 preload 钩子）

```bash
playwright-cli eval '(window.__APIAS_CALLS__ || []).reduce((acc, c) => {
  acc[c.kind] = (acc[c.kind] || 0) + 1; return acc;
}, {})' --session SESSION
```

## 五、`eval` 与 `page.evaluate` 的差别

| 维度 | `playwright-cli eval` | 测试里的 `page.evaluate` |
|---|---|---|
| 参数传递 | `--arg`（字符串，需自行解析） | 原生 JS 值，自动序列化 |
| 返回值 | 打印到 stdout（`--json` 包一层信封） | 直接是 Promise 结果 |
| 错误 | 退出码 1 + `data.error` | 抛异常，可用 `expect` 包 |
| 适合 | 一次性探查 | 稳定断言/夹具 |

结论：**探索用 `eval`，固化用 `page.evaluate`**。把 `eval` 的片段直接搬进测试是可行的，
但要把 `--arg` 换成函数参数，并去掉 `JSON.parse` 包裹。

## 六、反模式

| 反模式 | 后果 | 正确做法 |
|---|---|---|
| 用 `eval` 点元素 | 绕过可访问性判定，可能点到隐藏层 | 用 `click REF` |
| 用 `eval` 读 `document.cookie` | 凭据进输出，违反本 skill 边界 | 用 `storage-state export` |
| 用 `eval` 取整个 `outerHTML` | 体积爆炸（1 万字起） | 取字段，或落文件 |
| 用 `eval` 造 `XHR` 发请求 | 绕过 `network` 观测，证据链断裂 | 正常交互，让页面自己发 |
| 依赖 `Map`/`Set` 返回 | 静默变 `{}` | 先转数组/对象 |
| 在 `eval` 里写 `debugger` | 会话卡住 | 删掉 |

## 七、检查清单

- [ ] 返回值已转成 JSON 可表达的类型（无 `Map`/`Set`/DOM/`undefined`）。
- [ ] `eval` 之前有确定的等待锚点（响应或选择器）。
- [ ] 输出里没有 `document.cookie`、没有密码框 `value`。
- [ ] 单次 `eval` 输出 ≤120 行（超出先 `slice`）。
- [ ] 片段里不依赖页面的原型方法（防 monkey-patch）。
- [ ] 探索成功的片段已记入 `notes.md`，标注「可固化为 `page.evaluate`」。
