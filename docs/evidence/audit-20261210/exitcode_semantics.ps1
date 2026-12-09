$ErrorActionPreference = 'Continue'
cmd /c exit 1
cmd /c exit 0
Write-Host ("case1 LASTEXITCODE=" + $LASTEXITCODE)
cmd /c exit 0
cmd /c exit 1
Write-Host ("case2 LASTEXITCODE=" + $LASTEXITCODE)
