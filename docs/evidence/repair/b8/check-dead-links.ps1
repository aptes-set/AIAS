# =============================================================
# A8-2 / A8-8 死链自查：抽出 README / docs/RELEASE-8.0.md / docs/STATE-MASTER.md
# 里的相对路径（markdown 链接 + 裸路径 token），逐个 Test-Path。
# 用法：pwsh -File docs\evidence\repair\b8\check-dead-links.ps1 [-Root D:\projects\AIAS]
# 退出码：0 = 无死链；1 = 有死链（清单会打印并落盘）
# =============================================================
[CmdletBinding()]
param(
    [string]$Root = "D:\projects\AIAS"
)

$ErrorActionPreference = "Stop"
$targets = @("README.md", "docs/RELEASE-8.0.md", "docs/STATE-MASTER.md")

# 只认这些顶层前缀的相对路径；其余（P5/P6/P7 这类）不算路径
$topPrefixes = @("docs", "scripts", "labs", "migration", "frontend", "backend", "ai-platform", "engine")
$rootFiles = @("README.md", "CHANGELOG.md", "SECURITY.md", "LICENSE")

$linkRe = [regex]'\]\(\s*([^)\s]+)'
$barePattern = '(?<![A-Za-z0-9_.\-/])((?:\.\./)*(?:' + ($topPrefixes -join '|') + ')/[A-Za-z0-9_.\-/]*)'
$bareRe = [regex]$barePattern
$upRe = [regex]'(?<![A-Za-z0-9_./\-])((?:\.\./)+[A-Za-z0-9_.\-/]+)'
$rootPattern = '(?<![A-Za-z0-9_./\-])(' + ($rootFiles -join '|') + ')(?![A-Za-z0-9_])'
$rootRe = [regex]$rootPattern

function Normalize([string]$p) {
    $p = $p.Trim()
    $p = $p -replace '#.*$', ''            # 去掉锚点
    $p = $p -replace '\?.*$', ''           # 去掉查询串
    $p = $p.TrimEnd(')', '.', ',', ';', '。', '、', '；')
    return $p
}

function IsCandidate([string]$p) {
    if ([string]::IsNullOrWhiteSpace($p)) { return $false }
    if ($p -match '^[a-zA-Z]+://') { return $false }      # http(s) 外链
    if ($p -match '^mailto:') { return $false }
    if ($p -match '^#') { return $false }
    if ($p -match '[<>{}*]') { return $false }            # 占位符 / 通配
    if ($p -match '^[A-Za-z]:') { return $false }         # Windows 绝对路径
    if ($p.StartsWith('/')) { return $false }             # 站点绝对路径
    $isPath = $false
    foreach ($pre in $topPrefixes) {
        if ($p -eq $pre -or $p.StartsWith("$pre/") -or $p.StartsWith("../$pre/")) { $isPath = $true; break }
    }
    if ($p.StartsWith('../') -and -not $isPath) { $isPath = $true }
    if ($rootFiles -contains $p) { $isPath = $true }
    if (-not $isPath) { return $false }
    # 只保留“看起来是文件或目录”的：.md / .log / .json / .ps1 / .py / 以 / 结尾 / ../ 开头
    if ($p -match '\.(md|log|json|ps1|py|sh)$') { return $true }
    if ($p.EndsWith('/')) { return $true }
    if ($p.StartsWith('../')) { return $true }
    return $false
}

$rows = New-Object System.Collections.Generic.List[object]
foreach ($rel in $targets) {
    $file = Join-Path $Root $rel
    if (-not (Test-Path -LiteralPath $file)) {
        $rows.Add([pscustomobject]@{ Source = $rel; Target = "(文件本身缺失)"; Exists = $false })
        continue
    }
    $text = [System.IO.File]::ReadAllText($file)
    $baseDir = Split-Path -Parent $file

    $cands = New-Object System.Collections.Generic.List[string]
    foreach ($m in $linkRe.Matches($text)) { $cands.Add((Normalize $m.Groups[1].Value)) }
    foreach ($m in $bareRe.Matches($text)) { $cands.Add((Normalize $m.Groups[1].Value)) }
    foreach ($m in $upRe.Matches($text))   { $cands.Add((Normalize $m.Groups[1].Value)) }
    foreach ($m in $rootRe.Matches($text)) { $cands.Add((Normalize $m.Groups[1].Value)) }

    $seen = @{}
    foreach ($c in $cands) {
        $p = Normalize $c
        if (-not (IsCandidate $p)) { continue }
        $key = "$rel|$p"
        if ($seen.ContainsKey($key)) { continue }
        $seen[$key] = $true
        # 解析顺序：先按仓库根（docs 里的命令/路径都是仓库根相对），再按文件所在目录（markdown 链接语义）
        $rootPath = [System.IO.Path]::GetFullPath((Join-Path $Root $p))
        $filePath = [System.IO.Path]::GetFullPath((Join-Path $baseDir $p))
        $exists = (Test-Path -LiteralPath $rootPath) -or (Test-Path -LiteralPath $filePath)
        $rows.Add([pscustomobject]@{
            Source = $rel
            Target = $p
            Exists = $exists
        })
    }
}

$ok   = @($rows | Where-Object { $_.Exists })
$dead = @($rows | Where-Object { -not $_.Exists })

Write-Output "=== A8-2 / A8-8 死链自查 ==="
Write-Output ("root   : {0}" -f $Root)
Write-Output ("扫描文件: {0}" -f ($targets -join ', '))
Write-Output ("检查路径: {0} 条" -f $rows.Count)
Write-Output ""
Write-Output "--- 存在 ---"
$ok | ForEach-Object { Write-Output ("[OK]   {0,-40} <- {1}" -f $_.Target, $_.Source) }
Write-Output ""
Write-Output "--- 死链 ---"
if ($dead.Count -eq 0) {
    Write-Output "[NONE] 死链清单为空"
} else {
    $dead | ForEach-Object { Write-Output ("[DEAD] {0,-40} <- {1}" -f $_.Target, $_.Source) }
}
Write-Output ""
Write-Output ("SUMMARY checked={0} ok={1} dead={2}" -f $rows.Count, $ok.Count, $dead.Count)

if ($dead.Count -gt 0) { exit 1 }
exit 0
