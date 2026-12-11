## 这个 PR 做了什么

<!-- 一句话说明。比如：fix(scan): 停止任务时保留已有 result_json -->

## 为什么这么做

<!-- 场景 / 问题 / 取舍。如果有关联 issue，写 Closes #123 -->

## 测试

<!-- 贴出你跑过的命令和结果，没有测试结果的 PR 会被要求补充 -->

```
python scripts/check-matrix-rules.py     → PASS=7 FAIL=0
./mvnw -B test                           → BUILD SUCCESS
python -m pytest -q                      → 0 failed
npm test                                 → 83 passed
```

## 影响面自查

- [ ] 没有提交 `.env` / 密钥 / 内网地址
- [ ] 没有改验收判据（R1–R8、L6 判据、25 项口径）
- [ ] 涉及数据库结构变更的话，已经在 issue 里讨论过
- [ ] 文档同步更新（如果改了行为）
- [ ] 一个 PR 只做一件事
