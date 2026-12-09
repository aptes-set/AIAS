# B9 探针：验证 acceptance.ps1 的 Run-Command 路径下，子进程 UTF-8 中文输出是否 mojibake。
# 用法: powershell -NoProfile -ExecutionPolicy Bypass -File scripts\e2e\_probe_encoding.ps1
$ErrorActionPreference = "Continue"

function Capture([string]$command, [switch]$ForceUtf8) {
    if ($ForceUtf8) {
        $oldOut = [Console]::OutputEncoding
        [Console]::OutputEncoding = New-Object System.Text.UTF8Encoding $false
        $env:PYTHONIOENCODING = 'utf-8'
        $env:PYTHONUTF8 = '1'
    }
    try {
        $out = & powershell -NoProfile -ExecutionPolicy Bypass -Command $command 2>&1 | Out-String
    } finally {
        if ($ForceUtf8) {
            [Console]::OutputEncoding = $oldOut
            Remove-Item Env:PYTHONIOENCODING -ErrorAction SilentlyContinue
            Remove-Item Env:PYTHONUTF8 -ErrorAction SilentlyContinue
        }
    }
    return $out
}

$cmd = "python -c ""print('[PASS] P9-01 中文检查名 ok=1')"""

Write-Host "== console OutputEncoding (default) =="
Write-Host ("    " + [Console]::OutputEncoding.WebName + " cp=" + [Console]::OutputEncoding.CodePage)
$raw = Capture $cmd
Write-Host ("    bytes-as-read: " + (($raw.ToCharArray() | Select-Object -First 24 | ForEach-Object { [int]$_ }) -join ','))
$okDefault = $raw -match [regex]::Escape("中文检查名")
Write-Host ("    contains-CJK = " + $okDefault)

Write-Host "== with UTF-8 console + PYTHONIOENCODING =="
$utf8 = Capture $cmd -ForceUtf8
$okUtf8 = $utf8 -match [regex]::Escape("中文检查名")
Write-Host ("    contains-CJK = " + $okUtf8)
Write-Host ("    raw: " + ($utf8.Trim()))
if ($okUtf8) { Write-Host "RESULT: utf8-safe=yes" } else { Write-Host "RESULT: utf8-safe=no" }
