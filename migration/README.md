# Sentinel-X 数据库迁移方案

本项目采用 **按序号编号的 SQL 迁移脚本**（未引入 Flyway 运行时依赖，避免对既有部署产生
额外组件要求；脚本规范对齐 Flyway 命名，未来如需切换 Flyway 可平移）。

## 版本规则

```
migration/
├── README.md                                  # 本说明
├── V1__baseline.sql                           # 基线说明（内容即根目录 init.sql，勿重复执行）
└── V<N>__<描述>.sql                           # 从 V2 开始的增量升级脚本
```

- `init.sql`（项目根目录）：**全新部署**使用，由 MySQL 容器首次初始化时自动执行，
  等价于基线版本 V1 + 当前全部已发布的增量变更（保持"新装即最新"）。
- `V<N>__*.sql`：**存量环境升级**使用，每个脚本只执行一次，按编号从小到大依次应用。

## 已发布版本

| 版本 | 文件 | 内容 |
| --- | --- | --- |
| V1 | init.sql（基线） | 13 张表、角色/权限/报告模板默认数据 |
| V2 | V2__user_must_change_password_and_evidence_index.sql | `user_account` 增加 `must_change_password` 列；`vuln_evidence` 增加 `create_time` 索引 |

> V2 已通过升级演练验证：在 MySQL 8.4 容器中构造 V1 存量形态库后连续执行两遍，
> 第一遍补齐列与索引，第二遍全部自动跳过且无报错，业务数据（用户/角色/权限/模板）完好。

## 升级步骤（存量环境）

1. **备份数据库**（必做）：
   ```bash
   docker exec sentinel-mysql sh -c 'exec mysqldump -uroot -p"$MYSQL_ROOT_PASSWORD" sentinel_x' > backup_$(date +%F).sql
   ```
2. 查看当前已应用到的版本（首次升级无需建表，直接从 V2 开始）：
   ```bash
   docker exec -it sentinel-mysql mysql -uroot -p<密码> sentinel_x -e "SELECT 1;"
   ```
3. 按顺序执行未应用的脚本：
   ```bash
   docker exec -i sentinel-mysql sh -c 'exec mysql -uroot -p"$MYSQL_ROOT_PASSWORD" sentinel_x' \
     < migration/V2__user_must_change_password_and_evidence_index.sql
   ```
4. 重启后端使实体变更生效：
   ```bash
   docker compose up -d backend
   ```
5. （可选）自建 `schema_migrations` 表记录已执行版本，便于多人协作：
   ```sql
   CREATE TABLE IF NOT EXISTS schema_migrations (
     version VARCHAR(32) PRIMARY KEY,
     applied_at DATETIME DEFAULT CURRENT_TIMESTAMP
   );
   INSERT INTO schema_migrations(version) VALUES ('V2');
   ```

## 注意事项

- 增量脚本自 V2 起均设计为**幂等**：DDL 前先探测 INFORMATION_SCHEMA，已存在的
  列/索引自动跳过（PREPARE/EXECUTE 动态 SQL，MySQL 8.0/8.4 均支持），重复执行安全。
- 升级 V2 后 `admin` 账号会被标记为 `must_change_password=1`，下次登录强制改密
  （后端拦截器会对未改密用户硬拦截业务接口，仅放行改密/登出等白名单接口）。
- 编写新的迁移脚本时：只允许增量（新增表/列/索引/数据修补），不要修改历史脚本；
  同时同步更新根目录 `init.sql`，保证全新部署与升级后的结构一致。
