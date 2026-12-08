# P10 旧代码清理 / 切换验收文档

- 当前状态：未开始（破坏性，最后做）
- 强制规则：[00-RULES.md](00-RULES.md)（P 系列唯一主线、禁止双控制面/旧残留）
- CP 已封存：[CP任务计划现状总结.md](CP任务计划现状总结.md)；CP 代码/旧表/旧品牌清理统一在本阶段
- 原则：先替换，再删除；先备份/分支，再执行

## 1. 当前残留

```text
ai-platform/app/agent/task_registry.py
ai-platform/app/agent/planner.py
ai-platform/app/routers/agent.py
ai-platform/app/routers/artifact.py
旧 AI 测试
旧前端源码/CSS/API（部分已删）
旧业务表：scan_task / scan_report / http_exchange / crawl_* / ai_session ...
Docker 镜像 tag 7.0
```

## 2. 删除前条件

```text
P5-P9 已完成并通过
旧 API 无调用
旧前端无引用
新 8.0 路径可完成同样功能
数据库迁移/备份方案确认
```

## 3. 删除顺序

```text
1. 停用旧路由
2. 跑回归
3. 删除旧前端
4. 删除旧后端 controller/service/DTO/entity
5. 删除旧 AI 模块
6. 迁移/归档旧业务表
7. 删除旧测试
8. 更新 Docker tag/镜像
9. 全量 404/引用检查
```

## 4. 验收矩阵

```text
[ ] /api/ai/pentest 不再注册
[ ] /api/v1/agent 不再注册
[ ] TaskRegistry 不再初始化
[ ] 旧前端入口无引用
[ ] 仓库无旧控制面 import
[ ] 旧表迁移/归档
[ ] V18-V22 迁移可重复
[ ] 8.0 API 全绿
[ ] 回滚路径明确
```

## 5. 不做什么

```text
不先删后补
不在没有 P11 回归时执行
不删业务数据 before backup
```
