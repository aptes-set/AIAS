# Sentinel-X 自动化测试运行指南

本项目自动化测试分为三部分：后端（JUnit 5 + MockMvc + Mockito）、
扫描引擎（Python 自研脚本风格）、前端（Vitest + Vue Test Utils）。

## 1. 后端测试（sentinel-x）

```bash
cd D:\sentinel\projects\sentinel-x

# 只编译不运行（快速验证测试代码可编译）
mvn test-compile

# 运行全部单元测试
mvn test

# 运行单个测试类
mvn test -Dtest=AssetControllerTest
mvn test -Dtest=VulnerabilityControllerTest
```

已覆盖：

| 测试类 | 覆盖内容 |
| --- | --- |
| `AssetControllerTest` | 资产列表分页 / 新增 / 修改 / 删除 / 批量删除 / 批量修改分组（MockMvc standalone + Mockito） |
| `ScanTaskControllerTest` | 任务创建（参数透传校验）/ 列表 / 详情 / 删除 / 停止 / 越权删除他人任务报错 |
| `VulnerabilityControllerTest` | 漏洞列表 / 新增 / 删除 / 证据图谱（分页参数）/ 他人漏洞越权拦截 / 业务逻辑分析（有数据与空数据） |
| `MustChangePasswordInterceptorTest` | 强制改密硬拦截：业务接口 403、白名单（改密/登出/profile/权限/refresh/OPTIONS）放行、已改密用户正常 |
| `AdminPasswordInitializerTest` | 管理员占位密码：环境变量匹配时启动重哈希、缺失/不匹配时保持占位（弱密码不暴露） |

说明：Controller 测试使用 MockMvc standalone 模式，不连接真实数据库；
`SentinelXApplicationTests`（contextLoads）需要 MySQL/Redis/RabbitMQ 可用，
默认 `mvn test` 会执行，无环境时可跳过：`mvn test -Dtest='!SentinelXApplicationTests'`。

## 2. 引擎测试（sentinel-x-engine）

使用项目自带的脚本式测试（aiohttp 本地 mock 服务器，无需 pytest）：

```bash
cd D:\sentinel\projects\sentinel-x-engine

# SQL 注入引擎防误报（已有）
python test_sqli_false_positive.py

# XSS 引擎防误报（本次新增）
python test_xss_false_positive.py

# 语法/导入完整性检查
python -m compileall -q core plugins utils main.py config.py
```

`test_xss_false_positive.py` 覆盖：正常页面不误报、转义回显不误报（实体/URL 编码
payload 原样回显不再命中）、真实反射型检出、DOM 启发式检出。

## 3. 前端测试（sentinel-x-frontend）

```bash
cd D:\sentinel\projects\sentinel-x-frontend

npm test              # vitest run，一次性执行
npm run test:watch    # 监听模式
```

已覆盖：`tests/asset-management.test.js` —— 资产列表渲染（接口 mock + 断言行数与内容）、
新增资产表单提交（断言 POST /assets 的请求体）。

## 4. 一键顺序执行（Git Bash）

```bash
cd /d/sentinel/projects/sentinel-x && mvn test -Dtest='!SentinelXApplicationTests' -q && \
cd ../sentinel-x-frontend && npm test && \
cd ../sentinel-x-engine && python test_sqli_false_positive.py && python test_xss_false_positive.py
```
