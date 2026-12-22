"""One-shot: PHASE-7 §4 rewritten with the real B1 GLOBAL run + quantified gaps."""
from __future__ import annotations

import pathlib

PHASE7 = pathlib.Path("docs/REPORT-2026-12-10-PHASE-7.md")
FINAL = pathlib.Path("docs/REPORT-2026-12-10-FINAL.md")
STATE = pathlib.Path("docs/STATE-MASTER.md")

NEW = """## 4. ⑨ 跨环境：B1 过 GLOBAL 9/9；B2 未执行（已定位到 Dockerfile 缺口）

### 4.1 B1 是怎么跑起来的

原始 `docker-compose.env-b1.yml` 用 Linux 绝对路径（`/srv/aias2/**`），本机跑不了，所以新增
`docker-compose.env-b1.local.yml`（相对路径 + `-p aias-b1` 独立 project）：

```text
docker compose -p aias-b1 -f docker-compose.yml -f docker-compose.env-b1.local.yml \\
    up -d mysql redis rabbitmq qdrant backend ai-platform
mysql aias-db-2:3308  redis aias-redis-2:6380  rabbitmq aias-rabbitmq-2  qdrant aias-qdrant-2
backend aias-backend-2:18083   ai aias-ai-2   frontend aias-frontend-2:8443
```

### 4.2 B1 上跑 GLOBAL 9/9（容器名可见，证明确实打到 B1）

先补掉两处写死的容器名（这就是上一条"GLOBAL 在 B1 跑不了"的修法）：

- `scripts/e2e/check_main_db_clean.ps1`（G-06）：容器/库/口令改读
  `AIAS_MYSQL_CONTAINER` / `AIAS_MYSQL_DATABASE` / `MYSQL_ROOT_PASSWORD`，默认值不变；
- 新增 `scripts/e2e/audit_selfcheck.ps1`（G-07 的 wrapper）：容器读 `AIAS_AI_CONTAINER`；
  matrix 的 G-07 改成调用它（`check-matrix-rules` 仍 7/7）。

```text
$env:AIAS_MYSQL_CONTAINER="aias-db-2"; $env:AIAS_AI_CONTAINER="aias-ai-2"
powershell -File scripts\\acceptance.ps1 -Stage GLOBAL
[PASS] G-01 .. G-08  （9/9）
结果: PASS=9 FAIL=0 -> docs/evidence/acceptance/GLOBAL-20261210_172113.json
G-06 -> task_rows=0 | container=aias-db-2 database=aias
G-07 -> audit container=aias-ai-2 | [PASS] A0 扫描范围非空 -> {'files': 55}
```

功能往返也单独测过（读 B1 自己的库）：

```text
python scripts/e2e/verify_crossenv_b1.py
login token: True password: Sentinel@Test2026b
task: 874d36ab-... http: 200  -> steps=0/1/2, state=running
[PASS] B1 round-trip steps=2 state=running
```

### 4.3 B1 抓到的 4 个可移植性问题（这一维的价值就在这里）

1. **compose `ports` 是追加语义** → overlay 必须用 `!override`，否则与主栈的 3307/18082 冲突。
2. **显式命名的 named volume 跨 project 共享**（`aias_mysql_data` / `aias_rabbitmq_data` …）
   → B1 全部改 bind mount 到 `./volumes/env-b1/*`。
3. **空 RabbitMQ 让后端起不来**：消费端等 `scan_result_queue`，Spring AMQP 默认
   `missing-queues-fatal=true` → `channel error; reply-code=404 NOT_FOUND - no queue 'scan_result_queue'`，
   后端 fatal 退出。B1 先用 `SPRING_RABBITMQ_LISTENER_SIMPLE_MISSING_QUEUES_FATAL=false` 绕过；
   **建议进默认配置或把队列声明补齐**（真正的产品缺陷）。
4. **脚本里写死容器名**（见 §4.4 的量化）。

### 4.4 ⑨ 还是没到"通过"：两处硬缺口（都量化了）

```text
① 阶段级 B1 跑不动：scripts/e2e 下 **53 个脚本**里仍有 aias-ai / aias-mysql / aias-engine-tools /
   aias-redis 写死（grep 统计）。GLOBAL 已参数化，但 14 个 L5 阶段的 verify_* 还没参数化，
   所以"B1 上跑 L5 四关"做不到。
② B2 没跑：ai-platform/Dockerfile **没有 PYTHON_VERSION ARG**（`FROM python:3.11-slim` 写死），
   现有 docker-compose.env-b2.yml 传的 build-arg 是空操作；且本机没有 python:3.12-slim 镜像、
   registry 拉不动（其它证据见 TRIVY 那段）。要做 B2 必须先改 Dockerfile 再离线导镜像。
```

判定：**⑨ 记 FAIL**（任务书口径是"B1+B2 两套都过 L5 四关"），但 B1 这一半已经**真跑过 GLOBAL 9/9**，
不是在纸面上了。

### 4.5 顺带记一次 G-04 抖动（与 B1 无因果，但要留档）

B1 拆栈后第一次跑 GLOBAL，G-04 直接红了：`counts passed=-1 ... 未解析到 passed 计数（测试可能没跑）`，
`output_tail` 里是 pytest 自身的栈（`in _console_main` → 进程异常退出）。手动重跑
`python -m pytest -q --no-header` → `1760 passed, 36 skipped`（232s）；再跑 GLOBAL → 9/9，
`g04_retries_total=1`（重试留痕生效，见 N-31）。

"""


def main() -> int:
    p7 = PHASE7.read_text(encoding="utf-8")
    start = p7.find("## 4. ⑨ 跨环境")
    nxt = p7.find("## 5. 下一步")
    if start < 0 or nxt < 0:
        print("phase7 anchors missing")
        return 1
    p7 = p7[:start] + NEW + p7[nxt:]
    PHASE7.write_text(p7, encoding="utf-8")

    text = FINAL.read_text(encoding="utf-8")
    repl = [
        (
            "⑨ **B1 功能往返 PASS**（另一套名字/端口/卷上跑到 steps=2），但 B1 上跑 GLOBAL 被两处写死的容器名挡住；B2 未执行 → ⑨ 记 FAIL。",
            "⑨ **B1 过 GLOBAL 9/9**（G-06/G-07 已参数化，证据里能看到 aias-db-2 / aias-ai-2），"
            "但阶段级 B1（14 个 L5 的 verify_* 里还有 53 个脚本写死容器名）与 B2（Dockerfile 无 PYTHON_VERSION ARG）未完成 → ⑨ 记 FAIL。",
        ),
        (
            "3. **L6 ⑨ 跨环境**：B1/B2 compose 已提交、`config --quiet` 通过，但未起第二套栈；\n   B2 还要重建 Python 3.12 镜像。这是 L6 最后一个维度。",
            "3. **L6 ⑨ 跨环境**：B1 已过 GLOBAL 9/9；剩下①把 53 个 verify_* 的容器名参数化（阶段级 B1）\n   ②给 ai-platform/Dockerfile 加 `PYTHON_VERSION` ARG 并离线导入 python:3.12-slim 才能做 B2。",
        ),
    ]
    applied, missing = 0, []
    for old, new in repl:
        if old in text:
            text = text.replace(old, new, 1)
            applied += 1
        else:
            missing.append(old[:40])
    FINAL.write_text(text, encoding="utf-8")

    state = STATE.read_text(encoding="utf-8")
    old_block_start = state.find("- ⑨ 跨环境：")
    old_block_end = state.find("- L6 阶段数仍是")
    if old_block_start > 0 and old_block_end > old_block_start:
        new_block = (
            "- ⑨ 跨环境：**B1 过 GLOBAL 9/9**（G-06 `container=aias-db-2`、G-07 `audit container=aias-ai-2`，\n"
            "  evidence `GLOBAL-20261210_172113.json`）+ 功能往返 steps=2；未完成：阶段级 B1（53 个 verify_*\n"
            "  仍写死容器名）、B2（Dockerfile 无 PYTHON_VERSION ARG、本机无 3.12 镜像）→ ⑨ 记 FAIL。\n"
        )
        state = state[:old_block_start] + new_block + state[old_block_end:]
        STATE.write_text(state, encoding="utf-8")
    print(f"final applied={applied} missing={missing}")
    return 0 if not missing else 1


if __name__ == "__main__":
    raise SystemExit(main())
