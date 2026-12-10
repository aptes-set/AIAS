# Phase 7 交付报告 · L6 升级（5 维）· 2026-12-10

> L6 = L5 全部 + ⑤盲测 ⑥破坏性 ⑦稳定性 ⑧成本 ⑨跨环境（B1+B2）
> 口径：⑤ PASS；⑥ **1/3**（C 过、A/B 不过，根因已抓）；⑦⑧ BLOCKED（要真模型预算窗口）；⑨ 文件就绪未执行。

## 0. 结论

| 维度 | 状态 | 依据 |
|---|---|---|
| ⑤ 盲测 | **PASS**（3/3 次识别出登录面） | `scripts/e2e/verify_blind.py`，`docs/evidence/blind/` |
| ⑥ 破坏性 | **1/3**（只有 C 过） | `scripts/e2e/l6_gate.py --dim destructive`，signoff `docs/evidence/signoff/L6-destructive-*.json` |
| ⑦ 稳定性 | **BLOCKED** | 需真模型预算跑 3×10 步 |
| ⑧ 成本 | **BLOCKED** | 需先测基线 tokens/step（3 次取中位数） |
| ⑨ 跨环境 | **文件就绪、未执行** | `docker-compose.env-b1.yml` / `env-b2.yml`，`config --quiet` exit 0 |
| L6 阶段数 | **0 / 5 目标** | ⑥ 未过，⑦⑧⑨ 未做 |

## 1. ⑤ 盲测（PASS）

靶场 `labs/blind/app.py`（18204）：字段名换成 `account`/`secret`、路径改成 `/auth/signin`、
**验证码排在账号框之前**、字段声明只出现在内联 JS 里 —— 所有"先验"都被抹掉。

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

边界：证明"探测层不依赖字段名/路径/DOM 顺序"，不证明"真 LLM 无提示下一定会去登录"（H-1/H-5 人工项）。

## 2. ⑥ 破坏性（1/3，两个 FAIL 都带根因）

脚本：`scripts/e2e/l6_gate.py --dim destructive`（真任务 + 三段破坏 + 每次断言 steps 不回退 /
证据不丢 / 无重复 fingerprint）。

```text
task=2ac06115-... target=http://aias-backend:8080/actuator/health
initial progress -> steps=1 evidence=1 state=running dup=0

A) docker kill aias-ai            -> [FAIL] after 150s: steps=1 evidence=1（没有继续）
B) network disconnect 30s + connect -> [FAIL] after 150s: steps=1 evidence=1
C) docker restart backend+ai       -> [PASS] steps 1->4 evidence 1->4 dup=0
signoff=docs/evidence/signoff/L6-destructive-20261210_150149.json
```

抓到的根因（`docker logs aias-ai` 原文）：

```text
runtime worker list planning failed: All connection attempts failed
runtime worker list running failed: All connection attempts failed
```

- **A（kill 容器）**：`docker kill` 后容器按 `restart: unless-stopped` 被拉起，但 worker 起来后
  **列任务就连不上 backend**（`All connection attempts failed`）→ 任务停在 1 步。
  观察到的状态是 `exited` 一段时间后才 startup（重启退避），150s 窗口内没有完成"重连 + 下一步"。
- **B（断网 30s）**：`docker network disconnect/connect aias-net aias-ai` 之后**同样的错误**：
  网络重新接上，但容器内的名字解析/连接池已经坏了 → worker 认为 backend 不可达。
- **C（整栈 restart）**：容器被重建，网络配置重新下发 → 立刻恢复（1→4 步，无重复证据）。

结论（不是"能力缺失"，是两条具体缺陷）：

1. AI 侧的 HTTP 客户端在 `ConnectError` 之后没有重建连接池/重解析 DNS（N-27 里已经为证据链
   做过 `trust_env=False`，这里是同一层的恢复问题）。
2. `docker network disconnect` 属于"网络重下发"场景，Docker 会把容器的 `/etc/resolv.conf`
   留在旧状态；产品侧要么在启动时重新解析，要么在第一次 `All connection attempts failed`
   之后退避重试（当前是直接放弃这一 tick）。

修复方向（下一窗口）：`app/runtime/client.py` 在连续 N 次 ConnectError 后重建 `httpx.AsyncClient`，
并在 worker 层把"list 失败"从 warn 升级成带退避的重试。

## 3. ⑦ 稳定性 / ⑧ 成本（BLOCKED）

```text
⑦ 判据：同一任务（IDOR 靶场 10 步）跑 3 次，有效步（有真 http_exchange 且 args 非空）占比 ≥90%
   阻塞：需要 3×10 步真模型预算与时间；本轮栈上还有 6 个历史任务在抢 worker 轮转
   （实测：6 个 running 任务时，新任务 180s 只走 1 步）——这一点本身也说明"任务清理"是稳定性的前置条件
⑧ 判据：先测基线 tokens/step（3 次取中位数），阈值 = 基线 × 1.2
   阻塞：tokens 只能从真模型 usage 事件取，不能估算
```

## 4. ⑨ 跨环境 B1 / B2（文件就绪，未执行）

```text
AIAS-docker/docker-compose.env-b1.yml   换容器名/hostname/端口/挂载点（18083/8443、/srv/aias2/**）
AIAS-docker/docker-compose.env-b2.yml   mysql:8.4 + PYTHON_VERSION=3.12
两个 overlay 过 docker compose config --quiet（exit 0），未起栈
```

## 5. 下一步（按性价比）

1. 修 §2 的两条恢复缺陷 → ⑥ 应从 1/3 到 3/3，这是 L6 里最便宜的一维。
2. ⑦⑧ 需要一次真模型预算窗口（3×10 步），顺带产出 tokens/step 基线。
3. ⑨ 先 B1（不重建镜像），B2 最后（Python 3.12 可能要改 datetime.utcnow）。
