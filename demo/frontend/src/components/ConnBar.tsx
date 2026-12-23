import { useState } from 'react'
import { lockAction, login, logout, useConn } from '../lib/conn'

/** 页面顶部常驻：断线提示与操作权（桌面化打包说明 §10.3）。只有本机客户端自己用时不显示操作权。 */
export function ConnBar() {
  const c = useConn()
  const { lock, env, me } = c
  return (
    <>
      {!c.connected && (
        <div className="conn-bar lost" role="alert">后端连接中断，正在重连…
          {window.feedNav && <button className="btn small" onClick={() => window.feedNav!.openLogsDir()}>打开日志目录</button>}
        </div>
      )}
      {c.notice && <div className="conn-bar lost" role="alert">{c.notice}</div>}
      {env?.lock_enabled && me && (
        <div className={`conn-bar ${lock.mine ? 'mine' : lock.held ? 'other' : ''}`} data-lock={lock.mine ? 'mine' : lock.held ? 'other' : 'free'}>
          {lock.mine ? <>您正在操作 <button className="btn small" onClick={() => lockAction('release')}>释放操作权</button></>
            : lock.held ? <>当前由 <b>{lock.by}</b> 操作，您处于观看模式 <button className="btn small" onClick={() => lockAction('acquire')}>申请操作权</button>
              {me.can_admin && <button className="btn small" onClick={() => confirm(`从“${lock.by}”收回操作权？`) && lockAction('force')}>强制收回</button>}</>
            : <>无人操作，您处于观看模式 <button className="btn small primary" onClick={() => lockAction('acquire')}>取得操作权</button></>}
          <span className="spacer" />
          <span className="muted">{me.display_name}</span>
          {env.mode === 'web' && <button className="btn small" onClick={() => logout()}>退出登录</button>}
        </div>
      )}
    </>
  )
}

export function LoginPage() {
  const [code, setCode] = useState('')
  const [name, setName] = useState('')
  const [err, setErr] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const submit = async (e: React.FormEvent) => {
    e.preventDefault()
    setBusy(true); setErr(null)
    try { await login(code, name) } catch (x) { setErr(x instanceof Error ? x.message : String(x)) } finally { setBusy(false) }
  }
  return (
    <form className="panel login" onSubmit={submit}>
      <h2>投料导航Demo</h2>
      <label>访问口令<input type="password" name="passcode" autoFocus autoComplete="current-password" value={code} onChange={(e) => setCode(e.target.value)} /></label>
      <label>显示名称<input name="display_name" maxLength={20} placeholder="别人会看到这个名称" value={name} onChange={(e) => setName(e.target.value)} /></label>
      <button className="btn primary" disabled={busy || !code || !name.trim()}>登录</button>
      {err && <p className="error">{err}</p>}
    </form>
  )
}

/** 就绪前的整页状态：连接中 / 初始化进度 / 失败 */
export function WaitPage() {
  const c = useConn()
  return (
    <div className="panel login">
      <h2>投料导航Demo</h2>
      {c.phase === 'initializing' ? <><p>{c.message || '正在初始化'}…</p><progress max={100} value={c.progress} /></>
        : c.phase === 'error' ? <p className="error">{c.message}</p>
        : <p className="muted">{c.connected ? '加载中…' : '正在连接服务…'}</p>}
    </div>
  )
}
