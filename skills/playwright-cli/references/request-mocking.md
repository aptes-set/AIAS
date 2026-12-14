# request-mocking · 拦截、改造与模拟异常

`route` 是浏览器自动化的「手术刀」：不改后端、不碰环境，就能让页面进入你想观察的分支。
但它也最容易制造假结论——**mock 出来的 200 不是目标的 200**。所以本文的每一条都配一条
「结论边界」。

## 一、三种动作

| 动作 | 命令 | 效果 | 结论边界 |
|---|---|---|---|
| 改造响应 | `--mock-file` | 命中请求返回你给的 body | 只验证「前端对这份数据的处理」 |
| 中断请求 | `--abort` | 请求失败（`net::ERR_FAILED`） | 只验证降级逻辑，不代表接口会挂 |
| 透传 + 观测 | `--pattern` 只登记 | 不改内容，只记请求/响应 | 可作证据 |

```bash
# 改造
playwright-cli route --session SESSION --pattern '**/api/v1/orders' \
  --mock-file "$OUTDIR/orders.fake.json" --status 200 --content-type application/json

# 中断
playwright-cli route --session SESSION --pattern '**/api/v1/reports' --abort

# 只观测
playwright-cli route --session SESSION --pattern '**/api/**' --observe-only
```

## 二、匹配语法

`--pattern` 用 glob，不是正则：

| 写法 | 匹配 | 注意 |
|---|---|---|
| `**/api/v1/orders` | 任意 host 的该路径 | 会连第三方同名路径一起命中 |
| `BASE_URL/api/*` | 指定 host 的一层 | 需要把 `BASE_URL` 换成真实值 |
| `**/*.{json,js}` | 扩展名 | glob 的 `{}` 在部分 shell 里要引号 |
| `**/orders?page=1` | 带 query | query 参与匹配，分页要逐个写 |
| `**/orders*` | 前缀匹配 | 最宽，慎用 |

三条口径：

1. **能窄不要宽**：`**/api/**` 会把静态资源与埋点一起拦，出问题时极难定位。
2. **query 参与匹配**：`?page=1` 与 `?page=2` 是两个 pattern，写 `*` 才能一起命中。
3. **顺序有意义**：后注册的规则覆盖先注册的（last match wins 由实现决定，必须在 `notes.md` 写明）。

## 三、`fulfill` 的最小可用 body

```json
{
  "code": 0,
  "data": { "list": [], "total": 0 },
  "msg": "ok"
}
```

要测「空列表」就只改 `list` 与 `total`；**其余字段保持与真实响应一致**（`code`、`msg` 这些
前端会判）。整份自造 body 的通病是：前端读一个你没写的字段就崩溃，于是你测的是「崩溃」而不是「空列表」。

取真实响应做模板：

```bash
playwright-cli network --session SESSION --filter '/api/v1/orders' --json \
  | jq -r '.data[0].response_body' > "$OUTDIR/orders.real.json"
cp "$OUTDIR/orders.real.json" "$OUTDIR/orders.fake.json"
```

然后只改一个字段——这是「单变量」原则。

## 四、状态码与延迟

| 参数 | 用途 | 典型值 |
|---|---|---|
| `--status` | 覆盖状态码 | `401` / `403` / `500` / `503` |
| `--delay-ms` | 延迟响应 | `3000`（测 loading 态） |
| `--content-type` | 覆盖类型 | `application/json`、`text/html` |
| `--header` | 附加响应头 | `Set-Cookie`、`X-Request-Id` |

延迟是测「骨架屏/加载态」的唯一可靠手法：没有延迟，loading 态一闪而过，截图永远抓不到。

```bash
playwright-cli route --session SESSION --pattern '**/api/v1/orders' \
  --mock-file "$OUTDIR/orders.fake.json" --delay-ms 3000
playwright-cli goto BASE_URL/orders --session SESSION --wait-for domcontentloaded
playwright-cli screenshot --session SESSION --path "$OUTDIR/loading.png"
```

## 五、错误分支矩阵

| 分支 | 造法 | 该断言什么 |
|---|---|---|
| 401 未登录 | `--status 401` + `{"code":-1001}` | 是否跳登录页；跳转是否丢 return url |
| 403 无权限 | `--status 403` + `{"code":-1002}` | 是否显示明确提示（而不是空白） |
| 500 服务错 | `--status 500` + HTML 错误页 | 是否显示「系统繁忙」而不是崩溃白屏 |
| 超时 | `--abort` 或 `--delay-ms 60000` | 是否有超时提示与重试入口 |
| 空数据 | `{"list":[],"total":0}` | 是否显示空态而不是「无数据」错位 |
| 脏数据 | 字段类型改成 `null` / 超长字符串 | 是否崩溃（`Cannot read property`） |

「脏数据」这一格最容易被跳过，但它产出的结论质量最高：前端对 `null` 的处理几乎总是缺的。

## 六、与 `api-recon` 的分工

| 问题 | 归谁 |
|---|---|
| 这个接口存在吗、需要什么身份 | `api-recon`（真实请求 + 鉴权三门） |
| 这个接口返回什么形状 | `playwright-cli network` 观测真实响应 |
| 前端拿到形状 X 会怎么渲染 | 本文（mock） |
| 这条渲染缺陷算不算漏洞 | `verify`（判据与证据） |

**边界铁律**：mock 出来的任何响应都不能当作「目标存在该行为」的证据。报告里引用 mock 结论时，
必须写明 `mocked=true` 与「只验证前端处理」。漏写这一句，等于把测试夹具当成了漏洞。

## 七、清理

拦截规则跟着 context 走，`session close` 就消失。但同一个会话里想撤掉某条规则：

```bash
playwright-cli route --session SESSION --pattern '**/api/v1/orders' --remove
playwright-cli route --session SESSION --list --json
```

收尾检查清单：`route --list` 为空 → 再 `session close`。留着规则去做下一轮探索，
下一轮的 `network` 观测全是假的，而这一点在结果里看不出来。

## 八、检查清单

- [ ] `--pattern` 尽量窄，没有 `**/api/**` 这种一把抓。
- [ ] mock body 以真实响应为模板，只改单变量。
- [ ] 每个错误分支都造过一遍，并断言了「用户看到什么」。
- [ ] 报告里 `mocked=true` 已标注，结论边界已写。
- [ ] 收尾 `route --list` 为空。
- [ ] 延迟类规则已删除（残留延迟会让后续所有观测变慢且难解释）。
