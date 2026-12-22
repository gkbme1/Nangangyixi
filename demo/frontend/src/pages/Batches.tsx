import { useEffect, useMemo, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { offline, type BatchRow } from '../api'
import { EChart } from '../components/EChart'
import { RESULT_LABEL, SERIES, TEXT2, GRID } from '../lib/viz'

const STEP_GRAY = '#b8bec8'
const BLOCK_COLOR: Record<string, string> = { A: SERIES[2], B: SERIES[0], C: SERIES[6], D: SERIES[1] }

/** 批次总览（§8.2）：筛选、步骤甘特、表格；勾选批次进入对比。 */
export default function BatchesPage() {
  const [rows, setRows] = useState<BatchRow[]>([])
  const [err, setErr] = useState('')
  const [fRes, setFRes] = useState('')
  const [fStrat, setFStrat] = useState('')
  const [fHv, setFHv] = useState('')
  const [sel, setSel] = useState<string[]>([])
  const nav = useNavigate()

  useEffect(() => { offline.batches().then(setRows).catch((e) => setErr(String(e))) }, [])

  const shown = useMemo(() => rows.filter((r) =>
    (!fRes || r.result === fRes) && (!fStrat || r.strategy === fStrat) && (!fHv || r.hv_level === fHv)), [rows, fRes, fStrat, fHv])

  const gantt = useMemo(() => {
    const ys = shown.map((r) => r.id).reverse()
    const data: any[] = []
    shown.forEach((r) => r.segments.filter((s) => s.kind !== 'round').forEach((s) => {
      data.push({ value: [ys.indexOf(r.id), s.s, s.e, s.code],
        itemStyle: { color: s.kind === 'loop' ? BLOCK_COLOR[s.code] ?? STEP_GRAY : STEP_GRAY } })
    }))
    return {
      animation: false,
      grid: { left: 90, right: 20, top: 10, bottom: 30 },
      tooltip: { formatter: (p: any) => `${ys[p.value[0]]} · ${p.value[3]}<br/>${p.value[1].toFixed(1)}–${p.value[2].toFixed(1)} min（${(p.value[2] - p.value[1]).toFixed(1)} min）` },
      xAxis: { type: 'value', name: '分钟（自批次窗口起点）', nameLocation: 'middle', nameGap: 22, axisLabel: { color: TEXT2 }, splitLine: { lineStyle: { color: GRID } } },
      yAxis: { type: 'category', data: ys, axisLabel: { color: TEXT2 }, axisTick: { show: false } },
      series: [{
        type: 'custom', encode: { x: [1, 2], y: 0 }, data,
        renderItem: (params: any, api: any) => {
          const y = api.value(0)
          const a = api.coord([api.value(1), y]); const b = api.coord([api.value(2), y])
          const h = api.size([0, 1])[1] * 0.56
          const w = Math.max(1, b[0] - a[0] - 2)
          return {
            type: 'group', children: [
              { type: 'rect', shape: { x: a[0] + 1, y: a[1] - h / 2, width: w, height: h, r: 3 }, style: api.style() },
              w > 18 ? { type: 'text', style: { text: data[params.dataIndex].value[3], x: a[0] + 1 + w / 2, y: a[1], fill: '#fff', align: 'center', verticalAlign: 'middle', fontSize: 10 } } : null,
            ].filter(Boolean),
          }
        },
      }],
    }
  }, [shown])

  const toggle = (id: string) => setSel((s) => (s.includes(id) ? s.filter((x) => x !== id) : [...s, id]))
  const uniq = (k: keyof BatchRow) => [...new Set(rows.map((r) => r[k]).filter(Boolean))] as string[]

  return (
    <div className="page">
      <div className="toolbar">
        <h2>批次总览</h2>
        <label>结果 <select value={fRes} onChange={(e) => setFRes(e.target.value)}><option value="">全部</option>
          {uniq('result').map((v) => <option key={v} value={v}>{RESULT_LABEL[v] ?? v}</option>)}</select></label>
        <label>策略 <select value={fStrat} onChange={(e) => setFStrat(e.target.value)}><option value="">全部</option>
          {uniq('strategy').map((v) => <option key={v} value={v}>{v}</option>)}</select></label>
        <label>热值 <select value={fHv} onChange={(e) => setFHv(e.target.value)}><option value="">全部</option>
          {uniq('hv_level').map((v) => <option key={v} value={v}>{v}</option>)}</select></label>
        <span className="spacer" />
        <span className="muted">已选 {sel.length} 个批次</span>
        <button className="btn primary" disabled={sel.length < 1}
          onClick={() => nav(`/compare?batches=${sel.join(',')}`)}>跨批次对比</button>
      </div>
      {err && <p className="error">{err}</p>}
      <div className="panel" style={{ height: 40 + shown.length * 30 }}>
        <EChart option={gantt} onClick={(p) => nav(`/batches/${shown.slice().reverse()[p.value[0]].id}`)} />
      </div>
      <div className="legend-row muted">
        <span><i className="swatch" style={{ background: STEP_GRAY }} />步</span>
        {Object.entries(BLOCK_COLOR).map(([k, c]) => <span key={k}><i className="swatch" style={{ background: c }} />循环块 {k}</span>)}
        <span>点击色条进入批次详情</span>
      </div>
      <div className="panel">
        <table className="grid">
          <thead><tr><th /><th>批次</th><th>开始</th><th>结果</th><th>自动识别策略</th><th>热值</th><th className="num">总时长 min</th>
            <th className="num">轮数</th><th className="num">COT 最低 ℃</th><th className="num">原料压力余量 MPa</th><th>标注进度</th></tr></thead>
          <tbody>
            {shown.map((r) => (
              <tr key={r.id} className="clickable" onClick={() => nav(`/batches/${r.id}`)}>
                <td onClick={(e) => e.stopPropagation()}><input type="checkbox" checked={sel.includes(r.id)} onChange={() => toggle(r.id)} /></td>
                <td><b>{r.id}</b></td>
                <td>{r.start_ts.slice(0, 16)}</td>
                <td><span className={`res res-${r.result}`}>{RESULT_LABEL[r.result] ?? r.result}</span>{r.trip_cause && <span className="muted"> {r.trip_cause}</span>}</td>
                <td>{r.strategy ?? '—'}</td>
                <td>{r.hv_level} <span className="muted">{r.hv.toFixed(2)}</span></td>
                <td className="num">{r.total_min?.toFixed(0) ?? '—'}</td>
                <td className="num">{r.rounds ?? '—'}</td>
                <td className="num">{r.cot_min?.toFixed(1) ?? '—'}</td>
                <td className="num">{r.feed_p_margin_min?.toFixed(3) ?? '—'}</td>
                <td><Progress done={r.annotated} total={r.annotatable} /></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  )
}

function Progress({ done, total }: { done: number; total: number }) {
  const p = total ? Math.min(1, done / total) : 0
  return <span className="progress"><i style={{ width: `${p * 100}%` }} /><small className="muted">{done}/{total}</small></span>
}
