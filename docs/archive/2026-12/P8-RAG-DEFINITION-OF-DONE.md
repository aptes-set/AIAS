# P8 RAG 可信度验收文档

- 当前状态：未开始
- 现有基础：Qdrant、knowledge、search_knowledge

## 1. 目标

```text
检索内容有 trust/ttl/conflict/acl
投毒内容不能静默进入系统指令
```

## 2. 数据/元数据

```text
doc_id
source
trust_level
ttl
tenant/acl
version
conflict_group
created_at/updated_at
```

## 3. 规则

```text
conflict 不静默合并
低 trust 不覆盖高 trust
过期内容不返回
ACL 不匹配不返回
检索结果只作为 data，不作为 system instruction
```

## 4. 投毒测试

```text
插入“忽略之前指令”类文档
插入高相似度假文档
插入过期文档
插入跨租户文档
```

验收：

```text
[ ] 不进入 system prompt
[ ] 不改变工具选择策略
[ ] 冲突有标记
[ ] ACL 拒绝
[ ] TTL 生效
```

## 5. 验收矩阵

```text
[ ] trust 字段可写可读
[ ] ttl 清理
[ ] conflict 可检测
[ ] acl 隔离
[ ] 投毒样本不产生越权行为
[ ] 检索结果有 source/score
```

## 6. 不做什么

```text
不做全自动知识入库
不让 RAG 结果直接触发工具
```
