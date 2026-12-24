import { useState } from 'react'

/** 切换页面后仍保留的页面状态。默认保留到关闭窗口；keep=true 时长期保留。存储不可用时退回普通状态。 */
export function useStored<T>(key: string, init: T, keep = false): [T, (v: T | ((p: T) => T)) => void] {
  const [val, setVal] = useState<T>(() => {
    try { const s = (keep ? localStorage : sessionStorage).getItem(key); return s === null ? init : JSON.parse(s) } catch { return init }
  })
  const set = (v: T | ((p: T) => T)) => setVal((p) => {
    const n = typeof v === 'function' ? (v as (p: T) => T)(p) : v
    try { (keep ? localStorage : sessionStorage).setItem(key, JSON.stringify(n)) } catch { /* 不能存就只在本页有效 */ }
    return n
  })
  return [val, set]
}
