$ErrorActionPreference = 'Stop'
$pocRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
if ($pocRoot -ne 'D:\Glow\Projects\bidding\backend') { throw 'Unexpected workspace' }
$evidenceRoot = Join-Path $pocRoot 'var/quality/s2-implementation-2026-10-29/d52-review'
$recordPath = Join-Path $evidenceRoot 'online-activation.json'
if (Test-Path -LiteralPath $recordPath) { throw 'Activation evidence already exists' }
if (Get-NetTCPConnection -State Listen -LocalPort 8901 -ErrorAction SilentlyContinue) { throw '8901 occupied; no process will be stopped' }
$auxOwners = @(Get-NetTCPConnection -State Listen -LocalPort 8902 -ErrorAction SilentlyContinue | Select-Object -ExpandProperty OwningProcess -Unique)
$env:BIDPOC_DATABASE_URL = 'postgresql+psycopg://bid_poc:bid_poc_dev@localhost:15432/bid_poc'
$env:HTTP_PROXY = 'http://192.168.1.10:8886'
$env:HTTPS_PROXY = $env:HTTP_PROXY
Remove-Item Env:ALL_PROXY -ErrorAction SilentlyContinue
$env:NO_PROXY = 'localhost,127.0.0.1,::1'
$started = Get-Date
$launcher = Start-Process -FilePath (Join-Path $pocRoot '.venv/Scripts/python.exe') `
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
if (-not $health -or $health.app -ne 'water-bid-poc' -or $health.status -ne 'ok') { throw 'POC did not become healthy' }
$online = Invoke-RestMethod 'http://127.0.0.1:8901/api/v1/skills/water_design_v1' -Headers @{'X-POC-User'='alice'} -TimeoutSec 10
if ($online.version -ne '1.5.56' -or $online.content_hash -ne '7b99ab44cc04fb77d39d556d226d8992582edcaa070757a081ff6d05ded2aedb') { throw 'Unexpected online package' }
$owners = @(Get-NetTCPConnection -State Listen -LocalPort 8901 | Select-Object -ExpandProperty OwningProcess -Unique)
if ($owners.Count -ne 1) { throw 'Cannot verify listener identity' }
$server = Get-CimInstance Win32_Process -Filter "ProcessId=$($owners[0])"
if ($server.CommandLine -notmatch 'uvicorn app\.main:app --host 127.0.0.1 --port 8901' -or $server.CreationDate -lt $started.AddSeconds(-1)) { throw 'Unexpected server process' }
$afterAux = @(Get-NetTCPConnection -State Listen -LocalPort 8902 -ErrorAction SilentlyContinue | Select-Object -ExpandProperty OwningProcess -Unique)
if (Compare-Object $auxOwners $afterAux) { throw 'Workbench listener changed' }
$hashes = @{}
Get-ChildItem (Join-Path $pocRoot 'app/services') -Filter '*.py' | ForEach-Object { $hashes[$_.Name] = (Get-FileHash -LiteralPath $_.FullName -Algorithm SHA256).Hash.ToLowerInvariant() }
@{verified_at=(Get-Date).ToString('o'); started_at=$started.ToString('o'); health=$health; version=$online.version; content_hash=$online.content_hash; new_server_id=$owners[0]; launcher_id=$launcher.Id; server_command=$server.CommandLine; server_created=$server.CreationDate.ToString('o'); workbench_listener_unchanged=$true; workbench_process_ids=$afterAux; service_sha256=$hashes; previous_listener_absent=$true; stopped_processes=@(); durability='Verified now; cross-turn persistence is not established'} | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath $recordPath -Encoding utf8
Write-Output "ONLINE_VERSION=$($online.version) PID=$($owners[0]) WORKBENCH_UNCHANGED=True"
