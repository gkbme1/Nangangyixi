import { useEffect, useRef } from 'react'
import * as echarts from 'echarts'

type Props = {
  option: echarts.EChartsCoreOption
  style?: React.CSSProperties
  onClick?: (p: any) => void
  /** 每次 setOption 之后调用（用于绑定事件、切换刷选等） */
  onReady?: (c: echarts.ECharts) => void
}

/** 极简 ECharts 包装：option 变化时整体 setOption，容器尺寸变化时 resize。 */
export function EChart({ option, style, onClick, onReady }: Props) {
  const el = useRef<HTMLDivElement>(null)
  const chart = useRef<echarts.ECharts | null>(null)
  const clickRef = useRef(onClick)
  clickRef.current = onClick
  const readyRef = useRef(onReady)
  readyRef.current = onReady

  useEffect(() => {
    if (!el.current) return
    const c = echarts.init(el.current)
    chart.current = c
    c.on('click', (p) => clickRef.current?.(p))
    const ro = new ResizeObserver(() => c.resize())
    ro.observe(el.current)
    return () => {
      ro.disconnect()
      c.dispose()
    }
  }, [])

  useEffect(() => {
    if (!chart.current) return
    chart.current.setOption(option, true)
    readyRef.current?.(chart.current)
  }, [option])

  return <div ref={el} style={{ width: '100%', height: '100%', ...style }} />
}
