# C3 第 2 步 · 其余 4 张表的合并方案（只出方案，不动数据）

- 编写：legacy（C3 执行子代理）· 2026-12-09 17:5x
- 基线：`v8-clean` @ `8d3dd66`，备份 `backups/aias_20261209_173914.sql.gz`，tag `pre-c3-20261209`
- 覆盖表：`http_exchange` / `ai_session` / `crawl_finding` / `crawl_page`（+ 依附的 `http_exchange_archive`、`crawl_task`）
- 不在本方案内：`attack_state` / `attack_experience`（依赖 P10 删 `app/agents`，顺序在后）、
  `task_evidence` / `task` / `engagement` / `scan_task`（现役，1 行 RESTORE 演示数据不许删）

## 通用硬约束（每张表都适用）

1. 只 `RENAME`，不 `DROP`；改名统一带日期后缀 `legacy_<table>_20261209`，保留一版观察期。
2. 任何写操作前先跑 `scripts/backup-db.ps1`，文件名写进本文对应小节。
3. 存在 `docs\evidence\acceptance\_phaseA\.global_running` 时禁止 `docker restart/build/compose up|down`。
4. 回填必须可重跑（`INSERT ... ON DUPLICATE KEY UPDATE` 或 `WHERE NOT EXISTS`），失败不影响线上读写。
5. 双写上线前必须先有「回填 + 读切换」的对照查询（旧表和新表各查一遍，逐行 diff）。

---

## 表 1 · `http_exchange`（3,425 行）+ `http_exchange_archive`（491 行）

**定位**：它自己就是新家，不是待清理的旧表。要合并的是它的两个"影子"：
`http_exchange_archive`（body 轮转旁路表）和散落在 `task_evidence.payload` 里的 exchange 引用。
本表 3,425 行里 `AUTO_INCREMENT=3435`，说明没有删除空洞以外的异常。

### 1.1 代码引用清单（真列出来）

后端（读写的全部落点）：

| 文件:行 | 角色 |
|---|---|
| `backend/src/main/java/com/sentinel/sentinel_x/entity/HttpExchange.java:10` | `@TableName("http_exchange")` |
| `backend/src/main/java/com/sentinel/sentinel_x/entity/HttpExchangeArchive.java:10` | `@TableName("http_exchange_archive")` |
| `backend/src/main/java/com/sentinel/sentinel_x/mapper/HttpExchangeMapper.java:8` | `BaseMapper<HttpExchange>` |
| `backend/src/main/java/com/sentinel/sentinel_x/mapper/HttpExchangeArchiveMapper.java:8` | `BaseMapper<HttpExchangeArchive>` |
| `backend/src/main/java/com/sentinel/sentinel_x/service/HttpExchangeService.java:8-11` | `save / getById / pageByUser` 接口 |
| `backend/src/main/java/com/sentinel/sentinel_x/service/HttpExchangeServiceImpl.java:23-50` | **写落点** `save(HttpExchangeDTO)` |
| `.../HttpExchangeServiceImpl.java:53-56` | **读落点** `getById` |
| `.../HttpExchangeServiceImpl.java:58-61` | 列表 `pageByUser` |
| `backend/src/main/java/com/sentinel/sentinel_x/controller/InternalEvidenceController.java:25-30` | `POST /api/internal/evidence/http-exchange`（Python 写入入口） |
| `.../InternalEvidenceController.java:35-36` | `GET /api/internal/evidence/http-exchange/{id}`（P5 证据原文） |
| `backend/src/main/java/com/sentinel/sentinel_x/controller/EvidenceController.java:22-34` | 用户侧列表 + 详情 |
| `backend/src/main/java/com/sentinel/sentinel_x/service/HttpExchangeArchiveService.java:29,33,34,40,46,65,74,82,88,92` | 轮转：body→archive.payload，主表置 `body_omitted=1` |
| `backend/src/main/java/com/sentinel/sentinel_x/task/HttpExchangeArchiveTask.java:14-26` | 定时任务 |
| `backend/src/main/java/com/sentinel/sentinel_x/controller/InternalArchiveController.java:16` | 手动触发归档 |
| `backend/src/main/resources/db/migration/V25__scan_task_http_exchange_drift.sql` | `authorization_ref` 等列漂移补齐 |

Python（同一张表，经内部 HTTP 走）：

| 文件:行 | 角色 |
|---|---|
| `ai-platform/app/clients/backend.py:104-116` | `write_http_exchange()` → POST，写前 `redact_exchange` 脱敏 |
| `ai-platform/app/clients/backend.py:119-127` | `get_http_exchange()` → GET，P5 证据取原文 |
| `ai-platform/app/collector/redact.py:4` | 脱敏占位符 `{{secret:ai_session:<id>:<field>}}`（与表 2 耦合点） |
| `ai-platform/app/agent/executor.py:499-501` | `evidence_get` 工具（只支持 exchangeId） |
| `ai-platform/app/collector/http_engine.py:271-272` | 响应里回填 `exchangeId` |
| `ai-platform/app/collector/browser_engine.py:563-564` | 同上（浏览器侧） |
| `ai-platform/app/collector/mutation.py:239,257` | 基线/变异请求都记 exchangeId |
| `ai-platform/app/agent/tree.py:142` | 树节点 `evidence_ref` = exchange_id |
| `ai-platform/app/agent/planner.py:81,220,234` | 规划约束：每个结论必须绑 exchangeId |
| `ai-platform/app/agent/report.py:22-64`、`learning.py:29-68`、`observation.py:15` | 报告/复盘按 exchange_id 聚合 |

### 1.2 字段映射

| 来源列 | 新家列 | 类型 / 可空 | 转换 |
|---|---|---|---|
| `http_exchange.id` | 不变 | `bigint NOT NULL` PK | 主键不动（所有 evidence_ids 都指向它） |
| `http_exchange_archive.orig_id` | `http_exchange.id` | JOIN 键 | 一一对应 |
| `http_exchange_archive.payload`（longblob, zlib） | `http_exchange.response_body` | `longtext NULL` | 解压 → UTF-8；失败保留 base64 并置 `body_truncated=1` |
| `http_exchange_archive.body_sha256` | `http_exchange.body_hash` | `varchar(80) NULL` | 回填后校验 `sha256(response_body)` |
| `http_exchange.body_omitted=1` | `body_omitted=0` | `tinyint(1) NOT NULL` | 仅在 body 成功回填时翻转 |
| `task_evidence.payload.exchangeId` | 不改（引用方） | — | 回填后做一次引用完整性校验 |

### 1.3 双写落点

- 写：`HttpExchangeServiceImpl.save` (:23-50) 是唯一写方法；`InternalEvidenceController:28` 与
  Python `clients/backend.py:111` 都收敛到这里。**双写不需要**——这里已经是单写。
- 需要双写的是"归档旁路"：`HttpExchangeArchiveService.archiveOne` (:65-88) 现在把 body 搬去
  `http_exchange_archive` 并从主表抹掉。合并后应改成 **body 留在主表 + archive 只存 hash/指针**，
  或者直接停用本表（见 1.5）。过渡期双写点：`archiveOne` 写完 archive 后**不**清空主表 body，
  用 `body_truncated/body_omitted` 标记，让 P5 读路径永远能拿到原文。

### 1.4 回填 SQL 骨架

```sql
-- 1) 预览：有多少 archive 行还能回填回主表
SELECT COUNT(*) AS backfillable
  FROM http_exchange_archive a
  JOIN http_exchange h ON h.id = a.orig_id
 WHERE h.body_omitted = 1 AND a.payload IS NOT NULL;

-- 2) 应用层回填（zlib 解压只能由应用做，SQL 里不要 attempt）
--    Java 一次性 Runner：select archive → inflate → update http_exchange
UPDATE http_exchange
   SET response_body = ?, body_omitted = 0, body_hash = ?
 WHERE id = ? AND body_omitted = 1;

-- 3) 幂等断言（回填后必须为 0）
SELECT COUNT(*) FROM http_exchange_archive a
  JOIN http_exchange h ON h.id = a.orig_id
 WHERE h.body_omitted = 1;
```

### 1.5 读切换点（P5 证据链 / 报告 / PoC 回放）

- P5 证据原文：`InternalEvidenceController:35-36` → `HttpExchangeServiceImpl.getById:53-56` → `HttpExchangeMapper`。
- Python 侧：`agent/executor.py:499-501`（`evidence_get`）→ `clients/backend.py:119-127`。
- 报告：`task/ReportFinalizerService.java:455-464`（finding → poc_id / evidence_ids 渲染）。
- PoC 回放：`task/TaskPocService.java:205-207` 先校验 finding 归属，回放用 `task_poc.request_raw`，
  证据原文另行按 `evidence_ids` 查 `http_exchange`。
- 切换动作：以上读点统一走新增门面 `EvidenceReadService`（禁 `select` 直连），
  archive 解码逻辑只在门面内发生；切换前后各跑一次 `scripts/e2e/verify_p5_report.py`。

### 1.6 风险与回滚

| 项 | 内容 |
|---|---|
| 风险 1 | 主表被误改 → 3,425 条证据链断链。**双写没做完不许动主表**（lead 原话，保留） |
| 风险 2 | `response_body` 是 `longtext`，回填 491 行 body 可能撑大表；先按 `content_length` 估算总量 |
| 风险 3 | `ck_exch_source` CHECK 限定 `engine/nuclei/sqlmap/nikto/manual/import`，回填时 `source` 不能写其它值 |
| 回滚 | `RENAME TABLE http_exchange_archive TO legacy_http_exchange_archive_20261209;` 反向一行可还原 |
| 备份 | `backups/aias_20261209_173914.sql.gz`（含两表全量） |
| tag | `pre-c3-20261209`（改动前）；改完打 `post-c3-http-exchange` |

---

## 表 2 · `ai_session`（17 行）→ `auth_session`（0 行）

**先纠正一个前提（有实测证据）**：`ai_session.encrypted_data` 与
`auth_session.cookies_enc / headers_enc` **用的是同一个加密器、同一个密钥、同一个信封格式**：

- `backend/src/main/java/com/sentinel/sentinel_x/util/ApiKeyEncryptor.java:19-78`
  → `AES/GCM/NoPadding`，base64( `iv[12] || ciphertext || tag[16]` )，密钥来自
  property `ai.config.encrypt-key` ↔ env **`AI_CONFIG_ENCRYPT_KEY`**（base64 的 32 字节）。
- `AiSessionServiceImpl.java:26,35,53,96` 用的就是它；
  `AuthSessionService.java:30,53,92-93,234-255` 用的也是它（同一 bean）。
- 实测（`scripts/check-ai-session-crypto.py`，只打印结构不打印明文）：

```
key: AI_CONFIG_ENCRYPT_KEY present, decoded bytes = 32 (expect 32)
ai_session rows: 17
  id=1    user=1 cipher_len=212 decrypt=ok keys=7 has_cookies=False has_headers=False
  id=2    user=2 cipher_len=200 decrypt=ok keys=7 has_cookies=True  has_headers=False
  ...
  id=1826 user=1 cipher_len=208 decrypt=ok keys=7 has_cookies=False has_headers=True
decrypt ok=17 fail=0
  17 x plaintext keys: autoLogin, cookies, headers, loginPayload, loginUrl, password, username
auth_session: {'n': 0, 'with_cookies': None, 'with_headers': None}
```

所以「格式不同」的准确含义是 **payload schema 不同**，不是密文解不开：
`ai_session` 一个 blob 装 7 个字段（含账号密码），`auth_session` 拆成
`cookies_enc` / `headers_enc` 两个纯 map。**禁止 `INSERT ... SELECT` 直接 COPY 的真原因**：

1. 直接把 7 字段 blob 塞进 `cookies_enc`，读方 `AuthSessionService.decryptMap`(:250-255)
   解密后得到的是整个会话对象而不是 cookies map → 静默错乱，不报错；
2. `auth_session.task_id CHAR(36) NOT NULL` + `uk_auth_session_task_label(task_id,label)`
   而 `ai_session` 没有 `task_id` 列，`label` 可空 → 必填/唯一键必然冲突；
3. `username/password/loginUrl/loginPayload` 在 `auth_session` 根本没有列，
   必须决定落到 `credential`（`CredentialServiceImpl.java:79` 同一个 encryptor）还是丢弃。

### 2.1 代码引用清单

| 文件:行 | 角色 |
|---|---|
| `backend/src/main/java/com/sentinel/sentinel_x/entity/AiSession.java:10,18` | `@TableName("ai_session")`，`encryptedData` |
| `.../mapper/AiSessionMapper.java:8` | `BaseMapper<AiSession>` |
| `.../service/AiSessionService.java:8-14` | 接口：create/update/getBySessionId/listByUser/delete/verify/getDecryptedForCall |
| `.../service/AiSessionServiceImpl.java:35,53` | **写落点**（`encryptor.encrypt(buildPlain(dto))`） |
| `.../service/AiSessionServiceImpl.java:60-64` | `getBySessionId`（user_id + session_id） |
| `.../service/AiSessionServiceImpl.java:92-100` | `getDecryptedForCall`（解密给调用方） |
| `.../service/AiSessionServiceImpl.java:102-116` | `buildPlain`：7 字段 JSON（映射依据） |
| `.../controller/AiSessionController.java:18-47` | 用户侧 CRUD |
| `.../controller/InternalAiSessionController.java:18-41` | AI 内部取会话 |
| `.../dto/AiSessionDTO.java:8` | 入参形状 |
| `.../entity/AuthSession.java:13,31` | 目标表：AES-256-GCM 密文格式说明 |
| `.../service/AuthSessionService.java:30,53,92-93,234-255` | 目标侧 encrypt/decryptMap |
| `.../util/ApiKeyEncryptor.java:19-78` | 唯一加密实现（两表共用） |
| `.../config/AiConfigKeyRotationRunner.java:25,33,48` | **密钥轮换**：`OLD_AI_CONFIG_ENCRYPT_KEY` → `ai.config.encrypt-key` |
| `backend/src/main/resources/db/migration/V1__baseline.sql:1063-1075` | `ai_session` 建表（含 `uk_ai_session_user_sid`） |
| `backend/src/main/resources/db/migration/V29__auth_session.sql:4` | 「只新建表，旧 ai_session 保留（历史端点仍在用）」 |
| `ai-platform/app/collector/redact.py:4` | 脱敏占位符命名空间 `ai_session`（会话 id 被 PoC 文本引用） |
| `ai-platform/tests/test_redact.py:140-142` | 占位符往返测试 |

### 2.2 字段映射

| `ai_session` 列 | `auth_session` 列 | 类型 / 可空 | 转换规则 |
|---|---|---|---|
| `id` BIGINT AUTO | `id` CHAR(36) | NOT NULL | 新生成 UUIDv4（旧 id 写进 `source_*`，见下） |
| `user_id` BIGINT | `user_id` BIGINT | NOT NULL | 直通 |
| `session_id` VARCHAR(128) | *无列* | — | **新增列** `source_session_id VARCHAR(128) NULL`；不塞 `label` |
| `label` VARCHAR(128) NULL | `label` VARCHAR(128) | NOT NULL | 空值兜底 `'session-'||id` |
| `role_tag` VARCHAR(64) NULL | `role_tag` VARCHAR(32) | NOT NULL dft `anonymous` | 截断 32；空 → `anonymous` |
| `encrypted_data` TEXT | `cookies_enc` + `headers_enc` MEDIUMTEXT | NULL | **解密 → 取 `.cookies` / `.headers` 两个子对象 → 各自 JSON → 重新 encrypt** |
| （blob 内 username/password） | *无列* | — | 决策项：落 `credential`（encryptor 相同）或丢弃（推荐丢弃，17 行里 8 行有密码，均为测试夹具） |
| （blob 内 loginUrl/loginPayload/autoLogin） | *无列* | — | 丢弃，或存 `credential.meta` |
| `status` VARCHAR(32) `active/expired` | `revoked_at` DATETIME(3) NULL | NULL | `expired` → `COALESCE(expires_at, update_time)`；`active` → NULL |
| `create_time` DATETIME | `created_at` DATETIME(3) | NOT NULL | 补 `.000` 毫秒 |
| `update_time` DATETIME | *无列* | — | 丢弃（或写 `source_evidence_id` 旁注） |
| `expires_at` DATETIME | `expires_at` DATETIME(3) NULL | NULL | 直通 |
| — | `task_id` CHAR(36) | **NOT NULL** | **阻断项**，见 2.3 |
| — | `source_evidence_id` CHAR(36) NULL | NULL | 可存 `ai_session:<id>`（≤36 字符，能放下 14 字符）作溯源 |

### 2.3 阻断项：`task_id` 从哪来（必须先决策）

`ai_session` 是**用户级**会话（user_id + session_id），`auth_session` 是**任务级**
（task_id + label 唯一）。三个选项：

| 选项 | 做法 | 代价 |
|---|---|---|
| A 哨兵 task | `task_id = '00000000-0000-0000-0000-000000000000'`，`label = 'ai_session:'||id` | 不动表结构，但 `uk(task_id,label)` 可容忍；缺点：出现假 task |
| B 放宽约束（推荐） | V32：`ALTER TABLE auth_session MODIFY task_id CHAR(36) NULL`，唯一键改 `(task_id,label)`（MySQL 唯一索引允许多 NULL） | 需要一次 DDL + 复核 `AuthSession` 实体与索引 |
| C 加范围列 | 新增 `scope ENUM('task','user')` + `user_session_id`，唯一键 `(scope, COALESCE(task_id,''), label)` | 最干净，改动最大 |

本方案默认走 **B**，并把 `source_session_id` 一起加进同一条 DDL。

### 2.4 双写落点

- 写：`AiSessionServiceImpl.create`(:29-45，写密文在 :35) 与 `update`(:47-57，:53)。
  两处写完 `ai_session` 后，同事务调用 `AuthSessionService` 新增的
  `upsertFromAiSession(...)`（内部走 `encrypt()` :234-248）。
- 反向（新代码只写 auth_session 时）：`AuthSessionService` 的创建路径需回写 `ai_session`，
  保持老端点 `AiSessionController` 读得到 → 一个迭代后停写。
- 密钥：两条路径都必须注入同一个 `ApiKeyEncryptor`（bean 已存在），**不许**各自 new。

### 2.5 回填（必须应用层，不能纯 SQL）

```python
# scripts/backfill-ai-session.py 骨架（一次性，可重跑）
# 1) 读旧表（明文只在内存里活着）
rows = q("SELECT id,user_id,session_id,label,role_tag,encrypted_data,status,"
         "create_time,expires_at,update_time FROM ai_session")
for r in rows:
    blob = json.loads(AESGCM(KEY).decrypt(b64(r.encrypted_data)[:12], b64(r.encrypted_data)[12:], None))
    cookies = blob.get("cookies") or {}
    headers = blob.get("headers") or {}
    new_id  = uuid4()
    q("""INSERT INTO auth_session
           (id, task_id, user_id, label, role_tag, cookies_enc, headers_enc,
            created_at, expires_at, revoked_at, source_evidence_id, source_session_id)
         VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
         ON DUPLICATE KEY UPDATE
            cookies_enc = VALUES(cookies_enc),
            headers_enc = VALUES(headers_enc),
            revoked_at  = VALUES(revoked_at)""",
      new_id, None, r.user_id, r.label or ("session-%s" % r.id), (r.role_tag or "anonymous")[:32],
      AESGCM(KEY).encrypt(b64(...)), ...)
```

`cookies_enc` 的明文必须是 **cookies map 的 JSON**（对齐 `AuthSessionService.decryptMap` :250-255），
不是整包 JSON。回填后断言：

```sql
SELECT COUNT(*) FROM auth_session WHERE source_evidence_id LIKE 'ai_session:%';  -- 期望 17
```

### 2.6 读切换

- `AiSessionServiceImpl.getBySessionId`(:60-64) → 改读 `auth_session`
  （`WHERE user_id=? AND source_session_id=?`，`revoked_at IS NULL`）。
- `getDecryptedForCall`(:92-100) → 改成 `AuthSessionService.decryptMap(cookies_enc/headers_enc)`
  后按旧形状回装 `{cookies, headers}`，**对外 JSON 形状不变**，`AiSessionController` /
  `InternalAiSessionController` 一行不改。
- 切换前后跑 `ai-platform/tests/test_redact.py` 与 P7/P8 相关 e2e（占位符 `{{secret:ai_session:<id>}}`
  里写的是**旧 id**，读切换后旧 id 仍要能解析 → 保留 `source_session_id` 映射）。

### 2.7 风险与回滚

| 项 | 内容 |
|---|---|
| 风险 1（最高） | **密钥轮换**：`AiConfigKeyRotationRunner.java:25,33` 一旦把 `ai.config.encrypt-key` 换成新值，旧密文只能用 `OLD_AI_CONFIG_ENCRYPT_KEY` 解。迁移必须在轮换窗口之外做，或把 old key 一起带上 |
| 风险 2 | 直接 COPY 密文 → 读方拿到整包 JSON 当 cookies map，静默错乱（无异常、无日志） |
| 风险 3 | `role_tag` 64→32 截断；`label` NULL→NOT NULL |
| 回滚 | `RENAME TABLE ai_session TO legacy_ai_session_20261209;`（V32 里 `DROP` 改成 `RENAME`），auth_session 侧 `DELETE WHERE source_evidence_id LIKE 'ai_session:%'` |
| 备份 | `aias_20261209_173914.sql.gz` + `mysqldump aias ai_session` 单独一份（密文原样） |
| 观察期 | 1 个迭代（≥3 天），期间两表都读得到 |

---

## 表 3 · `crawl_finding`（632 行）→ `vulnerability`（0 行）+ `vuln_evidence`（1,848 行）

**定位**：爬虫敏感信息发现（API/JS/敏感串），现在是"爬虫 tab 里的一张明细表"，
目标并进统一的漏洞主表 + 证据表，让 `/vulns` 页面和扫描报告都能看见。

### 3.1 代码引用清单

| 文件:行 | 角色 |
|---|---|
| `backend/src/main/java/com/sentinel/sentinel_x/entity/CrawlFinding.java:11` | `@TableName("crawl_finding")` |
| `.../mapper/CrawlFindingMapper.java:8` | `BaseMapper<CrawlFinding>` |
| `.../service/CrawlResultImportService.java:101-122` | **写落点** `insertFindings`（batch INSERT at :118） |
| `.../service/CrawlerQueryServiceImpl.java:26,55-63` | 读 `listFindings` |
| `.../service/CrawlerQueryServiceImpl.java:79` | 删（按 `crawl_task_id` 清空） |
| `.../controller/CrawlerController.java:40` | `GET /api/crawler/tasks/{id}/findings` |
| `.../mq/ScanTaskConsumer.java:248-250` | `CRAWL_TYPE` → `crawlResultImportService.importFromCrawlResult` |
| 目标侧 | `.../service/VulnerabilityServiceImpl.java:206-262`（`importFromScanResult`，dedup 口径 `user_id+vuln_name+description` :258-262） |
| 目标侧 | `.../service/VulnerabilityService.java:31`、`.../service/ScanVulnImportService.java:92,118,132`、`.../mq/ScanTaskConsumer.java:228,288,308` |
| 目标侧 | `.../entity/VulnEvidence.java:11`、`.../service/ScanReportServiceImpl.java:584-595`（报告证据段） |

### 3.2 字段映射

| `crawl_finding` 列 | 目标列 | 类型 / 可空 | 转换 |
|---|---|---|---|
| `id` | — | — | 不回填（新表自增）；映射关系记在 `vuln_evidence.content` 的 `src_id` |
| `crawl_task_id` | `vulnerability.task_id` | BIGINT NULL | `JOIN crawl_task c ON c.id=crawl_finding.crawl_task_id` → `c.scan_task_id` |
| — | `vulnerability.user_id` | BIGINT NULL | 旧表无 user_id，取 `crawl_task.user_id` |
| `finding_type` | `vulnerability.vuln_name` | VARCHAR(255) NULL | 前缀映射：`API`→`接口暴露`、`JS`→`JS 敏感信息`、`SENSITIVE`→`敏感信息泄露`，后接 `: <value 前 40 字符>` |
| `value` | `vulnerability.description` | TEXT | `目标: <source_url>，值: <value>`（截 200）+ 完整值落证据 |
| `source_url` | `vulnerability.evidence` | TEXT | `source_url: <url>` |
| `risk_level` | `vulnerability.level` | VARCHAR(16) NULL | 归一化到 `vulnerability` 现有取值（**需先抽样确认是中文还是大写英文**） |
| `extra` (TEXT) | `vuln_evidence.content` | LONGTEXT | `evidence_type='CRAWL_EXTRA'`，原样 JSON |
| `value` | `vuln_evidence.content` | LONGTEXT | 第二条：`evidence_type='DETAIL'`，含 url + value + 采集时间 |
| `create_time` | `vulnerability.create_time` / `vuln_evidence.create_time` | DATETIME | 直通 |
| — | `vulnerability.status` | VARCHAR(32) | 常量 `open`（需对齐现有取值） |
| — | `vuln_evidence.vuln_id` | BIGINT **NOT NULL** | 先插 vulnerability 再取 `LAST_INSERT_ID()` |

一条 `crawl_finding` → 1 行 `vulnerability` + 2 行 `vuln_evidence`（DETAIL / CRAWL_EXTRA），
632 行 → 约 632 漏洞 + 1,264 证据（现有 1,848 行是历史 AI 分析证据，不冲突）。

### 3.3 双写落点

- 主落点：`CrawlResultImportService.insertFindings`(:101-122) 的 batch INSERT 之后，
  新增 `CrawlFindingProjector.project(crawlTaskId, List<CrawlFinding>)`，
  在**同一事务**里写 `vulnerability` + `vuln_evidence`；失败只记日志、不阻断爬虫入库
  （与 `ScanTaskConsumer:242-244` 的容错口径一致）。
- 幂等：projector 先用 `VulnerabilityServiceImpl:258-262` 的 dedup 口径查一次，
  存在则只补 `vuln_evidence`。

### 3.4 回填 SQL 骨架

```sql
-- 幂等前提：vulnerability 目前没有唯一键（V1 只建了 idx_vuln_*），先加去重键
ALTER TABLE vulnerability
  ADD UNIQUE KEY uk_vuln_dedup (user_id, vuln_name, task_id);

-- 回填漏洞主体
INSERT INTO vulnerability (vuln_name, level, status, task_id, user_id, description, evidence, create_time)
SELECT CONCAT(
         CASE cf.finding_type
           WHEN 'API' THEN '接口暴露'
           WHEN 'JS'  THEN 'JS 敏感信息'
           ELSE '敏感信息泄露' END,
         ': ', LEFT(COALESCE(cf.value,''), 40))                              AS vuln_name,
       UPPER(COALESCE(cf.risk_level,'INFO'))                                 AS level,
       'open'                                                                AS status,
       ct.scan_task_id                                                       AS task_id,
       ct.user_id                                                            AS user_id,
       CONCAT('目标: ', COALESCE(cf.source_url,''), '，值: ', LEFT(COALESCE(cf.value,''),200)),
       CONCAT('source_url: ', COALESCE(cf.source_url,'')),
       COALESCE(cf.create_time, NOW())
  FROM crawl_finding cf
  JOIN crawl_task ct ON ct.id = cf.crawl_task_id
 WHERE ct.scan_task_id IS NOT NULL
ON DUPLICATE KEY UPDATE
       evidence = VALUES(evidence),
       level    = VALUES(level);

-- 回填证据（DETAIL）
INSERT INTO vuln_evidence (vuln_id, evidence_type, content, create_time)
SELECT v.id, 'DETAIL',
       JSON_OBJECT('src_id', cf.id, 'url', cf.source_url, 'value', cf.value,
                   'risk', cf.risk_level, 'collected_at', cf.create_time),
       COALESCE(cf.create_time, NOW())
  FROM crawl_finding cf
  JOIN crawl_task ct ON ct.id = cf.crawl_task_id
  JOIN vulnerability v
    ON v.task_id = ct.scan_task_id
   AND v.vuln_name = CONCAT(CASE cf.finding_type WHEN 'API' THEN '接口暴露'
                                               WHEN 'JS'  THEN 'JS 敏感信息'
                                               ELSE '敏感信息泄露' END,
                            ': ', LEFT(COALESCE(cf.value,''),40))
 WHERE NOT EXISTS (SELECT 1 FROM vuln_evidence e
                    WHERE e.vuln_id = v.id
                      AND JSON_EXTRACT(e.content,'$.src_id') = cf.id
                      AND e.evidence_type = 'DETAIL');

-- 断言：回填后的对应关系数应等于基线
SELECT COUNT(*) FROM crawl_finding;                                  -- 632
SELECT COUNT(*) FROM vulnerability;                                  -- 回填后 ≥ 632
SELECT COUNT(*) FROM vuln_evidence WHERE evidence_type='DETAIL';     -- ≥ 632
```

### 3.5 读切换

- `CrawlerController:40` → `CrawlerQueryServiceImpl.listFindings`(:55-63)：
  改成查 `vulnerability + vuln_evidence`（按 `task_id` + `vuln_name` 前缀过滤），
  返回结构保持 `CrawlFinding` DTO 形状（`finding_type/value/source_url/risk_level`）
  → 前端 `/scans/:id` 爬虫 tab 零改动（P9 契约 `SCAN-AI-RESTORE-CONTRACT.md:82`）。
- `CrawlerQueryServiceImpl:79` 的删除逻辑同步改成按 `vulnerability.task_id` 级联删
  `vuln_evidence`（先证据后主体）。

### 3.6 风险与回滚

| 项 | 内容 |
|---|---|
| 风险 1 | `risk_level` 值域未知（`INFO/LOW/HIGH` 还是中文），映射错会让 `/vulns` 级别筛选失效 → 先 `SELECT risk_level, COUNT(*) FROM crawl_finding GROUP BY 1` |
| 风险 2 | 一键入库 S2（`POST /api/vulns/import-from-scan/{id}`）会二次写 `vulnerability` → 靠 `uk_vuln_dedup` 兜 |
| 风险 3 | 加唯一键可能因存量重复失败（现表 0 行，安全；但 `task_id` 为 NULL 的行在唯一键下允许多条） |
| 回滚 | `ALTER TABLE vulnerability DROP INDEX uk_vuln_dedup;` + `DELETE FROM vuln_evidence WHERE evidence_type IN ('DETAIL','CRAWL_EXTRA')`（按 `content->>'$.src_id'` 限定） |
| 备份 | `aias_20261209_173914.sql.gz`；改名阶段再补 `mysqldump aias crawl_finding` |

---

## 表 4 · `crawl_page`（448 行）/ `crawl_task`（46 行）→ `scan_task`（1 行）+ 爬虫明细

**定位**：`crawl_task` 是"爬虫作业头"，`crawl_page` 是"逐 URL 明细"。目标是让
`scan_task`（扫描作业主表）统一承接作业头，明细单独成表（不塞 `result_json`）。

### 4.1 代码引用清单

| 文件:行 | 角色 |
|---|---|
| `backend/src/main/java/com/sentinel/sentinel_x/entity/CrawlTask.java:12` | `@TableName("crawl_task")` |
| `.../entity/CrawlPage.java:12` | `@TableName("crawl_page")` |
| `.../mapper/CrawlPageMapper.java:8` | `BaseMapper<CrawlPage>` |
| `.../service/CrawlResultImportService.java:59-70` | **写** `crawl_task`（INSERT + `LAST_INSERT_ID()`） |
| `.../service/CrawlResultImportService.java:77-98` | **写** `crawl_page`（batch INSERT at :95） |
| `.../service/CrawlerQueryServiceImpl.java:27,67-71` | 读 `listPages` |
| `.../service/CrawlerQueryServiceImpl.java:80` | 删（按 `crawl_task_id`） |
| `.../controller/CrawlerController.java:47` | `GET /api/crawler/tasks/{id}/pages` |
| `.../mq/ScanTaskConsumer.java:248-250` | 爬虫结果入口 |
| 目标侧 | `backend/src/main/java/com/sentinel/sentinel_x/entity/ScanTask.java:10`（`@TableName("scan_task")`） |
| 目标侧 | `.../service/ScanTaskServiceImpl.java:433-445`（按 `task_id` 反查漏洞，说明 `scan_task` 已是作业主表） |

### 4.2 字段映射

`crawl_task` → `scan_task`：

| `crawl_task` 列 | `scan_task` 列 | 类型 / 可空 | 转换 |
|---|---|---|---|
| `id` | *无列* | — | 新增 `source_crawl_task_id BIGINT NULL` 溯源（或塞 `options`） |
| `scan_task_id` | `id` | BIGINT | 已有 37/46 行有值；9 行 NULL → 回填时先建 `scan_task` |
| `task_name` | `task_name` | VARCHAR(128) | 直通 |
| `seed_url` VARCHAR(512) | `target` VARCHAR(255) | NULL | **截断风险**（512→255），先抽样最长值 |
| `target_domain` VARCHAR(255) | `target`（`seed_url` 为空时） | NULL | 空值兜底 |
| `max_depth` / `max_urls` | `options` TEXT(JSON) | NULL | `JSON_OBJECT('maxDepth',..,'maxUrls',..)` |
| `status` | `status` | VARCHAR(32) | 值域对齐（`FINISHED`→`success/3` 等项目现有口径，需抽样） |
| `crawled_urls/api_count/js_count/sensitive_count/elapsed_seconds` | `result_json.summary.*` | LONGTEXT | `JSON_SET` 合并，别覆盖已有 `result_json` |
| `user_id` | `user_id` | BIGINT NULL | 直通 |
| `create_time` / `finish_time` | `create_time` / `update_time` | DATETIME | 直通 |
| — | `scan_type` | VARCHAR(32) | 常量 `crawl`（`ScanTaskConsumer:248` 的 `CRAWL_TYPE`） |
| — | `asset_type` | VARCHAR(32) dft `sandbox` | 走默认 |

`crawl_page` → 新表 `scan_page`（推荐，别塞 JSON）：

| `crawl_page` 列 | `scan_page` 列 | 类型 / 可空 | 转换 |
|---|---|---|---|
| `id` | `id` | BIGINT AUTO PK | 直通（保留 id 便于回滚比对） |
| `crawl_task_id` | `scan_task_id` | BIGINT NULL | `JOIN crawl_task` → `scan_task_id` |
| `url` VARCHAR(1024) | `url` | VARCHAR(1024) | 直通 |
| `depth` | `depth` | INT NULL | 直通 |
| `status` | `http_status` | INT NULL | 改名（`status` 在新表里留给业务态） |
| `content_type` | `content_type` | VARCHAR(128) | 直通 |
| `content_length` | `content_length` | INT NULL | 直通 |
| `title` | `title` | VARCHAR(512) | 直通 |
| `elapsed` DECIMAL(10,3) | `elapsed_ms` | INT NULL | `ROUND(elapsed*1000)` |
| `create_time` | `created_at` | DATETIME | 直通 |

### 4.3 双写落点

- `CrawlResultImportService.importFromCrawlResult`：`insertCrawlTask`(:59-70) 之后同事务
  写 `scan_task`（拿 `LAST_INSERT_ID` 回填 `crawl_task.scan_task_id`）；
  `insertPages`(:77-98) 的 batch 同时写 `scan_page`。
- 现有 `crawl_task.scan_task_id` 已经是外键语义，双写只是补"作业头"，
  不引入新概念；失败只记日志（同 `:71-74` 的容错）。

### 4.4 回填 SQL 骨架

```sql
-- 0) 新表（V32，幂等）
CREATE TABLE IF NOT EXISTS scan_page (
  id BIGINT NOT NULL AUTO_INCREMENT,
  scan_task_id BIGINT NULL,
  url VARCHAR(1024) NULL,
  depth INT NULL,
  http_status INT NULL,
  content_type VARCHAR(128) NULL,
  content_length INT NULL,
  title VARCHAR(512) NULL,
  elapsed_ms INT NULL,
  created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  KEY idx_scan_page_task (scan_task_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 1) 给还没挂 scan_task 的 crawl_task 补作业头（9 行）
INSERT INTO scan_task (task_name, target, scan_type, status, user_id, result_json, create_time, update_time)
SELECT ct.task_name, LEFT(COALESCE(ct.seed_url, ct.target_domain), 255), 'crawl', ct.status,
       ct.user_id,
       JSON_OBJECT('sourceCrawlTaskId', ct.id,
                   'summary', JSON_OBJECT('crawledUrls', ct.crawled_urls,
                                          'api', ct.api_count, 'js', ct.js_count,
                                          'sensitive', ct.sensitive_count,
                                          'elapsedSeconds', ct.elapsed_seconds)),
       ct.create_time, COALESCE(ct.finish_time, ct.create_time)
  FROM crawl_task ct
 WHERE ct.scan_task_id IS NULL;

UPDATE crawl_task ct
  JOIN scan_task st ON st.result_json ->> '$.sourceCrawlTaskId' = ct.id
   SET ct.scan_task_id = st.id
 WHERE ct.scan_task_id IS NULL;

-- 2) 明细回填
INSERT INTO scan_page (id, scan_task_id, url, depth, http_status, content_type,
                       content_length, title, elapsed_ms, created_at)
SELECT p.id, ct.scan_task_id, p.url, p.depth, p.status, p.content_type,
       p.content_length, p.title, ROUND(p.elapsed*1000), p.create_time
  FROM crawl_page p
  JOIN crawl_task ct ON ct.id = p.crawl_task_id
 WHERE ct.scan_task_id IS NOT NULL
ON DUPLICATE KEY UPDATE
       scan_task_id = VALUES(scan_task_id), url = VALUES(url),
       http_status = VALUES(http_status), title = VALUES(title);

-- 3) 断言
SELECT (SELECT COUNT(*) FROM crawl_page)                                AS old_pages,   -- 448
       (SELECT COUNT(*) FROM scan_page)                                 AS new_pages,
       (SELECT COUNT(*) FROM crawl_task WHERE scan_task_id IS NULL)     AS orphan_tasks; -- 期望 0
```

### 4.5 读切换

- `CrawlerController:47` → `CrawlerQueryServiceImpl.listPages`(:67-71)：改查 `scan_page`，
  返回结构保持 `CrawlPage` 形状（`status` 由 `http_status` 回装）。
- 爬虫 tab 的作业头读 `scan_task`（`scan_type='crawl'`），`GET /api/crawler/tasks/{id}`
  用 `id = scan_task.id`；前端 `/scans/:id` 只认 `scan_task.id`，不需要知道 `crawl_task`。
- 切换期两个接口都保留，用开关（配置项）灰度。

### 4.6 风险与回滚

| 项 | 内容 |
|---|---|
| 风险 1 | **回填会新增 45 行 `scan_task`**（现有仅 1 行 RESTORE 演示数据），`/scans` 列表会突然变长 → 回填的 `scan_type='crawl'`，列表默认过滤或打标签；**那 1 行演示数据不许删** |
| 风险 2 | `seed_url` 512→255 截断，`target_domain` 兜底顺序要先抽样确认 |
| 风险 3 | `status` 值域（`FINISHED` vs `success`）不一致会让前端进度条误判 |
| 回滚 | `RENAME TABLE crawl_page TO legacy_crawl_page_20261209, crawl_task TO legacy_crawl_task_20261209;`（同一句原子执行）；`scan_page` 直接 `DROP`（回填副本，可重建） |
| 备份 | `aias_20261209_173914.sql.gz`；改名阶段另存 `mysqldump aias crawl_task crawl_page` |

---

## 排期建议（本批之后）

1. **先做表 2（ai_session）**：目标表 0 行，风险面最小，且能顺手验证 `ApiKeyEncryptor` 迁移链路。
2. **再做表 4（crawl_*）**：纯明细搬迁，读切换只影响爬虫 tab。
3. **表 3（crawl_finding）** 跟在表 4 后：依赖 `scan_task_id` 回填完成。
4. **表 1（http_exchange）最后**：它是 P5 证据链主表，必须先完成"读门面 + 双写"再谈 archive 合并。
5. `attack_state` / `attack_experience`（267 / 1,842）等 P10 删 `app/agents` 之后再排。

## 附录 · 本批未处理的表

| 表 | 行数 | 处置 |
|---|---|---|
| `attack_state` | 267 | 依赖 P10 删 `app/agents`（`ai-platform/app/agents/*` 仍在使用），顺序在后 |
| `attack_experience` | 1,842 | 同上；经验库还要迁进 Qdrant 或 `knowledge_contribution` |
| `task_evidence` / `task` / `engagement` | 1 / 0 / 1 | 现役 P4 表，不合并 |
| `scan_task` | 1 | RESTORE 演示数据，**禁止删** |
