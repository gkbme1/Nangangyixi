/** 后端地址、令牌与请求封装（桌面化打包说明 §5、§10.3）。页面里不直接用 fetch / WebSocket。 */
export type BackendInfo = { baseUrl: string; wsUrl: string; token: string | null; mode: 'desktop' | 'web' }
declare global {
  interface Window {
    feedNav?: {
      getBackendInfo(): Promise<{ baseUrl: string; wsUrl: string; token: string }>
      openLogsDir(): Promise<void>
      openDataDir(): Promise<void>
      getVersions(): Promise<{ desktop: string; backend: string | null; ontology: string | null }>
    }
  }
}

let info: Promise<BackendInfo> | null = null
async function resolve(): Promise<BackendInfo> {
  if (window.feedNav) return { ...(await window.feedNav.getBackendInfo()), mode: 'desktop' }
  if (import.meta.env.DEV) {
    const base: string = import.meta.env.VITE_BACKEND_URL ?? 'http://127.0.0.1:18080'
    return { baseUrl: base, wsUrl: base.replace(/^http/, 'ws'), token: 'dev', mode: 'desktop' }
  }
  const base = window.location.origin
  return { baseUrl: base, wsUrl: base.replace(/^http/, 'ws'), token: null, mode: 'web' }
}
export const backendInfo = () => (info ??= resolve())

/** 登录失效时由 conn.ts 注册，切到登录页 */
let onUnauthorized: () => void = () => {}
export const setUnauthorizedHandler = (f: () => void) => { onUnauthorized = f }

export class ApiError extends Error {
  status: number
  constructor(status: number, message: string) { super(message); this.status = status }
}

export async function api<T>(url: string, method = 'GET', body?: unknown): Promise<T> {
  const b = await backendInfo()
  const headers: Record<string, string> = {}
  if (b.token) headers['X-FeedNav-Token'] = b.token
  if (body !== undefined) headers['Content-Type'] = 'application/json'
  const r = await fetch(b.baseUrl + url, { method, headers, body: body === undefined ? undefined : JSON.stringify(body) })
  if (r.ok) return r.json()
  const text = await r.text()
  let msg = text
  try { const d = JSON.parse(text).detail; if (typeof d === 'string') msg = d } catch { /* 非 JSON，原样显示 */ }
  if (r.status === 401) onUnauthorized()
  throw new ApiError(r.status, msg || `请求失败（${r.status}）`)
}

export async function openSocket(path: string): Promise<WebSocket> {
  const b = await backendInfo()
  return new WebSocket(b.wsUrl + path + (b.token ? `?token=${encodeURIComponent(b.token)}` : ''))
}
