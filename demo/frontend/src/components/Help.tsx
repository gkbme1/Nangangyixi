import { useRef, useState, type ReactNode } from 'react'

/** “？”：说明平时收起，鼠标停上去或用键盘选中才显示。label 写在问号前面。 */
export function Help({ label, className = '', children }: { label?: string; className?: string; children: ReactNode }) {
  const [at, setAt] = useState<React.CSSProperties | null>(null)
  const ref = useRef<HTMLSpanElement>(null)
  const show = () => {
    const r = ref.current!.getBoundingClientRect(), w = Math.min(420, innerWidth - 24)
    const left = Math.max(12, Math.min(r.left, innerWidth - w - 12)), below = r.bottom < innerHeight * 0.6
    setAt({ width: w, left, ...(below ? { top: r.bottom, maxHeight: innerHeight - r.bottom - 12 } : { bottom: innerHeight - r.top, maxHeight: r.top - 12 }) })
  }
  const hide = () => setAt(null)
  return <span ref={ref} className={`help ${className}`} role="button" tabIndex={0} aria-label={label ?? '说明'} aria-expanded={!!at}
    onMouseEnter={show} onMouseLeave={hide} onFocus={show} onBlur={hide} onKeyDown={(e) => { if (e.key === 'Escape' && at) { e.preventDefault(); hide() } }} onClick={(e) => e.stopPropagation()}>
    {label}<i>?</i>{at && <span className="help-pop" role="tooltip" style={at}><span className="help-box">{children}</span></span>}</span>
}
