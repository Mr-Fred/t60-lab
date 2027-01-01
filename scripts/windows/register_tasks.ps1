<#
.SYNOPSIS
    Register Windows Task Scheduler jobs for t60-lab Move #2 snapshot recording.
.DESCRIPTION
    Supports -WhatIf preview so nothing is modified until you review the schedule.
    Recommended sleep guard (run in elevated PowerShell):
      powercfg /change standby-timeout-ac 0
#>
[CmdletBinding(SupportsShouldProcess = $true)]
param(
    [ValidateSet("mock", "historical", "live", "hybrid")]
    [string]$Mode = "historical",

    [string]$DataDir = "G:\My Drive\t60-lab\data",

    [string]$TaskPrefix = "t60-lab-move2",

    [ValidateSet("Weekly", "Daily")]
    [string]$Schedule = "Weekly",

    [DayOfWeek[]]$DaysOfWeek = @([DayOfWeek]::Monday),

    [Alias("StartTime")]
    [string]$DailyStartTime = "09:00",

    [int]$HistoricalLookbackDays = 10,

    [switch]$ShowPowerTip
)

$ErrorActionPreference = "Stop"
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$RunnerScript = Join-Path $RepoRoot "scripts\windows\run_recorder.ps1"

if ($ShowPowerTip) {
    Write-Host "Power tip (elevated PowerShell): powercfg /change standby-timeout-ac 0"
}

$TaskName = "$TaskPrefix-$Mode"
$CleanDataDir = $DataDir.TrimEnd('\', '/')
$ArgLine = "-NoProfile -ExecutionPolicy Bypass -File `"$RunnerScript`" -Mode $Mode -DataDir `"$CleanDataDir`" -HistoricalLookbackDays $HistoricalLookbackDays"
$Action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument $ArgLine -WorkingDirectory $RepoRoot
if ($Schedule -eq "Weekly") {
    $Trigger = New-ScheduledTaskTrigger -Weekly -DaysOfWeek $DaysOfWeek -At $DailyStartTime
    $ScheduleDesc = "weekly ($($DaysOfWeek -join ', ')) at $DailyStartTime"
} else {
    $Trigger = New-ScheduledTaskTrigger -Daily -At $DailyStartTime
    $ScheduleDesc = "daily at $DailyStartTime"
}
$Settings = New-ScheduledTaskSettingsSet `
    -StartWhenAvailable `
    -WakeToRun `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries

if ($PSCmdlet.ShouldProcess($TaskName, "Register $Schedule Scheduled Task ($ScheduleDesc)")) {
    try {
        Register-ScheduledTask `
            -TaskName $TaskName `
            -Action $Action `
            -Trigger $Trigger `
            -Settings $Settings `
            -Description "t60-lab Move #2 research snapshot recorder (paper/research only)." `
            -Force | Out-Null
    }
    catch {
        if ($_.Exception.Message -match "Access is denied|0x80070005|Unauthorized" -or $_.CategoryInfo.Category -eq "PermissionDenied") {
            Write-Host "Note: -WakeToRun requires elevated PowerShell; retrying without -WakeToRun."
            $FallbackSettings = New-ScheduledTaskSettingsSet `
                -StartWhenAvailable `
                -AllowStartIfOnBatteries `
                -DontStopIfGoingOnBatteries
            Register-ScheduledTask `
                -TaskName $TaskName `
                -Action $Action `
                -Trigger $Trigger `
                -Settings $FallbackSettings `
                -Description "t60-lab Move #2 research snapshot recorder (paper/research only)." `
                -Force | Out-Null
        } else {
            throw
        }
    }
    Write-Host "Registered task '$TaskName' ($ScheduleDesc) -> $RunnerScript ($DataDir)"
}
