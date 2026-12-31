import { useEffect, useRef, useState } from 'react'
import type { ReactNode } from 'react'

/** 下拉菜单：点外面或按 Esc 收起。children 拿到 close，选完后自行收起。 */
export function Menu({ label, className, children }: { label: ReactNode; className: string; children: (close: () => void) => ReactNode }) {
  const [open, setOpen] = useState(false)
  const ref = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (!open) return
    const out = (e: Event) => { if (!ref.current?.contains(e.target as Node)) setOpen(false) }
    const esc = (e: KeyboardEvent) => { if (e.key === 'Escape') setOpen(false) }
    document.addEventListener('mousedown', out); document.addEventListener('keydown', esc)
    return () => { document.removeEventListener('mousedown', out); document.removeEventListener('keydown', esc) }
  }, [open])
  return <div className="menu" ref={ref}>
    <button className={className} aria-expanded={open} onClick={() => setOpen(!open)}>{label}</button>
    {open && <div className="menu-list">{children(() => setOpen(false))}</div>}
  </div>
}
