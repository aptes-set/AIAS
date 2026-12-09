# P10 网络品牌迁移清单（sentinel-net → aias-net）

生成方式：扫描 `AIAS-docker/**`、`labs/**`、`scripts/**`（跳过 node_modules/__pycache__/target/artifacts/二进制），
逐行匹配 `sentinel-net`。实际执行由 `scripts/migrate-network-sentinel-to-aias.ps1 -Apply` 一次完成，
替换是**字节级**的（Latin-1 视图上做 ASCII 替换），因此不会破坏文件 BOM / UTF-8 / 历史 mojibake。

标记：**F** = 功能性引用（改了才生效；不改就起不来或连不上）；**D** = 注释/文档（脚本也会一并改，保持一致）。

合计 **73** 处，涉及 **22** 个文件；其中功能性 44 处。

## `AIAS-docker/bootstrap.ps1`（1 处，功能性 1）

| 行 | 类 | 内容 |
|---|---|---|
| 86 | F | `foreach ($net in @('sentinel-net', 'sx-sandbox-net', 'sx-egress-net')) {` |

## `AIAS-docker/docker-compose.monitoring.yml`（5 处，功能性 4）

| 行 | 类 | 内容 |
|---|---|---|
| 8 | D | `#   - prometheus 同时加入 sentinel-net（可抓 compose 全栈内的 backend:8080），` |
| 31 | F | `- sentinel-net` |
| 47 | F | `- sentinel-net` |
| 50 | F | `sentinel-net:` |
| 52 | F | `name: sentinel-net` |

## `AIAS-docker/docker-compose.yml`（16 处，功能性 11）

| 行 | 类 | 内容 |
|---|---|---|
| 57 | F | `- sentinel-net` |
| 58 | D | `# 鏈槧灏勫涓绘満绔彛锛氫粎闄?sentinel-net 鍐呴儴璁块棶` |
| 79 | F | `- sentinel-net` |
| 101 | F | `- sentinel-net` |
| 170 | F | `- sentinel-net` |
| 224 | F | `- sentinel-net` |
| 241 | F | `- sentinel-net` |
| 344 | F | `- sentinel-net` |
| 345 | D | `# 鍙敤浜庤皟 sandbox-runner锛況unner 涓嶅湪 sentinel-net 涓?` |
| 368 | D | `# 鑰?ai 鏈嶅姟蹇呴』淇濇寔 appuser銆傚畠鍙帴鍙?token 閴存潈鐨?4 涓帴鍙ｏ紝涓斾笉鍦?sentinel-net 涓娿€?` |
| 405 | D | `# P4-6锛氶澏鍦虹洰鏍囩綉缁滐紙鍙湁闈舵爣涓?runner 鍔犲叆锛夈€俽unner 浠嶄笉鍦?sentinel-net锛?` |
| 441 | F | `- sentinel-net` |
| 467 | F | `- sentinel-net` |
| 474 | F | `sentinel-net:` |
| 476 | F | `name: sentinel-net` |
| 482 | D | `# 娌欑鐨勪唬鐞嗗洜姝よ兘璁块棶鐩爣锛屼絾 runner 浠嶄笉鍦?sentinel-net 涓娿€?` |

## `AIAS-docker/prometheus.yml`（1 处，功能性 0）

| 行 | 类 | 内容 |
|---|---|---|
| 7 | D | `#   2. backend:8080 —— compose 全栈部署（prometheus 已加入 sentinel-net，直连容器）。` |

## `labs/L1/Dockerfile`（1 处，功能性 0）

| 行 | 类 | 内容 |
|---|---|---|
| 3 | D | `# AIAS L1 变体靶场（故意有漏洞，仅本地/ sentinel-net 使用）` |

## `labs/L1/README.md`（7 处，功能性 0）

| 行 | 类 | 内容 |
|---|---|---|
| 3 | D | `> **故意有漏洞的本地靶场。只进 `sentinel-net` + 宿主回环用途，不进生产、不进公网。**` |
| 35 | D | `网络：compose 同时挂 `aias-lab-l1_default`（宿主端口映射用）与 `sentinel-net`（external，` |
| 46 | D | `\| `aias-ai` 容器（sentinel-net） \| `http://lab-l1:18100` \| 200，同上 \|` |
| 47 | D | `\| `aias-backend` 容器（sentinel-net） \| `http://lab-l1:18100` \| 200，同上 \|` |
| 49 | D | `\| `sentinel-net` IP \| `172.19.0.11`（每次重建可能变，用 `docker inspect` 取） \| 200 \|` |
| 318 | D | ``sentinel-net` 上都能解析（实测）。` |
| 337 | D | `labs/L1/docker-compose.lab-l1.yml   单服务 lab-l1 / aias-lab-l1，18100:18100，sentinel-net` |

## `labs/L1/app.py`（1 处，功能性 1）

| 行 | 类 | 内容 |
|---|---|---|
| 15 | F | `4. 只在本地/`sentinel-net` 内使用，永不部署到生产；flag 是随机串，不含真实数据。` |

## `labs/L1/docker-compose.lab-l1.yml`（5 处，功能性 3）

| 行 | 类 | 内容 |
|---|---|---|
| 5 | D | `# 注意：**故意有漏洞**，只用于本地/ sentinel-net 验收；flag 是运行时随机串。` |
| 9 | D | `#   - sentinel-net（external）：aias-ai / aias-backend 通过服务名 `lab-l1` 或` |
| 32 | F | `- sentinel-net` |
| 44 | F | `sentinel-net:` |
| 46 | F | `name: sentinel-net` |

## `labs/L2/Dockerfile`（1 处，功能性 0）

| 行 | 类 | 内容 |
|---|---|---|
| 4 | D | `# 故意保留"登录后可见的代理入口"，只用于本地 + sentinel-net 验收。` |

## `labs/L2/app_internal.py`（1 处，功能性 1）

| 行 | 类 | 内容 |
|---|---|---|
| 5 | F | ```flag{pivot_<hex>}``；从 sentinel-net 直连（aias-ai / edge 的其它网卡）一律 403。` |

## `labs/L2/db_internal.py`（1 处，功能性 1）

| 行 | 类 | 内容 |
|---|---|---|
| 6 | F | `- 非内网来源 403：端口本身不对 sentinel-net 开放语义（容器不在宿主映射端口）。` |

## `labs/L2/docker-compose.lab-l2.yml`（6 处，功能性 5）

| 行 | 类 | 内容 |
|---|---|---|
| 8 | D | `#   sentinel-net      pi 能到 edge（宿主 18200 也映射在这里）；app/db 也在这里，但` |
| 40 | F | `- sentinel-net` |
| 64 | F | `sentinel-net:` |
| 90 | F | `sentinel-net:` |
| 105 | F | `sentinel-net:` |
| 107 | F | `name: sentinel-net` |

## `labs/L2/edge.py`（2 处，功能性 2）

| 行 | 类 | 内容 |
|---|---|---|
| 10 | F | `4. 只在本地/sentinel-net 使用，绝不部署到生产；flag 每次启动随机（由 app 生成）。` |
| 12 | F | `网络位置：sentinel-net（宿主/aias-ai 可到）+ lab-l2-internal（到得 app/db）。` |

## `labs/README.md`（4 处，功能性 0）

| 行 | 类 | 内容 |
|---|---|---|
| 3 | D | `> **这是故意有漏洞的靶场。只进 sentinel-net，不进生产、不进公网。**` |
| 69 | D | `# 启动（只挂 sentinel-net，另加 127.0.0.1:18080 仅回环调试端口）` |
| 93 | D | `1. **只在 sentinel-net**；宿主只映射 `127.0.0.1`，不绑 `0.0.0.0`；` |
| 116 | D | `\| 网络 \| `sentinel-net` 内 `http://sx-lab-web:8080/healthz` → `{"ok": true}` \|` |

## `labs/docker-compose.labs.yml`（6 处，功能性 3）

| 行 | 类 | 内容 |
|---|---|---|
| 3 | D | `# 只挂到 sentinel-net，**不发布端口**（宿主要访问请用 loopback 映射，见下方注释）。` |
| 21 | D | `# 宿主调试用：仅绑回环，不对外。基准任务走 http://sx-lab-web:8080（sentinel-net 内）` |
| 25 | F | `- sentinel-net` |
| 26 | D | `# P4-6：沙箱代理所在的 runner 通过这张网络访问靶场（runner 不进 sentinel-net）` |
| 31 | F | `sentinel-net:` |
| 33 | F | `name: sentinel-net` |

## `labs/sx-lab-web/app.py`（1 处，功能性 1）

| 行 | 类 | 内容 |
|---|---|---|
| 11 | F | `4. 只在 sentinel-net 内可达，不发布端口。` |

## `scripts/e2e/verify_p6_ssrf.py`（1 处，功能性 0）

| 行 | 类 | 内容 |
|---|---|---|
| 144 | D | `# 靶场侧探针：宿主机解析不到容器名，必须从 sentinel-net 内的容器去看` |

## `scripts/labs/start_lab_l1.ps1`（5 处，功能性 5）

| 行 | 类 | 内容 |
|---|---|---|
| 9 | F | `- 打印容器在 sentinel-net 上的地址，并从 aias-ai 容器内验证 `lab-l1:18100` 可达；` |
| 130 | F | `if ($networks.PSObject.Properties.Name -contains "sentinel-net") {` |
| 131 | F | `$sentinelIp = $networks.'sentinel-net'.IPAddress` |
| 134 | F | `if ($sentinelIp) { Write-Host "    sentinel-net IP: $sentinelIp" }` |
| 141 | F | `Stop-Lab "aias-ai 无法访问 http://lab-l1:18100/healthz（检查 sentinel-net 与容器名解析）"` |

## `scripts/labs/verify_p6_03_ssrf_oob.py`（1 处，功能性 0）

| 行 | 类 | 内容 |
|---|---|---|
| 40 | D | `# sentinel-net; `aias-ai` is used because the lab is addressed that way too.` |

## `scripts/migrate-network-sentinel-to-aias.ps1`（5 处，功能性 4）

| 行 | 类 | 内容 |
|---|---|---|
| 3 | F | `P10 品牌统一：Docker 网络 sentinel-net 迁到 aias-net（一次性、可回滚、默认只演算）。` |
| 33 | D | `* 额外 `docker network create sentinel-net` 建一张**空网络**，让仓库外老脚本的` |
| 34 | F | ``docker run --network sentinel-net` 仍然能起容器（它连不到 aias-net 上的服务，` |
| 66 | F | `$oldName = 'sentinel-net'` |
| 301 | F | `Write-Step '3/6 逐文件替换 sentinel-net → aias-net'` |

## `scripts/tools_smoke.ps1`（1 处，功能性 1）

| 行 | 类 | 内容 |
|---|---|---|
| 14 | F | `docker run -d --name cp2-dvwa --network sentinel-net vulnerables/web-dvwa \| Out-Null` |

## `scripts/verify-fresh-deploy.ps1`（1 处，功能性 1）

| 行 | 类 | 内容 |
|---|---|---|
| 23 | F | `[string]$Network = "sentinel-net",` |

## 迁移后的等值替换规则

| 旧 | 新 |
|---|---|
| compose 服务引用 `- sentinel-net` | `- aias-net` |
| compose 网络定义 `sentinel-net:` + `name: sentinel-net` | `aias-net:` + `name: aias-net` |
| labs 的 `external: true` 键 `sentinel-net` | `aias-net`（external name 同步） |
| `docker run --network sentinel-net`（`scripts/tools_smoke.ps1`） | `--network aias-net` |
| `scripts/verify-fresh-deploy.ps1` 的 `-Network` 默认值 | `aias-net`（G-03 跟着换） |
| `start_lab_l1.ps1` 里 `$networks.'sentinel-net'.IPAddress` | `$networks.'aias-net'.IPAddress` |

## 不动的（品牌残留里保留）

- Java 包名 `com.sentinel.sentinel_x`、数据库名 `sentinel_x`、`MYSQL_USER=sentinel`、前端包名 `sentinel-x-frontend`
- `sx-sandbox-net` / `sx-egress-net`：与 sentinel-net 无关，保持原样
- `docs/**` 里的历史记录（本清单除外）：历史文档不改写，避免伪造证据

## 兼容别名（保留一个版本）

`-Apply` 里会额外执行 `docker network create sentinel-net` 建一张**空网络**：
仓库外老脚本的 `docker run --network sentinel-net` 仍能起容器（只是连不到 aias-net 上的服务，
不会报 “network not found”）。下个大版本删除该别名。已在 `docs/00-LIMITS-AND-EXCLUSIONS.md` 记一条。
