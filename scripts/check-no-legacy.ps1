# AIAS 旧控制面 / 旧残留检查（R2 / R3）
#
# 用法：
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts/check-no-legacy.ps1
# 退出码：0 = 干净；1 = 发现旧路由/旧调用/旧引用
#
# 检查项：
#   1) backend controller 不得出现 /api/ai/orchestrator、/api/ai/pentest 映射
#   2) frontend/src 不得引用 orchestrator / /api/v1/agent
#   3) ai-platform/app/runtime、app/routers 不得 import app.agents 旧栈
#   4) 运行中的 aias-ai 不得挂载 /api/v1/agent/*（容器不存在时跳过并告警）
#   5) 仓库内不得再出现 cp*_verify / cp*_smoke / e2e_frontend.py 等 CP 脚本

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$fail = $false

function Fail([string]$msg) {
    Write-Host "[FAIL] $msg" -ForegroundColor Red
    $script:fail = $true
}

function Ok([string]$msg) {
    Write-Host "[ OK ] $msg" -ForegroundColor Green
}

# 1) backend 旧路由
$backend = Join-Path $root 'backend\src\main\java\com\sentinel\sentinel_x\controller'
$hits = Get-ChildItem $backend -Filter *.java -ErrorAction SilentlyContinue |
    Select-String -Pattern '@(Get|Post|Put|Delete|Request)Mapping\("[^"]*(orchestrator|pentest)'
if ($hits) {
    Fail "backend 仍存在旧控制面映射：$($hits.Count) 处"
    $hits | Select-Object -First 5 | ForEach-Object { Write-Host "       $($_.Filename):$($_.LineNumber)" }
} else {
    Ok 'backend 无 /api/ai/orchestrator|/api/ai/pentest 映射'
}

# 2) frontend 旧调用
#    P9 的唯一例外：frontend/src/router/legacy-redirects.js —— 显式退役映射，
#    只允许 path -> 新路由的 redirect，不允许接口调用/组件引用。
#    其余任何 js/ts/vue 出现 orchestrator 或 /api/v1/agent 仍然 FAIL。
$legacyRedirect = Join-Path $root 'frontend\src\router\legacy-redirects.js'
$frontend = Join-Path $root 'frontend\src'
$hits = Get-ChildItem $frontend -Recurse -File -ErrorAction SilentlyContinue |
    Where-Object { $_.Extension -in '.js', '.ts', '.vue' } |
    Where-Object { $_.FullName -ne $legacyRedirect } |
    Select-String -Pattern 'orchestrator|/api/v1/agent'
if ($hits) {
    Fail "frontend 仍引用旧控制面：$($hits.Count) 处"
    $hits | Select-Object -First 5 | ForEach-Object { Write-Host "       $($_.Filename):$($_.LineNumber)" }
} else {
    Ok 'frontend 无 orchestrator / /api/v1/agent 引用'
}

if (Test-Path $legacyRedirect) {
    $bad = Select-String -Path $legacyRedirect -Pattern 'axios|fetch\s*\(|/api/|import .*View'
    if ($bad) {
        Fail "legacy-redirects.js 只许 redirect 映射，发现接口/组件引用：$($bad.Count) 处"
        $bad | Select-Object -First 5 | ForEach-Object { Write-Host "       $($_.LineNumber): $($_.Line.Trim())" }
    } else {
        Ok 'legacy-redirects.js 仅含 redirect 映射（无接口/组件引用）'
    }
}

# 3) 新链路 import 旧 agents（B10：改成 AST 级扫描）
#    历史坑：原来是纯字符串匹配 'from app\.agents|import app\.agents'，
#    于是**注释/文档字符串里出现** app.agents 也会红：
#      app/agent/construct_tools.py:11  "* 无全局状态、不落盘、不 import ``app.agents.*``。"
#    已经误伤过一次（为了变绿只能改注释，等于门禁在惩罚写文档的人）。
#    现在交给 scripts/e2e/scan_legacy_imports.py：只认真实 import 语句 + importlib 动态导入，
#    注释/docstring/普通字符串不算；扫描范围从“runtime+routers”放大到整个 app/
#    （app/agents 自身除外：它就是旧栈本体，删除动作归 P10）。
$scan = Join-Path $root 'scripts\e2e\scan_legacy_imports.py'
if (-not (Test-Path $scan)) {
    Fail "缺少旧栈扫描脚本：scripts\e2e\scan_legacy_imports.py"
} else {
    $scanOut = & python $scan --root (Join-Path $root 'ai-platform\app') --exclude agents 2>&1
    $scanCode = $LASTEXITCODE
    if ($scanCode -ne 0) {
        Fail "ai-platform/app（不含 app/agents）仍 import app.agents 旧栈"
        $scanOut | Select-Object -First 8 | ForEach-Object { Write-Host "       $_" }
    } else {
        Ok 'ai-platform/app 无 app.agents import（AST 扫描）'
    }
}

# 4) 运行中的 AI 路由（容器不存在则跳过）
$container = docker ps --format '{{.Names}}' 2>$null | Select-String -Quiet '^aias-ai$'
if ($container) {
    $paths = docker exec aias-ai python -c "from app.main import app; print([getattr(r,'path','') for r in app.routes if '/agent/' in getattr(r,'path','')])" 2>$null
    if ($paths -match '/agent/') {
        Fail "运行中的 aias-ai 仍挂载旧路由：$paths"
    } else {
        Ok 'aias-ai 未挂载 /api/v1/agent/*'
    }
} else {
    Write-Host '[SKIP] aias-ai 未运行，跳过运行态路由检查' -ForegroundColor Yellow
}

# 5) CP 脚本残留
$cpFiles = Get-ChildItem $root -Recurse -File -ErrorAction SilentlyContinue |
    Where-Object {
        $_.FullName -notmatch 'node_modules|\.git|target|artifacts|__pycache__' -and
        ($_.Name -match '^cp[0-9]_(verify|smoke|routes|step|probe|e2e|weak|db|live)|^e2e_frontend\.py$')
    }
if ($cpFiles) {
    Fail "仍有 CP 验收脚本残留：$($cpFiles.Count) 个"
    $cpFiles | Select-Object -First 5 | ForEach-Object { Write-Host "       $($_.FullName)" }
} else {
    Ok '无 CP 验收脚本残留'
}

if ($fail) {
    Write-Host "`n检查未通过：按 docs/00-RULES.md R2/R3 处理后再收口。" -ForegroundColor Red
    exit 1
}
Write-Host "`n全部通过：当前只有 P 系列控制面。" -ForegroundColor Green
exit 0

