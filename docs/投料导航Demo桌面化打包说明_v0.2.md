# 投料导航 Demo 桌面化打包说明 v0.2

> v0.2 变更：新增第 10 节“网页与客户端双模式”；第 0、3.4、5、6.5、7.2、11、12 节相应调整。

> 用途：把已实现的 Demo（后端 FastAPI + 前端 React/Vite，见《投料导航Demo开发说明 v0.2》及《修改说明 v0.3》）改造成 **Windows 桌面客户端**：Electron 作为客户端外壳，后端用 PyInstaller 打包成 exe，由客户端自动拉起。
> 本文只涉及打包与启动方式，业务功能不变。

---

## 0. 约束与决策

| 项 | 决策 |
|---|---|
| 操作系统 | Windows 10 / 11，x64 |
| 客户端 | Electron（自带 Chromium 与 Node.js，不依赖 WebView2 或系统浏览器） |
| 后端 | Python 3.11 x64 + PyInstaller，`onedir` 形式（文件夹），不做单文件 exe |
| 安装包 | electron-builder 生成 NSIS 安装程序；按“所有用户”安装，需要管理员权限 |
| 用户电脑 | **不需要安装任何其他软件**（无需 Python、Node.js、浏览器、运行库） |
| 网络 | 离线可用；前端资源全部打包在本地；客户端方式下后端只监听 `127.0.0.1` |
| 访问方式 | 同一套前端既可在客户端中使用，也可通过浏览器访问（见第 10 节） |
| 暂不考虑 | 代码签名、杀毒软件误报、自动更新、Win7 |
| 名称约定 | 显示名称“投料导航Demo”；**所有目录和可执行文件名使用英文 `FeedNavDemo`**，避免中文路径引起的打包和编码问题 |

---

## 1. 总体结构

```
用户双击“投料导航Demo”快捷方式
        │
        ▼
FeedNavDemo.exe（Electron 主进程）
  1. 单实例检查
  2. 显示启动画面
  3. 准备数据目录
  4. 选一个空闲端口、生成随机令牌
  5. 拉起后端：resources\backend\FeedNavBackend.exe --port --data-dir --parent-pid
  6. 轮询 http://127.0.0.1:<port>/api/health，直到就绪
  7. 打开主窗口，加载本地前端页面
        │                         ▲
        ▼                         │ HTTP / WebSocket（127.0.0.1，带令牌）
  渲染进程（React 前端） ───────────┘
        │
关闭主窗口 → 主进程通知后端退出 → 超时则强制结束后端进程
```

- 后端始终是 Electron 的**子进程**，客户端关闭后端就退出；后端还会监视父进程，父进程异常消失时自行退出，不留残留进程。
- 前端通过 preload 暴露的接口拿到后端地址和令牌，不在代码里写死端口。

---

## 2. 目录结构

### 2.1 源码仓库（在原 Demo 仓库上新增 `desktop/` 与构建脚本）
```
demo/
├─ backend/                 # 原后端，新增 run_server.py、backend.spec、paths.py
├─ frontend/                # 原前端，调整 API 地址获取方式与路由
├─ config/                  # 原配置与本体（作为“出厂默认”打进安装包）
├─ desktop/                 # 新增：Electron 工程
│  ├─ package.json
│  ├─ main.js
│  ├─ preload.js
│  ├─ splash.html
│  ├─ build/                # 图标 icon.ico、installer.nsh
│  ├─ renderer/             # 构建时复制前端 dist（不入库）
│  └─ resources-src/        # 构建时复制后端 dist 与默认配置（不入库）
├─ scripts/
│  └─ build.ps1             # 一键构建
└─ VERSION                  # 版本号唯一来源，如 0.3.0
```

### 2.2 安装后
```
C:\Program Files\FeedNavDemo\
├─ FeedNavDemo.exe                 # Electron 主程序
├─ resources\
│  ├─ app.asar                     # 主进程、preload、前端页面
│  ├─ backend\
│  │  ├─ FeedNavBackend.exe
│  │  └─ _internal\...             # Python 运行时与依赖（PyInstaller onedir）
│  └─ default-config\              # 出厂默认配置与本体（只读）
└─ ...（Electron 运行文件）

C:\ProgramData\FeedNavDemo\        # 数据目录（安装时创建，所有用户可写）
├─ config\                         # 运行配置（首次启动从 default-config 复制）
├─ ontology\                       # 本体定义态（同上）
├─ data\                           # SQLite、Parquet（历史批次、标注、经验、会话）
└─ logs\                           # backend.log、desktop.log
```

---

## 3. 后端改造（backend/）

### 3.1 启动入口 `run_server.py`
- 命令行参数：`--port`（必填）、`--data-dir`（必填）、`--token`（客户端方式必填，也可用环境变量 `FEEDNAV_TOKEN`；服务器方式可省略）、`--parent-pid`（可选）、`--log-level`（默认 info）；网页访问相关参数见第 10.2 节。
- 只监听 `127.0.0.1`（默认）；不开启 reload；不使用多 worker。
- 入口最前面调用 `multiprocessing.freeze_support()`。
- 端口被占用时立即以退出码 `10` 退出，并写日志。

```python
# run_server.py（示意）
import argparse, multiprocessing, os, sys, threading, time
import uvicorn

def watch_parent(pid: int):
    import psutil
    while True:
        if not psutil.pid_exists(pid):
            os._exit(0)
        time.sleep(2)

def main():
    multiprocessing.freeze_support()
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, required=True)
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--token", default=os.environ.get("FEEDNAV_TOKEN"))
    ap.add_argument("--parent-pid", type=int)
    ap.add_argument("--log-level", default="info")
    a = ap.parse_args()

    from backend import paths
    paths.init(data_dir=a.data_dir)          # 设定数据目录，首次运行复制默认配置
    from backend.api.app import create_app
    app = create_app(token=a.token)

    if a.parent_pid:
        threading.Thread(target=watch_parent, args=(a.parent_pid,), daemon=True).start()

    uvicorn.run(app, host="127.0.0.1", port=a.port,
                log_config=paths.uvicorn_log_config(a.log_level), access_log=False)

if __name__ == "__main__":
    main()
```

### 3.2 路径处理 `paths.py`
- **只读资源**（出厂默认配置、本体）：打包后位于 `sys._MEIPASS` 或 exe 同级的 `default-config`；开发时位于仓库 `config/`。统一由 `paths.resource_dir()` 返回。
- **可写数据**：一律放在 `--data-dir` 下（安装后为 `C:\ProgramData\FeedNavDemo`），代码中**不得**向安装目录写任何文件。
- **首次运行初始化**：若数据目录下没有 `config/`、`ontology/`，从默认配置复制过去；已存在则**不覆盖**。
- 所有路径使用 `pathlib`，文件读写显式指定 `encoding="utf-8"`。

### 3.3 新增接口
| 接口 | 说明 |
|---|---|
| `GET /api/health` | 不需要令牌；返回 `{status: "ok" \| "initializing", version, onto_version, init_progress}` |
| `POST /api/shutdown` | 需要令牌；停止模拟器与后台任务，保存状态后退出进程 |
| `POST /api/admin/reset-demo-data` | 需要令牌；清空数据目录中的业务数据并重新生成历史批次（菜单“恢复演示数据”调用） |
| `POST /api/admin/reset-config` | 需要令牌；用出厂默认配置覆盖数据目录中的 config 与 ontology（先自动备份） |

### 3.4 令牌与跨域
- 除 `/api/health` 外，所有 HTTP 请求校验请求头 `X-FeedNav-Token`；WebSocket 在查询参数 `?token=` 中校验。
- CORS 允许的来源：`app://feednav`（打包后）与 `http://localhost:5173`（前端开发模式）。
- 网页方式（浏览器访问）使用口令登录与会话 Cookie，见第 10.2 节；两类校验并存。

### 3.5 首次启动较慢
首次启动需要生成 12 个历史批次。生成过程放到后台任务，`/api/health` 先返回 `initializing` 和进度（0～100），Electron 的启动画面显示进度；生成完成后再返回 `ok`。

### 3.6 日志
写入 `<data-dir>/logs/backend.log`，按大小轮转（10 MB × 5 个）。未捕获异常也要写入日志。

---

## 4. PyInstaller 打包（backend/backend.spec）

- 在一台 **Win10/11 x64** 电脑上打包（PyInstaller 不能跨平台打包）。
- 使用虚拟环境，只安装运行所需依赖，避免把开发工具打进去。
- 先打一个带控制台窗口的调试版（`console=True`）验证，再打正式版（`console=False`）。

```python
# backend.spec（示意）
from PyInstaller.utils.hooks import collect_submodules, collect_data_files

hidden = (
    collect_submodules("uvicorn")
    + ["uvicorn.logging", "uvicorn.loops.auto", "uvicorn.protocols.http.auto",
       "uvicorn.protocols.websockets.auto", "uvicorn.lifespan.on"]
    + collect_submodules("websockets")
    + ["pyarrow.vendored.version", "networkx"]
)

a = Analysis(
    ["run_server.py"],
    pathex=[".."],
    hiddenimports=hidden,
    datas=collect_data_files("pyarrow") + [("../config", "default-config")],
    excludes=["tkinter", "matplotlib", "IPython", "pytest"],
)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True,
          name="FeedNavBackend", console=False, upx=False)
coll = COLLECT(exe, a.binaries, a.datas, name="backend", upx=False)
```

构建与自测：
```powershell
cd demo\backend
pyinstaller backend.spec --noconfirm --clean
.\dist\backend\FeedNavBackend.exe --port 18080 --data-dir D:\tmp\feednav --token test
# 另开窗口
curl http://127.0.0.1:18080/api/health
```
若实际依赖了 scipy、scikit-learn 等库，按运行时报错补充 `hiddenimports`。打包产物 `dist\backend\` 整个文件夹交给 Electron。

---

## 5. 前端改造（frontend/）

| 项 | 改动 |
|---|---|
| 后端地址 | 不再写死。客户端中从 `window.feedNav.getBackendInfo()` 取得；开发模式用环境变量 `VITE_BACKEND_URL`；浏览器访问时用当前页面地址（判定顺序见第 10.3 节） |
| 请求封装 | 所有 HTTP 请求统一加请求头 `X-FeedNav-Token`；WebSocket 地址附加 `?token=` |
| 路由 | 改用 `HashRouter`（本地协议下刷新不会 404） |
| 构建 | `vite.config` 设置 `base: './'`；输出 `dist/` |
| 资源 | ECharts、字体、图标全部来自 npm 依赖或本地文件，不引用任何外网地址 |
| 断线提示 | WebSocket 断开时显示“后端连接中断，正在重连”，自动重连 |

（`backendInfo()` 的完整写法见第 10.3 节。）

---

## 6. Electron 客户端（desktop/）

### 6.1 启动流程（main.js）
1. `app.requestSingleInstanceLock()`：已在运行则激活已有窗口并退出。
2. 注册自定义协议 `app://feednav/`，映射到打包内的 `renderer/` 目录（代替 `file://`）。
3. 显示启动画面 `splash.html`（显示“正在启动服务…”与初始化进度）。
4. 确定数据目录：`%PROGRAMDATA%\FeedNavDemo`；不存在则创建（正常情况下由安装程序创建，见 7.2）。
5. 选择空闲端口：先试 18080，被占用则向系统申请一个随机空闲端口。
6. 生成 32 位随机令牌。
7. 拉起后端：
   ```js
   spawn(backendExe, ["--port", port, "--data-dir", dataDir,
                      "--token", token, "--parent-pid", process.pid],
         { cwd: backendDir, windowsHide: true, stdio: ["ignore", "pipe", "pipe"] })
   ```
   后端的标准输出与错误输出追加写入 `logs\desktop.log`。
8. 每 500 ms 轮询 `/api/health`：`initializing` 时更新启动画面进度；`ok` 时进入下一步。超时时间：首次启动 180 s，之后 60 s。
9. 创建主窗口并加载 `app://feednav/index.html`，关闭启动画面。

### 6.2 异常处理
| 情况 | 处理 |
|---|---|
| 后端进程启动后立即退出 | 弹窗“服务启动失败”，显示退出码与日志路径，提供“重试”“打开日志目录”“退出” |
| 健康检查超时 | 同上 |
| 运行中后端意外退出 | 主窗口显示遮罩“服务已停止”，提供“重新启动服务” |

### 6.3 退出流程
1. 主窗口关闭或选择“退出”时，调用 `POST /api/shutdown`。
2. 最多等待 5 秒，后端进程仍未退出则执行 `taskkill /PID <pid> /T /F`。
3. 再退出 Electron。

### 6.4 安全设置
- `contextIsolation: true`、`nodeIntegration: false`、`sandbox: true`。
- 禁止打开新窗口和跳转到外部地址。
- preload 只暴露以下接口：

```js
// preload.js
const { contextBridge, ipcRenderer } = require("electron");
contextBridge.exposeInMainWorld("feedNav", {
  getBackendInfo: () => ipcRenderer.invoke("backend-info"),   // {baseUrl, wsUrl, token}
  openLogsDir:    () => ipcRenderer.invoke("open-logs-dir"),
  openDataDir:    () => ipcRenderer.invoke("open-data-dir"),
  getVersions:    () => ipcRenderer.invoke("versions"),       // 客户端、后端、本体版本
});
```

### 6.5 窗口与菜单
- 主窗口默认 1600 × 1000，最小 1280 × 800，标题“投料导航Demo”。
- 菜单：
  - 文件：退出
  - 工具：恢复演示数据、恢复默认配置（均先弹窗确认）；局域网访问…（见第 10.4 节）
  - 帮助：打开日志目录、打开数据目录、关于（显示客户端、后端、本体版本）

---

## 7. 安装包（electron-builder）

### 7.1 配置（desktop/package.json 的 build 部分，示意）
```json
{
  "name": "feednav-demo",
  "productName": "FeedNavDemo",
  "version": "0.3.0",
  "main": "main.js",
  "build": {
    "appId": "com.example.feednavdemo",
    "productName": "FeedNavDemo",
    "directories": { "output": "release" },
    "files": ["main.js", "preload.js", "splash.html", "renderer/**"],
    "extraResources": [
      { "from": "resources-src/backend", "to": "backend" },
      { "from": "resources-src/default-config", "to": "default-config" }
    ],
    "asar": true,
    "win": {
      "target": [{ "target": "nsis", "arch": ["x64"] }],
      "icon": "build/icon.ico",
      "requestedExecutionLevel": "asInvoker"
    },
    "nsis": {
      "oneClick": false,
      "perMachine": true,
      "allowElevation": true,
      "allowToChangeInstallationDirectory": true,
      "createDesktopShortcut": true,
      "createStartMenuShortcut": true,
      "shortcutName": "投料导航Demo",
      "uninstallDisplayName": "投料导航Demo",
      "artifactName": "FeedNavDemo-Setup-${version}.exe",
      "include": "build/installer.nsh",
      "deleteAppDataOnUninstall": false
    }
  }
}
```
说明：
- `productName` 用英文，安装目录即为 `C:\Program Files\FeedNavDemo`；中文只用于快捷方式、卸载名称和窗口标题。
- 后端放在 `extraResources`，不打进 asar（exe 不能在 asar 内运行）。
- 程序本身以普通权限运行（`asInvoker`），只有安装和卸载需要管理员权限。

### 7.2 数据目录与权限（build/installer.nsh）
> 最终版 `installer.nsh` 以第 10.6 节为准（在本节基础上增加了防火墙规则）。

安装时创建 `C:\ProgramData\FeedNavDemo`，并授予本机“Users”组修改权限，保证任何登录用户运行客户端都能写数据：
```nsis
!macro customInstall
  CreateDirectory "$COMMONPROGRAMDATA\FeedNavDemo"
  nsExec::Exec 'icacls "$COMMONPROGRAMDATA\FeedNavDemo" /grant *S-1-5-32-545:(OI)(CI)M /T'
!macroend

!macro customUnInstall
  ; 默认保留数据目录；如需删除，在卸载界面提示后手动删除
!macroend
```
（`S-1-5-32-545` 为本机 Users 组的 SID，可避免中英文系统组名不同的问题。）

### 7.3 升级与卸载
- 覆盖安装新版本：替换程序文件，**保留** `C:\ProgramData\FeedNavDemo` 下的全部数据与配置。
- 若新版本出厂配置或本体有变化，不自动覆盖用户数据；用户可通过“工具 → 恢复默认配置”手动更新（自动先备份到 `config_backup_<时间>`）。
- 卸载：删除程序文件与快捷方式，保留数据目录。

---

## 8. 一键构建（scripts/build.ps1）

```powershell
$ErrorActionPreference = "Stop"
$root    = Split-Path $PSScriptRoot -Parent
$version = (Get-Content "$root\VERSION").Trim()

# 1. 前端
Push-Location "$root\frontend"
npm ci; npm run build
Pop-Location
Remove-Item "$root\desktop\renderer" -Recurse -Force -ErrorAction SilentlyContinue
Copy-Item "$root\frontend\dist" "$root\desktop\renderer" -Recurse

# 2. 后端
Push-Location "$root\backend"
.\.venv\Scripts\pyinstaller.exe backend.spec --noconfirm --clean
Pop-Location
Remove-Item "$root\desktop\resources-src" -Recurse -Force -ErrorAction SilentlyContinue
New-Item "$root\desktop\resources-src" -ItemType Directory | Out-Null
Copy-Item "$root\backend\dist\backend" "$root\desktop\resources-src\backend" -Recurse
Copy-Item "$root\config" "$root\desktop\resources-src\default-config" -Recurse

# 3. 客户端与安装包
Push-Location "$root\desktop"
npm ci
npm version $version --no-git-tag-version --allow-same-version
npx electron-builder --win nsis --x64
Pop-Location

Write-Host "完成：desktop\release\FeedNavDemo-Setup-$version.exe"
```

开发机需要：Node.js 20 LTS、Python 3.11 x64（含虚拟环境与 PyInstaller）、PowerShell 5+。**用户电脑不需要这些。**

---

## 9. 开发模式

| 方式 | 做法 |
|---|---|
| 纯网页开发（日常） | 后端：`python run_server.py --port 18080 --data-dir D:\tmp\feednav --token dev`；前端：`npm run dev`，`VITE_BACKEND_URL=http://127.0.0.1:18080` |
| 客户端联调 | `desktop/` 下 `npm start`；主进程检测到环境变量 `FEEDNAV_DEV=1` 时，用本机 Python 启动后端源码、加载 `http://localhost:5173`，并打开开发者工具 |

---

## 10. 网页与客户端双模式

### 10.1 目标与运行方式
同一份前端构建产物、同一个后端 exe，支持三种运行方式，只靠启动参数区分：

| 方式 | 适用场景 | 后端如何启动 | 监听 | 谁能访问 | 身份校验 |
|---|---|---|---|---|---|
| **客户端**（默认） | 单机演示 | Electron 拉起 | `127.0.0.1`，随机空闲端口 | 只有本机客户端窗口 | 内部随机令牌，用户无感知 |
| **客户端 + 局域网网页**（用法 A） | 演示时让别人在自己电脑上用浏览器跟看或操作 | Electron 拉起，加 `--host 0.0.0.0 --web` | `0.0.0.0`，固定端口（默认 18080） | 本机客户端 + 局域网浏览器 | 本机窗口用内部令牌；浏览器用访问口令登录 |
| **服务器**（用法 B） | 试点阶段多人使用，不装客户端 | 单独运行后端 exe（可设为开机自启） | `0.0.0.0`，固定端口 | 局域网浏览器 | 访问口令登录 |

浏览器要求：最新版 Chrome 或 Edge。Demo 阶段只在局域网内使用，不启用 HTTPS。

### 10.2 后端改动

**新增启动参数**
| 参数 | 默认 | 说明 |
|---|---|---|
| `--host` | `127.0.0.1` | 监听地址；网页访问时为 `0.0.0.0` |
| `--web` | 关闭 | 开启网页访问：挂载前端页面、启用口令登录 |
| `--static-dir` | 打包内 `web/` | 前端页面目录（开发时可指向 `frontend/dist`） |
| `--set-passcode` | — | 交互式设置访问口令后退出（服务器方式首次部署用） |
| `--reset-demo-data` | — | 重置演示数据后退出（服务器方式的维护命令） |

`--token` 改为可选：客户端方式必须传；服务器方式可以不传（此时不存在内部令牌，只能口令登录）。

**挂载前端页面**
开启 `--web` 时，在注册完 `/api`、`/ws` 路由之后，把前端页面挂到根路径：
```python
from fastapi.staticfiles import StaticFiles
if args.web:
    app.mount("/", StaticFiles(directory=paths.web_dir(args.static_dir), html=True), name="web")
```
浏览器访问 `http://<地址>:18080/` 即打开 Demo；页面与接口同源，不需要跨域设置。

**两类身份校验并存**
| 类型 | 用于 | 方式 |
|---|---|---|
| 内部令牌 | 本机客户端窗口 | 请求头 `X-FeedNav-Token`，WebSocket 查询参数 `?token=`（同第 3.4 节） |
| 网页会话 | 浏览器 | `POST /api/auth/login {passcode, display_name}` 校验口令，成功后写入 HttpOnly Cookie（随机会话 ID，有效期 12 小时）；WebSocket 握手时校验同一 Cookie |

- 新增接口：`/api/auth/login`、`/api/auth/logout`、`/api/auth/me`。
- 新增 `GET /api/env`（无需登录）：返回 `{mode: "desktop" | "web", web_enabled, need_login}`；登录后 `/api/auth/me` 返回 `{display_name, client_id, can_admin}`。
- 访问口令以 PBKDF2 哈希保存在 `<data-dir>/config/web.yaml`，不保存明文。未设置口令时，`--web` 不生效并写日志提示。
- 连续 5 次口令错误，该来源地址锁定 1 分钟。
- `can_admin`：只有本机客户端窗口（内部令牌）为 `true`。“恢复演示数据”“恢复默认配置”“强制收回操作权”只对它开放；网页用户不可用。

**操作权（多人同时打开时防止互相干扰）**
- 所有连接（客户端窗口或浏览器）共享同一套实时数据，WebSocket 广播给所有人。
- 以下“操作类”动作需要持有**操作权**，同一时间只有一个连接持有：
  - 模拟 DCS 面板上的全部操作、外操区操作、自动演示开关；
  - 在线导航的启动与结束、场景切换、“外操确认”、“已阅/不采纳”；
  - 设置页中的倍速等全局设置。
- 离线工具中的标注、批次用途确定、经验确认不加锁，按“后写覆盖”处理，并记录操作人（显示名称）与时间。
- 接口：`GET /api/lock`、`POST /api/lock/acquire`、`POST /api/lock/release`、`POST /api/lock/force`（仅 `can_admin`）。
- 持有者断开连接，或 5 分钟内没有任何操作类动作，操作权自动释放；变化通过 WebSocket 广播。
- 未持有操作权的请求返回 `423`，前端提示“当前由 XXX 操作”。

### 10.3 前端改动
- **后端地址判定顺序**（替换第 5 节示例）：
  1. 存在 `window.feedNav`：客户端方式，向客户端取地址与令牌；
  2. 开发模式（`import.meta.env.DEV`）：使用 `VITE_BACKEND_URL`；
  3. 其他情况：网页方式，接口地址为 `window.location.origin`，WebSocket 为对应的 `ws://` 地址，请求自动携带 Cookie。
  ```ts
  export async function backendInfo() {
    if (window.feedNav) return { ...(await window.feedNav.getBackendInfo()), mode: "desktop" };
    if (import.meta.env.DEV) {
      const base = import.meta.env.VITE_BACKEND_URL ?? "http://127.0.0.1:18080";
      return { baseUrl: base, wsUrl: base.replace("http", "ws"), token: "dev", mode: "desktop" };
    }
    const base = window.location.origin;
    return { baseUrl: base, wsUrl: base.replace("http", "ws"), token: null, mode: "web" };
  }
  ```
- **登录页**：网页方式下，接口返回 `401` 时跳转登录页（访问口令 + 显示名称）；客户端方式永远不出现登录页。
- **功能差异**：网页方式隐藏“打开日志目录”“打开数据目录”“恢复演示数据”“恢复默认配置”；以 `/api/env` 与 `/api/auth/me` 返回的标志为准，不在前端写死。
- **操作权条**：页面顶部常驻一条状态栏：
  - 自己持有：“您正在操作 · 释放操作权”；
  - 他人持有：“当前由 XXX 操作，您处于观看模式 · 申请操作权”（他人空闲超时后可直接取得）；
  - 无人持有：“取得操作权”。
  未持有时，模拟 DCS 面板与导航中的操作类按钮置灰。
- 页面标题与图标在两种方式下一致。

### 10.4 客户端改动（用法 A）
- 菜单“工具 → 局域网访问…”打开设置窗口：
  - 开关“允许局域网通过浏览器访问”；
  - 端口（默认 18080）；
  - 访问口令（设置 / 重置；首次开启时必须设置）；
  - 显示本机全部 IPv4 访问地址，如 `http://192.168.1.20:18080`，可一键复制。
- 设置保存到 `<data-dir>\config\desktop.json`；修改后提示“需要重启服务”，确认后按第 6.3 节流程停止后端，再按新参数拉起。
- 开启时拉起参数为：`--host 0.0.0.0 --port <固定端口> --web --token <随机令牌> ...`。固定端口被占用时**不自动换端口**（其他人需要固定地址），直接弹窗提示更换端口。
- 本机客户端窗口仍使用内部令牌，具备 `can_admin`，可强制收回操作权。

### 10.5 服务器方式（用法 B）
- **获取**：构建脚本额外输出 `FeedNavDemo-Server-<版本>.zip`，内含后端文件夹（已包含前端页面）与 `server-tools\` 下的辅助脚本；也可以直接使用客户端安装目录下的 `resources\backend`。
- **首次部署**（管理员 PowerShell）：
  ```powershell
  # 1. 解压到 D:\FeedNavServer，数据放 D:\FeedNavData
  # 2. 设置访问口令
  D:\FeedNavServer\backend\FeedNavBackend.exe --data-dir D:\FeedNavData --set-passcode
  # 3. 添加防火墙规则（见 10.6）
  D:\FeedNavServer\server-tools\setup-firewall.ps1
  # 4. 注册开机自启（Windows 自带“任务计划程序”，无需额外软件）
  D:\FeedNavServer\server-tools\register-startup.ps1
  ```
- `register-startup.ps1`：用 `Register-ScheduledTask` 创建计划任务，触发器为“系统启动时”，以 SYSTEM 账户运行：
  `FeedNavBackend.exe --host 0.0.0.0 --port 18080 --web --data-dir D:\FeedNavData`，失败后每 1 分钟重试，最多 3 次。
- 维护：停止任务后执行 `--reset-demo-data`，再启动任务；日志在 `D:\FeedNavData\logs\`。
- 服务器方式下没有 `can_admin` 用户，管理操作只能通过上述命令行完成。

### 10.6 防火墙
- 只监听 `127.0.0.1` 时不涉及防火墙。
- 客户端安装包在安装时为后端 exe 添加入站规则（仅“域”和“专用”网络），卸载时删除；规则只在开启局域网访问、后端监听 `0.0.0.0` 时才实际生效：
  ```nsis
  !macro customInstall
    CreateDirectory "$COMMONPROGRAMDATA\FeedNavDemo"
    nsExec::Exec 'icacls "$COMMONPROGRAMDATA\FeedNavDemo" /grant *S-1-5-32-545:(OI)(CI)M /T'
    nsExec::Exec 'netsh advfirewall firewall add rule name="FeedNavDemo Backend" dir=in action=allow program="$INSTDIR\resources\backend\FeedNavBackend.exe" profile=domain,private enable=yes'
  !macroend

  !macro customUnInstall
    nsExec::Exec 'netsh advfirewall firewall delete rule name="FeedNavDemo Backend"'
  !macroend
  ```
  （本段替换第 7.2 节中的 `installer.nsh`。）
- 服务器方式用 `setup-firewall.ps1` 添加同样的规则（程序路径改为实际解压路径）。
- 若现场网络被识别为“公用”网络，规则不生效，需要由 IT 把网络类型改为“专用”或“域”。

### 10.7 构建改动
- `backend.spec` 的 `datas` 增加前端页面：`("../frontend/dist", "web")`。
- `build.ps1` 中前端构建已在后端打包之前，无需调整顺序；在第 2 步之后增加服务器 zip 输出：
  ```powershell
  # 2b. 服务器方式压缩包
  $srv = "$root\desktop\release\server"
  Remove-Item $srv -Recurse -Force -ErrorAction SilentlyContinue
  New-Item "$srv" -ItemType Directory | Out-Null
  Copy-Item "$root\backend\dist\backend" "$srv\backend" -Recurse
  Copy-Item "$root\scripts\server-tools" "$srv\server-tools" -Recurse
  Compress-Archive "$srv\*" "$root\desktop\release\FeedNavDemo-Server-$version.zip" -Force
  ```
- 新增 `scripts/server-tools/`：`setup-firewall.ps1`、`register-startup.ps1`、`README.txt`（部署步骤）。

---

## 11. 验收清单

- [ ] 在一台**全新**的 Win10 与一台 Win11 电脑（未装 Python、Node.js）上，运行安装包即可安装，无需安装其他软件。
- [ ] 安装目录为 `C:\Program Files\FeedNavDemo`；桌面与开始菜单出现“投料导航Demo”快捷方式。
- [ ] 首次启动显示启动画面与初始化进度，完成后进入主界面；离线、在线全部页面功能与网页版一致。
- [ ] 第二次启动在 15 秒内进入主界面【假设目标】。
- [ ] 断网状态下一切功能正常；任务管理器中后端仅监听 127.0.0.1，系统不弹出防火墙提示。
- [ ] 关闭客户端后，任务管理器中没有残留的 `FeedNavBackend.exe`；用任务管理器强制结束客户端，后端也会在数秒内自行退出。
- [ ] 重复双击快捷方式只会激活已有窗口。
- [ ] 18080 端口被其他程序占用时，客户端仍能自动换端口正常启动。
- [ ] 另一个 Windows 普通用户登录后运行客户端，能读写数据。
- [ ] 覆盖安装新版本后，历史批次、标注、经验、本体版本都保留。
- [ ] 卸载后程序文件与快捷方式删除，数据目录保留。
- [ ] “恢复演示数据”“恢复默认配置”可用，执行前有确认，恢复配置前自动备份。
- [ ] 后端启动失败时有明确提示和日志路径；日志按大小轮转。

**双模式**
- [ ] 未开启局域网访问时，其他电脑无法访问；本机浏览器访问 `127.0.0.1` 也不提供页面。
- [ ] 开启局域网访问后，局域网内另一台电脑用 Chrome/Edge 打开显示的地址，输入口令即可使用；页面与客户端一致，客户端专属功能不显示。
- [ ] 口令错误 5 次后锁定 1 分钟；口令以哈希保存。
- [ ] 客户端与两个浏览器同时打开时，实时数据一致；同一时间只有一方能操作模拟 DCS 面板，其余为观看模式；持有者断开或空闲 5 分钟后操作权自动释放；本机客户端可强制收回。
- [ ] 服务器方式：仅用 zip 包（不装客户端）在一台 Win10/11 电脑上完成口令设置、防火墙、开机自启；重启电脑后浏览器可直接访问。
- [ ] 固定端口被占用时给出明确提示，不自动换端口。

---

## 12. 常见问题

| 现象 | 排查 |
|---|---|
| 启动画面一直停留 | 查看 `C:\ProgramData\FeedNavDemo\logs\backend.log`；用调试版（`console=True`）后端在命令行直接运行，看报错 |
| 后端报 `ModuleNotFoundError` | 在 `backend.spec` 的 `hiddenimports` 中补充对应模块，重新打包 |
| 数据写入失败（权限不足） | 检查安装时 7.2 的 `icacls` 是否执行；确认代码没有向安装目录写文件 |
| 页面空白 | 检查前端 `base: './'` 与 `HashRouter`；打开开发者工具（开发模式）查看资源加载路径 |
| 中文显示或文件名乱码 | 确认所有文件读写指定 `utf-8`；目录与文件名使用英文 |
| 其他电脑打不开网页 | 确认已开启局域网访问并重启服务；本机 `netstat -ano \| findstr 18080` 确认监听 `0.0.0.0`；检查防火墙规则与网络类型（公用网络下规则不生效）；确认两台电脑在同一网段 |
| 浏览器反复跳回登录页 | 浏览器禁用了 Cookie，或会话已过期（12 小时）；重新登录 |
| 操作按钮一直是灰色 | 他人持有操作权；点“申请操作权”，或由本机客户端强制收回 |
