// 后端子进程的生命周期：选端口、拉起、等就绪、停止（桌面化打包说明 §6.1、§6.3）
const { spawn, spawnSync } = require('child_process')
const crypto = require('crypto')
const fs = require('fs')
const net = require('net')
const path = require('path')

const DEFAULT_PORT = 18080
const EXIT_PORT = 10
const sleep = (ms) => new Promise((r) => setTimeout(r, ms))

class StartError extends Error {}

function portFree(port, host = '127.0.0.1') {
  return new Promise((resolve) => {
    const s = net.createServer()
    s.once('error', () => resolve(0))
    s.listen({ port, host, exclusive: true }, () => { const p = s.address().port; s.close(() => resolve(p)) })
  })
}

class Backend {
  /** opts: {exe, args, cwd, dataDir, onExit(code), onProgress({status, progress, message})} */
  constructor(opts) {
    Object.assign(this, opts)
    this.proc = null
    this.stopping = false
    this.port = 0
    this.token = ''
  }

  get baseUrl() { return `http://127.0.0.1:${this.port}` }
  get running() { return !!this.proc }

  /** 日志超过 10 MB 换新文件，保留一个旧文件 */
  logStream() {
    const dir = path.join(this.dataDir, 'logs')
    fs.mkdirSync(dir, { recursive: true })
    const f = path.join(dir, 'desktop.log')
    try { if (fs.statSync(f).size > 10 * 1024 * 1024) fs.renameSync(f, f + '.1') } catch { /* 还没有日志 */ }
    return fs.createWriteStream(f, { flags: 'a' })
  }

  async request(p, { method = 'GET', body, timeout = 5000 } = {}) {
    const r = await fetch(this.baseUrl + p, {
      method, signal: AbortSignal.timeout(timeout),
      headers: { 'X-FeedNav-Token': this.token, ...(body ? { 'Content-Type': 'application/json' } : {}) },
      body: body ? JSON.stringify(body) : undefined,
    })
    const d = await r.json().catch(() => ({}))
    if (!r.ok) throw new Error(typeof d.detail === 'string' ? d.detail : `请求失败（${r.status}）`)
    return d
  }

  /** lan: {enabled, port}。局域网方式端口固定，被占用时不自动更换。 */
  async start(lan) {
    this.stopping = false
    const fixed = lan && lan.enabled
    for (let i = 0; ; i++) {
      this.port = fixed ? lan.port : (i === 0 && await portFree(DEFAULT_PORT)) || await portFree(0)
      const code = await this.launch(fixed)
      if (code === null) return
      // 探测与绑定之间端口被抢走：换一个再试
      if (code === EXIT_PORT && !fixed && i < 3) continue
      if (code === EXIT_PORT) throw new StartError(`端口 ${this.port} 已被其他程序占用。请在“工具 → 局域网访问…”中更换端口。`)
      throw new StartError(`服务启动后退出，退出码 ${code}。`)
    }
  }

  /** 返回 null = 就绪；否则为进程退出码 */
  async launch(fixed) {
    this.token = crypto.randomBytes(16).toString('hex')
    const args = [...this.args, '--port', String(this.port), '--data-dir', this.dataDir, '--parent-pid', String(process.pid)]
    if (fixed) args.push('--host', '0.0.0.0', '--web')
    const log = this.logStream()
    log.write(`\n${new Date().toISOString()} 启动后端：端口 ${this.port}${fixed ? '，局域网访问' : ''}\n`)
    // 令牌走环境变量，不放命令行：命令行对本机其他用户可见
    const p = spawn(this.exe, args, {
      cwd: this.cwd, windowsHide: true, stdio: ['ignore', 'pipe', 'pipe'],
      env: { ...process.env, FEEDNAV_TOKEN: this.token, PYTHONIOENCODING: 'utf-8' },
    })
    let exit
    this.proc = p
    let ready = false
    const ended = (code) => {
      if (exit !== undefined) return
      exit = code
      log.end(`${new Date().toISOString()} 后端退出，退出码 ${code}\n`)
      if (this.proc === p) this.proc = null
      if (ready && !this.stopping) this.onExit(code)
    }
    p.stdout.on('data', (d) => log.writable && log.write(d))
    p.stderr.on('data', (d) => log.writable && log.write(d))
    p.on('error', (e) => { if (log.writable) log.write(`无法启动：${e.message}\n`); ended(e.code || -1) })
    p.on('exit', (code, sig) => ended(code ?? sig))

    // 已在初始化：进度 180 s 没有变化才算超时；否则 60 s
    let deadline = Date.now() + 60000, seen = -1
    for (;;) {
      if (exit !== undefined) return exit
      if (this.stopping) throw new StartError('已取消启动。')
      const h = await this.request('/api/health', { timeout: 2000 }).catch(() => null)
      if (exit !== undefined) return exit
      if (h) {
        if (h.status === 'ok') { ready = true; return null }
        if (h.status === 'error') { await this.stop(); throw new StartError(h.message || '初始化失败') }
        this.onProgress({ progress: h.init_progress, message: h.message })
        if (h.init_progress !== seen) { seen = h.init_progress; deadline = Date.now() + 180000 }
      }
      if (Date.now() > deadline) { await this.stop(); throw new StartError('等待服务就绪超时。') }
      await sleep(500)
    }
  }

  /** 恢复演示数据后等重新就绪 */
  async waitReady() {
    for (;;) {
      if (!this.proc) throw new StartError('服务已停止。')
      const h = await this.request('/api/health').catch(() => null)
      if (h?.status === 'ok') return
      if (h?.status === 'error') throw new StartError(h.message)
      if (h) this.onProgress({ progress: h.init_progress, message: h.message })
      await sleep(500)
    }
  }

  /** 先请后端自己退出，最多等 5 秒，仍在则强制结束整个进程树 */
  async stop() {
    this.stopping = true
    const p = this.proc
    if (!p) return
    const gone = new Promise((r) => p.once('exit', r))
    await this.request('/api/shutdown', { method: 'POST', timeout: 3000 }).catch(() => {})
    await Promise.race([gone, sleep(5000)])
    if (this.proc === p) {
      if (process.platform === 'win32') spawnSync('taskkill', ['/PID', String(p.pid), '/T', '/F'], { windowsHide: true })
      else p.kill('SIGKILL')
      await Promise.race([gone, sleep(2000)])
    }
  }
}

module.exports = { Backend, StartError, portFree, DEFAULT_PORT }
