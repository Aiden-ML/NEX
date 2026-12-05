# Start this project's local preview without changing other projects or services.
param([switch]$SkipTaskboard)

$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$previewUrl = 'http://localhost:3002'
$nextCli = Join-Path $projectRoot 'node_modules/next/dist/bin/next'
if (-not (Test-Path -LiteralPath $nextCli)) { throw 'Install dependencies with pnpm install first.' }
if (-not $SkipTaskboard) {
    & (Join-Path $PSScriptRoot 'start-taskboard.ps1')
}
$listener = Get-NetTCPConnection -State Listen -LocalPort 3002 -ErrorAction SilentlyContinue
if ($listener) {
    $response = Invoke-WebRequest -UseBasicParsing -Uri $previewUrl -TimeoutSec 20
    if ($response.Content -notmatch '<title>NEX</title>') { throw 'Port 3002 belongs to another service.' }
    Write-Output "NEX is already running: $previewUrl"
    return
}
$logDirectory = Join-Path $projectRoot '.runtime'
New-Item -ItemType Directory -Force -Path $logDirectory | Out-Null
$nodeBinary = (Get-Command node -ErrorAction Stop).Source
$previewArguments = @(('"' + $nextCli + '"'), 'dev', '--hostname', '127.0.0.1', '--port', '3002')
$process = Start-Process -FilePath $nodeBinary -ArgumentList $previewArguments -WorkingDirectory $projectRoot -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $logDirectory 'frontend.log') -RedirectStandardError (Join-Path $logDirectory 'frontend.error.log')
$process.Id | Set-Content -LiteralPath (Join-Path $logDirectory 'frontend.pid')
Write-Output "NEX started (PID $($process.Id)): $previewUrl"
