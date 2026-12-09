# P10 证据：app/agents 删除前后的扫描输出

## 删除前（2026-12-09 17:41，app/agents 仍在）
```
$ python scripts\e2e\scan_legacy_imports.py --root ai-platform/app --exclude agents
[ OK ] no legacy imports (scanned=271, excludes=['agents'])

$ python scripts\e2e\scan_legacy_imports.py --root ai-platform/tests
FAIL=118 scanned=206      # 54 个测试模块 / 118 条 import 行
```

## 删除后（2026-12-09 18:05，app/agents 已删 80 文件）
```
$ python scripts\e2e\scan_legacy_imports.py --root ai-platform/app --exclude agents
[ OK ] no legacy imports (scanned=272, excludes=['agents'])
FAIL=0

$ python scripts\e2e\scan_legacy_imports.py --root ai-platform/tests --exclude archive
[ OK ] no legacy imports (scanned=155, excludes=['archive'])
FAIL=0

$ python scripts\e2e\scan_legacy_imports.py --root ai-platform/tests   # 不排除 archive
FAIL=114 scanned=207
# ↑ 114 条全部位于 tests/archive/（历史原文，conftest collect_ignore 已排除收集）
```
