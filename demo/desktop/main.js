// 投料导航Demo 客户端主进程（桌面化打包说明 §6、§10.4）
const { app, BrowserWindow, Menu, WebContentsView, clipboard, dialog, ipcMain, net, protocol, shell } = require('electron')
const fs = require('fs')
const os = require('os')
const path = require('path')
const { pathToFileURL } = require('url')
const { Backend, DEFAULT_PORT } = require('./backend')

const DEV = process.env.FEEDNAV_DEV === '1' && !app.isPackaged
const TITLE = '投料导航Demo'
const ORIGIN = DEV ? 'http://localhost:5173' : 'app://feednav'
const INDEX = DEV ? `${ORIGIN}/` : `${ORIGIN}/index.html`
const LOCAL = path.join(__dirname, 'local')
const ICON = path.join(__dirname, 'build', 'icon.ico')

// 离线运行：关掉 Chromium 自带的后台联网。拼写检查在会话创建时就去下载词典，所以要在 session-created 里关
app.commandLine.appendSwitch('disable-component-update')
app.commandLine.appendSwitch('disable-background-networking')
app.on('session-created', (s) => {
  s.setSpellCheckerDictionaryDownloadURL('app://feednav/no-dictionary/')
  s.setSpellCheckerEnabled(false)
})

protocol.registerSchemesAsPrivileged([{ scheme: 'app', privileges: { standard: true, secure: true, supportFetchAPI: true } }])

const dataDir = process.env.FEEDNAV_DATA_DIR
  || (process.platform === 'win32' ? path.join(process.env.PROGRAMDATA || 'C:\\ProgramData', 'FeedNavDemo') : path.join(app.getPath('appData'), 'FeedNavDemo'))
const lanFile = path.join(dataDir, 'config', 'desktop.json')

let win = null, splash = null, lanWin = null, overlay = null, quitting = false
let backend = null

// ------------------------------------------------------------------- 后端
function backendCommand() {
  if (app.isPackaged) {
    const dir = path.join(process.resourcesPath, 'backend')
    return { exe: path.join(dir, process.platform === 'win32' ? 'FeedNavBackend.exe' : 'FeedNavBackend'), args: [], cwd: dir }
  }
  const root = path.join(__dirname, '..')
  return { exe: process.env.FEEDNAV_PYTHON || 'python', args: [path.join(root, 'backend', 'run_server.py')], cwd: root }
}

function readLan() {
  try {
    const d = JSON.parse(fs.readFileSync(lanFile, 'utf-8'))
    return { enabled: d.lan_enabled === true, port: validPort(d.lan_port) ? d.lan_port : DEFAULT_PORT }
  } catch { return { enabled: false, port: DEFAULT_PORT } }
}
const validPort = (p) => Number.isInteger(p) && p >= 1024 && p <= 65535
function writeLan(v) {
  fs.mkdirSync(path.dirname(lanFile), { recursive: true })
  fs.writeFileSync(lanFile, JSON.stringify({ lan_enabled: v.enabled, lan_port: v.port }, null, 2), 'utf-8')
}

/** 启动失败时可重试 / 看日志 / 退出；返回是否已就绪 */
async function startBackend() {
  for (;;) {
    showSplash()
    try {
      const lan = readLan()
      await backend.start(lan)
      return true
    } catch (e) {
      if (quitting) return false
      if (await askFailed(e.message)) continue
      app.quit()
      return false
    }
  }
}

async function askFailed(message) {
  for (;;) {
    const lan = readLan()
    const buttons = ['重试', '打开日志目录', '退出']
    if (lan.enabled) buttons.push('关闭局域网访问并重试')
    const { response } = await dialog.showMessageBox(splash || win, {
      type: 'error', title: TITLE, message: '服务启动失败', noLink: true, cancelId: 2, buttons,
      detail: `${message}\n\n日志：${path.join(dataDir, 'logs')}`,
    })
    if (response === 1) { shell.openPath(path.join(dataDir, 'logs')); continue }
    if (response === 3) writeLan({ ...lan, enabled: false })
    return response !== 2
  }
}

// ------------------------------------------------------------------- 窗口
// spellcheck 关掉：否则 Chromium 会联网下载拼写词典
const prefs = (preload) => ({ preload, contextIsolation: true, nodeIntegration: false, sandbox: true, spellcheck: false })
const localPrefs = prefs(path.join(LOCAL, 'preload.js'))
const appPrefs = prefs(path.join(__dirname, 'preload.js'))

function showSplash() {
  if (splash) return
  splash = new BrowserWindow({ width: 460, height: 260, frame: false, resizable: false, show: false, center: true, title: TITLE, icon: ICON, webPreferences: localPrefs })
  splash.loadFile(path.join(LOCAL, 'splash.html'))
  splash.once('ready-to-show', () => splash && splash.show())
  splash.on('closed', () => { splash = null })
}
const closeSplash = () => { if (splash) splash.destroy() }

function createMain() {
  win = new BrowserWindow({ width: 1600, height: 1000, minWidth: 1280, minHeight: 800, title: TITLE, icon: ICON, show: false, webPreferences: appPrefs })
  win.once('ready-to-show', () => { closeSplash(); win.show() })
  win.on('page-title-updated', (e) => e.preventDefault())
  win.on('resize', layoutOverlay)
  win.on('closed', () => { win = null; if (!quitting) app.quit() })     // 关主窗口 = 退出，同时关掉 DCS 面板窗口
  win.loadURL(INDEX)
  if (DEV) win.webContents.openDevTools()
}
const appWindows = () => BrowserWindow.getAllWindows().filter((w) => w !== splash && w !== lanWin)

// 只允许本应用自己的页面开新窗口（模拟 DCS 面板），其余一律拒绝；不允许跳到外部地址
const sameApp = (url) => { try { const u = new URL(url); return DEV ? u.origin === ORIGIN : u.protocol === 'app:' && u.host === 'feednav' } catch { return false } }
app.on('web-contents-created', (_e, wc) => {
  wc.setWindowOpenHandler(({ url }) => sameApp(url)
    ? { action: 'allow', overrideBrowserWindowOptions: { width: 1280, height: 900, title: `${TITLE} · 模拟 DCS`, icon: ICON, webPreferences: appPrefs } }
    : { action: 'deny' })
  wc.on('will-navigate', (e, url) => { if (!sameApp(url)) e.preventDefault() })
  wc.on('will-attach-webview', (e) => e.preventDefault())
})

/** 运行中服务停了：盖在主窗口上的遮罩 */
function showOverlay() {
  if (!win || overlay) return
  overlay = new WebContentsView({ webPreferences: localPrefs })
  overlay.setBackgroundColor('#00000000')
  overlay.webContents.loadFile(path.join(LOCAL, 'stopped.html'))
  win.contentView.addChildView(overlay)
  layoutOverlay()
}
function layoutOverlay() {
  if (!overlay || !win) return
  const { width, height } = win.getContentBounds()
  overlay.setBounds({ x: 0, y: 0, width, height })
}
function hideOverlay() {
  if (!overlay) return
  if (win) win.contentView.removeChildView(overlay)
  overlay.webContents.close()
  overlay = null
}

/** 停止（如在运行）→ 按当前设置重新拉起 → 刷新页面（端口、令牌都变了） */
let restarting = null
const restartBackend = () => (restarting ??= (async () => {
  try {
    hideOverlay()
    await backend.stop()
    if (!(await startBackend())) return false
    closeSplash()
    appWindows().forEach((w) => w.webContents.reload())
    return true
  } finally { restarting = null }
})())

// ------------------------------------------------------------------- 菜单
async function resetDemoData() {
  if (!backend.running) return
  const { response } = await dialog.showMessageBox(win, {
    type: 'warning', title: TITLE, message: '恢复演示数据？', buttons: ['恢复', '取消'], defaultId: 1, cancelId: 1, noLink: true,
    detail: '清空全部业务数据并重新生成历史批次：标注、批次用途、经验、已发布的本体版本和导航记录都会删除，不能撤销。',
  })
  if (response !== 0) return
  try {
    await backend.request('/api/admin/reset-demo-data', { method: 'POST' })
    showSplash()
    await backend.waitReady()
  } catch (e) { dialog.showErrorBox(TITLE, `恢复演示数据失败：${e.message}`) } finally { closeSplash() }
}

async function resetConfig() {
  if (!backend.running) return
  const { response } = await dialog.showMessageBox(win, {
    type: 'warning', title: TITLE, message: '恢复默认配置？', buttons: ['恢复', '取消'], defaultId: 1, cancelId: 1, noLink: true,
    detail: '用出厂默认覆盖当前的配置与本体定义，原配置先自动备份。历史批次、标注、经验和局域网访问设置不受影响。',
  })
  if (response !== 0) return
  try {
    const r = await backend.request('/api/admin/reset-config', { method: 'POST', timeout: 60000 })
    appWindows().forEach((w) => w.webContents.reload())
    await dialog.showMessageBox(win, { type: 'info', title: TITLE, message: '已恢复默认配置', detail: `原配置备份到：\n${r.backup}`, buttons: ['确定'] })
  } catch (e) { dialog.showErrorBox(TITLE, `恢复默认配置失败：${e.message}`) }
}

async function versions() {
  const h = backend.running ? await backend.request('/api/health').catch(() => null) : null
  return { desktop: app.isPackaged ? app.getVersion() : require('./package.json').version, backend: h?.version ?? null, ontology: h?.onto_version ?? null }
}

function openLan() {
  if (lanWin) return lanWin.focus()
  lanWin = new BrowserWindow({ width: 560, height: 520, parent: win, modal: true, resizable: false, minimizable: false, show: false, title: '局域网访问', icon: ICON, webPreferences: localPrefs })
  lanWin.setMenu(null)
  lanWin.loadFile(path.join(LOCAL, 'lan.html'))
  lanWin.once('ready-to-show', () => lanWin && lanWin.show())
  lanWin.on('closed', () => { lanWin = null })
}

function buildMenu() {
  Menu.setApplicationMenu(Menu.buildFromTemplate([
    { label: '文件', submenu: [{ label: '退出', click: () => app.quit() }] },
    { label: '工具', submenu: [
      { id: 'reset-data', label: '恢复演示数据', click: resetDemoData },
      { id: 'reset-config', label: '恢复默认配置', click: resetConfig },
      { type: 'separator' },
      { id: 'lan', label: '局域网访问…', click: openLan }] },
    { label: '帮助', submenu: [
      { label: '打开日志目录', click: () => shell.openPath(path.join(dataDir, 'logs')) },
      { label: '打开数据目录', click: () => shell.openPath(dataDir) },
      { type: 'separator' },
      { label: '关于', click: async () => {
        const v = await versions()
        dialog.showMessageBox(win, { type: 'info', title: `关于${TITLE}`, message: TITLE, buttons: ['确定'],
          detail: `客户端 ${v.desktop}\n后端 ${v.backend ?? '未运行'}\n本体 ${v.ontology ?? '—'}\n数据目录 ${dataDir}` })
      } }] },
  ]))
}

// --------------------------------------------------------------------- IPC
// 页面接口只认本应用页面，本地窗口（启动画面、遮罩、局域网设置）的接口只认本地文件
const fromApp = (e) => sameApp(e.senderFrame?.url ?? '')
const fromLocal = (e) => (e.senderFrame?.url ?? '').startsWith(pathToFileURL(LOCAL).href + '/')
const handle = (name, ok, f) => ipcMain.handle(name, (e, ...a) => { if (!ok(e)) throw new Error('拒绝访问'); return f(...a) })

handle('backend-info', fromApp, () => ({ baseUrl: backend.baseUrl, wsUrl: backend.baseUrl.replace('http', 'ws'), token: backend.token }))
handle('open-logs-dir', fromApp, () => { shell.openPath(path.join(dataDir, 'logs')) })
handle('open-data-dir', fromApp, () => { shell.openPath(dataDir) })
handle('versions', fromApp, versions)
handle('restart-backend', fromLocal, () => { restartBackend() })
handle('local-open-logs', fromLocal, () => { shell.openPath(path.join(dataDir, 'logs')) })
handle('copy', fromLocal, (s) => clipboard.writeText(String(s)))
handle('lan-get', fromLocal, async () => ({
  ...readLan(), passcode: backend.running ? (await backend.request('/api/admin/passcode')).set : false,
  addresses: Object.values(os.networkInterfaces()).flat().filter((a) => a && a.family === 'IPv4' && !a.internal).map((a) => a.address),
}))
handle('lan-save', fromLocal, async (v) => {
  const next = { enabled: v.enabled === true, port: Number(v.port) }
  if (!validPort(next.port)) return { error: '端口须为 1024～65535 的整数' }
  try {
    const has = (await backend.request('/api/admin/passcode')).set
    if (next.enabled && !has && !v.passcode) return { error: '首次开启须设置访问口令' }
    if (v.passcode) await backend.request('/api/admin/passcode', { method: 'POST', body: { passcode: String(v.passcode) } })
  } catch (e) { return { error: e.message } }
  const cur = readLan()
  if (cur.enabled === next.enabled && (cur.port === next.port || !next.enabled)) { writeLan(next); return { saved: true } }
  const { response } = await dialog.showMessageBox(lanWin, {
    type: 'question', title: TITLE, message: '需要重启服务才能生效', buttons: ['重启服务', '取消'], cancelId: 1, noLink: true,
    detail: '正在进行的导航会话会结束。',
  })
  if (response !== 0) return { error: '未修改访问设置' }
  writeLan(next)
  if (lanWin) lanWin.destroy()
  restartBackend()
  return { saved: true }
})

// ------------------------------------------------------------------- 启动
const CSP = "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; font-src 'self' data:; "
  + "connect-src 'self' http://127.0.0.1:* ws://127.0.0.1:*; object-src 'none'; base-uri 'none'; frame-src 'none'"
function serveRenderer() {
  const root = path.join(__dirname, 'renderer')
  protocol.handle('app', async (req) => {
    const u = new URL(req.url)
    const f = path.normalize(path.join(root, decodeURIComponent(u.pathname === '/' ? '/index.html' : u.pathname)))
    if (u.host !== 'feednav' || !f.startsWith(root + path.sep)) return new Response('Not found', { status: 404 })
    const r = await net.fetch(pathToFileURL(f).href).catch(() => null)
    if (!r) return new Response('Not found', { status: 404 })
    const h = new Headers(r.headers)
    h.set('Content-Security-Policy', CSP)
    return new Response(r.body, { status: r.status, headers: h })
  })
}

if (!app.requestSingleInstanceLock()) {
  app.quit()
} else {
  app.on('second-instance', () => {
    const w = win || splash
    if (!w) return
    if (w.isMinimized()) w.restore()
    w.show(); w.focus()
  })
  app.on('window-all-closed', () => {})                 // 退出时机由主窗口关闭决定，启动画面关闭不算
  app.on('before-quit', (e) => {
    if (quitting) return
    quitting = true
    e.preventDefault()
    if (win) win.hide()
    Promise.resolve(backend?.stop()).finally(() => app.exit(0))
  })
  app.whenReady().then(async () => {
    fs.mkdirSync(path.join(dataDir, 'logs'), { recursive: true })
    backend = new Backend({
      ...backendCommand(), dataDir,
      onExit: () => { if (!quitting) showOverlay() },
      onProgress: (p) => splash?.webContents.send('progress', p),
    })
    if (!DEV) serveRenderer()
    buildMenu()
    if (await startBackend()) createMain()
  }).catch((e) => { dialog.showErrorBox(TITLE, String(e.stack || e)); app.exit(1) })
}
