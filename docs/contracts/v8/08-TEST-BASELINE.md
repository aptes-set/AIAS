# 08 · 测试与发布基线

- 契约版本：8.0-p1-r1
- 目标：可重复、可比较、可阻断发布

---

## 1. 当前事实

```text
前端：15 passed / 4 files
AI：1458 collected；-x 复跑 1 failed / 277 passed
首个失败：tests/test_bench_p6.py::test_p5_endpoint_real_file_lab
          P5-Endpoint-Real 0/5
Java：本次未完成
Docker/preflight：未复跑
```

历史文档中的 117/1431/1455 测试数不再作为当前基线。

---

## 2. 测试金字塔

```text
单元
  state machine
  UUID
  tree/frontier
  attempt fingerprint
  report/poc
  tool router
  scope/egress

集成
  backend API + MySQL
  AI internal API
  OOB callback
  auth session
  captcha resume

E2E
  stop → report
  restart → recover
  duplicate → reject
  captcha → resume → retry
  login → IDOR
  OOB SSRF
  pivot lab

真实授权靶场
  sx-lab-web
  DVWA
  sx-lab-ad / sx-lab-internal
```

---

## 3. 8.0 推理回归基线

4.0 只作历史参考，不作为硬门槛。

8.0 自建 regression suite：

```text
20～30 个授权靶场任务/CTF 题
记录：
  solve_rate
  steps_to_solve
  duplicate_thought_rate
  evidence_coverage
  report_quality
```

门槛：

```text
新版本不低于 8.0 上一版
不做 4.0 数字硬对比
```

没有稳定回归基线 → 不能发布。

---

## 4. 发布门禁

```text
AI pytest 全绿
Java mvnw test 全绿
前端 npm test 全绿
preflight ALL GREEN
E2E stop/restart/captcha 通过
3 个本地授权靶场通过
8.0 reasoning regression 不低于上一版
无旧 API/旧前端入口引用
```

---

## 5. 命令

```powershell
# AI
cd D:\projects\AIAS\ai-platform
python -m pytest -q

# Java
cd D:\projects\AIAS\backend
.\mvnw.cmd test

# 前端
cd D:\projects\AIAS\frontend
npm run test

# E2E
cd D:\projects\AIAS
npx playwright test
```

---

## 6. 测试数据

```text
全部使用 fake/canary
不写真实凭据/个人信息
OOB 使用本地域
靶场只挂 sentinel-net/本机回环
```

---

## 7. P11 靶场

```text
1. sx-lab-web（已有）
2. DVWA（已有）
3. sx-lab-ad / sx-lab-internal（P7 新增）
```

---

## 8. 报告要求

每次测试输出：

```text
命令
commit
通过/失败数
失败用例
证据/PoC
环境
```

不能只写“全绿”。
