# 已知红（known-red）说明

- 机器口径：`docs/acceptance/known-red.json`（`acceptance.ps1` 的 `G-04` 读取它）
- 归口：**P10**（删旧控制面/旧路由时一并改成 404 契约或移入 archive）
- 基线：2026-12-09，AI 全量 `1566 passed / 27 failed / 33 skipped`

## 27 条预期失败（全部断言已删除的旧路由）

```text
tests/test_cp4_api.py       9 条（plan_jwt / plan_idor / plan_oauth_and_graphql / plan_unknown_signal /
                                  jwt_analyze / jwt_analyze_bad_token / reflection / dag /
                                  dag_fallback / dag_user_isolation）
tests/test_cp5_api.py       6 条（plan_upload / plan_lfi / plan_deser / plan_deser_dotnet /
                                  attack_chain / attack_chain_empty）
tests/test_cp6_api.py       5 条（business_analyze / business_plan / business_plan_autodetect /
                                  business_plan_no_apis / business_analyze_custom_model）
tests/test_pentest_api.py   4 条（pentest_start_byok / pentest_start_real / pentest_start_and_query /
                                  pentest_stop_not_found）
tests/test_ai_strategy.py   1 条（strategy_api）
tests/test_cve_planner.py   1 条（plan_api_returns_cve_block）
```

## 规则

```text
1. 出现不在清单内的失败 → 门禁 FAIL
2. 失败总数 > 27 → 门禁 FAIL（即使都在清单模块里）
3. 不允许用 --ignore / -k / --deselect 让门禁变绿
4. P10 完成后本清单清空，并删除对应旧测试
```
