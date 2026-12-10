# B0-2 证据（N-45②：新环境补建 aias 用户）

| 文件 | 对应验收 | 内容 |
|---|---|---|
| `ensure-user-already-ok.log` | A0-5（老卷幂等） | 在当前已起的主栈上跑 `ensure_app_user.ps1` → `already ok`、exit 0、61 条 grant |
| `ensure-user-created-probe.log` | A0-4 的"补建路径"（非破坏性代理） | 用一次性用户 `aias_b0probe` 走 create 分支 → `created user`、61 grants / 57 可写表；跑完已 `DROP USER` |
| `ensure-user-failpath.log` | "失败必须非零、不许静默" | 错误 root 密码 → `[FAIL] cannot connect/auth`、exit 2 |
| `matrix-rules.log` | A0-6 | `python scripts/check-matrix-rules.py` → `PASS=7 FAIL=0` |

## 破坏性步骤（只在 lead 执行，本会话没有跑）

```powershell
cd D:\projects\AIAS-docker
docker compose down -v            # 清空数据卷（会毁掉验收数据）
.\deploy.ps1                      # 期望日志含：
                                  #   [deploy] 调用 .../scripts/migrate/ensure_app_user.ps1
                                  #   ensure_app_user: created user 'aias'@'%'
                                  #   [deploy] 应用账号就绪（ensure_app_user exit=0）
                                  #   aias-backend 变 healthy
cd D:\projects\AIAS
python scripts/check-matrix-rules.py     # 期望 PASS=7 FAIL=0（A0-6）
```

老卷幂等（A0-5，非破坏性）：

```powershell
cd D:\projects\AIAS-docker
.\deploy.ps1                      # 期望：ensure_app_user: already ok + 应用账号就绪（exit=0）
```
