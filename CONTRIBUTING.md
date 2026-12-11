# 贡献指南

感谢你愿意花时间。这个项目是个人维护的，所以贡献规则尽量简单：**能跑通测试、改动有理由、别顺手重构无关代码**，就够了。

---

## 一、你可以做什么

| 类型 | 例子 | 难度 |
|---|---|---|
| 文档 | 补英文 README、修错别字、把某段设计写清楚 | 低 |
| 测试 | 给某个模块补单测、补一个负向用例 | 低–中 |
| Bug | 复现 + 修复，附最小复现步骤 | 中 |
| 功能 | **先开 issue 讨论**，达成一致再动手 | 中–高 |

不想从零找活的话，看 [good first issues](docs/good-first-issues.md)。

---

## 二、环境准备

最短路径（完整步骤见 [QUICKSTART.md](QUICKSTART.md)）：

```bash
git clone https://github.com/aptes-set/AIAS.git
git clone https://github.com/aptes-set/AIAS-docker.git   # 和源码放同级目录
cd AIAS-docker && ./deploy.sh            # Windows: .\deploy.ps1
```

不跑全栈也能改代码——单测不需要起容器。

---

## 三、跑测试（改完必须跑）

```bash
# 1) 矩阵闸门（几秒，改坏了立刻红）
python scripts/check-matrix-rules.py          # 期望 PASS=7 FAIL=0

# 2) 分模块单测
cd backend     && ./mvnw -B test             # Windows: .\mvnw.cmd -B test
cd ai-platform && python -m pytest -q
cd frontend    && npm test
```

**PR 里请贴出你的测试输出**（最后几行就够），没有测试结果的 PR 会被要求补。

---

## 四、提 PR

```bash
git checkout -b fix/短描述
# 改代码
git commit -m "fix(task): 迟到消息不再覆盖终态"     # 见下方格式
git push origin fix/短描述
```

然后在 GitHub 网页开 PR，按模板填。一个 PR 只做一件事——顺手重构会让 review 变成猜谜。

### 提交信息格式

```
<type>(<scope>): <一句话说明>

type   : feat | fix | docs | test | chore | refactor
scope  : 模块名，如 task / scan / report / frontend / deploy
示例   : fix(scan): 停止任务时保留已有 result_json
        docs(quickstart): 补 Windows 执行策略说明
```

---

## 五、代码风格

- **Java**：4 空格缩进，方法名驼峰，不引入新的 lombok 注解
- **Python**：4 空格，类型标注尽量加，行长 ≤ 120
- **前端**：Vue 3 `<script setup>`，跟现有 `frontend/` 风格保持一致
- **SQL**：迁移脚本放 `backend/src/main/resources/db/migration/`，**新增表/字段必须先开 issue**（涉及验收矩阵）

---

## 六、这些别做

1. **别提交 `.env`、密钥、内网地址**——PR 里出现真实凭据会被直接关闭
2. **别改验收判据**（`docs/00-RULES.md` 里的 R1–R8、L6 判据、25 项口径）——这些是项目的底线，改判据等于改考卷
3. **别加"顺手"重构**——格式化整个文件、改无关命名，这类 PR 不合并
4. **别跳过测试**——"本地跑过了"不算，贴输出

---

## 七、需要帮助

- 开 issue 问，标签选 `question`
- 或者直接在 PR 描述里写"这里我不确定，想请教"
- 响应时间：一般 48 小时内

---

## 许可

贡献的代码默认按 [Apache-2.0](LICENSE) 授权。
