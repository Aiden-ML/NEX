# Diagnose the checkout and optionally run its existing local gates without starting services.
param(
    [Parameter(Mandatory = $true)][string]$BackendPython,
    [switch]$RunChecks
)

$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$pythonPath = (Resolve-Path -LiteralPath $BackendPython).Path
$previousPythonPath = $env:PYTHONPATH

function Get-CandidateFingerprint {
    # Include dirty and untracked source files; HEAD alone does not identify this checkout.
    $sourcePaths = @(& git -c core.quotepath=false -C $projectRoot ls-files --cached --others --exclude-standard -- src tests scripts examples evals frontend pyproject.toml Dockerfile)
    if ($LASTEXITCODE -ne 0) { throw 'Cannot enumerate candidate source files.' }
    # Use ordinal ordering so Windows PowerShell and PowerShell 7 hash the same tree.
    $uniquePaths = [Collections.Generic.HashSet[string]]::new([StringComparer]::Ordinal)
    foreach ($sourcePath in $sourcePaths) { [void]$uniquePaths.Add($sourcePath) }
    $orderedPaths = [string[]]@($uniquePaths)
    [Array]::Sort($orderedPaths, [StringComparer]::Ordinal)
    $manifest = foreach ($relativePath in $orderedPaths) {
        $absolutePath = Join-Path $projectRoot $relativePath
        if (Test-Path -LiteralPath $absolutePath -PathType Leaf) {
            $hash = (Get-FileHash -LiteralPath $absolutePath -Algorithm SHA256).Hash.ToLowerInvariant()
            "$relativePath $hash"
        }
    }
    $algorithm = [Security.Cryptography.SHA256]::Create()
    try {
        $bytes = [Text.Encoding]::UTF8.GetBytes(($manifest -join "`n"))
        return ([BitConverter]::ToString($algorithm.ComputeHash($bytes))).Replace('-', '').ToLowerInvariant()
    } finally { $algorithm.Dispose() }
}

function Invoke-RequiredCommand {
    param([string]$Command, [string[]]$Arguments)
    & $Command @Arguments
    if ($LASTEXITCODE -ne 0) { throw "Check failed: $Command $($Arguments -join ' ')" }
}

Push-Location $projectRoot
try {
    $env:PYTHONPATH = Join-Path $projectRoot 'src'
    $initialFingerprint = Get-CandidateFingerprint
    $revision = (& git rev-parse HEAD).Trim()
    $dirtyEntries = @(& git status --short).Count
    Write-Output "candidate_head=$revision"
    Write-Output "candidate_dirty_entries=$dirtyEntries"
    Write-Output "candidate_source_sha256=$initialFingerprint"
    # Windows PowerShell 5 removes embedded double quotes when passing native arguments.
    $importCheck = @'
import sys
import importlib.metadata as metadata
import agentic_rag.api.app
print('backend_import=ok')
print('python=' + sys.version.split()[0])
for package in ('fast-agent-mcp', 'finrobot', 'edgartools'):
    print(package + '=' + metadata.version(package))
'@
    Invoke-RequiredCommand $pythonPath @('-c', $importCheck)
    Invoke-RequiredCommand $pythonPath @('-m', 'agentic_rag.api', '--help')
    Invoke-RequiredCommand 'node' @('--version')
    Invoke-RequiredCommand 'pnpm' @('--version')
    if ($RunChecks) {
        Invoke-RequiredCommand $pythonPath @('-m', 'unittest', 'discover', '-s', 'tests', '-v')
        Push-Location (Join-Path $projectRoot 'frontend')
        try {
            Invoke-RequiredCommand 'pnpm' @('test')
            Invoke-RequiredCommand 'pnpm' @('build')
        } finally { Pop-Location }
    }
    $finalFingerprint = Get-CandidateFingerprint
    Write-Output "candidate_source_after_sha256=$finalFingerprint"
    if ($initialFingerprint -ne $finalFingerprint) {
        throw 'Candidate source changed during verification. Repeat affected checks after edits stop.'
    }
    Write-Output "checks_ran=$([bool]$RunChecks)"
    Write-Output 'diagnostics=passed'
} finally {
    $env:PYTHONPATH = $previousPythonPath
    Pop-Location
}
