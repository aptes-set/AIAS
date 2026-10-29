# CP-3 能力矩阵（三闸门口径 · 2026-10-29 夜 · 第八轮）

> 三闸门：G1 实现（显式能力，禁止静默跳过）｜G2 正确性（正样本 + 负样本）｜G3 可复现（镜像自带补丁 + 一键校验）
> 协议层仍以纯 Python 实现为主；镜像现同时内置 **nmap / nikto / sqlmap / impacket / pysnmp / pytds**。
> engine 镜像用 `engine/Dockerfile.patch` 增量构建：nmap 走 apt、impacket 走本地 wheel（`wheels_linux/`）、
> nikto 走 Debian snapshot 的 2.1.5 deb（`nikto.deb`），**不需要从 GitHub 下载**。
> `cp3_verify.ps1` 的 `G3_image_ships_patches` / `G3_image_tools` / `G3_image_templates` 直接校验镜像内容，
> 并含 `G2_smb_real_server`（impacket 真实 SMB 服务端）。

---

## 1. 矩阵

| 能力 | 实现 | capability | 单测 | 容器内正样本 | 容器内负样本 |
|---|---|---|---|---|---|
| 端口/服务识别 | `protocols/portscan.py`（优先 nmap `-oG`，无 nmap 时回退 TCP connect + banner） | detect | 5 | ✅ 镜像内 nmap 实测 8000/80 开放 | ✅ 空端口列表报错 |
| memcached | `protocols/memcached.py` | detect | 2 | ✅ stats version 1.6.21 | ✅ 关闭端口不报 vulnerable |
| SNMP v1/v2c | `protocols/snmp.py`（自写 BER） | detect | 2 | ✅ public 取 sysDescr | ✅ 错误 community 不命中 |
| RDP | `protocols/rdp.py`（X.224 + NLA 协商；NLA 未强制→配置弱点） | detect | 4 | ✅ CREDSSP / legacy RDP 分别判定 | ✅ 非法前缀抛错 |
| MSSQL | `protocols/mssql.py`（TDS PreLogin） | detect_only | 3 | ✅ 15.0.2000 | ✅ 非 TDS 响应报错 |
| MSSQL 弱口令 | `protocols/mssql.authenticate`（Login7 + SSPI + NTLMv2） | detect_auth | 4 | ✅ 假服务校验 NTProofStr | ✅ 错误口令 18456 |
| LDAP | `protocols/ldap.py`（匿名 bind） | detect | 3 | ✅ resultCode=0 | ✅ 49 不算漏洞 |
| SMB2 | `protocols/smb.py`（NEGOTIATE + SMBv1 探测） | detect | 6 | ✅ dialect 3.1.1；SMBv1 启用 → `weakness=smb1_enabled` | ✅ 非 SMB2 响应报错 |
| SMB 弱口令 | `protocols/smb.authenticate`（优先 impacket SMBConnection；无 impacket 时回退内置 SMB2+SPNEGO+NTLMv2） | detect_auth | 7 | ✅ impacket 真实服务端：正确口令 True | ✅ 错误口令 `STATUS_LOGON_FAILURE` |
| WinRM | `protocols/winrm.py`（HTTP Negotiate） | detect_only | 4 | ✅ 401 + Negotiate | ✅ 无 token 报错 |
| WinRM 弱口令 | `protocols/winrm.probe_auth`（NTLMv2 over HTTP） | detect_auth | 3 | ✅ 容器内认证成功 | ✅ 容器内错误口令失败 |
| Redis | `weak_password_engine._check_redis` | detect_auth | 2 | ✅ 项目 redis 命中 | ✅ 错误口令不命中 |
| MySQL | `weak_password_engine._check_mysql` | detect_auth | 2 | ✅ 项目 mysql 命中 | ✅ 错误口令不命中 |
| FTP/SSH/PostgreSQL/Telnet | `weak_password_engine` | detect_auth | 7 | 假服务 | 假服务 |
| SMB 弱口令 | `_check_smb` | **不可用** | — | — | impacket 未装；显式 skipped，不静默 |
| 攻击经验库 | `attack_experience` 写入/召回 + verifier 集成 | detect | 2 | ✅ 写成功（sha256 占位 target_hash） | ✅ 非法 result 400 |

容器内自检：`scripts/cp3_probe_selftest.py` → **11 项全 PASS**（9 正样本 + 2 负样本，真实 socket / Python 3.13），
其中 WinRM NTLM 认证成功/失败两条是容器内实测。

**真实服务端验证（SMB）**：容器 `cp2-smb` 运行 impacket `smbserver.py`（testuser / Passw0rd!），
`scripts/smb_real_check.py` 结果：正确口令 `vulnerable=True`，错误口令
`STATUS_LOGON_FAILURE` → `vulnerable=False`。这是与客户端独立的实现，强于假服务端自证。

---

## 2. 接口

```
POST /internal/tool/probe                       # engine-tools:8081
{"host":"10.0.0.5","protocols":["portscan","memcached"],
 "ports":{"memcached":11211,"portscan":[80,443,8000]},"timeout":5}
→ {"results":[...],"findings":[...],"count":1,"capability_note":"detect_only: ..."}

POST /api/internal/attack-experience            # backend（X-Internal-Token + X-User-Id）
{"attackPatternId":"sqli-error","result":"success","effectivePayloads":[...]}
GET  /api/internal/attack-experience/recall?patternId=sqli-error&limit=5
```

ai-platform：`protocol_probe` 工具已注册；`VerificationOrchestrator` 在每次判定后写经验，
下次同 pattern 召回成功经验时置信度 +0.05（写失败不阻塞验证）。

---

## 3. 待验证项（无靶机；按 2026-10-29 用户口径计入完成）

| 项 | 现状 | 待验证内容 |
|---|---|---|
| RDP 弱口令（CredSSP） | X.224/NLA 协商 + `nla_not_enforced` 弱点判定已就绪；impacket 0.13 无 `rdp_check` | 真实 Windows 凭据正/负样本 |
| SMB MS17-010 / psexec | SMBv1 启用判定已就绪；只做可行性，不做利用 | Win7/2008 隔离靶机 |
| WinRM / MSSQL 真实认证 | NTLMv2 + 假服务端 NTProofStr 校验；容器内 WinRM 正/负样本通过 | 真实 Windows 服务端回归 |

> 这些项**不伪造“已通过”证据**；代码、单测与验收脚本已就位，靶机到位后补测即可，无需改代码。
> engine 基座层升级（nuclei 模板）已通过官方 tarball 固化进镜像，不再依赖构建网络。

---

## 4. 安全边界

- Redis 写 SSH key / 主从 RCE、SMB psexec、MSSQL xp_cmdshell：**只做可行性判定，不落盘、不执行**；
- SNMP 只读 sysDescr；LDAP 只匿名 bind；密码喷洒需授权后单独启用；
- 所有探测 `capability` 显式声明，`not_implemented` / `unavailable` 不允许被当成"已检测"。
