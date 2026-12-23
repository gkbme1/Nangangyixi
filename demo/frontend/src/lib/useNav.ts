import { useEffect, useRef, useState } from 'react'
import type { NavEvent, Snapshot } from '../api'

const MAX_TREND = 3600

/** 订阅 /ws/nav/{id}：首帧全量，之后事件、趋势点增量追加，其余字段整体替换。断线自动重连。 */
export function useNav(id: number) {
  const [snap, setSnap] = useState<Snapshot | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [connected, setConnected] = useState(false)
  const acc = useRef<{ events: NavEvent[]; trend: Snapshot['trend'] }>({ events: [], trend: [] })

  useEffect(() => {
    let ws: WebSocket | null = null
    let stop = false
    let retry: ReturnType<typeof setTimeout> | undefined
    const open = () => {
      const proto = location.protocol === 'https:' ? 'wss' : 'ws'
      ws = new WebSocket(`${proto}://${location.host}/ws/nav/${id}`)
      ws.onopen = () => { setConnected(true); setError(null) }
      ws.onmessage = (m) => {
        const s: Snapshot = JSON.parse(m.data)
        if (s.error) { setError(s.error); stop = true; return }
        if (s.full) acc.current = { events: [], trend: [] }
        if (s.finished) stop = true                       // 会话已结束：收到最后一帧后不再重连
        acc.current.events = acc.current.events.concat(s.events)
        acc.current.trend = acc.current.trend.concat(s.trend).slice(-MAX_TREND)
        setSnap({ ...s, events: acc.current.events, trend: acc.current.trend })
      }
      ws.onclose = () => {
        setConnected(false)
        if (!stop) retry = setTimeout(open, 1500)
      }
    }
    open()
    return () => { stop = true; clearTimeout(retry); ws?.close() }
  }, [id])

  return { snap, error, connected }
}

export const fmtSim = (t: number) => {
  const h = Math.floor(t / 3600), m = Math.floor((t % 3600) / 60), s = Math.floor(t % 60)
  return `${h ? `${h}:` : ''}${String(m).padStart(h ? 2 : 1, '0')}:${String(s).padStart(2, '0')}`
}

export const SYMBOL_TEXT: Record<string, string> = {
  FEED_UP: '提量', FUEL_UP: '跟燃料', DAMPER: '调风门', COT_UP: '升 COT', DS_ADJ: '调 DS',
  FEED_DOWN: '减量', FUEL_DOWN: '减燃料', SEC_OPEN: '投二级喷枪',
}

export const LEVEL: Record<string, { text: string; icon: string; color: string }> = {
  green: { text: '正常', icon: '✓', color: '#00794d' },
  yellow: { text: '注意', icon: '!', color: '#b26a00' },
  red: { text: '危险', icon: '✕', color: '#c62828' },
  violated: { text: '越限', icon: '✕', color: '#c62828' },
  inactive: { text: '不适用', icon: '–', color: '#8a909a' },
  unknown: { text: '无数据', icon: '?', color: '#8a909a' },
}
