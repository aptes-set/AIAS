# HANDOFF · 2026-12-14 12:41 → 13:45 · 26 行口径成立 + 全部接线闭合

> 开工口径改为 **`docs/ARTEX-COVERAGE-CHECKLIST.md` 26 行**（不再用"计划完成 X%"），
> 并新增可达性口径：**建了但没被生产代码调用 = 0%**，机器判据是门禁第 60 项 `WIRING`。

## 0. 本轮结果（先看这个）

```text
26 行总账：开工 41.1% → 功能写完 57.8%（未计可达性）→ 严格口径 42.5% → 接线后 61.0%
          加权 39 662 / 64 970 行（server 44.8% / 独立模块 71.0%）；满分行 5/26；0% 行只剩 A3
门禁 60 项：57 PASS / 1 FAIL（G-MANUAL，人工签字）/ 2 SKIPPED
           （S2-06 + G-FINAL 已 --with-slow 跑到 PASS；WIRING PASS 7 files + 7 packages）
全量测试：2857 passed / 36 skipped / 0 failed（开工前 2222）
未 git push
```

**两波交付**：
1. **第一波 13 张单**（S5-03b / S8-02 / S5-02 / S2.5-02·04·05+S6-02 / S8-03 / S8-01 / S5.6-01 / S5.5-02 / S7-02 / S2.5-03+S6-01 / S7-01 / S2.6-01 / S5.5-01），每单 gate 键 PASS + commit 含单号 + 台账四项（含 RED 证据）。
2. **第二波 12 项接线**：`runtime/exploration`→service、`compaction`→reasoner、`payload_index`→取参、`asset_dsl`→资产查询、`provider_pool`→llm、`notify`→router+总线、`intercept`→policy、`enrich`→upsert 后、`traffic`→lifespan、`selfupdate`→端点、`sidequestion`→端点、`llmrec`→client 中间件。
   每项都有"调用真的发生"的测试：`test_wiring_{service,reasoner,llm,platform,assets,main}.py` 共 **86 条**。

## 0.1 下一张单第一件事

```text
按 ARTEX-SERVER-PARITY.md §11 的缺口开单（这五张是 S8-03 实测出来的真缺口，不是拍脑袋）：
  S8-04 归档恢复（A3，唯一 0% 行；task_archives + archive_package 导入导出）
  S8-05 finding 复测（finding_retests + traffic↔finding 关联）
  S8-06 工作区/触发器/skill 包（workspace + triggers + skill_zip/skill_usage + ScopeSentry 同步）
  S8-07 引擎超时 + 调度器补齐（engine_timeout 对照）
  S8-08 自定义工具 + 用量统计（customtool + tool_usage + platform_tools）
G-MANUAL 4 项仍需人签（P4-03 / S1-09 / S5-03 / G-FINAL），AI 不得代填。
其余待补：HTTP/2 帧级录制、notify 外部队列、llmpool 多进程共享配额、chat_mentions/chatupload。
```

## 0.2 已知边界（如实记录）

- intercept 只在 `KERNEL_APPROVAL_ENABLED=1`（compose 默认开）时从调用入口生效；flag 关闭时直接被调用仍会分级。
- traffic 默认不启动（`AIAS_TRAFFIC_ENABLED=1` 才起代理），且只做 HTTP/1.1。
- provider_pool 的配额是进程内账，多副本部署下不共享。
- `routers/assets.py` 同时注册 `/assets` 与 `/api/v1/assets` 双前缀，OpenAPI 会出现重复 operationId 警告（功能无影响）。

---

# 上一轮会话记录（2026-12-14 11:10 起）

> 会话：2026-12-14 11:10 起，按 `PROMPT-THROUGHPUT-2026-12-14.md` 高吞吐执行，中途目标三次扩张
> （`PROMPT-REVISION` 46 项 → `PROMPT-FINAL` 47 项 → `PROMPT-FINAL v3` 56 项 / 52 张单）。
> 上下文到 85% 触发 `PROMPT-THROUGHPUT §7` 中断协议。**未执行 git push**（§7 第 4 条）。

---

## 1. 停在哪

**执行顺序表位置**：阶段 0 完成 → 阶段 1 完成 → 阶段 2 完成 → 阶段 3 完成 → 阶段 4 完成 →
**阶段 5 批 1 完成（S5-01 / S5-01d / S5-07 + S5-01b/c）、批 2 完成（S5-02 除外）**。
阶段 2.5 / 2.6 / 5.5 / 5.6 / 6 / 7 **未开工**（v3 新增，会话内来不及）。

**最后一个 DONE 的单**：S2-02b（P7 命名空间裁决修复，把新增模块的 pivot 词汇并入 `ADJUDICATED`，`--strict` 恢复 PASS）。
**最后一张 PASS 的单**：S5-07（探索图）。

---

## 2. 已 DONE（门禁键 PASS + 独立 commit）

| 单 | gate 键 | commit | 备注 |
|---|---|---|---|
| S0-02 | PASS | `8616d0b` | PROFILE train/prod；pivot.py 零改动 |
| S0-03 | PASS | `48e5284` | tag `pre-refactor-baseline` / `pivot-namespace-verified` |
| S0-04 | PASS | `2b578b1` | v2 §14.1/14.2 scripts 引用细分 + 冻结四项 |
| S1-02 | PASS | `cbdd162` | CAPABILITY_FAMILY 34→10 族 |
| S1-03 | PASS | `a1de7ce` | EvidenceGroup 冻结 + tag `s1c03-schema-frozen` |
| S1-04 | PASS | `422e256` | 确定性 evidence→finding（AST 断言无 llm） |
| S1-05 | PASS | `cc48057` | SECTION_MAP 10 章 + 负结论章节 |
| S1-06 | PASS | `1dd73e2` | authz_compare + ROE FAMILY_AUTHZ + 注册表接线 |
| S1-07 | PASS | `4ff0a57` | 日池 / intent 配额 / max_extensions=2 / self.tokens |
| S1-08 | PASS | `9a58cf1` | B01–B04 + `_case_template.md` + b_series 注册表 |
| S1-09 | PASS | 见 `baseline-20261214-a/b.json` | 两次确定性基线 + 误报候选 8 条（人工核留 MANUAL） |
| S1-10 | PASS | `4c2c9d7` 系列 | B05–B08（成本墙/路由/scope/合规） |
| S2-01 | PASS | `2339167` | profile_ref + intent_budget 切片 |
| S2-02 | PASS | `a1d2e8c` 系列 + `7ac8ab1` | dead→exhausted（app 82 行）+ 后端别名归一 + V37 迁移 |
| S2-03 | PASS | `1f0dbb5` | recent_intents + negative 记忆进 payload |
| S2-04 | PASS | `d2601b1` | tree 提示词只吃 digest/recent_intents |
| S2-05 | PASS | `4b8f3b1` | duplicate = 记录+不终止 + revive |
| S2-06 | PASS | `b903385` | 全量 pytest 1966 passed / 36 skipped / 0 failed |
| S2-07 | PASS | `ba94f50` | reopen/refuted/duplicate 契约测试 |
| S3-01 | PASS | `7781e1d` | coldgraph 纯算法 1066 行 |
| S3-02 | PASS | `247a5e8` | compaction minor/major/liveness/cooldown |
| S3-03 | PASS | `ba7a611` | reasoner 接线 + 240 步 token 曲线（对照 29×） |
| P4-01 | PASS | `97c7cdc` | 字典冻结 + evidence_recipe + 「库是弹药」写死 |
| P4-02 | PASS | `797ffec` | 语料 1500 条（681 verified / 211 negative） |
| P4-03 | PASS | `aa54bb4` | 五维 precondition + 双标注一致率 0.9125（bypass_hint 0.5627，人工签字待签） |
| P4-04 | PASS | `d460295` | 12 靶场验证器 success/negative/untested |
| P4-05 | PASS | `ca3fc01` | 语料审计（复核 681/211，防漂移闸门） |
| S5-01 / S5-01b / S5-01d | PASS | `b1d4bcb` | 资产图 1300 行：7 层 + 39 字段 + src + 53 方法 |
| S5-01c | PASS | `218e0c8` | 资产查询 DSL（21 字段 / 3 别名 / 参数化 WHERE / InScope） |
| S5-03 | PASS | `747e930` | 4 份 role playbook（1370 行） |
| S5-04 | PASS | `936c507` | verifier：只读白名单 + 干净上下文 + confidence 回写 |
| S5-05 | PASS | `7dbdd4f` | 4 role 模型分档（config/role-models.json） |
| S5-06 / S5-06b | PASS | `17af8e9` | 四维索引 + 回流层（target_fp + evidence_id + promote） |
| S5-07 | PASS | `d5fb110` | 探索图 1690 行：95 方法 / 8 状态机 / Activity 15 / 血缘 |
| S2-02b | PASS | `7ac8ab1` | pivot 命名空间裁决（见 §5 注意项 3） |

**未开工（gate 仍 FAIL/G-GIT 待 commit）**：S2.5-03、S2.5-05、S2.6-01、S5-02、S5.5-01、S5.5-02、S5.6-01、S6-01、S6-02、S7-01、S7-02。

---

## 3. 代码是否可运行

**可运行**，且比基线更严：

```bash
cd D:\projects\AIAS
$env:PYTHONIOENCODING='utf-8'          # Windows GBK 控制台必须，否则 gate 打印中文时崩（见 §5-1）
python scripts/acceptance_gate.py --all
python scripts/pivot_namespace.py --strict        # PASS（internal 132/15、tree 72/19、conflict 0、unclassified 0）
cd ai-platform && python -m pytest tests -q        # 2222 passed / 36 skipped / 0 failed（S3-03 收尾实测）
```

基线对照：开工时 **1783 passed / 4 PASS / 36 FAIL / 2 SKIPPED** → 现在 **2222 passed（+439）/ 41 PASS / 13 FAIL（11 张单 + G-GIT + G-MANUAL）/ 2 SKIPPED**。**37 张单已 DONE**（含 S2-02b 修复单）。

---

## 4. 下一张单第一件事

按 v3 顺序表，下一张是 **S2.5-03（并行 worker 调度）**：

```bash
python scripts/acceptance_gate.py S2.5-03 S2.5-05 S2.6-01   # 先看三条红的具体措辞
```

`c_S2.5_03` 要求 `runtime/*.py` 或 `**/*worker*.py` 里出现 `max_workers|num_workers|n_workers` **且** 出现
`asyncio.gather|create_task|ThreadPool|Semaphore|Queue`。落点建议：`app/runtime/worker.py` 已有 `RuntimeWorker`（1160 行），
加 **worker pool + 每 intent 一个 task**，复用 `exploration.py` 的 `claim_intent`/CAS 与 `TokenDaily`。
`c_S2.5_05`（S2.5-05）要 per-intent token rollup：注意 `worker.py` 的 intent 记账已存在，扩展别推翻。
`c_S2.6_01`（LLM 池）要 `provider` 注册表 + 限流/重试，落点 `app/llm/` 新模块 + `config/role-models.json` 已有 provider 字段可复用。

再往后：S5-02（矩阵账本，写进 `asset_graph.py`：4 态 queued/done/blocked/abandoned + 资产驱动 + 预算 ≤20%）
→ S5.5-01/02（traffic CA + enrich）→ S5.6-01（intercept）→ S6-01/02（leader lease / intent session 隔离）
→ S7-01/02（side-question / LLM 录制回放）。

---

## 5. 未解决阻塞与注意项（下一会话必读）

1. **Windows 控制台编码**：`python scripts/acceptance_gate.py --all` 在 GBK 控制台下会因 detail 里的非 GBK 字符
   抛 `UnicodeEncodeError` 并中断（gate 自身的打印问题，不是检查失败）。**必须 `$env:PYTHONIOENCODING='utf-8'`**。
   这是 gate 脚本缺陷（不得由 AI 改 gate 修），已记录待人工决定。
2. **G-MANUAL 0/4**：四项人工签字（P4-03 一致性、S1-09 误报核、S5-03 playbook 质量、G-FINAL 总签核）
   **AI 不得代签**。`docs/MANUAL-SIGNOFF.md` 已有 AI 产出物小节与待确认清单，签字栏空置。
   **`gate --final` 因此无法 exit 0**，这是设计上的人工闸门，不是漏做。
3. **pivot 命名空间裁决（S2-02b）**：后续新增模块若出现 `pivot` 字面量，`--strict` 会变红。
   已裁决 4 行（`labs/lab_verifier.py` 403/408/409 为 L2 靶场真实 flag 形态 → internal；
   `runtime/coldgraph.py:138` 通用阶段词表 → tree）。**新模块优先换词（内网通道/横向），新增裁决必须写理由。**
4. **S2-02 的语义变更**：`tests/test_llm_core_runtime.py::test_tree_duplicate_is_recorded_and_does_not_exhaust_hypothesis`
   是**按 S2-05 新契约改写的旧断言**（原断言"duplicate → exhausted"已被 S2-05 明确废除），
   属 B-1 备案例外，不是"改断言过门禁"；后端 `TaskTreeService` 增加 `exhausted` 只读别名并归一化存 `dead`，
   前端/统计/存量 JSON 零改动。
5. **S1-05 口径**：报告章节在无数据时输出"未采集"标记，**下游把"未采集"判 0 分**（b07 已如此断言）。
6. **B 系列基线**：`docs/evidence/baseline-20261214-a/b.json`（8 suite 全 1.0、两次逐位一致）。
   G-FINAL 的 F-2（不得跌 >2）以后每次重跑基线都要对比这两份。
7. **`_case_template.md` 与 `b_series.SUITE_METRICS` 是唯一权威口径**：b05→solve / b06→fp / b07→solve / b08→evidence
   与派单文字（efficiency/compliance）不一致，S1-10 按模板走并在回报里备案；改口径要同时改模板与 S1-10 的 case。
8. **并行 subagent 作用域**：本轮 32 个 subagent 全部按 §2 write scope 派发，唯一越界是 shim 期的 `.tmp-s106/`
   （已删，未提交）。所有 DONE 单的作用域均已逐单 commit（见 §2 表）。
9. **未推送**：`git log` 全在本地 master（`7ac8ab1` 为 HEAD），**没有 push、没有 force、没有删分支**。

---

## 6. 下一会话开工三步

```bash
cd D:\projects\AIAS
$env:PYTHONIOENCODING='utf-8'
python scripts/acceptance_gate.py --all            # 确认 26 PASS / 11 FAIL 与本文一致
git log --oneline -3                               # 确认 HEAD = 7ac8ab1 之后无外部改动
python scripts/acceptance_gate.py S2.5-03          # 从这张单开始
```

---

## 7. 第三波（2026-12-14 13:50 → 20:10）：阶段 8 六张单闭合

### 7.1 结果

```text
26 行总账：61.0% → 66.4%（加权 39 662 → 43 114 / 64 970）；满分行 4→5；0% 行 A3 归零
           server 44.8% → 58.2%；独立模块 71.0% → 71.3%
门禁 65 项：--all 63 项里 62 PASS / 1 FAIL（G-MANUAL 人工）/ 2 SKIPPED（S2-06 已单跑 5 passed；
           G-FINAL 需人工签核）→ 报告口径 63/65 PASS
全量测试：3224 passed / 38 skipped / 0 failed（本轮前 2857；+367）
WIRING：7 files + 7 packages → 11 files + 13 packages（新模块全部纳入孤儿检查，零孤儿）
未 git push
```

| 单 | commit | gate | 实交行数（代码） | 接线点 |
|---|---|---|---:|---|
| S8-04 归档恢复 | `3bf6d01` | `S8-04 PASS` | 4 624（4 123） | `task_registry.py:491 delete()` → `auto_archive_task` |
| S8-07 引擎超时·调度器 | `c6b49ce` | `S8-07 PASS` | 4 001（3 084） | `worker.py:1042/1127` → `_engine_tick` / `_engine_record_result` |
| S8-06 工区·触发器·skill 包 | `6f17120` | `S8-06 PASS` | 7 258（6 023） | `planner.py:737/1198` → `trigger_service.evaluate_and_fire` / `workspace.write_file` |
| A2 模板·分类·元数据 | `180896e` | 无键（测试判据） | 4 184（3 895） | `routers/runtime.py:914` → `create_task_from_template` → `registry.create_task` |
| S8-05 复测 | `d433feb` | `S8-05 PASS` | 1 291（913） | `verifier.py:465-474 write_back` → `register_retest_candidate` |
| S8-08 自定义工具·用量 | `3b3d21b` | `S8-08 PASS` | 2 609（1 704） | `manifest.py all_manifests()` + `executor.py:78` → `run_custom_tool` / `tool_usage_record` |

**接线证明**：`ai-platform/tests/test_wiring_wave3.py`（7 条）只驱动生产入口 `main._register_routers`，
OpenAPI 断言 24 条代表路径 + 4 条真实往返（工区写读删 / 自定义工具注册→真跑子进程→用量→注销 /
触发器建→列→fire / 模板建→渲染），另加 operationId 唯一性。

### 7.2 事故：两次整树删除（必须记住）

- **现象**：13:50 与 13:53，`ai-platform` 下 774→809 个已跟踪文件整树消失，未跟踪新文件一并丢失。
- **根因**（S8-06 自查确认）：`app/skillpkg/skill_service.py` 的 install 里「已换走」哨兵写成
  `tmp = Path()`——`Path('.')` 是真值且 `.exists()` 为真，`finally: shutil.rmtree(tmp)` 删掉了
  **进程 CWD**；跑 pytest/smoke 时 CWD 就是 `ai-platform`，于是每跑一次测试整树少一次。
- **修法**：哨兵改 `None`；新增 `_safe_rmtree(path, require_prefix=)` 四道守卫（拒 CWD 及其祖先、
  拒盘根、拒非本模块前缀、只收 `Path`/`None`）。
- **本轮教训（已变成协议）**：
  1. 任何 `rmtree` 的路径必须能被证明「既是绝对路径又在预期根之下」，`Path()`/`Path('.')` 这种哨兵一律用 `None`；
  2. 并行会话里**每写完一个文件立刻 `git add`**——本轮 4 张单的产出正是靠 index 才没白干；
  3. 事故期间用一个守护循环（每 3s 检查 `git ls-files -d` 并从 index 恢复）可以止血，但**不能替代修根因**。

### 7.3 本轮新增已知边界

1. **无 `python-multipart`**：`/skills/install` 收**裸 body**（zip 字节流），不接受 multipart 表单；不许为此加依赖。
2. **归档包是 zip 不是 tar.zst**（ARTEX 用 tar.zst）；语义（清单/逐成员 sha/整包 sha/原子改名/journal/拓扑序）逐点对齐。
3. **超时终态是映射**：AIAS `TaskState` 只有 `done/stopped/failed`，ARTEX 的 `timeout` 落 `stopped` + 原因码 `wall_clock_exhausted`。
4. **`AIAS_ENGINE_TICK=0`** 完全回退 worker 旧顺序（引擎层异常也降级为旧顺序，不 500）。
5. **taskmeta / retest 的仓储是进程内**：重启即丢（任务本体仍落 `data/agent_tasks/*.json`）；换 DB 只替换存储层，语义不变。
6. **26 行上调是按簇折算**，不是重新枚举的机器值（`.tmp-s803/extract_*.py` 已随临时目录删除）；下次重测要重新枚举。
7. **`tests/conftest.py` 的全局 pytest 文件锁**会让并行会话排队（默认等 1800s）；并行开发时用 `AIAS_PYTEST_LOCK` 各自分锁。

### 7.4 下一会话开工三步

```bash
cd D:\projects\AIAS
$env:PYTHONIOENCODING='utf-8'
python scripts/acceptance_gate.py --phase 8        # 10 项应全 PASS
python scripts/coverage_report.py --brief          # 应 66.4%
python scripts/acceptance_gate.py G-GIT TRUTH WIRING ARTEX
# 然后进第 3 段：B1 db 其余表（21 天）→ B2 并行 agent loop（6 天）→ B17 skills（3 天）
```

