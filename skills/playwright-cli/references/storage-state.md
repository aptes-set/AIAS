# storage-state · 登录态的导出、复用与失效判断

`storage-state` 是「把登录态变成文件」的唯一正规通道。它比在命令行里塞 `--headers 'Cookie: ...'`
可靠得多：后者只覆盖 cookie，漏掉 localStorage / sessionStorage，而现代 SPA 的 token
八成存在 localStorage 里。

## 一、文件里有什么

```json
{
  "cookies": [
    {
      "name": "SESSION_ID",
      "value": "<占位>",
      "domain": "TARGET",
      "path": "/",
      "expires": 1790000000,
      "httpOnly": true,
      "secure": true,
      "sameSite": "Lax"
    }
  ],
  "origins": [
    {
      "origin": "BASE_URL",
      "localStorage": [
        { "name": "access_token", "value": "<占位>" },
        { "name": "tenant", "value": "TENANT_ID" }
      ]
    }
  ]
}
```

两个容易忽略的点：

1. **`origins` 与 `cookies` 是两套作用域**。`localStorage` 按 origin 精确匹配——
   `BASE_URL` 与 `BASE_URL:8443` 是两个 origin，导出的 state 不通用。
2. **`expires` 是秒级时间戳**。`-1` 表示会话级 cookie（关浏览器即失效），
   这类 state 文件存活时间极短。

## 二、导出

```bash
export OUTDIR="artifacts/playwright-cli/TASK_ID"
mkdir -p "$OUTDIR"
chmod 700 "$OUTDIR"
playwright-cli storage-state export --session SESSION --path "$OUTDIR/state-role-a.json"
chmod 600 "$OUTDIR/state-role-a.json"
```

导出时机：**登录完成且首屏加载完之后**。太早导出会漏掉登录后异步写入的 token。

## 三、复用

```bash
playwright-cli session open --name SESSION --storage-state "$OUTDIR/state-role-a.json" \
  --viewport 1440x900 --timezone Asia/Shanghai
playwright-cli goto BASE_URL/ --session SESSION --wait-for networkidle
```

复用的第一条验证：**确认身份对**。

```bash
playwright-cli eval '(document.body.innerText.match(/当前用户[:：]\s*(\S+)/) || [])[1] || null' \
  --session SESSION --json | jq -r '.data'
```

拿不到就换一条更稳的信号：`/api/v1/users/me` 的响应里读 `userId`。**身份不明的会话不许继续操作**——
所有后续结论都会挂在这个错误前提上（`FM-PW3`）。

## 四、失效的四种信号

| 信号 | 含义 | 处置 |
|---|---|---|
| 跳转到登录页 | cookie 过期或被服务端踢了 | 重新登录并重新导出 |
| `401` + `{"code":-1001}` | token 过期 | 同上 |
| 页面显示匿名导航 | token 在 localStorage 里失效，但 cookie 还在 | 重导 state（两套作用域要一起更新） |
| 请求带 `Authorization: Bearer undefined` | 前端读了不存在的键 | state 缺 `origins` 段，检查导出时机 |

判据：**`state` 文件不是「登过的证明」，只是一份快照**。每次复用都要有一条「身份正确」的断言。

## 五、跨域与多 origin

多子系统共用一个 state 的常见形态：

```json
{
  "cookies": [ { "domain": ".TARGET", "name": "SSO", "value": "<占位>" } ],
  "origins": [
    { "origin": "BASE_URL", "localStorage": [ { "name": "token", "value": "<占位>" } ] },
    { "origin": "BASE_URL_ASSET", "localStorage": [] }
  ]
}
```

口径：

- `domain` 以 `.` 开头表示父域共享，这是 SSO 的典型写法。
- 每个子系统一份 `origins` 条目；漏一个就会出现「主站正常、子系统 401」。
- 不要手工拼这份 JSON：`origins` 里的键名（`localStorage` 而非 `local_storage`）写错不会报错，
  只会静默失效。

## 六、与 mock / 拦截的关系

`storage-state` 只影响**请求携带的凭据**，不影响响应。做了 `route --mock-file` 的会话，
其导出的 state 依然有效（它记录的是浏览器侧存储），但**这一轮的业务观测不可当证据**
（见 `request-mocking.md` 的第六节）。

## 七、多角色对比的正确姿势

```bash
for role in role-a role-b; do
  playwright-cli session open --name "SESSION-$role" --storage-state "$OUTDIR/state-$role.json"
  playwright-cli goto BASE_URL/ --session "SESSION-$role" --wait-for networkidle
  playwright-cli eval 'JSON.stringify({url: location.href, items: document.querySelectorAll("nav a").length})' \
    --session "SESSION-$role" --json | jq -r '.data' >> "$OUTDIR/identity-$role.txt"
  playwright-cli session close --session "SESSION-$role"
done
```

先验身份、再比菜单、最后打接口。三步顺序不能换：身份错了，菜单差异就是噪声。

## 八、安全与卫生

| 要求 | 理由 |
|---|---|
| 文件权限 600，目录 700 | 里面是可直接复用的凭据 |
| 不进 git（检查 `.gitignore`） | 一旦进了历史就删不掉 |
| 不进报告、不贴 `notes.md` | 报告会被转发 |
| 引用时用 `state-role-a.json#cookie:SSO` 这种形式 | 说明用的是哪一份，不暴露值 |
| 任务结束按需要销毁 | 长期滞留的 state 是最大的凭据泄漏面 |

## 九、检查清单

- [ ] 导出发生在「登录完成 + 首屏加载完」之后。
- [ ] 复用后有一条身份断言（`/users/me` 或页面用户名）。
- [ ] 多 origin 场景每个子系统都有 `origins` 条目。
- [ ] 文件权限 600 / 目录 700，未进 git。
- [ ] 失效信号已按第四节归类，没有在失效 state 上继续跑。
- [ ] 报告里只引用文件名与 cookie 名，不引用值。
