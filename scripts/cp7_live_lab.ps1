# CP-7 真实实验室：kind 集群 + 真实 kube-bench + 本地 registry
# 前置：Docker daemon 可拉镜像（或被镜像源覆盖）、kind.exe/kubectl.exe 在 PATH 或 D:\projects\tools
# 用法：
#   powershell -File D:\projects\sentinel\scripts\cp7_live_lab.ps1            # 全量
#   powershell -File D:\projects\sentinel\scripts\cp7_live_lab.ps1 -SkipKind  # 只跑 registry/扫描
# 说明：本脚本会创建 kind 集群 sx-lab 与容器 sx-registry；清理见文件末尾。

param(
    [string]$Cluster = 'sx-lab',
    [int]$RegistryPort = 5000,
    [switch]$SkipKind
)

$ErrorActionPreference = 'Continue'
$fails = @()
function Check([string]$name, [bool]$ok, [string]$detail = '') {
    if ($ok) { Write-Host "[PASS] $name $detail" }
    else { Write-Host "[FAIL] $name $detail"; $script:fails += $name }
}

$tools = 'D:\projects\tools'
if (-not (Get-Command kind.exe -ErrorAction SilentlyContinue) -and (Test-Path "$tools\kind.exe")) {
    $env:PATH = "$tools;$env:PATH"
}
if (-not (Get-Command kubectl.exe -ErrorAction SilentlyContinue) -and (Test-Path "$tools\kubectl.exe")) {
    $env:PATH = "$tools;$env:PATH"
}

if (-not $SkipKind) {
    # ---------- 1. kind 集群 ----------
    $clusters = kind.exe get clusters 2>$null
    if ($clusters -notcontains $Cluster) {
        Write-Host "[..] 创建 kind 集群 $Cluster ..."
        kind.exe create cluster --name $Cluster --image kindest/node:v1.30.0 --wait 180s 2>&1 | Out-Null
    }
    $clusters = kind.exe get clusters 2>$null
    Check 'kind_cluster' ($clusters -contains $Cluster) "clusters=$($clusters -join ',')"

    $env:KUBECONFIG = "D:\projects\tools\kubeconfig-$Cluster.yaml"
    kind.exe get kubeconfig --name $Cluster > $env:KUBECONFIG
    $nodes = kubectl.exe get nodes --no-headers 2>$null
    Check 'kind_node_ready' (($nodes -join '') -match ' Ready ') (($nodes | Select-Object -First 1))

    # API server 端口
    $port = (kubectl.exe cluster-info 2>$null | Select-String 'https://127\.0\.0\.1:(\d+)').Matches.Groups[1].Value
    Check 'api_server_url' ([bool]$port) "port=$port"

    # ---------- 2. 真实 K8s 探针（匿名 403 → 绑定后 200 → 解绑 403） ----------
    $probe = {
        param($p)
        docker exec -e PYTHONPATH=/app -w /app sentinel-engine python -c "import asyncio,json; from core.protocols.k8s import probe; r=asyncio.run(probe('host.docker.internal',$p,timeout=6)); print(json.dumps(r.to_dict()))" 2>$null
    }
    $r1 = & $probe $port | ConvertFrom-Json
    Check 'probe_anonymous_denied' (($r1.reachable -eq $true) -and ($r1.vulnerable -eq $false) -and ($r1.evidence.namespaces_status -in 401,403)) `
        "version=$($r1.evidence.git_version) ns_status=$($r1.evidence.namespaces_status)"

    kubectl.exe create clusterrolebinding sx-anon-view --clusterrole=view --user=system:anonymous 2>&1 | Out-Null
    Start-Sleep 2
    $r2 = & $probe $port | ConvertFrom-Json
    Check 'probe_anonymous_read_detected' (($r2.vulnerable -eq $true) -and ($r2.evidence.namespaces_status -eq 200)) `
        "ns_count=$($r2.evidence.namespace_count)"
    kubectl.exe delete clusterrolebinding sx-anon-view 2>&1 | Out-Null

    # ---------- 3. 真实 kube-bench（在 kind 节点容器内） ----------
    $node = "$Cluster-control-plane"
    docker cp "D:\projects\sentinel\engine\bin\kube-bench" "${node}:/root/kube-bench" 2>$null | Out-Null
    docker exec $node mkdir -p /etc/kube-bench
    docker cp "D:\projects\sentinel\engine\bin\cfg" "${node}:/etc/kube-bench/cfg" 2>$null | Out-Null
    docker exec $node chmod +x /root/kube-bench
    docker exec $node sh -c "/root/kube-bench run --json 2>/dev/null" > "$env:TEMP\kb.json"
    $kb = Get-Content "$env:TEMP\kb.json" -Raw | ConvertFrom-Json
    Check 'kube_bench_controls' ($kb.Controls.Count -ge 3) "controls=$($kb.Controls.Count)"
    $pass = 0; $fail = 0; $warn = 0
    foreach ($c in $kb.Controls) { foreach ($t in $c.tests) { foreach ($r in $t.results) {
        switch ($r.status) { 'PASS' { $pass++ } 'FAIL' { $fail++ } 'WARN' { $warn++ } }
    } } }
    Check 'kube_bench_results' (($pass + $fail + $warn) -gt 0) "PASS=$pass FAIL=$fail WARN=$warn"
}

# ---------- 4. 本地 registry + 真实镜像扫描 ----------
docker rm -f sx-registry 2>$null | Out-Null
docker run -d --name sx-registry -p "${RegistryPort}:5000" registry:2 2>&1 | Out-Null
Start-Sleep 3
docker tag sentinel-x/frontend:4.0 "localhost:${RegistryPort}/sx/frontend:cp7"
docker push "localhost:${RegistryPort}/sx/frontend:cp7" 2>&1 | Out-Null
$catalog = curl.exe -s "http://127.0.0.1:${RegistryPort}/v2/_catalog"
Check 'registry_push' (($catalog -join '') -match 'sx/frontend') ($catalog -join '')

$tok = (Select-String -Path 'D:\projects\sentinel-docker\.env' -Pattern '^INTERNAL_API_TOKEN=').Line.Split('=', 2)[1]
$body = @{ target_type = 'image'; target = "host.docker.internal:${RegistryPort}/sx/frontend:cp7"; insecure = $true; timeout = 240 } | ConvertTo-Json -Compress
[IO.File]::WriteAllText("$env:TEMP\trivy-lab.json", $body, (New-Object Text.UTF8Encoding($false)))
docker cp "$env:TEMP\trivy-lab.json" sentinel-engine-tools:/tmp/trivy-lab.json | Out-Null
$scan = docker exec sentinel-engine-tools sh -c "curl -sS -X POST http://127.0.0.1:8081/internal/tool/trivy -H 'Content-Type: application/json' -H 'X-Internal-Token: $tok' --data-binary @/tmp/trivy-lab.json" 2>$null
$sj = ($scan -join '') | ConvertFrom-Json
Check 'registry_scan' (($sj.exit_code -eq 0) -and ($sj.count -gt 0)) "count=$($sj.count) sev=$($sj.by_severity | ConvertTo-Json -Compress)"

Write-Host ''
if ($fails.Count -eq 0) { Write-Host 'CP-7 LIVE LAB: ALL GREEN'; exit 0 }
Write-Host ("CP-7 LIVE LAB FAILED: " + ($fails -join ', '))
exit 1
