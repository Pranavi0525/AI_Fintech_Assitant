# Registers a Windows Task Scheduler job that refreshes the stock prices every weekday after the NSE close.
# Run once from the project root in PowerShell:   .\scripts\schedule_stock_refresh.ps1
# Optional:  .\scripts\schedule_stock_refresh.ps1 -Time "16:45"       (local time of this computer; use India time)
# Remove:    Unregister-ScheduledTask -TaskName "FinAvatar-StockRefresh" -Confirm:$false
param([string]$Time = "16:30")

$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root "venv\Scripts\python.exe"
if (-not (Test-Path $python)) { throw "Cannot find $python. Create the venv first." }

$action = New-ScheduledTaskAction -Execute $python -Argument "-m src.phase3.stock_refresh" -WorkingDirectory $root
$trigger = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Monday,Tuesday,Wednesday,Thursday,Friday -At $Time
# StartWhenAvailable: if the computer was off at 16:30, run as soon as it is back on.
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -RunOnlyIfNetworkAvailable -ExecutionTimeLimit (New-TimeSpan -Hours 1)

Register-ScheduledTask -TaskName "FinAvatar-StockRefresh" -Action $action -Trigger $trigger -Settings $settings `
    -Description "Validated refresh of NSE stock prices for FinAvatar (writes reports\stock_data_health.json)" -Force | Out-Null

Write-Host "Scheduled 'FinAvatar-StockRefresh' every weekday at $Time."
Write-Host "Test it now:   Start-ScheduledTask -TaskName FinAvatar-StockRefresh"
Write-Host "Check result:  Get-Content reports\stock_data_health.json | Select-Object -First 12"
