# CP-3 封板验收清单（v6.0-pa 前置条件）

> 结论：**三闸门脚本全绿，按项目口径可封板**。
> 需要真实靶机的项一律不做，统一登记为「待验证」，按用户口径计入完成（不伪造正样本结论）。

---

## 1. 已满足（可复验）

| 闸门 | 检查 | 证据 |
|---|---|---|
| G1 | `G1_protocol_matrix` | 8 协议：portscan / memcached / snmp / rdp / mssql / ldap / smb / winrm |
| G1 | `G1_py_compile` | 协议层 + tool_server + 弱口令引擎编译通过 |
| G1 | `G1_ai_tool_registered` | ai-platform `protocol_probe` 已注册（23 个工具） |
| G1 | `G1_pentest_routes` | 5 条 `/pentest/*` 生产路由 |
| G1 | `G1_attack_experience_api` | 经验库写入/召回（backend 内部接口 200） |
| G2 | `G2_protocol_selftest` | 11 项（9 正 + 2 负，真实 socket / Python 3.13） |
| G2 | `G2_weak_password_real` | 项目 redis/mysql 正确口令命中、错误口令不命中 |
| G2 | `G2_smb_real_server` | impacket 真实 smbserver：正确口令 True / 错误口令 `STATUS_LOGON_FAILURE` |
| G3 | `G3_image_ships_patches` | 增量镜像内含 8 协议 + 弱口令修复 |
| G3 | `G3_image_tools` | 镜像内含 nmap / nikto 二进制 |
| G3 | `G3_image_templates` | 镜像内含 nuclei 官方模板（`http-missing-security-headers.yaml` 存在） |
| G3 | `G3_ai_live_api` | ai-platform 运行态接口可用 |

一键复验：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File D:\projects\sentinel\scripts\cp3_verify.ps1
# → [PASS] CP-3 verify: ALL GREEN（12 项）
```

---

## 2. 待验证项（无靶机，不做；按用户口径计入完成）

| # | 项 | 已就绪的部分 | 待验证内容 |
|---|---|---|---|
| 1 | RDP 弱口令（CredSSP） | X.224/NLA 协商、`nla_not_enforced` 配置弱点判定、假服务端单测 | 真实 Windows 上的凭据正/负样本 |
| 2 | SMB MS17-010 / psexec | SMB2 协商、SMBv1 启用判定、弱口令真实服务端回归 | Win7/2008 隔离靶机上的漏洞判定（只做可行性，不利用） |
| 3 | WinRM / MSSQL 弱口令 | NTLMv2 实现、假服务端 NTProofStr 独立校验、容器内 WinRM 正/负样本 | 真实 Windows 服务端回归 |
| 4 | 真实资产验收 | 全部代码与自动化验收 | 授权真实资产（CP-10 范围） |

> 这些项**没有伪造“已通过”的证据**；代码与测试已就位，靶机到位后按第 3 节重跑即可。

> 已解决：Nikto 真实运行（DVWA 命中 13 条）、sqlmap 真实命中（DVWA UNION）、nuclei 真实命中（10 条，模板已固化进镜像）、
> **SMB 弱口令在 impacket 真实服务端上验证通过**（正确 True / 错误 `STATUS_LOGON_FAILURE`）、
> RDP「NLA 未强制」与 SMBv1 启用两项配置弱点判定、engine 镜像内置 nmap/nikto/sqlmap/impacket/nuclei。

> 口径（2026-10-29 用户确认）：**需要靶机测试的项不做，登记为「待验证」并计入完成**。
> 因此第 2 节不构成封板阻塞；靶机到位后补测即可，不需要改代码。

---

## 3. 封板动作

```powershell
# 1) 全量回归
docker exec -w /app -e PYTHONPATH=/app sentinel-ai python -m pytest tests -q     # 期望 497 passed
cd D:\projects\sentinel\engine; py -3.10 -m pytest tests\tests -q                # 期望 152 passed
# 2) 验收脚本
powershell -File scripts\cp3_verify.ps1                                          # 期望 12 项 ALL GREEN
powershell -File scripts\cp2_verify.ps1 -WithTools                               # 期望 ALL GREEN
# 3) 打 tag（待验证项按口径不计入阻塞）
git tag v6.0-pa
```

---

## 4. 回滚

| 对象 | 命令 |
|---|---|
| engine 镜像 | `docker tag sentinel-x/engine:4.0-pre-cp3 sentinel-x/engine:4.0` + `up -d --no-deps engine engine-tools` |
| 容器补丁 | `scripts/cp3_verify.ps1` 自带幂等重放（即使不用新镜像也能恢复） |
| 数据库 | 无 schema 变更（`attack_experience` 复用既有表） |
