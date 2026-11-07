$ErrorActionPreference = 'Stop'
$pocRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
if ($pocRoot -ne 'D:\Glow\Projects\bidding\backend') { throw 'Unexpected project directory' }
$evidenceRoot = Join-Path $pocRoot 'var/quality/s2-implementation-2026-10-29/d51-review'
$oldServerId = 32636
$owners = @(Get-NetTCPConnection -State Listen -LocalPort 8901 | Select-Object -ExpandProperty OwningProcess -Unique)
if ($owners.Count -ne 1 -or $owners[0] -ne $oldServerId) { throw '8901 ownership changed; refusing to stop any process' }
$oldServer = Get-CimInstance Win32_Process -Filter "ProcessId=$oldServerId"
$oldLauncher = Get-CimInstance Win32_Process -Filter "ProcessId=$($oldServer.ParentProcessId)"
if ($oldServer.CommandLine -notmatch 'uvicorn app\.main:app --port 8901' -or
    $oldLauncher.CommandLine -notlike '*D:\Glow\Projects\bidding\backend\.venv\Scripts\python.exe*') {
    throw 'The current listener is not the verified bidding POC instance'
}
$auxOwners = @(Get-NetTCPConnection -State Listen -LocalPort 8902 | Select-Object -ExpandProperty OwningProcess -Unique)
$before = Get-Date
# Only the verified local POC listener is stopped. Its launcher exits naturally.
Stop-Process -Id $oldServerId
for ($attempt=0; $attempt -lt 20; $attempt++) {
    if (-not (Get-NetTCPConnection -State Listen -LocalPort 8901 -ErrorAction SilentlyContinue)) { break }
    Start-Sleep -Milliseconds 200
}
if (Get-NetTCPConnection -State Listen -LocalPort 8901 -ErrorAction SilentlyContinue) { throw '8901 remains occupied' }
$env:BIDPOC_DATABASE_URL = 'postgresql+psycopg://bid_poc:bid_poc_dev@localhost:15432/bid_poc'
$env:HTTP_PROXY = 'http://192.168.1.10:8886'
$env:HTTPS_PROXY = $env:HTTP_PROXY
Remove-Item Env:ALL_PROXY -ErrorAction SilentlyContinue
$env:NO_PROXY = 'localhost,127.0.0.1,::1'
$newLauncher = Start-Process -FilePath (Join-Path $pocRoot '.venv/Scripts/python.exe') `
    -ArgumentList @('-m','uvicorn','app.main:app','--host','127.0.0.1','--port','8901') `
    -WorkingDirectory $pocRoot -WindowStyle Hidden -PassThru `
    -RedirectStandardOutput (Join-Path $evidenceRoot 'online-backend.stdout.log') `
    -RedirectStandardError (Join-Path $evidenceRoot 'online-backend.stderr.log')
$health = $null
for ($attempt=0; $attempt -lt 40; $attempt++) {
    try {
        $health = Invoke-RestMethod 'http://127.0.0.1:8901/healthz' -TimeoutSec 2
        if ($health.app -eq 'water-bid-poc' -and $health.status -eq 'ok') { break }
    } catch { }
    Start-Sleep -Milliseconds 500
}
if (-not $health -or $health.status -ne 'ok') { throw 'New POC process did not become healthy' }
$onlineSkill = Invoke-RestMethod 'http://127.0.0.1:8901/api/v1/skills/water_design_v1' -Headers @{'X-POC-User'='alice'} -TimeoutSec 10
if ($onlineSkill.version -ne '1.5.52' -or $onlineSkill.content_hash -ne 'b7ffb067eefe9836789a374ba902009e7b6bf3bf349cc41155b5bc6ead6cb013') {
    throw 'The online skill version does not match the reviewed package'
}
$newServerId = @(Get-NetTCPConnection -State Listen -LocalPort 8901 | Select-Object -ExpandProperty OwningProcess -Unique)
if ($newServerId.Count -ne 1 -or $newServerId[0] -eq $oldServerId) { throw 'New listener identity could not be verified' }
$afterAuxOwners = @(Get-NetTCPConnection -State Listen -LocalPort 8902 | Select-Object -ExpandProperty OwningProcess -Unique)
if (Compare-Object $auxOwners $afterAuxOwners) { throw 'Workbench listener unexpectedly changed' }
$codeHashes = @{}
Get-ChildItem (Join-Path $pocRoot 'app/services') -Filter '*.py' | ForEach-Object {
    $codeHashes[$_.Name] = (Get-FileHash -LiteralPath $_.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
}
$record = @{
    old_server_id=$oldServerId; launcher_id=$newLauncher.Id; new_server_id=$newServerId[0]
    restarted_at=$before.ToString('o'); verified_at=(Get-Date).ToString('o')
    health=$health; version=$onlineSkill.version; content_hash=$onlineSkill.content_hash
    workbench_listener_unchanged=$true; workbench_process_ids=$afterAuxOwners; service_sha256=$codeHashes
}
$record | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath (Join-Path $evidenceRoot 'online-activation.json') -Encoding utf8
Write-Output "ONLINE_VERSION=$($onlineSkill.version) NEW_PID=$($newServerId[0]) WORKBENCH_UNCHANGED=True"
