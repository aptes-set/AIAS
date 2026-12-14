# element-attributes · 元素属性的来源与判读

快照里的每一行都是「角色 + 名称 + 状态 + 引用」，这四样东西都不是从 class 里读的，
而是从**可访问性树（accessibility tree）**推出来的。理解这一点，才能判断「为什么这个
`<div>` 在快照里是 `button`」「为什么那个 `<span>` 完全没有名字」。

## 一、四类属性

| 类别 | 快照字段 | 来源 | 典型取值 |
|---|---|---|---|
| 角色 | `role` | 标签隐式角色 → 显式 `role` 属性 | `button`、`textbox`、`link`、`cell`、`heading` |
| 名称 | `name` | `aria-labelledby` → `aria-label` → 关联 `<label>` → 文本内容 → `title` | `"查询"`、`"邮箱"` |
| 状态 | `disabled`、`checked`、`expanded`、`required`、`level` | 原生属性或 `aria-*` | `disabled=true` |
| 引用 | `ref` | 快照生成时按树序分配 | `e12`、`e21` |

判读顺序也是这个顺序：**先看 role 判断「它是什么」，再看 name 判断「它是哪一个」，
最后看状态判断「能不能动」**。跳过中间那步，就会出现「点了第一个『删除』」这种事故。

## 二、role 的隐式映射

| 标签 / 结构 | 隐式 role | 快照里长什么样 |
|---|---|---|
| `<button>` | `button` | `- button "提交" [ref=e9]` |
| `<a href>` | `link` | `- link "详情" [ref=e22]` |
| `<a>` 无 `href` | 无角色（`generic`） | 常常**不出现在** `--interactive-only` 快照里 |
| `<input type="text">` | `textbox` | `- textbox "搜索订单" [ref=e12]` |
| `<input type="checkbox">` | `checkbox` | `- checkbox "记住我" [checked] [ref=e4]` |
| `<input type="radio">` | `radio` | `- radio "按月" [checked] [ref=e5]` |
| `<select>` | `combobox` | `- combobox "状态" [ref=e6]` |
| `<table><tr><td>` | `row` / `cell` | 层级缩进体现归属 |
| `<h1>`…`<h6>` | `heading` + `level` | `- heading "订单列表" [level=1]` |
| `<div role="button">` | `button` | 与原生按钮等价——这是「ref 比 class 稳」的原因 |
| `<canvas>` | 无角色 | 只能靠外层容器或坐标点击 |

`<a>` 没有 `href` 时不会进交互面，这是最常见的「快照里找不到菜单项」原因。处置：
用 `snapshot`（不带 `--interactive-only`）看全量树，或改用 `--depth` 保留父层再定位。

## 三、name 的优先级链

名称解析是一条固定链，命中最靠前的就停：

1. `aria-labelledby="id1 id2"` → 引用元素的文本拼接。
2. `aria-label="..."` → 直接用。
3. 关联 `<label for="...">` → 标签文本。
4. 元素自身文本内容（`<button>提交</button>`）。
5. `title` 属性。
6. `alt`（图片）/ `placeholder`（部分输入框，视浏览器而定）。

实践含义：**给元素加 `aria-label` 就能让快照里出现稳定名称**，这比给 class 起名有用得多。
反过来，如果某个节点在快照里是 `button ""`（空名称），说明它只有图标（`<svg>`）——此时用
`data-testid` 或父级 `cell` 的文本做限定。

```bash
# 找出所有「有角色没名称」的节点：这些是定位的硬骨头
playwright-cli snapshot --session SESSION --json \
  | jq -r '.data.nodes[] | select(.name == "") | [.role, .ref] | @tsv' | head -n 20
```

## 四、状态属性的判读

| 状态 | 快照标记 | 含义 | 处置 |
|---|---|---|---|
| `disabled` | `[disabled]` | 不可交互 | 不要 `--force`；先找「为什么禁用」（前置条件未满足） |
| `checked` | `[checked]` | 选中 | `check`/`uncheck` 前先读它，避免「切反」 |
| `expanded` | `[expanded]` | 已展开 | 手风琴/树的当前状态 |
| `required` | `[required]` | 必填 | 表单校验用例的输入 |
| `level` | `[level=2]` | 标题层级 | 判断页面结构而不是视觉大小 |
| `pressed` | `[pressed]` | 切换按钮当前态 | 两次点击应互斥 |

## 五、属性能不能信

三条经验：

1. **`class` 一律不信**：它随构建工具与设计改版漂移，且同名 class 可能在两个组件里含义不同。
2. **`data-testid` 高度可信**：它由开发者为了测试而加，语义稳定。有就用，优先级仅次于 `ref`。
3. **`id` 半可信**：静态页面的 `id` 稳；SPA 里 `id` 常由框架生成（`id=":r1:"`、`id="el-8f3a"`），
   跨渲染就会变。看到冒号或长哈希的 `id`，直接放弃。

## 六、从属性反推页面结构

```bash
# 按 role 统计：快速判断页面形态（表单页 vs 列表页 vs 详情页）
playwright-cli snapshot --session SESSION --json \
  | jq -r '.data.nodes[].role' | sort | uniq -c | sort -rn | head -n 12
```

判读口径：

- `textbox`/`combobox` 占多数 → 表单页，重点在 `fill` 与校验断言。
- `cell`/`row`/`link` 占多数 → 列表页，重点在「按行定位」与分页。
- `heading` 多而交互节点少 → 详情/文档页，重点在文本断言。
- 出现 `dialog` 而 `button` 很少 → 弹窗页，先关弹窗再操作。

## 七、按行定位的稳定写法

列表页的经典问题：每行都有「详情」链接，名称相同。

```bash
# 不稳：命中所有行的「详情」
playwright-cli click 'role=link[name="详情"]' --session SESSION

# 稳：先定位行，再在行内定位链接
playwright-cli click 'role=row[name=/1001/] >> role=link[name="详情"]' --session SESSION

# 也稳：用行内唯一文本做锚
playwright-cli click '[data-testid="row-1001"] a' --session SESSION
```

「先容器、后目标」是列表页的通用解法：容器用行号/订单号这类业务唯一值，
目标用语义角色，两者拼起来就唯一了。

## 八、快照里的缩进是信息

缩进表示父子关系，裁剪快照时**不要裁掉父层**。一个孤立的 `[ref=e22]` 看不出它是第几行的链接；
带上 `- row` 的父层，才有「哪一行」这个信息。`--depth 4` 的意思正是「保留四层父链」。

## 九、检查清单

- [ ] 目标节点在快照里有 `role` 且 `name` 非空（否则换 `data-testid` 或加父级限定）。
- [ ] 目标节点状态不是 `disabled`；若是，先确认前置条件。
- [ ] 列表场景用「容器 + 角色」两级定位，不用全局角色名。
- [ ] 不用 class、不用框架生成的 `id`。
- [ ] 快照保留了父层缩进，交互后重新取 ref。
- [ ] 空名称节点已单独登记（这些是后续维护成本最高的定位点）。
