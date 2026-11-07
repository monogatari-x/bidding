$ErrorActionPreference = 'Stop'
$pocRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
if ($pocRoot -ne 'D:\Glow\Projects\bidding\backend') { throw 'Unexpected workspace' }
$evidenceRoot = Join-Path $pocRoot 'var/quality/s2-implementation-2026-10-29/r1-release'
if (Test-Path -LiteralPath (Join-Path $evidenceRoot 'online-activation.json')) { throw 'Already activated; inspect evidence first' }
$env:BIDPOC_DATABASE_URL = 'postgresql+psycopg://bid_poc:bid_poc_dev@localhost:15432/bid_poc'
$env:PYTHONIOENCODING = 'utf-8'
$env:HTTP_PROXY = 'http://192.168.1.10:8886'
$env:HTTPS_PROXY = $env:HTTP_PROXY
Remove-Item Env:ALL_PROXY -ErrorAction SilentlyContinue
$env:NO_PROXY = 'localhost,127.0.0.1,::1'
$python = Join-Path $pocRoot '.venv/Scripts/python.exe'
& $python scripts/publish_r1_release.py
if ($LASTEXITCODE -ne 0) { throw 'Release preflight failed; no process stopped' }
$auxBefore = @(Get-NetTCPConnection -State Listen -LocalPort 8902 -ErrorAction SilentlyContinue | Select-Object -ExpandProperty OwningProcess -Unique)
$owners = @(Get-NetTCPConnection -State Listen -LocalPort 8901 -ErrorAction SilentlyContinue | Select-Object -ExpandProperty OwningProcess -Unique)
$stopped = @()
if ($owners.Count -gt 0) {
    if ($owners.Count -ne 1 -or $owners[0] -ne 60428) { throw '8901 owner changed; refusing to stop an unexpected process' }
    $server = Get-CimInstance Win32_Process -Filter "ProcessId=$($owners[0])"
    $launcher = Get-CimInstance Win32_Process -Filter "ProcessId=$($server.ParentProcessId)"
    $oldActivation = Get-Content -LiteralPath (Join-Path $pocRoot 'var/quality/s2-implementation-2026-10-29/d52-review/online-activation.json') -Raw | ConvertFrom-Json
    if ($server.CommandLine -notmatch 'uvicorn app\.main:app --host 127.0.0.1 --port 8901' -or
        $launcher.CommandLine -notlike '*D:\Glow\Projects\bidding\backend\.venv\Scripts\python.exe*' -or
        ([DateTimeOffset]$server.CreationDate).UtcTicks -ne ([DateTimeOffset]$oldActivation.server_created).UtcTicks) { throw 'Listener identity does not match the verified D52 POC process' }
    Stop-Process -Id $server.ProcessId
    $stopped += $server.ProcessId
    for ($i=0; $i -lt 20; $i++) {
        if (-not (Get-NetTCPConnection -State Listen -LocalPort 8901 -ErrorAction SilentlyContinue)) { break }
        Start-Sleep -Milliseconds 200
    }
}
if (Get-NetTCPConnection -State Listen -LocalPort 8901 -ErrorAction SilentlyContinue) { throw '8901 remains occupied' }
& $python scripts/publish_r1_release.py --install
if ($LASTEXITCODE -ne 0) { throw 'Installation failed; inspect rollback state before restarting' }
$started = Get-Date
$newLauncher = Start-Process -FilePath $python -ArgumentList @('-m','uvicorn','app.main:app','--host','127.0.0.1','--port','8901') `
    -WorkingDirectory $pocRoot -WindowStyle Hidden -PassThru `
    -RedirectStandardOutput (Join-Path $evidenceRoot 'online-backend.stdout.log') `
    -RedirectStandardError (Join-Path $evidenceRoot 'online-backend.stderr.log')
$health = $null
for ($i=0; $i -lt 40; $i++) {
    try {
        $health = Invoke-RestMethod 'http://127.0.0.1:8901/healthz' -TimeoutSec 2
        if ($health.app -eq 'water-bid-poc' -and $health.status -eq 'ok') { break }
    } catch { }
    Start-Sleep -Milliseconds 500
}
if (-not $health -or $health.app -ne 'water-bid-poc' -or $health.status -ne 'ok') { throw 'R1 process did not become healthy' }
$online = Invoke-RestMethod 'http://127.0.0.1:8901/api/v1/skills/water_design_v1' -Headers @{'X-POC-User'='alice'} -TimeoutSec 10
$release = Get-Content -LiteralPath (Join-Path $evidenceRoot 'release-manifest.json') -Raw | ConvertFrom-Json
if ($online.version -ne '1.6.0' -or $online.status -ne 'released' -or $online.content_hash -ne $release.content_hash) { throw 'Online package differs from R1' }
$newOwners = @(Get-NetTCPConnection -State Listen -LocalPort 8901 | Select-Object -ExpandProperty OwningProcess -Unique)
if ($newOwners.Count -ne 1) { throw 'Cannot verify new listener' }
$newServer = Get-CimInstance Win32_Process -Filter "ProcessId=$($newOwners[0])"
if ($newServer.CreationDate -lt $started.AddSeconds(-1) -or $newServer.CommandLine -notmatch 'uvicorn app\.main:app --host 127.0.0.1 --port 8901') { throw 'New process identity mismatch' }
$auxAfter = @(Get-NetTCPConnection -State Listen -LocalPort 8902 -ErrorAction SilentlyContinue | Select-Object -ExpandProperty OwningProcess -Unique)
if (Compare-Object $auxBefore $auxAfter) { throw 'Workbench listener changed' }
$hashes = @{}
Get-ChildItem (Join-Path $pocRoot 'app/services') -Filter '*.py' | ForEach-Object { $hashes[$_.Name] = (Get-FileHash -LiteralPath $_.FullName -Algorithm SHA256).Hash.ToLowerInvariant() }
foreach ($prop in $release.consumer_service_sha256.PSObject.Properties) {
    if ($hashes[$prop.Name] -ne $prop.Value) { throw 'Services changed since exact-package tests' }
}
@{verified_at=(Get-Date).ToString('o'); started_at=$started.ToString('o'); version=$online.version; status=$online.status; content_hash=$online.content_hash; health=$health; new_server_id=$newOwners[0]; launcher_id=$newLauncher.Id; stopped_process_ids=$stopped; server_command=$newServer.CommandLine; server_created=$newServer.CreationDate.ToString('o'); workbench_listener_unchanged=$true; workbench_process_ids=$auxAfter; consumer_service_sha256=$hashes; durability='Verified at this time; no claim of cross-session persistence'} | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath (Join-Path $evidenceRoot 'online-activation.json') -Encoding utf8
Write-Output "ONLINE R1 1.6.0 released PID=$($newOwners[0]) WORKBENCH_UNCHANGED=True"
