param(
    [switch]$Unregister,
    [string]$Time = '04:00'
)

$ErrorActionPreference = 'Stop'
$taskName = 'DiscordVideoBot-LiveSmoke'

if ($Unregister) {
    Unregister-ScheduledTask -TaskName $taskName -Confirm:$false -ErrorAction SilentlyContinue
    Write-Host "Zamanlanmış görev kaldırıldı: $taskName"
    exit 0
}

$projectPath = Split-Path -Parent $PSScriptRoot
$pythonPath = Join-Path $projectPath '.venv\Scripts\python.exe'
$scriptPath = Join-Path $PSScriptRoot 'live_smoke.py'

if (-not (Test-Path -LiteralPath $pythonPath)) {
    throw 'Python sanal ortamı bulunamadı.'
}

$action = New-ScheduledTaskAction -Execute $pythonPath -Argument "`"$scriptPath`"" -WorkingDirectory $projectPath
$trigger = New-ScheduledTaskTrigger -Daily -At $Time
Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger -Force | Out-Null
Write-Host "Günlük canlı duman testi görevi oluşturuldu: $taskName (her gün $Time)"
