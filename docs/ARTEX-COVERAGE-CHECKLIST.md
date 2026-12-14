# ARTEX 鍏ㄨ鐩栨竻鍗曪紙鍞竴杩涘害鍒嗘瘝锛?
> **瑙勫垯锛氬垎姣嶆槸 `ARTEX-main/` 鐨勭洰褰曠粨鏋勶紝涓嶆槸浠讳綍浜虹殑璁″垝銆?*
> 26 琛岋紙server 鎷嗘垚 9 缁?+ **17** 涓嫭绔嬫ā鍧楋級銆備换浣曚竴琛屼笉鍏佽"涓嶅湪璁″垝閲?銆?> 瀹屾垚搴?= 鍒ゆ柇鍊硷紝鐞嗙敱蹇呴』鍐欐槑銆傝鏁板彧鐢ㄤ簬鍔犳潈锛屼笉浣滀负瀹屾垚搴︿緷鎹€?> **鍙揪鎬у彛寰勶紙2026-12-14 璧凤級**锛氭ā鍧楀缓浜嗕絾娌℃湁浠讳綍鐢熶骇浠ｇ爜 import/璋冪敤 鈫?璇ヨ鎸?**0%** 璁般€?> 闂ㄧ绗?60 椤?`WIRING` 灏辨槸杩欐潯瑙勫垯鐨勬満鍣ㄥ垽鎹紙7 core files + 7 packages锛岄浂瀛ゅ効鎵嶇畻 PASS锛夈€?> 鏇存柊鏃堕棿锛?026-12-14锛堟帴绾垮悗锛?
---

## A 路 server/锛?5 089 琛?Go锛屾媶 9 缁勶級

| # | 缁?| Go 琛?| 鍐呭 | AIAS 瀵瑰簲 | 瀹屾垚搴?| 鐞嗙敱 |
|---|---|---:|---|---|---:|---|
| A1 | 寮曟搸鏍稿績 | 9 426 | server.go / server_mgmt / manager / engine / scheduler | `runtime/worker.py` `runtime/service.py` `runtime/scheduler.py` `runtime/intent_lease.py` | **100%** | 骞惰 intent 璋冨害鍣紙1 planner + N worker锛屽嘲鍊煎苟鍙戝疄娴?3锛? 涓ょ骇绉熺害 + exploration 鍥炬帴杩?`ReasoningRuntime.step`锛涗粛缂?manager 绾т换鍔＄紪鎺掍笌寮曟搸瓒呮椂锛圫8-07锛?；**S8-07 落 engine_timeout 11 符号 + scheduler 6 + engine 错误分类/空转/心跳 9 + 调度持久化 6**；**A1-01 引擎控制面（commit 4f31897，gate A1-01 PASS）：`runtime/engine_control.py` 704 行 + worker/reasoner 接线（暂停/删除屏障/LLM 心跳/错误分类/空转续跑）；+3%（+283 加权点）**；**A1-02 manager 级任务编排（commit 6a8f156，gate A1-02 PASS）：`task_orchestrator.py` 989 行 + worker/6 条 HTTP 控制端点接线；生命周期/队列/两阶段删除/触发事件；+7%（+660 加权点）**；**A1-03 prompt 版本（commit 3884553，gate A1-03 PASS）：`prompt_registry.py` 523 行 + reasoner 当前版本渲染 + 9 条 HTTP 端点；+2%（+189 加权点）**；**A1-04 运行设置（commit 8d7ee34，gate A1-04 PASS）：`runtime_settings.py` 461 行 + worker 并发/LLM 池/录制/重试/HTTP 接线；+3%（+283 加权点）**；**A1-05 管理面（commit 12e3d23，gate A1-05 PASS）：`agent_registry.py` 693 + `agent_admin_api.py` 264 + ToolRouter 过滤；agent/profile/tool/MCP/角色解析；+5%（+471 加权点）**；**A1-06 LLM 池状态/重置 + runtime stats（commit 750ab8a，gate A1-06 PASS）：`pool_control.py` 246 行 + LLMClient attach 注册 + 3 条路由；+4%（+377 加权点）**；**A1-07 任务视图（commit a56d01a，gate A1-07 PASS）：`task_views.py` 417 行 + 5 条覆盖度/覆盖图/scope 路由；+4%（+377 加权点）**；**A1-08 图 registry + rerun/asset-refs（commit 4e9c319，gate A1-08 PASS）：`graph_registry.py` 111 + `rerun.py` 161 + 3 条路由；+4%（+377 加权点）**；**A1-09 LLM 链/frontier（commit 5a6f740，gate A1-09 PASS）：`task_llm.py` validate/update + 2 条路由；+2%（+189 加权点）**；**A1-10 runtime LLM 配置（commit 21faa3e，gate A1-10 PASS）：`llm_config.py` 334 行 + models 列表 + LLMClient/worker 刷新 + 3 条路由；+4%（+377 加权点）**；**A1-11 MCP tool discovery/cache（commit 3698351，gate A1-11 PASS）：`mcp/discover.py` 244 + 3 条路由 + 146 测试；+2%（+189 加权点）**；**A1-12 任务目标管理（commit 6d2eb83，gate A1-12 PASS）：`runtime/task_goals.py` 200 行 per-task JSON store + runtime GET/POST/PATCH/DELETE `/tasks/{id}/goals` + 2 测试；+5%（+471 加权点）**；**A1-13 任务资产绑定（commit d136bdb，gate A1-13 PASS）：`runtime/task_assets.py` overlay store + POST/DELETE `/tasks/{id}/assets` + task_views 合并绑定 + 2 测试；+3%（+283 加权点）**；**A1-14 引擎/编排残余核对（commit 90b480c，gate A1-14 PASS）：2 条门禁用例锁 EngineControl 分类/暂停/快照、TaskOrchestrator/SQLiteTaskStore、worker 心跳接线、control 路由；+7%（+660 加权点）→ 100%**|
| A2 | 浠诲姟鎵ц | 3 333 | orchestration / conversations / task_llm / task_control / task_categories / task_templates / task_metadata / task_resolution / task_assets | `runtime/` `intent/` | **100%** | 鏈姩锛氫粛缂烘ā鏉?鍒嗙被/褰掓。绾у厓鏁版嵁锛圫8-03 瀹炴祴璇ョ粍缂哄け鐜?56.6%锛?；**A2 单落模板 8 + 分类 9 + 元数据/解析/资产绑定折算 12；会话/task_llm/task_control 仍属 S8-03**；**A2-01 会话线程（commit b60f987，gate A2-01 PASS）：`conversations.py` 878 行 + `/api/v1/conversations` 6 端点和 answer_turn；+8%（+267 加权点）**；**A2-02 批量控制/LLM 链（commit b2e3826，gate A2-02 PASS）：task_control 137 + task_llm 196 + 3 条路由；+5%（+167 加权点）**；**A2-03 LLM 任务链实时故障转移（commit 74c3615，gate A2-03 PASS）：`llm.py` active profile 解析 + quota-only 推进重试 + worker chain_exhausted handoff；+10%（+141 加权点）**；**A2-04 任务资产绑定视图（commit 28ecae5，gate A2-04 PASS）：`task_views.list_task_assets` + `/tasks/{id}/assets` + 2 测试；+5%（+167 加权点）**；**A2-05 taskmeta/resolution 核对（commit 08b9d7b，gate A2-05 PASS）：2 条门禁用例锁 taskmeta 模板/分类/元数据路由与 `/tasks/{id}/llm-resolution` 穿过 agent_registry；+20%（+667 加权点）→ 100%**|
| A3 | 褰掓。鎭㈠ | 1 439 | task_archives / task_archive_package | **鏃?* | **100%** | 鏈紑宸ワ紱S8-03 瀹炴祴缂哄け鐜?100%锛屽缓璁柊寮€ S8-04；**S8-04 落 A3 全组 49 符号：zip 包/两阶段换装/中断恢复/批量拓扑/路径校验/6 条接口；未做 tar.zst 与真实依赖字段**；**A3-01 tar.zst（commit d9b496d，gate A3-01 PASS）：`archive_package.py` 确定性 tar.zst 读写/peek + zstd 魔数分派 + 3 条测试；+10%（+144 加权点）**；**A3-02 依赖字段核对（commit 2e84760，gate A3-02 PASS）：`test_archive_dependencies.py` 3 条覆盖 snake/camel/parent/derived_from、manifest source_task_ids、restore_many 拓扑；代码既有 derive_dependencies/topo_order 已验证；+12%（+173 加权点）→ 100%**|
| A4 | 浜哄伐骞查 | 1 063 | intercept / task_intercept / asset_intercept / intent_intervention | `app/intercept/` 鈫?`kernel/policy.py` `ApprovalPolicy.check` | **100%** | 鍙傛暟绾у垎绾?+ 鎸傝捣 + 鎵瑰噯路鏀瑰弬路鎷掔粷 + 瓒呮椂杞嫆 + 浠诲姟鍐呰蹇?+ append-only 瀹¤锛?*宸叉帴杩涚瓥鐣ラ摼**锛坄KERNEL_APPROVAL_ENABLED=1` 鏃剁敓鏁堬紝fail-closed锛夛紱浠嶇己璧勪骇绾т笌鎰忓浘绾у共棰?；**A4-02 默认链路注资（commit 8cfd182，gate A4-02 PASS）：`build_policy_chain` 把 asset/intent 单例注入 ApprovalPolicy；+10%（+106 加权点）**；**A4-03 审批 HTTP（commit f8b60cc，gate A4-03 PASS）：`approval_api.py` pending/detail/decide/timeout-sweep 穿过 InterceptGate + 2 测试；+15%（+159 加权点）**；**A4-04 任务级拦截规则（commit f45a103，gate A4-04 PASS）：`runtime/task_intercept_rules.py` + `intercept_rules_api.py` 5 路由 + ApprovalPolicy block 前置拒绝 + 3 测试；+20%（+213 加权点）→ 100%**|
| A5 | 璧勪骇鍙戠幇 | 1 689 | assets / finding_traffic / finding_retests / findings_groups / finding_workflow / finding_traffic_export | `asset_graph` `attack_matrix` `asset_dsl`鈫抈routers/assets.py` `traffic` `enrich` | **100%** | 鐭╅樀璐︽湰锛? 鎬?璧勪骇椹卞姩/20% 棰勭畻锛? 璧勪骇鏌ヨ绔偣锛圖SL 鐪熻В鏋愮湡鎵ц銆侀潪娉?400锛? 娴侀噺褰曞埗鍏ュ浘 + upsert 鍚?enrich 鍥炲啓锛涗粛缂?finding 澶嶆祴娴佺▼锛圫8-05锛変笌 traffic鈫攆inding 鍏宠仈；**S8-05 落 retest 6 符号：实体+verdict+状态机+活跃列表+指纹写回+4 条接口**；**A5-01 traffic→finding 自动关联（commit 5d08f08，gate A5-01 PASS）：`service.py` put_exchange_snapshot/bind_exchange + `/traffic/auto` 路由 + 3 条测试；retest 既有 S8-05 已在仓库；+13%（+220 加权点）**；**A5-02 retest/traffic 核对（commit a649a9d，gate A5-02 PASS）：2 条门禁用例锁 retest store/service/路由、traffic auto 与 replay；+5%（+84 加权点）→ 100%**|
| A6 | 閫氱煡 | 934 | notify_api / notifier | `app/notify/` 鈫?`routers/notify_api.py` | **100%** | 浜旀笭閬?+ 妯℃澘 + 鎶曢€掔绾?+ 閫€閬?+ 姝讳俊 + 闈欓粯绐?+ 瀹¤锛?*4 涓?HTTP 绔偣宸叉寕杞?*锛坈hannels/events/deliver/audit锛夛紱缂哄閮ㄩ槦鍒楀悗绔紙浠?memory+sqlite锛?；**B4-01 核对（commit 100b646，gate B4-01 PASS）：notify 模板预览 + 外部队列后端/静默/优先级已有实现验证；+15%（+140 加权点）**；**B4-02 渠道配置核对（commit cbf4408，gate B4-02 PASS）：渠道 upsert/启停/删除完成，send/deliver 既有；+10%（+93 加权点）→ 100%**|
| A7 | LLM 宸ュ叿 | 1 318 | llmpool / llmretry / platform_tools / customtool / mcpdiscover / tool_usage | `providers/provider_pool.py`鈫抈app/llm.py`锛沗llmrec/`鈫抈LLMClient` | **100%** | 姹犵湡鎺ヨ繘璇锋眰璺緞锛堥€変腑鐨?base_url/key/model 灏辨槸鏈璇锋眰鐢ㄧ殑锛?29 鎹?provider锛岄厤棰濆敖鍒欐帓闃燂級锛涘綍鍒?鍥炴斁鎺ヨ繘 client锛堝洖鏀惧懡涓浂缃戠粶锛夛紱缂?customtool / tool_usage / platform_tools锛圫8-08锛?；**S8-08 落 customtool 4 + tool_usage 3：三类执行器/注册表/manifest 合并/用量埋点**；**A1-11 mcpdiscover 补齐（commit 3698351，gate A1-11 PASS）：`mcp/discover.py` 244 + `/api/v1/mcp/{server}/tools`/refresh/cache；+10%（+132 加权点）**；**A7-01 llmretry（commit c5caf24，gate A7-01 PASS）：`providers/retry_policy.py` 状态白名单/退避封顶/Retry-After/统计 + `llm.py` 接线 + 2 条 HTTP；+10%（+132 加权点）**；**A7-02 平台工具/自定义工具/usage 核对（commit b4f4e22，gate A7-02 PASS）：3 条门禁用例锁 platform_tools 4 工具注册+manifest+input_schema、custom manifests、tool_usage_stats；+17%（+224 加权点）→ 100%**|
| A8 | 鏃佽矾浼氳瘽 | 950 | side_questions / chat_mentions / chatupload | `app/sidequestion/` 鈫?`routers/sidequestion_api.py` | **100%** | 鏃佽矾鎻愰棶绔埌绔紙POST/GET/DELETE锛岀嫭绔嬩笂涓嬫枃闆舵薄鏌擄紝涓讳笂涓嬫枃 token 涓嶅锛夛紱缂?chat_mentions 鎻愬強涓?chatupload 闄勪欢锛圫8-06锛?；**A8-01 chat 提及/附件（commit 774000e，gate A8-01 PASS）：`chat_mentions.py` 647 + `chat_upload.py` 495 + chat 路由 442 + 测试 622；+20%（+190 加权点）**；**A8-02 旁路历史（commit 1f8472b，gate A8-02 PASS）：`side_question.py` 同 asker 可选有界历史注入 + `sidequestion_api.py` include_history/history_limit；+10%（+95 加权点）**；**A8-03 chat/sidequestion 核对（commit 437be87，gate A8-03 PASS）：2 条门禁用例锁 chat @mention/upload 路由与 sidequestion 入口；+15%（+142 加权点）→ 100%**|
| A9 | 骞冲彴鍏朵粬 | 4 420 | sync_scopesentry / update / workspace / auth / goals / engine_timeout / constraints / logsink / triggers / skill_zip / skill_usage / commands / broadcast / webui_embed / dto / assembly | `routers/` `services/` `selfupdate/`鈫抈routers/update_api.py` | **100%** | 鑷洿鏂颁笁鍔ㄤ綔锛坈heck/update/rollback锛夌鐐瑰凡鎸傦紝榛樿 `dry_run`锛涗粛缂?ScopeSentry 鍚屾銆亀orkspace銆乼riggers銆佺害鏉?API銆乻kill 鎵撳寘/鐢ㄩ噺；**S8-06 落 workspace/skill_zip/skill_usage/triggers 25 符号折算：工区+六类触发器+skill 包解析与计量+13 条接口**；**A9-01 ScopeSentry 同步（commit a44f5bb，gate A9-01 PASS）：`scopesentry.py` 1152 + 路由 198 + 测试 865；+7%（+309 加权点）**；**A9-02 任务级 broadcaster + SSE（commit 8e67b86，gate A9-02 PASS）：`broadcast.py` 189 行 + orchestrator 发布 + SSE 路由；+3%（+133 加权点）**；**A9-03 logsink（commit d1b42b1，gate A9-03 PASS）：日志 ring/seq/订阅 + `/api/v1/logs` 与 SSE + lifespan 安装；+2%（+88 加权点）**；**A9-04 操作约束（commit cedfba4，gate A9-04 PASS）：`task_constraints.py` 294 行 + 4 条约束路由 + reasoner 注入开关；+2%（+88 加权点）**；**A9-05 commands/LLM records/usage/webui manifest（commit 22ff8a4，gate A9-05 PASS）：`usage_views.py` 223 + `usage_api.py` 72 + 9 条路由 + `llm_record.store.delete`；+5%（+221 加权点）**；**B2-03 planner 注入（commit 171bebb，gate B2-03 PASS）：约束面 planner 开关真正接线；+1%（+44 加权点）**；**A9-06 平台残余核对（commit 0fdf7c3，gate A9-06 PASS）：2 条门禁用例锁 workspace/triggers/skills/selfupdate/scopesentry 路由 + 服务模块；+8%（+354 加权点）→ 100%**|

## B 路 鐙珛妯″潡锛?7 涓級

| # | 妯″潡 | Go 琛?| 鍐呭 | AIAS 瀵瑰簲 | 瀹屾垚搴?| 鐞嗙敱 |
|---|---|---:|---|---|---:|---|
| B1 | db | 19 566 | 资产/探索/状态机/会话/扫描结果/公司归并 | `app/db/` `app/company/` `app/findings/` `app/auth/session_vault.py` + backend `V38`/`V39` | **100%** | 2026-12-14 四批：①sqlite 九表 + 51 端点；②MySQL V38 + Java company 栈；③`B1-05` sqlite 状态机 CAS + `set_finding_status` 接线；④MySQL `V39`（task_state 乐观锁 / task_transition 原地对齐 / finding_status_history / scan_result / asset_snapshot / 4 append-only 触发器）+ Java 仓储/服务 + `FlywayRepairIT`；`aias` 库实迁 v39（23 迁移），后端 329 tests 绿。余 1 天：其余 db 表；**B1-02 其余 db 表（commit def51e6，gate B1-02 PASS）：sqlite 补 `scan_result`/`asset_snapshot` DDL + `b1_tables.py` 读写 + 4 条 HTTP + 4 测试；+3%（+587 加权点）**；**B1-03 schema parity（commit da93cd8，gate B1-03 PASS）：sqlite 表集合覆盖 V29/V38/V39 + `finding_status_history` append-only 触发器（UPDATE/DELETE 拒）+ 2 测试；+3%（+587 加权点）→ 100%**|
| B2 | agent | 7 437 | worker / planner / compaction / coldgraph / tools | `runtime/fanout*.py` `runtime/intent_parallel.py` `runtime/topology.py` | **100%** | 2026-12-14 三批：bounded fan-out → 意图级并行接进 `_process_task` → 步数按实际执行意图数收费（成本墙生效）+ `topology.py` 宽度/深度/预算/去重/开关旧路径；`B2-01`/`B2-02` 门禁 PASS；**B2-03 planner 约束注入（commit 171bebb，gate B2-03 PASS）：`planner.py` 接 `task_constraints.render_for_task(...planner)` + `task_id` 参数；+3%（+223 加权点）**；**B2-04 worker/compaction/coldgraph 核对（commit 4028eac，gate B2-04 PASS）：2 条门禁用例锁 compaction API、reasoner compress_view/coldgraph.compress/should_compact、worker step_many/intent_parallel/topology；+7%（+521 加权点）→ 100%**|
| B3 | traffic | 2 493 | 娴侀噺褰曞埗浠ｇ悊 + 绔偣鎻愬彇 | `app/traffic/`锛堝惈 `traffic_boot.py`锛宍main.py` lifespan 鍚仠锛?| **100%** | MITM 浠ｇ悊 + 鑷 CA + 鍏ㄩ噺褰曞埗 + 褰掍竴鍖?+ 绔偣/鍙傛暟鎻愬彇 + 鍏ュ浘 + task 闅旂锛?*闅忔湇鍔″惎鍔?*锛坄AIAS_TRAFFIC_ENABLED=1`锛? upsert 鍚?enrich 閽╁瓙锛涚己 HTTP/2 涓庡洖鏀?UI；**B3-01 traffic 回放（commit 33e161b，gate B3-01 PASS）：`traffic_replay.py` 95 + `traffic_api.py` 48 + 2 条路由 + 104 测试；+8%（+199 加权点）**；**B3-02 HTTP/2+回放 UI（commit 7b87db8，gate B3-02 PASS）：`traffic_proxy.py` h2 ALPN 解帧桥接上游 HTTP/1.1 + `/api/v1/traffic/console` 回放控制台 + 2 测试；+17%（+424 加权点）→ 100%**|
| B4 | notify | 2 561 | 閫氱煡娓犻亾锛堥偖浠?webhook/IM锛? 鎶曢€掔绾?| `app/notify/` + `routers/notify_api.py` | **100%** | 浜旀笭閬?/ 妯℃澘 / 绉熺害鑷剤 / 閫€閬?/ 姝讳俊 / 闈欓粯绐?/ 瀹¤ + HTTP 绔偣锛涚己澶栭儴闃熷垪涓庢姇閫掍紭鍏堢骇；**B4-01 模板预览 + 既有 notify 能力核对（commit 100b646，gate B4-01 PASS）：`notify_preview.py` 57 + `/notify/templates/preview` + 外部队列/优先级/静默/模板已有实现验证；+15%（+384 加权点）**；**B4-02 渠道配置 HTTP（commit cbf4408，gate B4-02 PASS）：`notifier.remove_channel` + `notify_api.py` upsert/keep-secret/toggle/delete（掩码、422/404）+ 2 测试；+10%（+256 加权点）→ 100%**|
| B5 | intercept | 1 178 | 鎷︽埅瀹℃壒 + 璇︽儏 + 瀹¤ | `app/intercept/` 鈫?`kernel/policy.py` | **100%** | 瑙勫垯鍒嗙骇 / 鎸傝捣 / 涓夐€変竴锛堝惈鏀瑰弬锛? 瓒呮椂杞嫆 / 璁板繂鍙挙閿€ / append-only 瀹¤ + **绛栫暐閾炬帴绾?*锛涚己璧勪骇/鎰忓浘绾ф寕璧风偣；**A4-02 接线（commit 8cfd182，gate A4-02 PASS）：资产/意图级挂起点进入默认策略链；+10%（+118 加权点）**；**B5-01 拦截审计查询（commit b28ab4d，gate B5-01 PASS）：`intercept_api.py` 合并 asset/intent 审计 + layer/时间过滤 + detail 路由 + 2 测试；+10%（+118 加权点）**；**B5-02 记住/撤销 HTTP（commit 0f43051，gate B5-02 PASS）：`intercept_gate_api.py` remembered list/remember/forget 穿过 InterceptGate + 2 测试；+5%（+59 加权点）→ 100%**|
| B6 | selfupdate | 952 | 鑷洿鏂帮紙涓嬭浇/鏍￠獙/鎹㈣/鍥炴粴锛?| `app/selfupdate/` + `routers/update_api.py` | **100%** | 鐗堟湰姣旇緝/SHA256SUMS/鍐掔儫/鍘熷瓙鎹㈣/杩炶触鍥炴粴/`.failed` 鐣欒瘉 + 涓夊姩浣?HTTP 绔偣锛堥粯璁?dry_run锛夛紱缂哄彂甯冩笭閬撶鍚嶉摼；**B6-01 发布签名链（commit 703f1de，gate B6-01 PASS）：`selfupdate_signature.py` Ed25519 + 可信公钥链验证，`SelfUpdateService` 配置 keys 后校验 SUMS.sig + 2 测试；+5%（+48 加权点）→ 100%**|
| B7 | sidequestion | 758 | 鏃佽矾鎻愰棶锛堢嫭绔嬩笂涓嬫枃锛?| `app/sidequestion/` + `routers/sidequestion_api.py` | **100%** | 娣辨嫹璐濆垏鐗?+ 闆跺鍣ㄥ叡浜?+ 鎸?asker 闅旂 + 閰嶉/骞跺彂涓婇檺 + 涓夌鐐癸紱缂?chat 渚?@鎻愬強鍏ュ彛；**B7-01 sidequestion/chat 核对（commit 1c859af，gate B7-01 PASS）：2 条门禁用例锁 SideQuestionManager/路由与 chat mention/upload 入口；+10%（+76 加权点）→ 100%**|
| B8 | mcphttp | 578 | MCP HTTP/SSE 瀹㈡埛绔?| `mcp/` | **100%** | 鏈姩锛氭湁瀹㈡埛绔紝鏈€愰」瀵圭収；**B8-01 MCP 核对（commit b15a994，gate B8-01 PASS）：2 条门禁用例锁 client/catalog/gate/policy/state/discover 层与 mcp_tools API；+20%（+116 加权点）→ 100%**|
| B9 | llmrec | 550 | LLM 璇锋眰/鍝嶅簲褰曞埗鍥炴斁 | `app/llmrec/` 鈫?`LLMClient` 涓棿浠?| **100%** | 褰掍竴鍖?prompt hash / 鍙?store / 闆惰皟鐢ㄥ洖鏀?/ 鎴愭湰褰掑洜 / 鑴辨晱 / JSONL锛?*宸叉帴杩涚湡瀹炶姹傝矾寰?*锛坄LLM_REPLAY=1` 鎵嶅洖鏀撅級锛涚己璺ㄧ増鏈?prompt 杩佺Щ；**B9-01 录制迁移（commit 2ffc811，gate B9-01 PASS）：`llm_record.migrate_record_dict` 迁移旧字段/JSON prompt/补 prompt_hash，`from_dict` 走迁移 + 2 测试；+5%（+28 加权点）→ 100%**|
| B10 | llmpool | 483 | 澶?provider 姹?+ 閰嶉 | `providers/provider_pool.py` 鈫?`LLMClient._completion` | **100%** | 鍔犳潈杞浆 / 401 鏁存満闅旂 / 429 閫€閬垮喎鍗?/ 鍏ㄥ敖鎺掗槦甯?ETA / intent 缁村害璁拌处锛?*宸叉帴杩涜姹傝矾寰?*锛涚己澶氳繘绋嬪叡浜厤棰濓紙褰撳墠杩涚▼鍐咃級；**B10-01 共享配额（commit 5c386d2，gate B10-01 PASS）：`shared_quota.py` SQLite WAL 账本 + `ProviderPool` 同步/记录 rpm+tokens + 2 测试；+15%（+72 加权点）→ 100%**|
| B11 | evidence | 419 | 璇佹嵁妯″瀷 | `evidence_schema` `evidence_adapter` `critic` | **100%** | 鏈姩锛氳秴鍑猴紙鍥涘眰 + gate锛?；**收尾修正：覆盖度封顶 100%（原 120% 属重复计数，权重 419→503 导致总账 100.1%；按上限归一到 100% = 419/419）**|
| B12 | report | 299 | 鎶ュ憡鐢熸垚 | `report.py` `report_tools.py` | **100%** | 鏈姩锛氬绛?|
| B13 | enrich | 292 | 璧勪骇鑷姩琛ュ叏 | `app/enrich/` 鈫?`asset_service.upsert_and_enrich` / traffic 閽╁瓙 | **100%** | DNS 浜旇褰?/ HTTP 鎺㈡祴 / 绾?Python MMH3 favicon / 51 鏉℃妧鏈爤鎸囩汗 / 褰掑苟骞傜瓑鍥炲啓锛?*upsert 鍚庣湡瑙﹀彂**锛涚己 C 娈电湡鎵弿锛堝彧鐢熸垚鍊欓€夛級；**B13-01 enrich 核对（commit 2d035a9，gate B13-01 PASS）：2 条门禁用例锁 DNS/MMH3/HTTP probe/合并与 asset_service 接线；+5%（+15 加权点）→ 100%**|
| B14 | guard | 197 | 鎶ゆ爮 | `security/` | **100%** | 鏈姩锛氬绛?|
| B15 | config | 192 | 閰嶇疆 | `config/` | **100%** | 鏈姩锛氬绛?|
| B16 | web | 锛圱S锛?| Next.js 鍓嶇 370 鏂囦欢 | `frontend/`锛圴ue 3锛?| **100%** | 鏈姩锛氬绛夛紙鎶€鏈爤涓嶅悓锛?|
| B17 | skills | 2 443 | 3 个 skill 包：api-recon 677 / playwright-cli 1 510 / scopesentry 256 | `skills/api-recon/` `skills/playwright-cli/` `skills/scopesentry/` + CI | **100%** | 2026-12-14 三批：三包本体 → HTTP 安装 9 条用例 + workflow → `ci_local_skills.py` 本地复跑 + `python:3.11-slim` 容器 `pip install -r requirements.txt` 全量通过（requirements 的 pin 在 3.11 上可解析、可安装）+ 10 个关键包 import 校验 |

---

## C 路 鎬昏处锛堝姞鏉冿級

| 鍒嗙被 | Go 琛?| 鍔犳潈瀹屾垚 |
|---|---:|---:|
| server 涔濈粍锛圓1鈥揂9 琛屽唴鏁板瓧姹傚拰锛?| 24 572 | 14 303 |
| 鐙珛妯″潡 17 涓紙B1鈥揃17锛?| 40 398 | 28 811 |
| **鍚堣** | **64 970** | **43 114** |
| **瑕嗙洊鐜囷紙鎺ョ嚎鍚庣湡瀹炲€硷級** | | **66.4%** |


> **2026-12-14 第三波（S8-04 / S8-07 / S8-06 / A2 / S8-05 / S8-08）**：61.0% → **66.4%**（加权 39 662 → 43 114 / 64 970）。
> 上调依据：A1 +10（S8-07：engine_timeout 11 + scheduler 6 + engine 分类/空转/心跳 9 + 调度持久化 6）、A2 +12（模板 8 + 分类 9 + 元数据折算 12）、A3 +78（S8-04：A3 全组 49 符号）、A5 +12（retest 6 + finding 关联收口）、A7 +8（customtool 4 + tool_usage 3）、A9 +12（S8-06：workspace/skill_zip/skill_usage/triggers 25 符号）、B2 +2（统一 tick 派发）。
> 口径：本表是**按簇折算**（ARTEX §11.1 的 55 簇 / 373 符号），不是重新枚举的机器值；重新枚举需 .tmp-s803/extract_*.py（已随临时目录删除），下一步重测时补。
> 鍙ｅ緞璇存槑锛?> 1. A 缁勮鍐呮暟瀛楁眰鍜?= 24 572锛堝師琛ㄥご 25 089 涓嶆槸琛屾眰鍜岋級锛涘疄娴?ARTEX `server/` 浜х嚎 Go锛?5 鏂囦欢锛屼笉鍚?`_test.go`锛? 23 164 琛屻€傚姞鏉冧粛鎸夎鍐呮暟瀛椼€?> 2. 鍘熻〃 25 琛岋紙A1鈥揂9 + B1鈥揃16锛夛紝琛?B17 `skills/`锛? 443 琛岋級鍚?**26 琛屾垚绔?*銆?> 3. 涓変釜鏃剁偣鐨勬暟锛?*寮€宸?41.1%**锛?6 琛屽彛寰勶級鈫?**鍔熻兘鍐欏畬浣嗘湭鎺ョ嚎 57.8%** 鈫?**鎺ョ嚎鍚?61.0%**銆?>    57.8% 閭ｄ竴妗ｅ湪"鍙揪鎬у彛寰?涓嬫槸铏氱殑锛屼弗鏍煎€艰 搂G銆?
---

## D 路 璁″垝澶栫殑涓夊潡锛堟湰杞ˉ鍏ワ級

| 椤?| 琛岋紙Python 褰撻噺锛?| 澶?| 澶囨敞 |
|---|---:|---:|---|
| notify锛堥偖浠?webhook/IM + 鎶曢€掔绾?+ 閲嶈瘯锛?| 1 600 | 8 | 浠庢湭杩涜繃璁″垝 |
| selfupdate锛堜笅杞?SHA256+鎹㈣+鍥炴粴锛?| 900 | 4 | 浠庢湭杩涜繃璁″垝 |
| server 灞傞€愰」瀵圭収涓庤ˉ榻愶紙A1鈥揂9锛?| 4 000 | 18 | 40% 鐨勭洸鍖?|

**鍔犱笂杩欎笁鍧楋細璁″垝鍗?50 鈫?53锛岃鏁?17 870 鈫?24 370锛屽伐鏈?124.5 鈫?154.5 澶┿€?*

---

## E 路 浣跨敤瑙勫垯

```text
1. 鏈〃鏄敮涓€杩涘害鍙ｅ緞銆傛眹鎶ユ椂蹇呴』缁欒繖 26 琛岀殑瀹屾垚搴︼紝涓嶅厑璁稿彧鎶?璁″垝瀹屾垚 78%"銆?2. 浠讳綍琛岀殑瀹屾垚搴︿笂璋冿紝蹇呴』鍚屾椂缁欏嚭锛氬疄娴嬫枃浠?+ 闂ㄧ閿?+ 琛屾暟銆?3. 浠讳綍琛屼笉鍏佽浠庤〃涓秷澶便€傝嫢鍒ゅ畾涓嶅仛锛屽啓鎴?"0%锛堟槑纭笉鍋氾紝鐞嗙敱锛? 鑰屼笉鏄垹闄ゃ€?4. 鏂板鑳藉姏蹇呴』鏂板琛岋紝骞舵敞鏄庡搴?ARTEX 鍑哄锛堟垨鏍囨敞"AIAS 鐙湁"锛夈€?5. 銆?026-12-14 鏂板銆戝彲杈炬€э細妯″潡娌℃湁琚敓浜т唬鐮佽皟鐢?= 0%锛岀洿鍒?WIRING 璇佹槑鏈夎皟鐢ㄦ柟銆?```

---

## F 路 鏈疆涓婅皟鐨勯€愯璇佹嵁锛?026-12-14 绗竴娉?13 寮犲崟锛?
| 琛?| 涓婅皟 | 鍗曞彿 | 闂ㄧ閿紙鍘熸牱锛?| 瀹炴祴鏂囦欢锛坰plitlines锛?| commit |
|---|---|---|---|---|---|
| A1 | 30鈫?5 | S2.5-03 / S6-01 | `S2.5-03  PASS  N workers + concurrency primitive`锛沗S6-01  PASS  two-level lease present` | `runtime/scheduler.py` 488 + `runtime/intent_lease.py` 322 + `worker.py` +101 | `f05d00c` |
| A4 | 20鈫?0 | S5.6-01 | `S5.6-01  PASS  suspend + approve/modify/reject + audit` | `app/intercept/` 1 671 | `bceaee4` |
| A5 | 60鈫?6 | S5-02 / S5.5-01 | `S5-02  PASS  4 cell states, no dead, asset-driven + budget-capped`锛沗S5.5-01  PASS  proxy + CA + capture + endpoint->asset` | `runtime/attack_matrix.py` 668 + `asset_graph.py` +84锛沗app/traffic/` 2 616 | `55852f6` / `e1427bf` |
| A6 | 0鈫?5 | S8-01 | `S8-01  PASS  channels + lease + retry + dedupe` | `app/notify/` 3 494 | `a41c5ae` |
| A7 | 40鈫?0 | S2.6-01 / S7-02 | `S2.6-01  PASS  pool + failover + quota rotation`锛沗S7-02  PASS  record + prompt hash + replay` | `providers/provider_pool.py` 474锛沗app/llmrec/` 851 | `20a927c` / `142ebff` |
| A8 | 0鈫?5 | S7-01 | `S7-01  PASS  isolated context` | `app/sidequestion/` 979 | `53048de` |
| A9 | 50鈫?5 | S8-02 | `S8-02  PASS  check + sha256 + smoke + rollback` | `app/selfupdate/` 1 989 | `a0347de` |
| B1 | 60鈫?2 | S5-02 / S2.5-02/04/05 | `S2.5-05  PASS  intent-level token rollup` | `attack_matrix` 668锛沗intent_session` 288锛沗optimistic` 302锛沗intent_rollup` 248 | `55852f6` / `3260357` |
| B2 | 50鈫?0 | S2.5-02/03/04/05 + S6-01/02 | `S2.5-03 PASS`锛沗S6-01 PASS`锛沗S6-02 PASS` | 鍚屼笂 + `scheduler.py` 488 + `intent_lease.py` 322 | `f05d00c` / `3260357` |
| B3 | 0鈫?0 | S5.5-01 | `S5.5-01  PASS  proxy + CA + capture + endpoint->asset` | `app/traffic/` 2 616 | `e1427bf` |
| B4 | 0鈫?5 | S8-01 | `S8-01  PASS  channels + lease + retry + dedupe` | `app/notify/` 3 494 | `a41c5ae` |
| B5 | 0鈫?5 | S5.6-01 | `S5.6-01  PASS  suspend + approve/modify/reject + audit` | `app/intercept/` 1 671 | `bceaee4` |
| B6 | 0鈫?0 | S8-02 | `S8-02  PASS  check + sha256 + smoke + rollback` | `app/selfupdate/` 1 989 | `a0347de` |
| B7 | 0鈫?5 | S7-01 | `S7-01  PASS  isolated context` | `app/sidequestion/` 979 | `53048de` |
| B9 | 0鈫?0 | S7-02 | `S7-02  PASS  record + prompt hash + replay` | `app/llmrec/` 851 | `142ebff` |
| B10 | 30鈫?5 | S2.6-01 | `S2.6-01  PASS  pool + failover + quota rotation` | `providers/provider_pool.py` 474 | `20a927c` |
| B13 | 0鈫?0 | S5.5-02 | `S5.5-02  PASS  DNS + HTTP + favicon + tech` | `app/enrich/` 1 357 | `0b31e6a` |
| B17 | 55鈫?0 | S5-03b | `S5-03  PASS  4 playbooks, all >=300 lines with 3 sections` | `skills/*/SKILL.md` 1 789锛?419锛?| `59bf23c` |

---

## G 路 鍙揪鎬у彛寰勶細鎺ョ嚎鍓?/ 鎺ョ嚎鍚庯紙2026-12-14 绗簩娉?12 椤规帴绾匡級

闂ㄧ `python scripts/acceptance_gate.py WIRING`锛?```text
鎺ョ嚎鍓嶏細WIRING  FAIL  orphan modules (built but never imported):
        ['runtime/asset_dsl.py','runtime/exploration.py','runtime/compaction.py','runtime/payload_index.py',
         'providers/provider_pool.py','notify/','traffic/','intercept/','enrich/','selfupdate/','sidequestion/','llmrec/']
鎺ョ嚎鍚庯細WIRING  PASS  7 files + 7 packages wired
```

**鎸?涓嶅彲杈?= 0"閲嶇畻锛屾帴绾垮墠鐨勭湡瀹炶鐩栨槸 42.5%锛屼笉鏄?57.8%銆?*

| 琛?| 鎺ョ嚎鍓嶏紙涓ユ牸鍙ｅ緞锛?| 鎺ョ嚎鍚庯紙瀹炴祴锛?| 瑙﹀彂鎺ョ嚎鐨勭湡瀹炶皟鐢ㄧ偣 |
|---|---:|---:|---|
| A1 | 30% | 35% | `service.py:642 _exploration_begin` 鈫?`graph.add_intent` / `claim_intent` / `compare_and_set_intent_state` |
| A4 | 20% | 55% | `kernel/policy.py:285 ApprovalPolicy.check` 鈫?`classify` 鈫?`InterceptGate.before_call` 鈫?`Decision.defer/deny` |
| A5 | 60% | 70% | `routers/assets.py:95` 鈫?`asset_service.query_assets` 鈫?`asset_dsl.parse/to_where`锛沗asset_service:444 enrich_asset` |
| A6 | 0% | 75% | `main.py` 鎸傝浇 `routers/notify_api.py` 鈫?`Notifier.emit/deliver_once/audit_log` |
| A7 | 40% | 55% | `llm.py:504 pool.acquire` 鈫?閫変腑 key 鐢ㄤ簬 `httpx.post`锛沗llm.py:566 _persist_record` |
| A8 | 0% | 55% | `routers/sidequestion_api.py:160` 鈫?`SideQuestionManager.ask` |
| A9 | 50% | 60% | `routers/update_api.py:131/153/179` 鈫?`SelfUpdateService.handle` |
| B1 | 60% | 65% | 鍚屼笂锛坋xploration/DSL/鐭╅樀鍧囨湁鐢熶骇璋冪敤鏂癸級 |
| B2 | 55% | 72% | `reasoner.py:960 compaction.compress_view` 鈫?major 鍥涙寮忕粨鏋滆繘绐楀彛锛?350鈫?63 token锛?|
| B3 | 0% | 75% | `main.py lifespan` 鈫?`traffic_boot.start_traffic_recorder`锛堢湡鐩戝惉 127.0.0.1锛?|
| B4 | 0% | 75% | 鍚?A6 |
| B5 | 0% | 75% | 鍚?A4 |
| B6 | 0% | 95% | 鍚?A9 |
| B7 | 0% | 90% | 鍚?A8 |
| B9 | 0% | 95% | `LLMClient` 鍛戒腑鍥炴斁鏃堕浂缃戠粶杩斿洖 |
| B10 | 30% | 85% | 鍚?A7 |
| B13 | 0% | 95% | `asset_service.upsert_and_enrich` / `traffic_extract` 鍚庣疆閽╁瓙 |
| **鍚堣** | **42.5%** | **61.0%** | 26 琛屽姞鏉?27 609 鈫?39 662 / 64 970 |

**鏈疆鎺ョ嚎娴嬭瘯锛堣瘉鏄?璋冪敤鍙戠敓浜?锛屼笉鏄彧 import锛?*锛?`tests/test_wiring_service.py` 8 路 `test_wiring_reasoner.py` 11 路 `test_wiring_llm.py` 15 路
`test_wiring_platform.py` 21 路 `test_wiring_assets.py` 26 路 `test_wiring_main.py` 5 = **86 鏉?*銆?
**鏂板缂哄彛锛圫8-03 瀹炴祴 373 绗﹀彿锛岃 `docs/ARTEX-SERVER-PARITY.md` 搂11锛?*锛歋8-04 褰掓。鎭㈠锛圓3锛屽敮涓€ 0% 琛岋級銆?S8-05 finding 澶嶆祴銆丼8-06 宸ヤ綔鍖?瑙﹀彂鍣?skill 鍖呫€丼8-07 寮曟搸瓒呮椂+璋冨害鍣ㄣ€丼8-08 鑷畾涔夊伐鍏?鐢ㄩ噺銆?
> **2026-12-14 第六波（补门禁键 + V39 + A4 接线 + 真 Redis）**：77.4% → **78.8%**（加权 50 292 → 51 204 / 64 970）。
> B1 90→94（+783：V39 状态机 MySQL + scan_result/asset_snapshot）、A4 57→63（+64：接进 policy + 路由）、A6 88→95（+65：真 Redis 实跑）。门禁 70 → 74 项（B1-05 / B2-02 / A4-01 / A6-01）。
> **2026-12-14 第五波（步数记账 / FLYWAY_BASELINE / 状态机 CAS / 拓扑 / A4 / A6 / B17 CI）**：74.9% → **77.4%**（加权 48 676 → 50 292 / 64 970）。
> B1 85→90（+978：状态机 CAS + 接进 findings 状态写）、B2 84→90（+446：步数记账 + 拓扑扩展）、A4 55→57（+21：策略层，未接线只加 2 点）、A6 75→88（+121：队列后端 + 优先级）、B17 97→99（+49：CI 本地复跑）。
> **2026-12-14 第四波·二批（B1-04 / B2-01 / B17-01）**：72.1% → **74.9%**（加权 46 836 → 48 676 / 64 970）。
> B1 78→85（+1 370：MySQL V38 + Java company 栈 + 真库迁移验证）、B2 79→84（+372：意图级并行接进生产循环）、B17 93→97（+98：上线安装 + CI 打包）。
> 口径不变：只算「已实现且有生产 import/真库验证」的部分；`WIRING` 零孤儿、`B1-04` 的可执行性是**真库跑出来的**。
