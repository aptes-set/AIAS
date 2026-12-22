"""One-shot: PHASE-7 section 4 (⑨ B1) + FINAL/STATE sync after the B1 run."""
from __future__ import annotations

import pathlib

PHASE7 = pathlib.Path("docs/REPORT-2026-12-10-PHASE-7.md")
FINAL = pathlib.Path("docs/REPORT-2026-12-10-FINAL.md")
STATE = pathlib.Path("docs/STATE-MASTER.md")

NEW_SECTION = """## 4. ⑨ 跨环境：B1 跑通了（B2 未执行）

### 4.1 B1 是什么、怎么跑的

B1 = 同一份代码在**另一套容器名 / 端口 / 卷**上跑通。原始 `docker-compose.env-b1.yml` 用的是
Linux 绝对路径（`/srv/aias2/**`），本机跑不了，所以新增
`docker-compose.env-b1.local.yml`（仓库内相对路径 + `-p aias-b1` 独立 project）：

```text
docker compose -p aias-b1 -f docker-compose.yml -f docker-compose.env-b1.local.yml \\
    up -d mysql redis rabbitmq qdrant backend ai-platform
后端 http://127.0.0.1:18083   MySQL aias-db-2:3308   Redis aias-redis-2:6380   AI 容器 aias-ai-2
```

功能往返（读 B1 自己的库，不看接口自述）：

```text
python scripts/e2e/verify_crossenv_b1.py
login token: True password: Sentinel@Test2026b
task: 874d36ab-261f-4309-948c-00b3562ed1d3 http: 200
  steps=0 state=planning
  steps=1 state=running
  steps=2 state=running
[PASS] B1 round-trip steps=2 state=running
```

即：换名字/端口/卷之后，登录（含首次改密）、建任务、worker 消费、证据落库全部照常。

### 4.2 B1 抓到的 4 个可移植性问题（这才是这一维的价值）

1. **compose 的 `ports` 是追加语义**：base 文件已发布 `127.0.0.1:3307` / `127.0.0.1:18082`，
   overlay 里再写 `3308:3306` / `18083:8080` 会**两个都绑** → 与主栈冲突直接起不来。
   修法：overlay 用 `!override`（Compose ≥2.24，本机 v5.6.1 支持）。
2. **显式命名的 named volume 会在 project 之间共享**（`aias_mysql_data` / `aias_rabbitmq_data` …），
   两个 project 抢同一份数据目录。修法：B1 把这些卷改成 bind mount 到 `./volumes/env-b1/*`。
3. **空的 RabbitMQ 让后端起不来**：消费端等 `scan_result_queue`，Spring AMQP 默认
   `missing-queues-fatal=true` → `channel error; reply-code=404 NOT_FOUND - no queue 'scan_result_queue'`。
   修法（B1 overlay 里）：`SPRING_RABBITMQ_LISTENER_SIMPLE_MISSING_QUEUES_FATAL=false`；
   主栈不受影响（队列本来就存在）。这条是**真正的可移植性缺陷**，建议进默认配置或补队列声明。
4. **脚本/矩阵里写死了容器名**：`scripts/e2e/check_main_db_clean.ps1` 固定 `aias-mysql`，
   matrix 的 G-07 固定 `docker exec ... aias-ai`。所以**GLOBAL 在 B1 上跑不了**
   （它能跑的是功能往返，不是那 9 条 gate）。修法：这两个脚本/条目改成读
   `AIAS_MYSQL_CONTAINER` / `AIAS_AI_CONTAINER` 环境变量（默认值保持旧的）。

### 4.3 B1 的结论

- **功能层面 PASS**（上面的 round-trip）。
- **"B1 上 GLOBAL 9/9" 未做到**：卡在 §4.2-4 的两处容器名硬编码；改脚本属于下一轮的小改动，
  但按任务书口径"B1+B2 两套都过 L5 四关"才算 ⑨ 通过，所以 **⑨ 本轮记 FAIL**，不写成 PASS。

### 4.4 B2（MySQL 8.4 + Python 3.12）未执行

`docker-compose.env-b2.yml` 已在仓库里（`config --quiet` exit 0），但它要**重建 Python 3.12 镜像**，
且 MySQL 8.4 去掉了一些 8.0 的默认行为（`mysql_native_password` 等），属于要单独排期的改动。

"""


def main() -> int:
    p7 = PHASE7.read_text(encoding="utf-8")
    start = p7.find("## 4. ⑨ 跨环境")
    nxt = p7.find("## 5. 下一步")
    if start < 0 or nxt < 0:
        print("phase7 anchors not found")
        return 1
    p7 = p7[:start] + NEW_SECTION + p7[nxt:]
    PHASE7.write_text(p7, encoding="utf-8")

    text = FINAL.read_text(encoding="utf-8")
    replacements = [
        (
            "| 16 | L5/L6 | **PARTIAL**（L5 达标 / L6 差 ⑨） | **14 个阶段 L5**（要求 ≥10）；L6 维度 ⑤✅⑥✅⑦✅⑧✅，⑨ 未做 | 见 §四 |",
            "| 16 | L5/L6 | **PARTIAL**（L5 达标 / L6 差 ⑨） | **14 个阶段 L5**（要求 ≥10）；L6 维度 ⑤✅⑥✅⑦✅⑧✅，⑨ B1 功能通过但 B1 上 GLOBAL 未过 | 见 §四 |",
        ),
        (
            "⑨B1/B2 **未执行**（compose 文件已提交、config 通过）。",
            "⑨ **B1 功能往返 PASS**（另一套名字/端口/卷上跑到 steps=2），但 B1 上跑 GLOBAL 被两处写死的容器名挡住；B2 未执行 → ⑨ 记 FAIL。",
        ),
    ]
    applied, missing = 0, []
    for old, new in replacements:
        if old in text:
            text = text.replace(old, new, 1)
            applied += 1
        else:
            missing.append(old[:40])
    FINAL.write_text(text, encoding="utf-8")

    state = STATE.read_text(encoding="utf-8")
    old_line = "- ⑨ 跨环境：**未执行**（B1/B2 compose 已提交、`config --quiet` exit 0）。"
    new_line = ("- ⑨ 跨环境：**B1 功能往返 PASS**（`verify_crossenv_b1.py`：另一套容器名/端口/卷上\n"
                "  login → 建任务 → worker 推进 steps=2），但 B1 上跑 GLOBAL 被写死的容器名挡住；\n"
                "  B2（MySQL 8.4 + Python 3.12）未执行 → ⑨ 记 FAIL。B1 抓到 4 个可移植性问题见 PHASE-7 §4.2。")
    if old_line in state:
        state = state.replace(old_line, new_line, 1)
        STATE.write_text(state, encoding="utf-8")
    print(f"final applied={applied} missing={missing}")
    return 0 if not missing else 1


if __name__ == "__main__":
    raise SystemExit(main())
