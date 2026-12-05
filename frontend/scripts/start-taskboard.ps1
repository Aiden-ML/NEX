# Run the existing sibling Taskboard service on loopback, preserving its original SQLite data.
$ErrorActionPreference = 'Stop'
$taskboardRoot = if ($env:NEX_TASKBOARD_ROOT) {
    [System.IO.Path]::GetFullPath($env:NEX_TASKBOARD_ROOT)
} else {
    Join-Path (Split-Path -Parent (Split-Path -Parent $PSScriptRoot)) 'dashi-taskboard'
}
$taskboardUrl = 'http://127.0.0.1:47823'
$serverEntry = Join-Path $taskboardRoot 'server/index.mjs'
$webEntry = Join-Path $taskboardRoot 'dist/web/index.html'
$listener = Get-NetTCPConnection -State Listen -LocalPort 47823 -ErrorAction SilentlyContinue
if ($listener) {
    $health = Invoke-RestMethod -Uri "$taskboardUrl/health" -TimeoutSec 5
    if ($health.status -ne 'ok') { throw 'Port 47823 is not a healthy Taskboard service.' }
    Write-Output "Taskboard is already running: $taskboardUrl"
    return
}

if (-not (Test-Path -LiteralPath $serverEntry)) { throw "Taskboard project not found: $taskboardRoot. Set NEX_TASKBOARD_ROOT or start the frontend with -SkipTaskboard." }
if (-not (Test-Path -LiteralPath $webEntry)) { throw 'Build dashi-taskboard first with npm run build:web.' }

$logDirectory = Join-Path (Split-Path -Parent $PSScriptRoot) '.runtime'
New-Item -ItemType Directory -Force -Path $logDirectory | Out-Null
$nodeBinary = (Get-Command node -ErrorAction Stop).Source
$taskboardEnvironment = @{
    CODEX_TASKBOARD_HOST = '127.0.0.1'
    CODEX_TASKBOARD_PORT = '47823'
    CODEX_TASKBOARD_DATA_DIR = (Join-Path $taskboardRoot '.data')
}
$previousEnvironment = @{}
try {
    foreach ($entry in $taskboardEnvironment.GetEnumerator()) {
        $previousEnvironment[$entry.Key] = [Environment]::GetEnvironmentVariable($entry.Key, 'Process')
        [Environment]::SetEnvironmentVariable($entry.Key, $entry.Value, 'Process')
    }
    $process = Start-Process -FilePath $nodeBinary -ArgumentList ('"' + $serverEntry + '"') -WorkingDirectory $taskboardRoot -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $logDirectory 'taskboard.log') -RedirectStandardError (Join-Path $logDirectory 'taskboard.error.log')
} finally {
    foreach ($entry in $previousEnvironment.GetEnumerator()) {
        [Environment]::SetEnvironmentVariable($entry.Key, $entry.Value, 'Process')
    }
}
$process.Id | Set-Content -LiteralPath (Join-Path $logDirectory 'taskboard.pid')
for ($attempt = 0; $attempt -lt 30; $attempt++) {
    if ($process.HasExited) { throw "Taskboard exited. See $logDirectory/taskboard.error.log" }
    try {
        $health = Invoke-RestMethod -Uri "$taskboardUrl/health" -TimeoutSec 1
        if ($health.status -eq 'ok') {
            Write-Output "Taskboard started (PID $($process.Id)): $taskboardUrl"
            return
        }
    } catch {
        Start-Sleep -Milliseconds 200
    }
}
throw "Taskboard startup timed out. See $logDirectory/taskboard.error.log"
