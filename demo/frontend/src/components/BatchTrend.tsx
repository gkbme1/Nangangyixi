import { useEffect, useMemo, useRef } from 'react'
import type * as echarts from 'echarts'
import { EChart } from './EChart'
import type { Alarm, Segment, Trend } from '../api'
import { getStages, stageOf, stepLabel } from '../lib/steps'
import { fmtTime, GRID, HEARTH_COLOR, STAGE_COLOR, TEXT2, alpha, textW } from '../lib/viz'

/** 安全余量：炉膛颜色不变，不同的约束用线型区分；跨炉的用灰色 */
const LINE_TYPES = ['solid', 'dotted', 'dashed'] as const
const marginLine = (g: Trend['groups'][number], s: Trend['groups'][number]['series'][number]) => {
  const ids = [...new Set(g.series.map((x) => x.constraint))]
  const own = HEARTH_COLOR[s.hearth] && s.hearth
  return { color: own ? HEARTH_COLOR[s.hearth] : TEXT2, type: own ? LINE_TYPES[ids.indexOf(s.constraint) % LINE_TYPES.length] : 'solid' as const }
}
const INK = '#1f2328'
const LEFT = 52, RIGHT = 14, STRIP_H = 44

export type Range = [number, number]
type Props = {
  trend: Trend; segs: Segment[]; sel: Segment | null
  /** 时间 → 自趋势起点的分钟数，及其反函数（返回 HH:mm:ss） */
  toMin: (ts: string) => number; clock: (min: number) => string
  zoom: Range | null; cursor: string | null; alarm: Alarm | null; editing: boolean
  onSelect: (s: Segment) => void; onPick: (min: number) => void; onBrush: (r: Range | null) => void
  height: number
}

/** 批次趋势：顶部步序色带（可点选）+ 各组曲线。底色 = 步序颜色；选中段加深并描边，其余变淡。 */
export function BatchTrend(p: Props) {
  const { trend, segs, sel, toMin, clock, zoom, cursor, alarm, editing, height } = p
  const chart = useRef<echarts.ECharts | null>(null)
  const line = useRef<HTMLDivElement>(null)
  const alarmBox = useRef<HTMLDivElement>(null)
  const live = useRef(p); live.current = p
  const n = trend.groups.length

  // 有结束时间的段；极短的步（如 17 定 DS）至少画 0.25 min 宽，否则看不见
  const items = useMemo(() => segs.filter((s) => s.end_ts && s.code !== 'PREP').map((s) => {
    const a = toMin(s.start_ts)
    return { s, a, b: Math.max(toMin(s.end_ts!), a + 0.25), color: STAGE_COLOR[stageOf(s.code.split('#')[0])?.color ?? 'gray'] }
  }), [segs, toMin])
  const stages = useMemo(() => getStages().flatMap((g) => {
    const xs = items.filter((x) => x.s.kind !== 'round' && g.codes.includes(x.s.code))
    return xs.length ? [{ g, a: Math.min(...xs.map((x) => x.a)), b: Math.max(...xs.map((x) => x.b)), main: xs.find((x) => x.s.kind === 'loop') ?? xs[0] }] : []
  }), [items])
  // 色带第二行：单次步，和循环步的各轮
  const parts = useMemo(() => items.filter((x) => x.s.kind !== 'loop'), [items])

  const option = useMemo(() => {
    const top = STRIP_H + 30, gap = 26, bottom = 44
    const h = (height - top - bottom - gap * (n - 1)) / n
    const xs = Array.from({ length: trend.n }, (_, i) => +(i * trend.step_s / 60).toFixed(3))
    const hit = sel ? items.find((x) => x.s.id === sel.id) : undefined
    const areas: any[] = stages.map((x) => [
      { xAxis: x.a, itemStyle: { color: alpha(STAGE_COLOR[x.g.color], hit ? 0.07 : 0.17) } }, { xAxis: x.b }])
    if (hit) areas.push([{ xAxis: hit.a, itemStyle: { color: alpha(hit.color, 0.32), borderColor: INK, borderWidth: 1.5 } }, { xAxis: hit.b }])
    const starts = items.filter((x) => x.s.kind === 'round').map((x) => ({ xAxis: x.a, lineStyle: { color: alpha(x.color, 0.8), type: 'dashed', width: 1 } }))
    const series: any[] = []
    trend.groups.forEach((g, gi) => g.series.forEach((s, si) => series.push({
      name: s.name, type: 'line', xAxisIndex: gi, yAxisIndex: gi, showSymbol: false, sampling: 'lttb',
      data: s.data.map((v, i) => [xs[i], v]),
      lineStyle: { width: s.dashed ? 1 : 1.8, type: s.constraint ? marginLine(g, s).type : s.dashed ? 'dashed' : 'solid' },
      color: s.constraint ? marginLine(g, s).color : HEARTH_COLOR[s.hearth] ?? TEXT2,
      ...(si === 0 ? {
        markArea: { silent: true, data: areas },
        markLine: { silent: true, symbol: 'none', label: { show: false },
          data: [...starts, ...(g.bands ?? []).map((y) => ({ yAxis: y, lineStyle: { color: '#c62828', type: 'dotted' } }))] },
      } : {}),
    })))
    // 步序色带：第 1 行为步序段，第 2 行为单次步 / 轮
    const strip = [
      ...stages.map((x) => ({ value: [x.a, x.b, 1], color: STAGE_COLOR[x.g.color], texts: [`${x.g.no} ${x.g.name}`, x.g.name, x.g.no],
        on: !!hit && x.g.codes.includes(hit.s.code.split('#')[0]) })),
      ...parts.map((x) => { const r = x.s.code.split('#')[1]
        return { value: [x.a, x.b, 0], color: x.color, on: !!hit && (hit.s.id === x.s.id || (hit.s.kind === 'loop' && x.s.parent === hit.s.code)),
          texts: r ? [`第 ${r} 轮`, r] : [stepLabel(x.s.code), x.s.code] } }),
    ]
    series.push({ type: 'custom', xAxisIndex: n, yAxisIndex: n, encode: { x: [0, 1], y: 2 }, clip: true, data: strip, tooltip: { show: false }, cursor: 'pointer',
      renderItem: (pp: any, api: any) => {
        const d = strip[pp.dataIndex], cs = pp.coordSys, row = api.value(2)
        const x0 = Math.max(cs.x, api.coord([api.value(0), row])[0]), x1 = Math.min(cs.x + cs.width, api.coord([api.value(1), row])[0])
        if (x1 <= x0) return
        const w = Math.max(2, x1 - x0 - 1), hh = 19, y = cs.y + (row ? 0 : 22)
        const text = d.texts.find((t) => w > textW(t) + 6) ?? '', solid = row === 1
        return { type: 'group', children: [
          { type: 'rect', shape: { x: x0, y, width: w, height: hh, r: 2 },
            style: { fill: solid ? d.color : alpha(d.color, d.on ? 0.55 : 0.22), opacity: hit && !d.on ? 0.4 : 1, stroke: d.on ? INK : 'transparent', lineWidth: d.on ? 1.5 : 0 } },
          ...(text ? [{ type: 'text', style: { text, x: x0 + w / 2, y: y + hh / 2, align: 'center', verticalAlign: 'middle', fontSize: 12, fill: solid && !(hit && !d.on) ? '#fff' : INK, opacity: hit && !d.on ? 0.7 : 1 } }] : []),
        ] }
      } })
    // 悬停提示：每组一行，A / B 并列；安全余量只列最小的一条
    const tip = (ps: any) => {
      const list = (Array.isArray(ps) ? ps : [ps]).filter((x: any) => x.axisIndex < n && x.value?.[1] != null)
      if (!list.length) return ''
      const rows = trend.groups.map((g, gi) => {
        const xs2 = list.filter((x: any) => x.axisIndex === gi && !g.series.find((s) => s.name === x.seriesName)?.dashed)
        if (!xs2.length) return ''
        const f = (v: number) => v.toFixed(Math.abs(v) >= 100 ? 0 : 1)
        const low = xs2.reduce((a: any, b: any) => (b.value[1] < a.value[1] ? b : a))
        const val = g.series.some((s) => s.constraint) ? `最小 <b>${f(low.value[1])}</b>（${low.seriesName}）`
          : `<b>${xs2.map((x: any) => `<span style="color:${x.color}">${f(x.value[1])}</span>`).join(' / ')}</b> ${g.unit}`
        return `${g.name}：${val}`
      }).filter(Boolean)
      return `<div style="line-height:1.5"><b>${clock(list[0].value[0])}</b><br/>${rows.join('<br/>')}</div>`
    }
    const all = Array.from({ length: n + 1 }, (_, i) => i)
    const xMax = xs[xs.length - 1]
    const dz = zoom ? { startValue: Math.max(0, zoom[0]), endValue: Math.min(xMax, zoom[1]) } : {}
    return {
      animation: false,
      grid: [...trend.groups.map((_, i) => ({ left: LEFT, right: RIGHT, top: top + (h + gap) * i, height: h, outerBoundsMode: 'none' })), { left: LEFT, right: RIGHT, top: 4, height: STRIP_H, outerBoundsMode: 'none' }],
      axisPointer: { link: [{ xAxisIndex: 'all' }] },
      tooltip: { trigger: 'axis', confine: true, padding: [4, 8], formatter: tip,
        axisPointer: { type: 'line' }, textStyle: { fontSize: 12 } },
      xAxis: all.map((i) => ({ type: 'value', gridIndex: i, min: 0, max: xMax,
        axisPointer: { show: i < n, label: { formatter: (v: any) => clock(v.value) } },
        axisLine: { show: i < n }, axisTick: { show: i < n }, splitLine: { show: false },
        axisLabel: { show: i === n - 1, color: TEXT2, fontSize: 11, alignMinLabel: 'left', alignMaxLabel: 'right', hideOverlap: true, formatter: (v: number) => clock(v) } })),
      yAxis: [...trend.groups.map((g, i) => ({ type: 'value', gridIndex: i, scale: true, name: `${g.name}（${g.unit}）`, nameTextStyle: { color: TEXT2, align: 'left' },
        nameGap: 5, splitNumber: 2, axisLabel: { color: TEXT2, fontSize: 11 }, splitLine: { lineStyle: { color: GRID } } })),
      { type: 'value', gridIndex: n, min: 0, max: 1, show: false }],
      dataZoom: [{ type: 'inside', xAxisIndex: all, filterMode: 'weakFilter', ...dz }, { type: 'slider', xAxisIndex: all, filterMode: 'weakFilter', height: 16, bottom: 4, showDetail: false, ...dz }],
      brush: editing ? { xAxisIndex: all.slice(0, n), brushLink: 'all', brushMode: 'single', transformable: true, brushStyle: { color: 'rgba(23,102,194,0.15)', borderColor: '#1766c2' } } : undefined,
      toolbox: { show: false },
      series,
    }
  }, [trend, items, stages, parts, sel, zoom, editing, height, n, clock])

  // 日志光标：单独一条竖线，不重画曲线，也不会打断手动缩放
  const place = () => {
    const c = chart.current, el = line.current, cur = live.current.cursor
    if (!c || !el) return
    const x = cur ? c.convertToPixel({ xAxisIndex: 0 }, live.current.toMin(cur)) as unknown as number : -1
    const ok = x >= LEFT - 1 && x <= c.getWidth() - RIGHT + 1
    el.style.display = ok ? 'block' : 'none'
    if (ok) { el.style.left = `${x}px`; (el.firstChild as HTMLElement).textContent = fmtTime(cur!) }
    // 选中的报警：出现 → 消失的时间范围；未消失的画到右端
    const box = alarmBox.current, al = live.current.alarm
    if (!box) return
    const px = (m: number) => c.convertToPixel({ xAxisIndex: 0 }, m) as unknown as number
    const r = c.getWidth() - RIGHT
    const a = al ? px(live.current.toMin(al.ts_on)) : -1, b = al?.ts_off ? px(live.current.toMin(al.ts_off)) : r
    const show = !!al && b >= LEFT && a <= r
    box.style.display = show ? 'block' : 'none'
    if (show) {
      const x0 = Math.max(LEFT, a)
      box.style.left = `${x0}px`; box.style.width = `${Math.max(3, Math.min(r, b) - x0)}px`
      const tag = box.firstChild as HTMLElement
      tag.textContent = `${al!.tag} ${al!.type}`
      tag.className = x0 > r - 130 ? 'left' : ''
    }
  }
  useEffect(place, [cursor])
  // 选中报警时若已手动缩放到别处，把视野平移过去（宽度不变）
  useEffect(() => {
    const c = chart.current
    const z = c && (c.getOption() as any).dataZoom?.[0]
    if (c && alarm && z) {
      const t = toMin(alarm.ts_on), w = z.endValue - z.startValue
      if (t < z.startValue || t > z.endValue) c.dispatchAction({ type: 'dataZoom', startValue: Math.max(0, t - w / 2), endValue: Math.max(0, t - w / 2) + w })
    }
    place()
  }, [alarm]) // eslint-disable-line react-hooks/exhaustive-deps

  const ready = (c: echarts.ECharts) => {
    if (chart.current !== c) {
      chart.current = c
      c.on('dataZoom', () => place())
      c.on('brushEnd', (e: any) => {
        const r = e.areas?.[0]?.coordRange
        live.current.onBrush(r ? [Math.min(r[0], r[1]), Math.max(r[0], r[1])] : null)
      })
      c.getZr().on('click', (e: any) => handleClick.current(e.offsetX, e.offsetY))
    }
    if (live.current.editing) c.dispatchAction({ type: 'takeGlobalCursor', key: 'brush', brushOption: { brushType: 'lineX', brushMode: 'single' } })
    place()
  }
  const handleClick = useRef<(x: number, y: number) => void>(() => {})
  handleClick.current = (x, y) => {
    const c = chart.current
    if (!c || editing) return
    const min = c.convertFromPixel({ xAxisIndex: 0 }, x) as unknown as number
    if (c.containPixel({ gridIndex: n }, [x, y])) {
      const find = <T extends { a: number; b: number }>(l: T[]) => l.find((i) => min >= i.a && min <= i.b)
      const s = y < 4 + 21 ? find(stages)?.main.s : find(parts)?.s ?? find(stages)?.main.s
      if (s) p.onSelect(s)
    } else if (x >= LEFT && x <= c.getWidth() - RIGHT) p.onPick(min)
  }
  return (
    <div className="trend-wrap" style={{ height }}>
      <EChart option={option} onReady={ready} />
      <div ref={alarmBox} className="alarm-range"><span /></div>
      <div ref={line} className="log-cursor"><span /></div>
    </div>
  )
}

/** 曲线图例：炉膛颜色固定；安全余量用线型区分不同约束。 */
export function TrendLegend({ trend }: { trend: Trend }) {
  const g = trend.groups.find((x) => x.series.some((s) => s.constraint))
  const L = ({ c, t, dash }: { c: string; t: string; dash?: string }) => <span><i className="ln" style={{ borderTop: `2px ${dash ?? 'solid'} ${c}` }} />{t}</span>
  return (
    <div className="trend-legend muted">
      <L c={HEARTH_COLOR.A} t="炉膛 A" /><L c={HEARTH_COLOR.B} t="炉膛 B" /><L c={TEXT2} t="设定值" dash="dashed" />
      {g && <span>{g.name}：</span>}
      {g?.series.filter((s, i, a) => a.findIndex((x) => x.constraint === s.constraint) === i).map((s) =>
        <L key={s.name} c={TEXT2} dash={marginLine(g, s).type} t={HEARTH_COLOR[s.hearth] && s.hearth ? s.name.replace(` ${s.hearth}`, '') : s.name} />)}
    </div>
  )
}
