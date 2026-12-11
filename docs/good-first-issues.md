# Good First Issues（可直接发到 GitHub）

> 用法：GitHub 仓库 → Issues → New issue → 按下面每条的「标题」和「正文」粘贴，标签选 `good first issue`。
> 顺序建议：先发 1、2（最容易），再发 3、4、5。

---

## Issue 1 · 英文 README

**标题**

```
docs: add an English README
```

**正文**

```markdown
## 背景

主 README 是中文的，只有顶部一段 5 行英文摘要。英文读者（或非中文面试官）点进来
只能看懂一半。

## 要做什么

新增 `README.en.md`，是 `README.md` 的完整英文版：

- 保留原有结构：是什么 / 核心能力 / 架构 / 快速开始 / 配置 / 已知边界 / License
- 架构图可以直接复用 Mermaid（不用翻译节点名里的产品标识，如 aias-backend）
- 顶部互相链接：中文 README 加一行 "English | 中文"，英文版加 "中文 | English"

## 验收

- 结构完整，没有大段机器翻译感（宁可少写，不要硬翻）
- 代码块、命令保持原样
- 源 README 顶部加上切换链接

## 提示

`QUICKSTART.md` 里的命令可以直接复用，不需要重新写。
```

---

## Issue 2 · Linux 部署去掉 pwsh 依赖

**标题**

```
deploy: replace ensure_app_user.ps1 dependency on Linux with a bash equivalent
```

**正文**

```markdown
## 背景

`deploy.sh` 在第 8.5 步调用 `scripts/migrate/ensure_app_user.ps1`，这需要目标机器装了
`pwsh`。没装的话会打印警告并跳过——结果是老数据卷上首次启动时 backend 报 1045。

## 要做什么

写一个 `scripts/migrate/ensure_app_user.sh`，行为与 ps1 版一致：

1. 查 `SHOW GRANTS FOR 'aias'@'%'`
2. 为空则建用户 + 授 schema 级 CREATE/ALTER/DROP/INDEX/REFERENCES + SELECT，逐个表授 DML
3. 已存在则打印 `ensure_app_user: already ok` 并退出 0

然后 `deploy.sh` 优先用 `.sh`，找不到再回退到 `pwsh`。

## 验收

- `docker compose down -v` → `./deploy.sh` 全程不需要 pwsh
- 老卷场景（先用旧镜像起过一次）也能补建用户
- 脚本 `bash -n` 通过

## 提示

授权语句的权威定义在 `AppUserGrants.ps1`，抄它的表清单，不要自己拍脑袋加表。
```

---

## Issue 3 · docs 目录索引

**标题**

```
docs: generate an index for the 200+ markdown files
```

**正文**

```markdown
## 背景

`docs/` 下有 230+ 篇 Markdown，新人不知道从哪读起。现在只有 README 里一个简表。

## 要做什么

写一个脚本 `scripts/gen-docs-index.py`：

- 扫描 `docs/**/*.md`，按目录分组
- 提取每篇的标题（第一行 `# `）和首段摘要（第一段非空文本，截断 80 字）
- 生成 `docs/INDEX.md`，按目录分节、字母序排列

再在 CI 之外手动跑一次，把结果提交上来（不要求自动化）。

## 验收

- `python scripts/gen-docs-index.py` 能重复运行，输出稳定（同样输入同样输出）
- `docs/INDEX.md` 里所有链接都能点开
- 脚本加了文件头注释说明用法

## 提示

不要改任何已有 Markdown 文件，只新增脚本和 INDEX.md。
```

---

## Issue 4 · 补一组负向测试

**标题**

```
test(ai): add negative cases for placeholder resolution
```

**正文**

```markdown
## 背景

跨步占位符（`{{stepN.x}}`）现在有正向测试：能解析、能续跑。但缺少负向用例：

- 引用不存在的步骤
- 引用超出 window（最近 20 步）的步骤
- 引用存在但不含该字段的步骤

## 要做什么

在 `ai-platform/tests/` 下补 3 条测试，断言**显式报错**而不是静默返回空值：

```python
def test_placeholder_unknown_step_raises(): ...
def test_placeholder_out_of_window_raises(): ...
def test_placeholder_missing_field_raises(): ...
```

## 验收

- `python -m pytest -q tests/` 全绿，新增 3 条通过
- 断言检查的是异常类型/错误码，不是字符串包含

## 提示

现有实现见 `ai-platform/app/runtime/`，错误码在 `placeholder_undefined` 附近。
```

---

## Issue 5 · 前端 e2e 冒烟

**标题**

```
test(frontend): add a playwright smoke test for login -> task -> report
```

**正文**

```markdown
## 背景

前端有 96 条单元测试，但没有一条覆盖"登录后创建任务、打开报告"这条主路径。
每次改路由或权限都靠手工点。

## 要做什么

在 `frontend/` 下加一个 Playwright 冒烟测试（可以独立于现有 vitest 运行）：

1. 打开 `/login`，用 `admin` + 环境变量里的密码登录
2. 进 `/tasks`，断言列表渲染（空态也算通过）
3. 进 `/reports`，断言两个 tab 存在
4. 截图存 `docs/evidence/e2e/`

## 验收

- `npx playwright test` 能在本地跑通
- 失败时输出截图路径
- 不修改任何业务代码

## 提示

验证码会挡路——可以在测试里跳过验证码校验（加个只在 `NODE_ENV=test` 生效的分支），
或者在 issue 里先讨论怎么处理。
```

---

## 发完之后

1. 在 README 的 Contributing 一节指向这些 issue
2. 掘金/牛客的文末可以写一句"仓库有 5 个 good first issue，欢迎练手"
3. 有人领了就在 48 小时内回，别让 issue 冷掉
