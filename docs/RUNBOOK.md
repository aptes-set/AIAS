# 可复用命令（RUNBOOK）

> 每次要跑命令先来这里抄，别凭记忆。所有命令都在 `D:\projects\AIAS` 下执行，除非另注 `cwd`。

## 起栈 / 停栈

```powershell
cd D:\projects\AIAS-docker
docker compose up -d
docker compose -f docker-compose.browser.yml up -d
docker ps --format "{{.Names}}\t{{.Status}}"
```

## 跑门禁（唯一权威 = acceptance.ps1；参数是 `-Stage`，不是 `-Only`）

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\acceptance.ps1 -Stage GLOBAL
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\acceptance.ps1 -Stage AUTHZ
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\acceptance.ps1 -Stage LAB-IDOR
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\acceptance.ps1 -Stage LAB-PH
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\acceptance.ps1 -Stage LAB-RL
# 多个 stage 用 -File 方式，逗号分隔
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\acceptance.ps1 -Stage P7,P12B,P12C,P12D
```

证据落在 `docs/evidence/acceptance/<STAGE>-<timestamp>.json`（无 BOM UTF-8）。

## 靶场（进程内起，端口固定；被占会显式报 LabPortError）

```text
18181  labs/idor             LAB_MODE=safe
18182  labs/idor             LAB_MODE=vuln
18191  labs/placeholder      三步 token/session/flag
18192  labs/ratelimit        429 -> captcha
18201  labs/business         业务逻辑三缺陷（Phase 3）
18202  labs/phar             phar 上传/触发（Phase 3）
18203  labs/cmdi             命令注入回显/盲型（Phase 3）
18082  aias-backend（已被占用，不要抢）
```

单跑某个靶场验收：

```powershell
python scripts\e2e\verify_authz.py --case 2
python scripts\e2e\verify_lab_idor.py --all
python scripts\e2e\verify_lab_placeholder.py --all
python scripts\e2e\verify_lab_ratelimit.py --all
```

## 查主库 / 事件（G-06 要求 task=0，scan_task=1 是 RESTORE 演示数据）

```powershell
docker exec aias-mysql mysql -uroot -plocal_root_123 -N -B -e "SELECT COUNT(*) FROM aias.task; SELECT COUNT(*) FROM aias.scan_task;"
docker exec aias-mysql mysql -uroot -plocal_root_123 -N -B -e "SELECT type,LENGTH(payload),seq FROM aias.task_event WHERE task_id='<id>' ORDER BY seq;"
```

## 清任务（必须走三步法 R6：预检 COUNT → 落盘证据 → 才执行）

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\db-safe-delete.ps1 -Table task -Where "1=1" -Preview
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\db-safe-delete.ps1 -Table task -Where "1=1" -ExpectCount <N> -Execute
```

## 测试

```powershell
cd D:\projects\AIAS\ai-platform; python -m pytest tests\test_authz_compare.py -q --no-header
cd D:\projects\AIAS\ai-platform; python -m pytest -q --no-header          # G-04，很慢，conftest 有全局文件锁会排队
cd D:\projects\AIAS\backend; powershell -NoProfile -ExecutionPolicy Bypass -File ..\scripts\with-mvn-lock.ps1 -B test
cd D:\projects\AIAS\frontend; npm test
cd D:\projects\AIAS\frontend; npm run build
```

## 容器内跑 python（PYTHONPATH 必须给）

```powershell
docker exec -w /app -e PYTHONPATH=/app aias-ai python scripts/e2e/audit_code_selfcheck.py
```

## 矩阵规则（改 matrix.json 后必跑）

```powershell
python scripts\check-matrix-rules.py
```

规则要点：L3/L4 必须是产品路径命令；每个 L3+ 阶段至少一条负向用例；cmd 必须有 expect；
`expect.contains` 只允许 ASCII；命令里不许 `;` `&&` `||`。

## 红线自证（每个 Phase 结束）

```powershell
git diff --stat <phase-起点>..HEAD -- ai-platform/app/runtime/models.py ai-platform/app/runtime/compile_args.py ai-platform/app/runtime/arg_hints.py ai-platform/app/runtime/tool_router.py ai-platform/app/runtime/spec.py
```

期望：空。

## 提交（中文 commit message 写文件再 -F）

```powershell
# 写 docs/_commitmsg.txt 后
git add -A
git commit -F docs\_commitmsg.txt
git push
```
