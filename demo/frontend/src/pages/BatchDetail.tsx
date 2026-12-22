import { roundLabel, stepLabel, stepNo } from '../lib/steps'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Link, useParams, useSearchParams } from 'react-router-dom'
import { offline, USAGE_TEXT, type Alarm, type LogRow, type Segment, type Trend } from '../api'
import { UsageTag } from './Batches'
import { EChart } from '../components/EChart'
import { bandColor, fmtTime, GRID, HEARTH_COLOR, RESULT_LABEL, TEXT2 } from '../lib/viz'

// 标注标签（概要设计 v0.3 表 3-1）
const LOG_LABELS: [string, string][] = [['direct', '直接影响'], ['response', '响应操作'], ['irrelevant', '不相关'], ['unsure', '不确定']]
const SEG_LABELS: [string, string][] = [['normal', '正常'], ['over', '调整过量'], ['under', '调整不足']]

const TREND_H = 760
const parse = (s: string) => new Date(s.replace(' ', 'T'))
const pad = (n: number) => String(n).padStart(2, '0')
const fmt = (d: Date) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`

/** 批次详情（§8.3）：步骤色带 + 趋势分组 + 时间窗日志 + 标注 + 边界修正。 */
export default function BatchDetailPage() {
  const { id = '' } = useParams()
  const [info, setInfo] = useState<{ batch: any; segments: Segment[]; log_window: { pre_min: number; post_min: number } } | null>(null)
  const [trend, setTrend] = useState<Trend | null>(null)
  const [selId, setSelId] = useState<number | null>(null)
  const [logs, setLogs] = useState<{ logs: LogRow[]; alarms: Alarm[]; related: { loops: string[] }; window: (string | null)[] } | null>(null)
  const [pre, setPre] = useState(10)
  const [post, setPost] = useState(10)
  const [onlyRel, setOnlyRel] = useState(false)
  const [cursor, setCursor] = useState<string | null>(null)
  const [brush, setBrush] = useState<[number, number] | null>(null)
  const [editing, setEditing] = useState(false)
  const [msg, setMsg] = useState('')
  const [err, setErr] = useState('')
  const selKey = useRef<string | null>(null)

  const reload = useCallback(() => offline.batch(id).then((d) => {
    setInfo(d)
    setPre(d.log_window.pre_min); setPost(d.log_window.post_min)
  }).catch((e) => setErr(String(e))), [id])
  useEffect(() => { reload(); offline.trend(id).then(setTrend).catch((e) => setErr(String(e))) }, [id, reload])

  const segs = info?.segments ?? []
  const sel = segs.find((s) => s.id === selId) ?? null
  // ?seg=A#3：从经验证据跳转过来时直接定位到该轮
  const [sp] = useSearchParams()
  useEffect(() => {
    const code = sp.get('seg')
    if (!code || selId !== null) return
    const s = segs.find((x) => x.code === code)
    if (s) { setSelId(s.id); selKey.current = `${s.kind}:${s.code}` }
  }, [segs]) // eslint-disable-line react-hooks/exhaustive-deps
  // 选中段被人工修正后 id 会变：按 (kind, code) 找回
  useEffect(() => {
    if (selKey.current && !sel) {
      const s = segs.find((x) => `${x.kind}:${x.code}` === selKey.current)
      if (s) setSelId(s.id)
    }
  }, [segs, sel])

  const loadLogs = useCallback(() => {
    if (!sel) { setLogs(null); return }
    offline.logs(id, { segment_id: sel.id, pre_min: pre, post_min: post }).then(setLogs).catch((e) => setErr(String(e)))
  }, [id, sel?.id, pre, post]) // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { loadLogs() }, [loadLogs])

  const t0 = trend ? parse(trend.t0) : null
  const toMin = useCallback((ts: string) => (t0 ? (parse(ts).getTime() - t0.getTime()) / 60000 : 0), [t0])

  const option = useMemo(() => {
    if (!trend || !t0) return {}
    const groups = trend.groups
    const n = groups.length
    const top = 22, gap = 30, bottom = 40
    const h = (TREND_H - top - bottom - gap * (n - 1)) / n
    const xs = Array.from({ length: trend.n }, (_, i) => +(i * trend.step_s / 60).toFixed(3))
    const bands: any[] = []
    let ri = 0
    for (const s of segs) {
      if (!s.end_ts || s.code === 'PREP') continue
      const on = sel && s.id === sel.id
      bands.push([{ xAxis: toMin(s.start_ts), itemStyle: { color: on ? 'rgba(37,125,224,0.16)' : bandColor(s.kind, s.kind === 'round' ? ri++ : 0) } },
        { xAxis: toMin(s.end_ts) }])
    }
    const grids = groups.map((_, i) => ({ left: 64, right: 150, top: top + (h + gap) * i, height: h }))
    const series: any[] = []
    groups.forEach((g, gi) => {
      g.series.forEach((s, si) => {
        series.push({
          name: `${g.name} · ${s.name}`, type: 'line', xAxisIndex: gi, yAxisIndex: gi, showSymbol: false, sampling: 'lttb',
          data: s.data.map((v, i) => [xs[i], v]),
          lineStyle: { width: s.dashed ? 1 : 2, type: s.dashed ? 'dashed' : 'solid' },
          color: s.constraint ? ['#257de0', '#f47230', '#00b894', '#6a4ce2', '#ec4647'][si % 5] : HEARTH_COLOR[s.hearth] ?? TEXT2,
          endLabel: { show: true, formatter: s.name, color: TEXT2, fontSize: 10 },
          ...(si === 0 ? {
            markArea: { silent: true, data: bands },
            markLine: { silent: true, symbol: 'none', lineStyle: { color: '#1f2328', width: 1 }, label: { show: false },
              data: [...(cursor ? [{ xAxis: toMin(cursor) }] : []), ...(g.bands ?? []).map((y) => ({ yAxis: y, lineStyle: { color: '#c62828', type: 'dotted' } }))] },
          } : {}),
        })
      })
    })
    return {
      animation: false,
      grid: grids,
      axisPointer: { link: [{ xAxisIndex: 'all' }] },
      tooltip: { trigger: 'axis', valueFormatter: (v: any) => (v == null ? '—' : Number(v).toFixed(2)) },
      xAxis: groups.map((_, i) => ({ type: 'value', gridIndex: i, min: 0, max: xs[xs.length - 1],
        axisLabel: { show: i === n - 1, color: TEXT2, formatter: (v: number) => fmtTime(fmt(new Date(t0.getTime() + v * 60000))) },
        splitLine: { show: false } })),
      yAxis: groups.map((g, i) => ({ type: 'value', gridIndex: i, scale: true, name: `${g.name}（${g.unit}）`, nameTextStyle: { color: TEXT2, align: 'left' },
        nameGap: 6, splitNumber: 2, axisLabel: { color: TEXT2, fontSize: 10 }, splitLine: { lineStyle: { color: GRID } } })),
      dataZoom: [{ type: 'inside', xAxisIndex: groups.map((_, i) => i) }, { type: 'slider', xAxisIndex: groups.map((_, i) => i), height: 18, bottom: 6 }],
      brush: editing ? { xAxisIndex: 'all', brushLink: 'all', brushMode: 'single', transformable: true, brushStyle: { color: 'rgba(244,114,48,0.15)', borderColor: '#f47230' } } : undefined,
      toolbox: { show: false },
      series,
    }
  }, [trend, segs, sel, cursor, editing, toMin]) // eslint-disable-line react-hooks/exhaustive-deps

  const zoomTo = (s: Segment) => {
    setSelId(s.id); selKey.current = `${s.kind}:${s.code}`; setBrush(null); setEditing(false); setMsg('')
  }

  const saveBoundary = async () => {
    if (!sel || !brush || !t0) return
    const st = fmt(new Date(t0.getTime() + brush[0] * 60000)), en = fmt(new Date(t0.getTime() + brush[1] * 60000))
    try {
      await offline.editSegment(sel.id, st, en)
      setMsg(`已保存人工边界 ${fmtTime(st)}–${fmtTime(en)}`); setEditing(false); setBrush(null); reload()
    } catch (e) { setErr(String(e)) }
  }

  const label = async (body: { op_log_id?: number; segment_id?: number }, cur: string | null, v: string) => {
    await offline.annotate({ ...body, label: cur === v ? null : v })
    if (body.op_log_id) loadLogs(); else reload()
  }

  if (err) return <div className="page"><p className="error">{err}</p></div>
  if (!info) return <div className="page muted">加载中…</div>
  const b = info.batch
  const steps = segs.filter((s) => s.kind !== 'round' && s.code !== 'PREP')
  const rounds = (code: string) => segs.filter((s) => s.kind === 'round' && s.parent === code)
  const rows = (logs?.logs ?? []).filter((r) => !onlyRel || r.relevant)

  return (
    <div className="page">
      <div className="toolbar">
        <Link to="/batches" className="muted">← 批次总览</Link>
        <h2>{b.id}</h2>
        <span className={`res res-${b.result}`}>{RESULT_LABEL[b.result] ?? b.result}</span>
        {b.trip_cause && <span className="error">{b.trip_cause}</span>}
        <span className="muted">{b.start_ts.slice(0, 16)} · 热值 {b.hv_level} {b.hv} · 自动识别策略 {b.strategy_label ?? '—'}
          · 本体 {segs[0]?.onto_version}</span>
        <span className="spacer" />
        <button className="btn" onClick={async () => { const r = await offline.preset(id); setMsg(`已加载预置标注 ${r.labeled} 条`); reload(); loadLogs() }}>
          加载预置标注</button>
      </div>

      <ReviewPanel b={b} onSaved={(m) => { setMsg(m); reload() }} setErr={setErr} />

      <div className="seg-strip panel">
        {steps.map((s) => (
          <div key={s.id} className="seg-col">
            <button data-code={s.code} className={`chip ${s.kind === 'loop' ? 'loop' : ''} ${sel?.id === s.id ? 'on' : ''}`} title={s.name} onClick={() => zoomTo(s)}>
              {stepLabel(s.code)}{s.auto_or_manual === 'manual' && <sup>人工</sup>}
              <small className="muted"> {((parse(s.end_ts!).getTime() - parse(s.start_ts).getTime()) / 60000).toFixed(1)}′</small>
            </button>
            {s.kind === 'loop' && <div className="round-row">
              {rounds(s.code).map((r) => (
                <button key={r.id} className={`chip small ${sel?.id === r.id ? 'on' : ''} ${r.label ? 'lab-' + r.label : ''}`} onClick={() => zoomTo(r)}
                  title={r.label ? `标注：${SEG_LABELS.find((x) => x[0] === r.label)?.[1]}` : ''}>
                  {r.code.split('#')[1]}{r.auto_or_manual === 'manual' && '*'}</button>
              ))}
            </div>}
          </div>
        ))}
      </div>

      {sel && (
        <div className="sel-bar panel">
          <b>{sel.kind === 'round' ? `步序 ${stepNo(sel.parent ?? '')} · ${roundLabel(sel.code)}` : `步序 ${stepLabel(sel.code)}`}</b>
          <span className="muted">{fmtTime(sel.start_ts)} – {sel.end_ts ? fmtTime(sel.end_ts) : '…'} · {sel.auto_or_manual === 'manual' ? '人工修正' : '自动识别'}</span>
          {sel.kind === 'round' && <span className="label-btns">轮效果：
            {SEG_LABELS.map(([v, t]) => <button key={v} className={`chip small ${sel.label === v ? 'on' : ''}`} onClick={() => label({ segment_id: sel.id }, sel.label, v)}>{t}</button>)}
          </span>}
          <span className="spacer" />
          {!editing && <button className="btn" onClick={() => { setEditing(true); setBrush(null) }}>调整边界</button>}
          {editing && <>
            <span className="muted">在趋势图上拖出新的时间范围</span>
            <button className="btn primary" disabled={!brush} onClick={saveBoundary}>保存为人工边界</button>
            <button className="btn" onClick={() => { setEditing(false); setBrush(null) }}>取消</button>
          </>}
          {sel.auto_or_manual === 'manual' && <button className="btn" onClick={async () => { await offline.revertSegment(sel.id); reload() }}>恢复自动结果</button>}
        </div>
      )}
      {msg && <p className="ok">{msg}</p>}

      <div className="panel trend-box" style={{ height: TREND_H }}>
        {trend ? <TrendChart option={option} editing={editing} onBrush={setBrush}
          zoom={sel?.end_ts ? [toMin(sel.start_ts) - pre, toMin(sel.end_ts) + post] : null} /> : <p className="muted">加载趋势…</p>}
      </div>

      {sel && logs && (
        <div className="logs-grid">
          <div className="panel">
            <div className="toolbar small">
              <b>操作日志</b>
              <span className="muted">时间窗：段前 <input type="number" value={pre} min={0} onChange={(e) => setPre(+e.target.value)} /> min，
                段后 <input type="number" value={post} min={0} onChange={(e) => setPost(+e.target.value)} /> min</span>
              <label><input type="checkbox" checked={onlyRel} onChange={(e) => setOnlyRel(e.target.checked)} /> 只看相关</label>
              <span className="muted">相关回路（本体推出）：{logs.related.loops.join('、') || '—'}</span>
            </div>
            <table className="grid logs">
              <thead><tr><th>时间</th><th>位号</th><th>动作</th><th className="num">旧值</th><th className="num">新值</th><th>来源</th><th>符号</th><th>标注</th></tr></thead>
              <tbody>
                {rows.map((r) => (
                  <tr key={r.id} className={`${r.relevant ? 'rel' : 'irr'} ${cursor === r.ts ? 'cur' : ''}`} onMouseEnter={() => setCursor(r.ts)}>
                    <td>{fmtTime(r.ts)}</td>
                    <td title={r.loop ?? ''}>{r.tag}{r.note && <span className="muted"> {r.note}</span>}</td>
                    <td>{r.action}</td>
                    <td className="num">{r.old ?? ''}</td>
                    <td className="num">{r.new ?? ''}</td>
                    <td>{r.source}</td>
                    <td>{r.symbol && <span className="tag">{r.symbol}</span>}</td>
                    <td className="label-btns">{LOG_LABELS.map(([v, t]) => (
                      <button key={v} className={`chip small ${r.label === v ? 'on' : ''}`} onClick={() => label({ op_log_id: r.id }, r.label, v)}>{t}</button>))}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            {!rows.length && <p className="muted">时间窗内没有日志</p>}
          </div>
          <div className="panel">
            <b>报警</b>
            {logs.alarms.length ? (
              <table className="grid">
                <thead><tr><th>出现</th><th>消失</th><th>位号</th><th>类型</th><th className="num">限值</th><th className="num">值</th></tr></thead>
                <tbody>{logs.alarms.map((a) => (
                  <tr key={a.id} onMouseEnter={() => setCursor(a.ts_on)}><td>{fmtTime(a.ts_on)}</td><td>{a.ts_off ? fmtTime(a.ts_off) : '—'}</td>
                    <td>{a.tag}</td><td>{a.type}</td><td className="num">{a.limit_value}</td><td className="num">{a.value?.toFixed(2)}</td></tr>))}</tbody>
              </table>) : <p className="muted">时间窗内无报警</p>}
          </div>
        </div>
      )}
      {!sel && <p className="muted">点击上方步骤或轮次，查看该段前后时间窗内的日志并标注。</p>}
    </div>
  )
}

/** 趋势图：缩放到选中段；调整边界时开启横向刷选。 */
function TrendChart({ option, editing, onBrush, zoom }: { option: any; editing: boolean; onBrush: (r: [number, number] | null) => void
  zoom: [number, number] | null }) {
  const full = useMemo(() => {
    if (!zoom) return option
    const dz = (option.dataZoom ?? []).map((d: any) => ({ ...d, startValue: Math.max(0, zoom[0]), endValue: zoom[1] }))
    return { ...option, dataZoom: dz }
  }, [option, zoom])
  return <EChart option={full} style={{ height: '100%' }} onReady={(c) => {
    c.off('brushEnd')
    c.on('brushEnd', (p: any) => {
      const r = p.areas?.[0]?.coordRange
      onBrush(r ? [Math.min(r[0], r[1]), Math.max(r[0], r[1])] : null)
    })
    if (editing) c.dispatchAction({ type: 'takeGlobalCursor', key: 'brush', brushOption: { brushType: 'lineX', brushMode: 'single' } })
  }} />
}

/** 批次用途（概要设计 v0.3 §3.2.3）：系统初筛意见 → 专家确定（参考 / 异常 / 排除 / 待确定），记录确定人、时间、理由。 */
function ReviewPanel({ b, onSaved, setErr }: { b: any; onSaved: (m: string) => void; setErr: (s: string) => void }) {
  const p = b.prescreen
  const [reason, setReason] = useState<string>(b.review?.reason ?? '')
  const [open, setOpen] = useState(!b.review)
  const save = async (usage: string) => {
    try {
      const r = reason || (usage === b.prescreen?.suggest ? b.prescreen?.reason ?? '' : '')
      await offline.review(b.id, usage, r)
      setOpen(false)
      onSaved(`已确定为${USAGE_TEXT[usage]}`)
    } catch (e) { setErr(String(e)) }
  }
  const c = b.conditions ?? {}
  return (
    <div className="panel">
      <div className="toolbar small">
        <b>批次用途</b> <UsageTag r={{ review: b.review, prescreen: p }} />
        {b.review && <span className="muted">{b.review.reviewer} · {b.review.ts}{b.review.reason && ` · ${b.review.reason}`}</span>}
        <span className="muted">工况：{[c.feed_type, c.charge_type, c.other_furnace && `另一台炉${c.other_furnace}`, c.hv_level && `热值${c.hv_level}`].filter(Boolean).join(' · ')}</span>
        <span className="spacer" />
        <button className="btn small" onClick={() => setOpen(!open)}>{open ? '收起' : b.review ? '修改用途' : '确定用途'}</button>
      </div>
      {open && p && <div className="review-box">
        <div>
          <div className="section-title">系统初筛意见：{USAGE_TEXT[p.suggest]}{p.reason && `（${p.reason}）`}</div>
          <div className="muted">结果：{p.outcome.length ? '' : '用时、COT、停车均无明显问题'}</div>
          {p.outcome.length > 0 && <ul>{p.outcome.map((x: string) => <li key={x}>{x}</li>)}</ul>}
          <div className="muted">过程：{p.process.length ? '' : '无返工、调整频次与响应正常'}</div>
          {p.process.length > 0 && <ul>{p.process.map((x: string) => <li key={x}>{x}</li>)}</ul>}
          <div className="muted">同工况组：{Object.values(p.group).join(' · ')}{p.group_median_min != null && `，正常批次用时中位 ${p.group_median_min.toFixed(0)} min`}</div>
        </div>
        <div>
          <div className="section-title">专家确定</div>
          <textarea rows={2} placeholder="理由（异常 / 排除必须写明经核实的原因；留空时采用初筛理由）" value={reason} onChange={(e) => setReason(e.target.value)} />
          <div className="toolbar small">
            {Object.entries(USAGE_TEXT).map(([k, t]) => (
              <button key={k} className={`btn ${k === p.suggest ? 'primary' : ''}`} onClick={() => save(k)}>{t}</button>))}
          </div>
          <p className="muted">参考批次用于提取经验；异常批次（原因已核实）用于归纳风险经验；排除的批次两者都不用。</p>
        </div>
      </div>}
    </div>
  )
}
