# P11 测试 / 全量验收文档

- 依赖：P5-P10
- 当前基线（2026-12-09 P1 收口后）：Backend **243**、Engine **293**、AI 本轮相关 **141**（全量 1554 passed / 27 failed 旧路由 / 33 skipped）、Frontend **31**、真实栈 E2E **54/54**、空 volume 部署 **16/16**、Docker 10 服务 healthy
- 当前不是最终 P11：旧代码/旧测试/新阶段未全部完成；CP 文档/脚本已封存删除，见 docs/CP任务计划现状总结.md

## 1. 测试层

```text
Backend unit/integration
AI unit/contract/real DeepSeek
Frontend unit/component
API E2E
Browser E2E
Docker smoke
Reasoning regression
```

## 2. E2E

```text
stop / restart
captcha waiting / resume
browser handoff
report/PoC
OOB callback
auth session
```

## 3. 三个本地靶场

```text
1. Web/IDOR 靶场
2. 多步骤登录/验证码靶场
3. OOB/SSRF 靶场
```

## 4. 8.0 回归

```text
同一组任务
旧版 vs 新版
记录：
  完成率
  重复动作率
  证据数
  报告质量
  时延
```

## 5. 验收矩阵

```text
[ ] Backend 全量
[ ] AI 全量
[ ] Frontend build/test
[x] Docker 从干净环境启动（空 volume 部署 16/16，scripts/verify-fresh-deploy.ps1）
[x] 旧接口 404（NotFoundContractTest + 实栈验证；405 同理）
[ ] 新 API 全通
[ ] 三个靶场通过
[ ] 人工验证码通过
[ ] 浏览器窗口通过
[ ] 报告/PoC 通过
[ ] 主库无测试残留
[ ] 文档更新
```

## 6. 不做什么

```text
不用单元测试代替 E2E
不用 curl 代替 UI 验收
不把核心路径通过当全量通过
```
