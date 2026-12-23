# 注册开机自启（Windows 任务计划程序，SYSTEM 账户）。用管理员 PowerShell 执行。
#   .\register-startup.ps1 [-DataDir D:\FeedNavData] [-Port 18080]
#requires -RunAsAdministrator
param([string]$DataDir = "D:\FeedNavData", [int]$Port = 18080)
$ErrorActionPreference = "Stop"
$exe  = (Resolve-Path "$PSScriptRoot\..\backend\FeedNavBackend.exe").Path
$name = "FeedNavDemo Server"
if (-not (Test-Path "$DataDir\config\web.yaml")) {
  throw "还没有设置访问口令，先执行：FeedNavBackendCli.exe --data-dir $DataDir --set-passcode"
}
$action   = New-ScheduledTaskAction -Execute $exe -WorkingDirectory (Split-Path $exe) `
              -Argument "--host 0.0.0.0 --port $Port --web --data-dir `"$DataDir`""
$trigger  = New-ScheduledTaskTrigger -AtStartup
$settings = New-ScheduledTaskSettingsSet -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) `
              -ExecutionTimeLimit ([TimeSpan]::Zero) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
Register-ScheduledTask -TaskName $name -Action $action -Trigger $trigger -Settings $settings `
  -User "SYSTEM" -RunLevel Highest -Force | Out-Null
Start-ScheduledTask -TaskName $name
Write-Host "已注册并启动计划任务“$name”。浏览器访问 http://<本机地址>:$Port/"
Write-Host "日志：$DataDir\logs\backend.log"
