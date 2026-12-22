import { useEffect, useMemo, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { offline, USAGE_TEXT, type BatchRow } from '../api'
import { EChart } from '../components/EChart'
import { RESULT_LABEL, SERIES, TEXT2, GRID } from '../lib/viz'
import { getStages, stepLabel } from '../lib/steps'

const STAGE_COLOR: Record<string, string> = { green: SERIES[2], blue: SERIES[0], purple: SERIES[6], orange: SERIES[1], gray: '#7d8594' }

/** 10px 字号下的大致文字宽度：汉字 10，其余 5.6 */
const textW = (s: string) => [...s].reduce((n, c) => n + (c.charCodeAt(0) > 0x2e80 ? 10 : 5.6), 0)

const COND_TEXT = (c: Record<string, string>) => [c.feed_type, c.charge_type, c.other_furnace && `另一台炉${c.other_furnace}`].filter(Boolean).join(' · ')

/** 用途：已确定的实心；未确定的显示系统初筛意见（虚线框）。 */
export function UsageTag({ r }: { r: Pick<BatchRow, 'review' | 'prescreen'> }) {
  if (r.review) return <span className={`usage usage-${r.review.usage}`} title={`${r.review.reviewer} ${r.review.ts}${r.review.reason ? `：${r.review.reason}` : ''}`}>{USAGE_TEXT[r.review.usage]}</span>
  if (!r.prescreen) return <span className="muted">—</span>
  const p = r.prescreen
  return <span className={`usage usage-${p.suggest} usage-suggest`} title={[p.reason, ...p.outcome, ...p.process].filter(Boolean).join('；') || '结果与过程无明显问题'}>
    初筛：{USAGE_TEXT[p.suggest]}</span>
}

/** 批次总览（§8.2、概要设计 v0.3 §3.2.4）：用途与标注进度、筛选、步骤甘特、表格；勾选批次进入对比。 */
export default function BatchesPage() {
  const [rows, setRows] = useState<BatchRow[]>([])
  const [err, setErr] = useState('')
  const [fRes, setFRes] = useState('')
  const [fStrat, setFStrat] = useState('')
  const [fHv, setFHv] = useState('')
  const [fUse, setFUse] = useState('')
  const [msg, setMsg] = useState('')
  const [sel, setSel] = useState<string[]>([])
  const nav = useNavigate()

  const load = () => offline.batches().then(setRows).catch((e) => setErr(String(e)))
  useEffect(() => { load() }, [])
  const usage = (r: BatchRow) => r.review?.usage ?? 'unreviewed'
  const shown = useMemo(() => rows.filter((r) =>
    (!fRes || r.result === fRes) && (!fStrat || r.strategy === fStrat) && (!fHv || r.hv_level === fHv) && (!fUse || usage(r) === fUse)),
  [rows, fRes, fStrat, fHv, fUse])
  const nUse = (u: string) => rows.filter((r) => usage(r) === u).length
  const nUnreviewed = nUse('unreviewed')
  const accept = async () => {
    try {
      const r = await offline.acceptPrescreen()
      setMsg(`已按初筛意见确定：${Object.entries(r).map(([k, n]) => `${USAGE_TEXT[k]} ${n} 个`).join('，') || '无'}；初筛为“待确定”的请进入批次详情逐个判断`)
      load()
    } catch (e) { setErr(String(e)) }
  }

  const gantt = useMemo(() => {
    const ys = shown.map((r) => r.id).reverse()
    const data: any[] = []
    // 每条色条 = 规程步序中的一段（单次步并入所属的负荷段），停车批次只画到停车为止
    shown.forEach((r) => getStages().forEach((g) => {
      const parts = r.segments.filter((s) => s.kind !== 'round' && g.codes.includes(s.code))
      if (!parts.length) return
      const rounds = r.segments.filter((s) => s.kind === 'round' && g.codes.includes(s.code.split('#')[0])).length
      data.push({ value: [ys.indexOf(r.id), Math.min(...parts.map((s) => s.s)), Math.max(...parts.map((s) => s.e))],
        itemStyle: { color: STAGE_COLOR[g.color] }, stage: g, parts, rounds })
    }))
    return {
      animation: false,
      grid: { left: 90, right: 20, top: 10, bottom: 30 },
      tooltip: { formatter: (p: any) => {
        const d = p.data
        return [`<b>${ys[p.value[0]]} · 步序 ${d.stage.no} ${d.stage.name}</b>`, d.stage.note,
          `${p.value[1].toFixed(1)}–${p.value[2].toFixed(1)} min（共 ${(p.value[2] - p.value[1]).toFixed(1)} min${d.rounds ? `，${d.rounds} 轮` : ''}）`,
          ...(d.parts.length > 1 ? d.parts.map((s: any) => `　${stepLabel(s.code)}：${(s.e - s.s).toFixed(1)} min`) : [])].join('<br/>')
      } },
      xAxis: { type: 'value', name: '分钟（自批次窗口起点）', nameLocation: 'middle', nameGap: 22, axisLabel: { color: TEXT2 }, splitLine: { lineStyle: { color: GRID } } },
      yAxis: { type: 'category', data: ys, axisLabel: { color: TEXT2 }, axisTick: { show: false } },
      series: [{
        type: 'custom', encode: { x: [1, 2], y: 0 }, data,
        renderItem: (params: any, api: any) => {
          const y = api.value(0)
          const a = api.coord([api.value(1), y]); const b = api.coord([api.value(2), y])
          const h = api.size([0, 1])[1] * 0.56
          const w = Math.max(1, b[0] - a[0] - 2)
          const g = data[params.dataIndex].stage
          const full = `${g.no} ${g.name}`                       // 放得下写“编号 名称”，再窄只写名称、只写编号
          const text = w > textW(full) + 6 ? full : w > textW(g.name) + 6 ? g.name : w > textW(g.no) + 4 ? g.no : ''
          return {
            type: 'group', children: [
              { type: 'rect', shape: { x: a[0] + 1, y: a[1] - h / 2, width: w, height: h, r: 3 }, style: api.style() },
              text ? { type: 'text', style: { text, x: a[0] + 1 + w / 2, y: a[1], fill: '#fff', align: 'center', verticalAlign: 'middle', fontSize: 10 } } : null,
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
        <label>用途 <select value={fUse} onChange={(e) => setFUse(e.target.value)}><option value="">全部</option>
          {[...Object.keys(USAGE_TEXT), 'unreviewed'].map((v) => <option key={v} value={v}>{USAGE_TEXT[v] ?? '未确定'}</option>)}</select></label>
        <span className="spacer" />
        <span className="muted">已选 {sel.length} 个批次</span>
        <button className="btn primary" disabled={sel.length < 1}
          onClick={() => nav(`/compare?batches=${sel.join(',')}`)}>跨批次对比</button>
      </div>
      {err && <p className="error">{err}</p>}
      <div className="panel usage-bar">
        <b>批次用途</b>
        {Object.entries(USAGE_TEXT).map(([k, t]) => <span key={k}><span className={`usage usage-${k}`}>{t}</span> {nUse(k)}</span>)}
        <span>未确定 {nUnreviewed}</span>
        <span className="muted">经验只从参考批次提取；风险经验只从原因已核实的异常批次归纳。系统初筛只给意见，由工艺专家确定。</span>
        <span className="spacer" />
        <button className="btn" disabled={!nUnreviewed} onClick={accept}>按初筛意见批量确定</button>
      </div>
      {msg && <p className="ok">{msg}</p>}
      <div className="panel" style={{ height: 40 + shown.length * 30 }}>
        <EChart option={gantt} onClick={(p) => nav(`/batches/${shown.slice().reverse()[p.value[0]].id}`)} />
      </div>
      <div className="legend-row muted">
        <span>规程步序：</span>
        {getStages().map((g) => <span key={g.no + g.name} title={g.note}><i className="swatch" style={{ background: STAGE_COLOR[g.color] }} />{g.no} {g.name}</span>)}
        <span>悬停看各步用时，点击色条进入批次详情</span>
      </div>
      <div className="panel">
        <table className="grid">
          <thead><tr><th /><th>批次</th><th>开始</th><th>用途</th><th>结果</th><th>工况</th><th>自动识别策略</th><th>热值</th><th className="num">总时长 min</th>
            <th className="num">轮数</th><th className="num">COT 最低 ℃</th><th className="num">原料压力余量 MPa</th><th>标注进度</th></tr></thead>
          <tbody>
            {shown.map((r) => (
              <tr key={r.id} className="clickable" onClick={() => nav(`/batches/${r.id}`)}>
                <td onClick={(e) => e.stopPropagation()}><input type="checkbox" checked={sel.includes(r.id)} onChange={() => toggle(r.id)} /></td>
                <td><b>{r.id}</b></td>
                <td>{r.start_ts.slice(0, 16)}</td>
                <td><UsageTag r={r} /></td>
                <td><span className={`res res-${r.result}`}>{RESULT_LABEL[r.result] ?? r.result}</span>{r.trip_cause && <span className="muted"> {r.trip_cause}</span>}</td>
                <td className="muted">{COND_TEXT(r.conditions ?? {})}</td>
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
