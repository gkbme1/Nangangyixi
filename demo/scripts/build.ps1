# 一键构建（桌面化打包说明 §8、§10.7）：前端 → 后端 → 服务器压缩包 → 安装包
#   powershell -ExecutionPolicy Bypass -File scripts\build.ps1
# 需要 Windows x64、Node.js 22.12+、Python 3.11 x64。
# 本文件含中文，须保存为“UTF-8 带 BOM”，否则 Windows PowerShell 5 会乱码。
$ErrorActionPreference = "Stop"
$root    = Split-Path $PSScriptRoot -Parent
$version = (Get-Content "$root\VERSION").Trim()

# 外部程序失败时 PowerShell 不会自动停，逐个检查退出码
function Run([scriptblock]$cmd) {
  & $cmd
  if ($LASTEXITCODE -ne 0) { throw "命令失败（退出码 $LASTEXITCODE）：$cmd" }
}
function Clean($p) { if (Test-Path $p) { Remove-Item $p -Recurse -Force } }

# 1. 前端
Push-Location "$root\frontend"
Run { npm ci }
Run { npm run build }
Pop-Location
Clean "$root\desktop\renderer"
Copy-Item "$root\frontend\dist" "$root\desktop\renderer" -Recurse

# 2. 后端（独立虚拟环境，只装运行所需依赖）
Push-Location "$root\backend"
if (-not (Test-Path ".venv")) { Run { python -m venv .venv } }
Run { .\.venv\Scripts\python.exe -m pip install -r requirements-runtime.txt }
Run { .\.venv\Scripts\pyinstaller.exe backend.spec --noconfirm --clean }
Pop-Location
Clean "$root\desktop\resources-src"
New-Item "$root\desktop\resources-src" -ItemType Directory | Out-Null
Copy-Item "$root\backend\dist\backend" "$root\desktop\resources-src\backend" -Recurse
Copy-Item "$root\config" "$root\desktop\resources-src\default-config" -Recurse

# 2b. 服务器方式压缩包
$srv = "$root\desktop\release\server"
Clean $srv
New-Item $srv -ItemType Directory -Force | Out-Null
Copy-Item "$root\backend\dist\backend" "$srv\backend" -Recurse
Copy-Item "$root\scripts\server-tools" "$srv\server-tools" -Recurse
Compress-Archive "$srv\*" "$root\desktop\release\FeedNavDemo-Server-$version.zip" -Force

# 3. 客户端与安装包
Push-Location "$root\desktop"
Run { npm ci }
Run { npm version $version --no-git-tag-version --allow-same-version }
Run { npx electron-builder --win nsis --x64 }
Pop-Location

Write-Host "完成："
Write-Host "  desktop\release\FeedNavDemo-Setup-$version.exe"
Write-Host "  desktop\release\FeedNavDemo-Server-$version.zip"
