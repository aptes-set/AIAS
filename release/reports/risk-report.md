# Sentinel 4.0 发布风险报告（risk-report）

- 生成时间：2026-09-09
- 处理原则：**发现的风险一律不自动处置，等待人工确认**（按发布纪律执行）

| 编号 | 等级 | 风险描述 | 状态 | 建议处置 |
| --- | --- | --- | --- | --- |
| R1 | 高 | compose / deploy.sh / deploy.ps1 的源码路径与 BCrypt 引号修复已完成本机验证，但**未在真实 Ubuntu 22.04 服务器上端到端部署验证** | 待人工确认 | 按 `server-deploy-test.md` §6.2 清单在测试机演练一次 |
| R2 | 高 | projects 领先 origin/main 3 个提交**未推送**；sentinel-docker **未配置远程**；`SOURCE_REPO_URL`（gitee.com/aptes-906/sentinel.git）可达性未验证——deploy.sh 的自动克隆依赖该地址 | 待人工确认 | 推送 projects；为 sentinel-docker 配置远程并推送；确认 gitee 仓库地址有效 |
| R3 | 中 | deploy 脚本写入 .env 的 ADMIN_PASSWORD_HASH 已改单引号包裹；compose 插值与 shell source 两端已实测字面值保留，但**容器内 90-admin-user.sh 消费该值的行为**需真机冒烟 | 待人工确认 | 部署演练时核对 admin 登录与强制改密流程 |
| R4 | 低 | 本开发机端口 3306 被本地 MySQL 服务占用（环境检查 WARN）；不影响全新服务器 | 已知 | 服务器部署前用 `ss -lptn` 确认 80/443/3306/6379 空闲 |
| R5 | 低 | 大数据文件入库：ai-platform/data/local_index.json（1.08MB）、sentinel-x-engine/data/fingerprints.json（884KB）——均为功能性资产 | 保留 | 关注仓库体积增长；超过数 MB 时考虑 LFS/对象存储 |
| R6 | 低 | Mimosa 工具缓存目录（.mimosa）会在工具会话期间自动重建 | 已知 | 已被两仓库 .gitignore 排除，不会入库 |
| R7 | 中 | `sentinel-x-engine/ai-platform/` 为**未被 Git 跟踪**的历史遗留副本（被引擎目录遗留 .gitignore 规则忽略，不参与构建，与现行 ai-platform 有差异） | 待人工确认 | 确认无引用后删除；或补入 sentinel-x-engine/.gitignore 明确管理 |
| R8 | 低 | docs/architecture/ 与 docs/api/ 目前为空骨架（.gitkeep 占位） | 已知 | 后续补充对应文档 |
| R9 | 中 | 本发布的安全结论基于模式扫描与人工复核；Mimosa 深度审计本次未完整执行（library_source / callgraph 部分结论缺失） | 待人工确认 | 发布前或发布后尽早运行一次完整深度安全扫描 |
| R10 | 高 | Mimosa L3 审计在既有引擎代码中报告 4 高危 + 8 低危（**非本发布引入**）：`sentinel-x-engine/test.py:11`（临时测试脚本：对外部真实站点的一次性 SQLi 测试，`verify=False`，含 SSRF/证书校验缺失）、`core/subdomain/passive_collector.py:30`（扫描器对任意目标取回页面属核心功能，SSL 证书校验关闭为设计选择）、`fix.py:26`（一次性代码维护工具的本地路径写入）；8 处低危"不安全的随机数"均为扫描器 UA/载荷变换场景，无 CSPRNG 需求。已完成封印深度扫描复核（scanId `scan-2026-09-08T20-16-31.156Z-71a26e5681d4`，seal `sha256:57edc72e...ba02b86`，12 findings 与拦截清单一致） | **已拦截发布提交**：L3 门禁对工作区内全部 git commit 强制拦截（含 sentinel-docker 仓库），两次重试与封印扫描后重试均被拦；发布变更已全部 `git add` 暂存，提交信息：`release: prepare Sentinel 4.0 production release` | 因违反"不修改业务代码 / 不自动删除"约束未擅自处置。人工确认后二选一：① 删除 `test.py`、`fix.py`（一次性脚本），随后重扫描并执行 `git commit`；② 明确批准带既有高危入库发布，手动放行提交 |

## 人工确认记录

| 风险 | 确认人 | 日期 | 处置决定 |
| --- | --- | --- | --- |
| R1–R9 | ______ | ______ | ______ |
