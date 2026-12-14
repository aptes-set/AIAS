# tracing · 轨迹：一次失败的可回放证据

轨迹（trace）是唯一能同时证明「我做了什么」和「页面怎么响应」的产物。截图只能证明后者，
日志只能证明前者。一次难以复现的失败，如果没有 trace，复盘的结论就是猜的。

## 一、录制

```bash
export OUTDIR="artifacts/playwright-cli/TASK_ID"
mkdir -p "$OUTDIR"
playwright-cli tracing start --session SESSION --path "$OUTDIR/trace-$SESSION.zip" --screenshots
# ... 一串操作 ...
playwright-cli tracing stop --session SESSION
```

参数口径：

| 参数 | 默认 | 建议 | 代价 |
|---|---|---|---|
| `--screenshots` | 关 | **开** | 体积 ×3，但没有截图就无法肉眼回放 |
| `--snapshots` | 关 | 只在需要看 DOM 时序时开 | 体积 ×5 |
| `--sources` | 关 | 关（源码对复盘帮助有限） | 体积 ×2 |
| `--path` | 自动 | 显式给，带会话名 | — |

体积参考：一次 20 步操作 + 截图，约 2～6MB。超过 20MB 时先确认是不是开了 `--snapshots`。

## 二、什么时候该录

| 场景 | 录吗 | 理由 |
|---|---|---|
| 结论将要写进报告 | 录 | 报告里的每个断言都该能回放 |
| 偶发失败（第一次遇到） | 录 | 下次不复现时这就是唯一证据 |
| 简单「页面能不能开」 | 不录 | 一张截图足够 |
| 批量探索（几十页） | 只录关键几步 | 体积会失控 |
| 有副作用风险的操作 | 录 | 能证明「只点了一下」 |

## 三、结构

一个 trace 里通常有四类文件：

```text
trace.zip
  trace.trace        # 动作与事件时序（NDJSON）
  trace.network      # 每个请求/响应（含 headers 与 body 摘要）
  resources/         # 截图、DOM 快照、字体等
  test.trace         # 若由测试生成，含断言与错误
```

判读顺序：`trace.trace` 找**时刻**（第几步、间隔多久）→ `trace.network` 找**请求**
（哪一次请求异常）→ `resources/` 找**画面**（当时屏幕上是什么）。

## 四、引用方式

报告里引用轨迹必须**可定位**，只给 zip 路径等于没引用。三种可用的定位形式：

1. **时刻偏移**：`trace-SESSION.zip#t=21340ms`（从 `tracing start` 起算）。
2. **动作序号**：`trace-SESSION.zip#action=7`（`trace.trace` 里的第 7 个 action）。
3. **请求指纹**：`trace-SESSION.zip#req=POST /api/v1/orders -> 500`。

配套写法：结论句后面跟一次定位，读者能直接跳到那一帧：

```text
点击「提交」后接口返回 500，页面未显示错误提示。证据：trace-t-91.zip#action=7
```

## 五、体积与裁剪

```bash
# 看体积与条目数（不要 unzip 到工作目录）
python -c "import zipfile;z=zipfile.ZipFile('OUTDIR_PLACEHOLDER/trace-SESSION.zip');print(len(z.namelist()));print(sorted(z.namelist())[:5])"
```

裁剪原则：

- 只保留**出事那一段**：`tracing start` 放在关键步骤前 2～3 步，而不是会话开始。
- 大 body 的响应（>1MB）在 trace 里会被截断，别指望从 trace 里读完整 JSON。
- 产物目录只留最终一份 zip；中间产物按需要清掉，避免 `OUTDIR` 变成仓库里最大目录。

## 六、打开与分享

```bash
npx playwright show-trace "$OUTDIR/trace-SESSION.zip"
```

分享边界：trace 里含 cookie、请求体、页面文本。**未经确认不作外部附件**；
需要外发时先在本地打开，检查 `trace.network` 里是否含凭据或业务数据。

## 七、与视频的分工

| 维度 | trace | video |
|---|---|---|
| 证明「看到了什么」 | 强（截图 + DOM 时序） | 中（只有画面） |
| 证明「点了什么」 | 强（动作列表） | 弱（只能看着推断） |
| 证明「请求了什么」 | 强（network 清单） | 无 |
| 体积 | 中～大 | 大 |
| 可检索 | 强（JSON 可 `jq`） | 弱（要人看） |

结论：**优先 trace，视频只用于「动画/闪烁/时序」这类 trace 不易表达的现象**。

## 八、常见问题

**Q：trace 打不开，报版本不匹配**
trace 格式随 Playwright 版本演进。用生成它的同版本 `show-trace`；跨版本时先升级查看器。

**Q：trace 里没有请求体**
大 body 会被截断，或请求是 `multipart/form-data`（二进制不存）。需要 body 时用
`route --observe-only` 单独记。

**Q：录了 trace 但失败没复现**
trace 只记录发生过的事。失败没复现说明是环境/时序问题，改录**更长的前置段**再跑一次，
或用 `--headful` 观察。

**Q：`tracing start` 报了已存在**
同一会话只能有一路 trace。先 `tracing stop`，或换会话。忘记 stop 会导致 zip 不完整。

## 九、检查清单

- [ ] `tracing start` 放在关键步骤前 2～3 步。
- [ ] `--screenshots` 已开。
- [ ] `tracing stop` 一定执行（异常路径也要，用 `trap`）。
- [ ] `OUTDIR` 里只有一份最终 zip。
- [ ] 报告引用给了时刻/动作序号/请求指纹之一。
- [ ] 外发前已检查 `trace.network` 是否含凭据。
