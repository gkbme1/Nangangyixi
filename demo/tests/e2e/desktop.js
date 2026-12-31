// 客户端联调检查：用 Playwright 启动 desktop/（源码方式），走一遍启动、DCS 窗口、恢复配置、崩溃恢复、局域网双端、退出。
//   DATA=<已有数据目录> node tests/e2e/desktop.js        （先 npm run build 并把 frontend/dist 复制到 desktop/renderer）
// Linux 无显示器时用 xvfb-run。
const { _electron, chromium } = require('playwright')
const { execSync } = require('child_process')
const fs = require('fs'), path = require('path')
const root = path.join(__dirname, '..', '..'), DATA = process.env.DATA, OUT = process.env.OUT || path.join(root, 'out', 'desktop')
fs.mkdirSync(OUT, { recursive: true })
let bad = 0
const ok = (name, v, d = '') => { if (!v) bad++; console.log(`${v ? 'ok  ' : 'FAIL'} ${name} ${d}`) }
const sleep = (ms) => new Promise((r) => setTimeout(r, ms))
const until = async (f, t = 20000) => { const e = Date.now() + t; for (;;) { const v = await f().catch(() => null); if (v) return v; if (Date.now() > e) return null; await sleep(200) } }

/** 监听地址（读 /proc，不依赖 ss / netstat） */
const listening = (port) => {
  const hex = port.toString(16).toUpperCase().padStart(4, '0')
  const l = fs.readFileSync('/proc/net/tcp', 'utf8').split('\n').map((x) => x.trim().split(/\s+/)).find((x) => x[1]?.endsWith(':' + hex) && x[3] === '0A')
  return l ? l[1].slice(0, 8).match(/../g).reverse().map((x) => parseInt(x, 16)).join('.') : null
}

;(async () => {
  const electronPath = require(path.join(root, 'desktop', 'node_modules', 'electron'))
  const args = [...(process.getuid?.() === 0 ? ['--no-sandbox'] : []), path.join(root, 'desktop')]
  const env = { ...process.env, FEEDNAV_DATA_DIR: DATA, FEEDNAV_PYTHON: process.env.FEEDNAV_PYTHON || 'python' }
  const t0 = Date.now()
  const app = await _electron.launch({ executablePath: electronPath, args, env })
  const errs = []
  const watch = (p) => { p.on('pageerror', (e) => errs.push(e.message)); p.on('console', (m) => m.type() === 'error' && errs.push(m.text())) }
  app.on('window', watch)
  const page = await until(async () => app.windows().find((w) => w.url().startsWith('app://feednav')), 60000)
  await page.waitForSelector('.topbar', { timeout: 20000 })
  ok('启动到主界面', true, `${((Date.now() - t0) / 1000).toFixed(1)} s，${page.url()}`)
  const info = await page.evaluate(() => window.feedNav.getBackendInfo())
  const port = +new URL(info.baseUrl).port
  ok('只监听 127.0.0.1', listening(port) === '127.0.0.1', info.baseUrl)
  ok('令牌 32 位且不在命令行', info.token.length === 32 && !execSync('ps -eo args').toString().includes(info.token))
  ok('preload 只暴露 4 个接口', JSON.stringify(await page.evaluate(() => Object.keys(window.feedNav).sort())) === '["getBackendInfo","getVersions","openDataDir","openLogsDir"]'
    && await page.evaluate(() => typeof window.require === 'undefined' && typeof window.process === 'undefined'))
  ok('版本', true, JSON.stringify(await page.evaluate(() => window.feedNav.getVersions())))
  ok('单机不显示操作权条', await page.locator('[data-lock]').count() === 0)
  await page.click('.topbar >> text=批次')
  await page.waitForSelector('table tbody tr, .gantt, canvas', { timeout: 15000 })
  await page.screenshot({ path: path.join(OUT, '1-batches.png') })
  // DCS 面板是新窗口；外部地址一律打不开
  await page.click('.topbar >> text=在线')
  await page.click('text=开始导航')
  await page.waitForSelector('.nav-top')
  await page.click('.nav-top >> text=演示')
  const [dcs] = await Promise.all([app.waitForEvent('window'), page.click('text=模拟 DCS 面板')])
  await dcs.waitForSelector('.dcs-body')
  ok('DCS 面板独立窗口', dcs.url().includes('#/dcs/'), dcs.url())
  await dcs.screenshot({ path: path.join(OUT, '2-dcs.png') })
  const n = app.windows().length
  await page.evaluate(() => { window.open('https://example.com'); location.href = 'https://example.com/' })
  await sleep(800)
  ok('外部地址被拒绝', app.windows().length === n && page.url().startsWith('app://feednav'))
  // 恢复默认配置（原生对话框替换为自动点“恢复”）
  await app.evaluate(({ dialog }) => { dialog.showMessageBox = async (...a) => { globalThis.lastBox = a[a.length - 1]; return { response: 0 } } })
  const menu = (id) => app.evaluate(({ Menu }, id) => { Menu.getApplicationMenu().getMenuItemById(id).click() }, id)
  await menu('reset-config')
  ok('恢复默认配置并备份', await until(async () => fs.readdirSync(DATA).some((x) => x.startsWith('config_backup_'))))
  await sleep(1500)
  // 后端崩溃 → 遮罩 → 重新启动
  const bePid = () => +execSync(`pgrep -f "run_server.py --port .* --data-dir ${DATA}" | head -1`).toString()
  process.kill(bePid(), 'SIGKILL')
  const ov = await until(async () => {
    const i = await app.evaluate(({ webContents }) => webContents.getAllWebContents().find((w) => w.getURL().endsWith('stopped.html'))?.id)
    return i
  })
  ok('后端崩溃后显示遮罩', !!ov)
  ok('页面提示断线重连', await page.waitForSelector('text=后端连接中断', { timeout: 5000 }).then(() => true, () => false))
  await sleep(500)
  await app.evaluate(async ({ webContents, BrowserWindow }, i) => { globalThis.shot = (await BrowserWindow.getAllWindows()[0].capturePage()).toPNG().length; webContents.fromId(i).executeJavaScript("document.getElementById('restart').click()").catch(() => {}) }, ov)   // 点完遮罩页随即关闭，不等返回
  ok('重新启动服务后恢复', await until(async () => await page.locator('.topbar').count() && !(await page.locator('.conn-bar.lost').count()) && (await page.evaluate(() => window.feedNav.getBackendInfo())).token !== info.token, 40000))
  // 局域网访问
  await menu('lan')
  const lan = await until(async () => app.windows().find((w) => w.url().endsWith('lan.html')))
  await lan.waitForSelector('#addr >> text=/http|没有/')
  await lan.check('#enabled')
  await lan.click('#save')
  ok('首次开启须设口令', await until(async () => (await lan.textContent('#err')).includes('口令')))
  const LP = 18480
  await lan.fill('#port', String(LP)); await lan.fill('#passcode', 'demo123')
  await lan.screenshot({ path: path.join(OUT, '3-lan.png') })
  await lan.click('#save').catch(() => {})
  ok('重启为局域网方式', await until(async () => (await fetch(`http://127.0.0.1:${LP}/api/env`)).ok && await page.locator('[data-lock]').count(), 40000), `监听 ${listening(LP)}`)
  // 浏览器登录 + 操作权
  const b = await chromium.launch(), web = await (await b.newContext({ viewport: { width: 1500, height: 900 } })).newPage()
  watch(web)
  await web.goto(`http://127.0.0.1:${LP}/`)
  await web.waitForSelector('input[name=passcode]')
  await web.fill('input[name=passcode]', 'wrong00'); await web.fill('input[name=display_name]', '张三'); await web.click('text=登录')
  ok('口令错误有提示', await web.waitForSelector('text=访问口令不正确').then(() => true, () => false))
  await web.screenshot({ path: path.join(OUT, '4-login.png') })
  await web.fill('input[name=passcode]', 'demo123'); await web.click('button:has-text("登录")')
  await web.waitForSelector('.topbar')
  await web.click('text=取得操作权')
  await web.waitForSelector('[data-lock=mine]')
  ok('客户端显示他人操作', await page.waitForSelector('[data-lock=other] >> text=张三').then(() => true, () => false))
  await web.click('.topbar >> text=在线'); await web.click('text=开始导航'); await web.waitForSelector('.nav-top')
  const sid = web.url().match(/online\/(\d+)/)[1]
  await page.evaluate((s) => { location.hash = `#/dcs/${s}` }, sid)
  await page.waitForSelector('fieldset.dcs-body')
  ok('观看方 DCS 面板置灰', await page.locator('fieldset.dcs-body:disabled').count() === 1 && await page.locator('.dcs-body button').first().isDisabled())
  await page.screenshot({ path: path.join(OUT, '5-watch.png') })
  await page.evaluate(() => { window.confirm = () => true })          // Electron 的 confirm 是原生对话框，Playwright 点不到
  await page.click('text=强制收回')
  ok('客户端强制收回', await page.waitForSelector('[data-lock=mine]').then(() => true, () => false) && await web.waitForSelector('[data-lock=other]').then(() => true, () => false))
  ok('网页方操作按钮置灰', await web.locator('.nav-top button:has-text("暂停")').isDisabled())
  await web.screenshot({ path: path.join(OUT, '6-web-watch.png') })
  ok('观看方与操作方会话一致', (await web.textContent('.nav-top b')).includes(sid))
  await page.click('text=释放操作权')
  await web.click('text=取得操作权'); await web.waitForSelector('[data-lock=mine]')
  await b.close()
  ok('操作方断开后自动释放', await page.waitForSelector('[data-lock=free]', { timeout: 15000 }).then(() => true, () => false))
  // 重复启动只激活已有窗口
  const second = execSync(`timeout 15 ${JSON.stringify(electronPath)} ${args.map((x) => JSON.stringify(x)).join(' ')} >/dev/null 2>&1; echo $?`, { env }).toString().trim()
  ok('第二个实例直接退出', second === '0', `退出码 ${second}`)
  // 关闭 → 无残留
  const pid = bePid(), closed = new Promise((r) => app.on('close', r))
  await app.evaluate(({ BrowserWindow }) => { BrowserWindow.getAllWindows().forEach((w) => w.close()) }).catch(() => {})
  await Promise.race([closed, sleep(10000)])
  await sleep(500)
  let alive = true
  try { process.kill(pid, 0) } catch { alive = false }
  ok('关闭后后端无残留', !alive)
  const real = errs.filter((e) => !/ERR_CONNECTION|WebSocket connection|Failed to load resource|example\.com/.test(e))
  ok('页面无报错', !real.length, real.slice(0, 5).join(' | '))
  console.log(bad ? `${bad} 项失败` : '全部通过')
  process.exit(bad ? 1 : 0)
})().catch((e) => { console.error('Error', e); process.exit(1) })
