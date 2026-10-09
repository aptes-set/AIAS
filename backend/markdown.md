# Sentinel-X 后端（sentinel-x）

Spring Boot 3.5 / Java 17 后端服务，提供 Sentinel-X 平台 REST API，通过 RabbitMQ 与 Python 扫描引擎协作。

## 技术栈与关键依赖

- Spring Boot 3.5.5（Web、Security、Validation、AOP、AMQP、Actuator）
- MyBatis-Plus 3.5.12 + MySQL Connector/J（数据访问，逻辑删除字段 `deleted`）
- Spring Data Redis（Lettuce）
- JJWT 0.12.6（JWT 认证，`jwt.secret` / `jwt.access-expire-time` / `jwt.refresh-expire-time`）
- Flying Saucer + OpenPDF / jsoup（扫描报告 HTML → PDF 导出）
- Kaptcha（验证码）
- micrometer-registry-prometheus（`/actuator/prometheus` 指标端点，部署套件中已补充依赖）

## 工程结构

```
src/main/java/com/sentinel/sentinel_x/
├── SentinelXApplication.java   # 入口类
├── controller/ dto/ vo/        # REST 接口层
├── service/ mapper/            # 业务与数据访问层
├── entity/                     # 13 个实体：user_account、role、permission、user_role、
│                               #   role_permission、asset、asset_group、scan_task、
│                               #   vulnerability、vuln_evidence、scan_report、
│                               #   report_template、operation_log
├── mq/                         # RabbitMQ 生产/消费（scan_task_queue / scan_result_queue）
├── config/                     # SecurityConfig（JWT + CORS，读 cors.allowed-origins）、
│                               #   RedisConfig、MybatisPlusConfig 等
└── filter/                     # JwtAuthenticationFilter
```

## 本地开发

```bash
# 依赖本地 MySQL(sentinel_x 库)、Redis、RabbitMQ，见 src/main/resources/application.yml
mvnw spring-boot:run
```

- 服务端口：8080
- RabbitMQ 变量：`RABBITMQ_HOST/PORT/USER/PASSWORD`（application.yml 原生支持）
- CORS 默认放行 `http://localhost:5173` 等本机来源，可用 `cors.allowed-origins` 覆盖

## Docker 部署

镜像由 `../backend/Dockerfile` 多阶段构建（Maven 3.9 + Temurin 17 → Temurin 17 JRE），
以非 root 用户（uid 10001）运行，健康检查走 `/actuator/health`。

生产配置不在本工程文件中修改，而是由 `../docker-compose.yml` 通过标准 Spring 环境变量
与 `SPRING_APPLICATION_JSON` 注入：数据源指向 `mysql:3306`、Redis 指向 `redis`、RabbitMQ
指向 `rabbitmq`，JWT/CORS/vhost 来自 `../.env`。

数据库建表脚本位于 `../init.sql`（与 `entity/` 一一对应，含 `user_account.username`
唯一索引与默认角色/权限/管理员数据），由 MySQL 容器首次启动自动执行。

详细部署步骤见 `../README.md`。
