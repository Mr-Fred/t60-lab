<#
.SYNOPSIS
    Run t60-lab Move #2 snapshot recorder safely on Desktop Windows.
.DESCRIPTION
    Executes `.venv\Scripts\python.exe -m t60_lab.cli record` with explicit UTF-8 output
    and writes logs locally. Defaults to mock mode for safe dry runs.
#>
[CmdletBinding()]
param(
    [ValidateSet("mock", "historical", "live", "hybrid")]
    [string]$Mode = "mock",

    [string]$DataDir = "G:\My Drive\t60-lab\data",

    [string]$Leagues = "F1,SP1,D1,I1,P1,N1,B1",

    [double]$QuotaStopPct = 0.85,

    [string]$LiveLeague = "B1",

    [string]$LineupProvider = "null",

    [int]$HistoricalLookbackDays = 10
)

$ErrorActionPreference = "Stop"
$env:PYTHONUTF8 = "1"

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$PythonExe = Join-Path $RepoRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $PythonExe)) {
    throw "Missing virtualenv Python at $PythonExe. Run 'uv sync --locked' first."
}

$ResolvedDataDir = if ([System.IO.Path]::IsPathRooted($DataDir)) {
    $DataDir
} else {
    Join-Path $RepoRoot $DataDir
}
$LogDir = Join-Path $ResolvedDataDir "logs"
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null
$LogFile = Join-Path $LogDir ("recorder_" + (Get-Date -Format "yyyy-MM-dd") + ".log")

Push-Location $RepoRoot
try {
    $exitCode = 0
    $prevErrorAction = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        & $PythonExe -m t60_lab.cli record `
            --mode $Mode `
            --data-dir $DataDir `
            --leagues $Leagues `
            --quota-stop-pct $QuotaStopPct `
            --live-league $LiveLeague `
            --lineup-provider $LineupProvider `
            --historical-lookback-days $HistoricalLookbackDays 2>&1 |
            ForEach-Object { "$_" } |
            Tee-Object -FilePath $LogFile -Append
        $exitCode = $LASTEXITCODE
    }
    finally {
        $ErrorActionPreference = $prevErrorAction
    }
    if ($exitCode -ne 0) {
        exit $exitCode
    }
}
finally {
    Pop-Location
}
