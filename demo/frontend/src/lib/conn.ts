/** 全局连接状态：登录、初始化进度、操作权、断线重连（桌面化打包说明 §5、§10.3）。 */
import { useSyncExternalStore } from 'react'
import { ApiError, api, openSocket, setUnauthorizedHandler } from './backend'
import { loadSteps } from './steps'

export type Env = { mode: 'desktop' | 'web' | 'dev'; web_enabled: boolean; need_login: boolean; lock_enabled: boolean }
export type Me = { display_name: string; client_id: string; can_admin: boolean }
export type LockState = { held: boolean; by: string | null; mine: boolean }
export type Conn = {
  phase: 'connecting' | 'login' | 'initializing' | 'ready' | 'error'
  progress: number; message: string; connected: boolean
  env: Env | null; me: Me | null; lock: LockState
  notice: string | null
}

let state: Conn = {
  phase: 'connecting', progress: 0, message: '', connected: false, env: null, me: null,
  lock: { held: false, by: null, mine: false }, notice: null,
}
const subs = new Set<() => void>()
const set = (p: Partial<Conn>) => { state = { ...state, ...p }; subs.forEach((f) => f()) }
export const useConn = () => useSyncExternalStore((f) => { subs.add(f); return () => { subs.delete(f) } }, () => state)

/** 能否做操作类动作；没有启用操作权（只有本机客户端）时总是可以 */
export const useCanOperate = () => { const c = useConn(); return !c.env?.lock_enabled || c.lock.mine }

let gen = 0
let retry: ReturnType<typeof setTimeout> | undefined
const again = (g: number, ms = 1500) => { if (g === gen) { clearTimeout(retry); retry = setTimeout(() => void connect(), ms) } }

/** 查环境 → 需要时登录 → 连 /ws/status；断开后自动重连。 */
export async function connect() {
  const g = ++gen
  clearTimeout(retry)
  try {
    const env = await api<Env>('/api/env')
    if (g !== gen) return
    if (env.need_login) { set({ env, me: null, phase: 'login', connected: true }); return }
    const me = await api<Me>('/api/auth/me')
    const ws = await openSocket('/ws/status')
    if (g !== gen) { ws.close(); return }
    set({ env, me })
    ws.onmessage = async (m) => {
      if (g !== gen) { ws.close(); return }
      const s = JSON.parse(m.data)
      if (s.status === 'ok' && state.phase !== 'ready') {
        try { await loadSteps() } catch { ws.close(); return }
        if (g !== gen) return
      }
      set({ connected: true, lock: s.lock, progress: s.progress, message: s.message,
            phase: s.status === 'ok' ? 'ready' : s.status === 'initializing' ? 'initializing' : 'error' })
    }
    ws.onclose = () => { if (g === gen) { set({ connected: false }); again(g) } }
  } catch (e) {
    if (g !== gen || (e instanceof ApiError && e.status === 401)) return
    set({ connected: false })
    again(g)
  }
}
setUnauthorizedHandler(() => { gen++; clearTimeout(retry); set({ phase: 'login', me: null, connected: true }) })

export async function login(passcode: string, display_name: string) {
  await api('/api/auth/login', 'POST', { passcode, display_name })
  set({ phase: 'connecting' })
  await connect()
}
export async function logout() { await api('/api/auth/logout', 'POST'); await connect() }

export async function lockAction(a: 'acquire' | 'release' | 'force') {
  try { set({ lock: await api<LockState>(`/api/lock/${a}`, 'POST'), notice: null }) } catch (e) { notify(e) }
}

let clear: ReturnType<typeof setTimeout> | undefined
/** 顶部提示一条错误（如“当前由 XXX 操作”），几秒后消失 */
export function notify(e: unknown) {
  clearTimeout(clear)
  set({ notice: e instanceof Error ? e.message : String(e) })
  clear = setTimeout(() => set({ notice: null }), 5000)
}
