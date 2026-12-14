# session-management · 会话、上下文与并发

「会话」在 Playwright 里对应一个 browser context：cookie、localStorage、缓存、权限、
代理设置都在这一层。会话管理做错的代价不是报错，而是**结论错**——两个角色看起来一样，
或者第二轮跑出来的东西和第一轮不同，却找不到原因。

## 一、三个层级

| 层级 | 生命周期 | 共享什么 | 何时关心 |
|---|---|---|---|
| browser | 进程级 | 一切之外的容器 | 内存与启动耗时 |
| context | 会话级 | cookie / storage / 代理 / 权限 | **99% 的隔离问题在这一层** |
| page | 标签页级 | 同 context 内共享 cookie | `target=_blank`、多标签流程 |

```bash
playwright-cli session open --name SESSION --viewport 1440x900   # 创建 context
playwright-cli goto BASE_URL --session SESSION                    # 在其中开 page
playwright-cli pages --session SESSION --json                     # 看这个 context 有哪几个 page
```

## 二、命名规范

```text
SESSION                     单一角色的探索会话
SESSION-role-a              多角色对比（角色名做后缀）
SESSION-run1-orders         按「轮次-任务」命名，便于回溯
SESSION-selfcheck           环境自检（固定名，跑完必关）
```

规则：

1. 只允许 `[a-z0-9-]`，长度 ≤32。路径分隔符与空格会让产物路径解析出错。
2. **一个会话一个用途**。混用途的会话在 `session list` 里看不出该不该关。
3. 会话名要能进文件名（`$OUTDIR/net-$SESSION.json`），所以不要中文与特殊符号。

## 三、隔离矩阵

| 要做的事 | context 隔离 | storageState | 备注 |
|---|---|---|---|
| 同角色连续操作 | 复用 | 不需要 | 最少开销 |
| 多角色对比 | **必须新 context** | 每角色一份 | 同 context 切身份会串 cookie |
| 匿名 vs 认证 | 两个 context | 一份认证态 | 匿名那侧不要 import |
| 复跑同一场景 | 新 context | 同一份 state | 保证起点一致 |
| 并发采集 | 每并发一个 context | 按角色 | 单 context 并发会让 page 焦点漂移 |
| 验证登出 | 新 context | 先 import 再登出 | 登出后再 import 会污染 state 文件 |

## 四、并发

```bash
# 两路并发：注意会话名不同、输出文件不同
playwright-cli session open --name SESSION-a --storage-state "$OUTDIR/state-a.json"
playwright-cli session open --name SESSION-b --storage-state "$OUTDIR/state-b.json"
playwright-cli goto BASE_URL/orders --session SESSION-a --wait-for networkidle &
playwright-cli goto BASE_URL/reports --session SESSION-b --wait-for networkidle &
wait
```

并发的三条纪律：

1. **并发度 ≤3**。再高会被目标 WAF 判成扫描（对内部测试环境也会触发限流）。
2. **每路独立输出路径**，不要两个进程写同一个 `net.json`。
3. **并发前先串行跑通一遍**：并发失败时你无法区分「目标问题」与「脚本竞争」。

## 五、复用与重建

什么时候复用 context：

- 需要保留「刚操作完」的内存态（例如验证「返回上一页仍保留筛选」）。
- 目标有一次性 token（页面内生成的 CSRF 值），重建 context 会丢失。

什么时候必须重建：

- 切换身份。
- 上一次操作可能改了服务端状态。
- 观测到 `net::ERR_` 一类网络异常，需要干净起点复现。

重建成本很低（约 1 秒），宁可重建也不要「在脏 context 上继续」。

## 六、清理

```bash
# 收尾统一走这个模式：异常路径也关
trap 'playwright-cli session close --name SESSION --force' EXIT
```

`--force` 的语义：杀掉挂起的操作、落盘已产生的产物、删除 context。
它的作用是**保证不留僵尸**，不是「跳过正常收尾」。

清理检查：

```bash
playwright-cli session list --json | jq -r '.[] | [.name, .pages, .age_s] | @tsv'
# 期望：只剩正在用的那一个；其余 age_s 很大的都是泄漏
```

## 七、会话与产物对应

| 产物 | 归属 | 命名建议 |
|---|---|---|
| `net-$SESSION.json` | 会话 | 带会话名，避免覆盖 |
| `state-$SESSION.json` | 会话 | 凭据文件，权限 600，不进 git |
| `snap-$SESSION-NN.txt` | 步骤 | 序号递增，便于 diff |
| `trace-$SESSION.zip` | 会话 | 失败时才留 |
| `video-$SESSION/` | 会话 | 目录，按页分组 |

凭据文件三条铁律：不进 git、不贴报告、卸载/收尾时按任务要求销毁（或至少不复制到产物目录之外）。

## 八、常见问题

**Q：`session open` 报「browser closed」**
上一次会话异常退出留下半开进程。`session list` → `session close --force` → 重开。
仍失败则 `npx playwright install chromium` 重装二进制。

**Q：两个会话的 cookie 互相影响**
不可能——除非你用了 `--user-data-dir` 指向同一目录（持久化上下文）。检查参数。

**Q：`pages` 显示 3 个 page，但我只开了 1 个**
`target=_blank` 打开了新标签，或页面里有 `window.open`。用 `use-page N` 切过去处理，
或 `page close N` 关掉。多于 5 个 page 说明页面在刷弹窗，先处理根因。

**Q：会话跑久了内存涨**
每次 `snapshot`/`screenshot` 都有缓存。长会话（>200 次操作）建议分段：
关会话、export state、重开、import state，再继续。

## 九、检查清单

- [ ] 每个角色一个独立会话，会话名带角色后缀。
- [ ] 并发度 ≤3，每路独立输出路径。
- [ ] `trap ... EXIT` 已设置，收尾必关。
- [ ] `session list` 收尾时只剩 0～1 个会话。
- [ ] 凭据文件未进 git、未贴报告。
- [ ] 长会话已按 ≤200 次操作分段。
