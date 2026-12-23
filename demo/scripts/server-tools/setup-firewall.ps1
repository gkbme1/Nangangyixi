# 为后端添加入站规则（仅“域”和“专用”网络）。用管理员 PowerShell 执行。
#requires -RunAsAdministrator
$ErrorActionPreference = "Stop"
$exe  = (Resolve-Path "$PSScriptRoot\..\backend\FeedNavBackend.exe").Path
$name = "FeedNavDemo Server"
Get-NetFirewallRule -DisplayName $name -ErrorAction SilentlyContinue | Remove-NetFirewallRule
New-NetFirewallRule -DisplayName $name -Direction Inbound -Action Allow -Program $exe -Profile Domain,Private | Out-Null
Write-Host "已添加防火墙规则：$exe"
Write-Host "若本机网络类型是“公用”，规则不生效，需改为“专用”。"
