# P6 OOB 验收文档

- 契约：docs/contracts/v8/07-OOB-AUTH-SCOPE.md
- 当前状态：未开始

## 1. 目标

```text
盲 SSRF/XSS/命令注入能通过 OOB 回连产生证据
```

## 2. 组件

```text
oob 服务
  token 生成
  DNS/HTTP callback
  callback 查询
  TTL/清理

oob_probe / oob_poll 工具
  token
  payload 模板
  callback 证据
```

## 3. 数据

```text
oob_token
  token / task_id / user_id / kind / created_at / expires_at

oob_callback
  token / source_ip / method / path / headers / body / created_at
```

## 4. 流程

```text
任务需要 OOB
→ 生成 token
→ 注入 payload
→ 目标回连
→ oob_poll 拿到 callback
→ task_evidence 写入
→ 可进入 finding/PoC
```

## 5. 验收矩阵

```text
[ ] token 唯一且有过期
[ ] DNS callback 能记录
[ ] HTTP callback 能记录
[ ] 盲 SSRF 靶场能回连
[ ] callback 能转 task_evidence
[ ] 未授权 token 不能读别人的 callback
[ ] TTL 清理有效
[ ] 内部 token 保护
[ ] 不把 callback 原始 body 直接当系统指令
```

## 6. 外部依赖

```text
可控 DNS 域名
公网/内网可达 OOB 服务
授权靶场
```

## 7. 不做什么

```text
不做真实公网攻击
不做无授权扫描
不长期保存敏感 callback 正文
```

## 8. 与 P7 边界

```text
P6 只负责 OOB 回连和证据
P7 负责登录态、内网 pivot、横向
```
