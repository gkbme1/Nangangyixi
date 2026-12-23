投料导航Demo 服务器方式部署（管理员 PowerShell）

1. 解压到 D:\FeedNavServer，数据放 D:\FeedNavData
2. 设置访问口令（至少 6 位）
   D:\FeedNavServer\backend\FeedNavBackendCli.exe --data-dir D:\FeedNavData --set-passcode
3. 添加防火墙规则
   powershell -ExecutionPolicy Bypass -File D:\FeedNavServer\server-tools\setup-firewall.ps1
4. 注册开机自启并立即启动
   powershell -ExecutionPolicy Bypass -File D:\FeedNavServer\server-tools\register-startup.ps1

首次启动要生成演示数据，浏览器会显示进度。

维护
  停止    Stop-ScheduledTask  -TaskName "FeedNavDemo Server"
  启动    Start-ScheduledTask -TaskName "FeedNavDemo Server"
  重置演示数据（先停止任务）
          D:\FeedNavServer\backend\FeedNavBackendCli.exe --data-dir D:\FeedNavData --reset-demo-data
  修改口令后需停止再启动任务。
  日志    D:\FeedNavData\logs\backend.log

带 Cli 的程序有控制台窗口，用于输入口令和看报错；FeedNavBackend.exe 是无窗口的服务程序。
