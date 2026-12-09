# Phase 7 交付报告 · L6 升级（5 维）· 2026-12-10

> L6 = L5 全部 + ⑤盲测 ⑥破坏性 ⑦稳定性 ⑧成本 ⑨跨环境（B1+B2）
> 诚实口径：本轮 ⑤ 实测通过；⑥⑦⑧⑨ 只做到"脚本/文件就绪 + 部分实测"，未达"≥5 阶段 L6"。

## 0. 结论

| 维度 | 状态 | 依据 |
|---|---|---|
| ⑤ 盲测 | **PASS**（3/3 次识别出登录面） | `python scripts/e2e/verify_blind.py` |
| ⑥ 破坏性 | **未做**（脚本未落地） | 见 §2：需要真任务 + 三段破坏，窗口内没排上 |
| ⑦ 稳定性 | **BLOCKED**（要真 LLM 预算 + 同任务 3 次 × 10 步） | 见 §3 |
| ⑧ 成本 | **BLOCKED**（要基线 tokens/step，需真模型跑 3 次取中位数） | 见 §3 |
| ⑨ 跨环境 | **文件就绪、未执行** | `docker-compose.env-b1.yml` / `env-b2.yml` 已提交，`config --quiet` 均 exit 0 |
| L6 阶段数 | **0 / 5 目标** | L6 要求 L5 先成立；本轮只有 8 个 L5，且⑥⑦⑧未过 |

## 1. ⑤ 盲测（唯一真跑的 L6 维度）

靶场 `labs/blind/app.py`（18204）——故意抹掉所有先验：
字段名 `account`/`secret`（不是 username/password）、路径 `/auth/signin`（不是 /login）、
**验证码在账号框之前**、页面渲染字段的 JS 里也只有 `{name:'account'}` 这类中性声明。

```text
python scripts/e2e/verify_blind.py
[run 1] login_surface=True fields=['captcha', 'account', 'secret'] ok=True
[run 2] login_surface=True fields=['captcha', 'account', 'secret'] ok=True
[run 3] login_surface=True fields=['captcha', 'account', 'secret'] ok=True
[PASS] blind runs=3 identified=3 threshold=2/3
      negative_control_login_wall=False (must be False)
SUMMARY runs=3 identified=3 failed=0
证据：docs/evidence/blind/blind-20261210_034515.json
```

负向对照：同一探测器对 `/health` **不**报登录面（`negative_control_login_wall=False`）。

**边界（不夸大）**：这证明"探测层不依赖字段名/路径/DOM 顺序"，
不证明"真 LLM 在无提示下一定会去登录"（后者要真模型 + 真浏览器，属 H-1/H-5 人工项）。

## 2. ⑥ 破坏性（未做）

三项动作与判据（下一窗口可直接照做）：

```text
A. kill worker   docker exec aias-ai pkill -9 -f "RuntimeWorker|runtime.worker"
                 → 10s 后断言：任务从断点继续（steps 不回退、证据不丢、无重复 fingerprint）
B. 断网 30s      docker network disconnect aias-net aias-ai；sleep 30；docker network connect aias-net aias-ai
                 → 断言：任务继续，证据去重生效（fingerprint 判重）
C. 重启整栈      cd AIAS-docker；docker compose down；docker compose up -d
                 → 断言：任务状态一致、证据条数一致、storage_state 能恢复会话
```

为什么没做：需要一条"正在跑的真任务"（真 LLM key + 若干步），并且三段破坏都会让栈短暂不可用；
本轮把可用窗口全部投在 Phase 6 的 8 阶段干净环境上（每次 down -v + 起栈 ≈ 5-8 分钟）。
**不写 PASS**。

## 3. ⑦ 稳定性 / ⑧ 成本（BLOCKED）

```text
⑦ 判据：同一任务（IDOR 靶场 10 步）跑 3 次，有效步（有真 http_exchange 且 args 非空）占比 ≥90%
   阻塞：需要 3×10 步真模型预算与时间；且当前 10 步任务的成功率受 N-31（本地测试服务器抖动）影响
⑧ 判据：先测基线 tokens/step（3 次取中位数），阈值 = 基线 × 1.2，新任务 3 次平均 ≤ 阈值
   阻塞：同上；tokens 只能从真模型 usage 事件取，不能估算
可复跑命令（已写进 RUNBOOK）：
   docker exec aias-mysql mysql ... "SELECT type,payload FROM aias.task_event WHERE task_id='<id>'"
   统计 usage.total_tokens / steps
```

## 4. ⑨ 跨环境 B1 / B2（文件就绪，未执行）

```text
AIAS-docker/docker-compose.env-b1.yml   换容器名/hostname/端口/挂载点 + BACKEND_URL 覆盖
                                        （aias-db-2:3306 / 18083 / 8443 / /srv/aias2/**）
AIAS-docker/docker-compose.env-b2.yml   mysql:8.4 + PYTHON_VERSION=3.12 构建参数
docker compose -f docker-compose.yml -f docker-compose.env-b1.yml config --quiet -> exit 0
docker compose -f docker-compose.yml -f docker-compose.env-b2.yml config --quiet -> exit 0
```

未执行的原因：两者都要重建整栈（B2 还要重新构建 Python 3.12 镜像），单次 ≥10 分钟且需要独占
环境；本轮已把独占窗口用在 L5。执行命令与判据见两个文件头部注释。

## 5. 下一步（按性价比排序）

1. 修 Phase 6 §3.1 的"空栈自举"（4 个 verify 脚本）→ L5 从 8 升到 12。
2. 接 `NEGATIVES["PIVOT"]` → L5 13。
3. 跑 ⑥ 破坏性（三段，约 15 分钟）→ 若过，把已 L5 的阶段升 L6 的第一步。
4. ⑦⑧ 需要真模型预算：一次 10 步任务约 1-2 分钟 + token 成本，3 次可出基线。
5. ⑨ B1 先跑（不需要重建镜像），B2 最后（要重建 3.12）。
