# Adds Windows Defender exclusions for the bot's own program files.
# Run in an elevated PowerShell: powershell -ExecutionPolicy Bypass -File .\scripts\defender-exclusions.ps1
#
# Downloaded media stays scanned: neither data\ nor the project root is excluded,
# and no process is. A process exclusion such as "python.exe" would apply to every
# Python program on the computer, not just to the bot.
#
# -RemoveOld takes back the wider exclusions an earlier version of this script added.
param([switch]$RemoveOld)
$ErrorActionPreference = 'Stop'

$root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$preference = Get-MpPreference
$knownPaths = @($preference.ExclusionPath | Where-Object { $_ })
$knownProcesses = @($preference.ExclusionProcess | Where-Object { $_ })

if ($RemoveOld) {
    foreach ($path in @($root, (Join-Path $root 'data'))) {
        if ($knownPaths -contains $path) {
            Remove-MpPreference -ExclusionPath $path
            Write-Host "kaldırıldı: $path"
        }
    }
    foreach ($process in @('python.exe', 'ffmpeg.exe', 'ffprobe.exe', 'bun.exe')) {
        if ($knownProcesses -contains $process) {
            Remove-MpPreference -ExclusionProcess $process
            Write-Host "kaldırıldı: $process"
        }
    }
}

foreach ($path in @((Join-Path $root '.venv'), (Join-Path $root 'vendor'))) {
    if (-not (Test-Path -LiteralPath $path)) { continue }
    if ($knownPaths -contains $path) {
        Write-Host "zaten muaf: $path"
        continue
    }
    Add-MpPreference -ExclusionPath $path
    Write-Host "eklendi: $path"
}

Write-Host 'Tamam. Geri almak için: Remove-MpPreference -ExclusionPath ...'
