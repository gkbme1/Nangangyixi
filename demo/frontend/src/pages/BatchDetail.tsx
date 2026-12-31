import { roundLabel, stageOf, stepLabel, stepNo } from '../lib/steps'
import { Fragment, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Link, useParams, useSearchParams } from 'react-router-dom'
import { offline, STRATEGY_TEXT, type Alarm, type LogRow, type Segment, type Trend } from '../api'
import { ReviewForm, UsageTag } from '../components/Review'
import { Help } from '../components/Help'
import { DistillDialog } from '../components/Distill'
import { BatchTrend, TrendLegend, type Range } from '../components/BatchTrend'
import { SYMBOL_TEXT } from '../lib/useNav'
import { fmtTime, RESULT_LABEL, STAGE_COLOR } from '../lib/viz'

// 标注标签（概要设计 v0.3 表 3-1）
const LOG_LABELS: [string, string][] = [['direct', '直接影响'], ['response', '响应操作'], ['irrelevant', '不相关'], ['unsure', '不确定']]
const SEG_LABELS: [string, string][] = [['normal', '正常'], ['over', '调整过量'], ['under', '调整不足']]

/** 连着 3 条以上同样的确认、开阀记录折成一行，点开再看 */
type Fold = { id: number; list: LogRow[] }
const FOLD: Record<string, string> = { CONFIRM: '确认', OPEN: '开阀' }
function fold(rows: LogRow[]): (LogRow | Fold)[] {
  const out: (LogRow | Fold)[] = []
  for (let i = 0; i < rows.length;) {
    const a = rows[i]; let j = i + 1
    if (FOLD[a.action] && !a.symbol && !a.label) while (j < rows.length && rows[j].action === a.action && rows[j].relevant === a.relevant && !rows[j].symbol && !rows[j].label) j++
    if (j - i >= 3) out.push({ id: a.id, list: rows.slice(i, j) }); else out.push(...rows.slice(i, j))
    i = j
  }
  return out
}

const parse = (s: string) => new Date(s.replace(' ', 'T'))
const pad = (n: number) => String(n).padStart(2, '0')
const fmt = (d: Date) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`

/** 趋势 / 日志区高度：窗口高度减去上方工具栏、步序条 */
const boxHeight = () => Math.max(580, window.innerHeight - 350)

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
  const [onlyTodo, setOnlyTodo] = useState(false)
  const [cursor, setCursor] = useState<string | null>(null)
  const [alarm, setAlarm] = useState<Alarm | null>(null)
  const [brush, setBrush] = useState<[number, number] | null>(null)
  const [editing, setEditing] = useState(false)
  const [distilling, setDistilling] = useState(false)
  const [pickId, setPickId] = useState<number | null>(null)          // 正在改标注的那条日志
  const [opened, setOpened] = useState<number[]>([])                 // 点开的折叠行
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
  const urlUsed = useRef(false)
  useEffect(() => {
    const code = sp.get('seg')
    if (!code || selId !== null || urlUsed.current) return
    const s = segs.find((x) => x.code === code)
    if (s) { urlUsed.current = true; setSelId(s.id); selKey.current = `${s.kind}:${s.code}` }
  }, [segs]) // eslint-disable-line react-hooks/exhaustive-deps
  // 选中段被人工修正后 id 会变：按 (kind, code) 找回
  useEffect(() => {
    if (selKey.current && !sel) {
      const s = segs.find((x) => `${x.kind}:${x.code}` === selKey.current)
      if (s) setSelId(s.id)
    }
  }, [segs, sel])

  const loadLogs = useCallback(() => {
    offline.logs(id, sel ? { segment_id: sel.id, pre_min: pre, post_min: post } : {}).then(setLogs).catch((e) => setErr(String(e)))
  }, [id, sel?.id, pre, post]) // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { loadLogs() }, [loadLogs])

  const t0 = useMemo(() => (trend ? parse(trend.t0) : null), [trend])
  const toMin = useCallback((ts: string) => (t0 ? (parse(ts).getTime() - t0.getTime()) / 60000 : 0), [t0])
  const clock = useCallback((m: number) => (t0 ? fmtTime(fmt(new Date(t0.getTime() + m * 60000))) : ''), [t0])
  // 选中段后定位到该段前后；“看全程”保留高亮但显示整个批次
  const [whole, setWhole] = useState(false)
  const zoom = useMemo<Range | null>(() => (sel?.end_ts && !whole ? [toMin(sel.start_ts) - pre, toMin(sel.end_ts) + post] : null), [sel, whole, pre, post, toMin])

  // 趋势与日志等高，尽量占满一屏
  const [boxH, setBoxH] = useState(() => boxHeight())
  useEffect(() => { const f = () => setBoxH(boxHeight()); window.addEventListener('resize', f); return () => window.removeEventListener('resize', f) }, [])

  // 点曲线 → 右侧滚动到时间最近的一条日志
  const logBox = useRef<HTMLDivElement>(null)
  const pickLog = (min: number) => {
    const trs = [...(logBox.current?.querySelectorAll<HTMLTableRowElement>('tr[data-ts]') ?? [])]
    if (!trs.length) return
    const gap = (tr: HTMLTableRowElement) => Math.abs(toMin(tr.dataset.ts!) - min)
    const best = trs.reduce((a, b) => (gap(b) < gap(a) ? b : a))
    setCursor(best.dataset.ts!)
    // 只滚日志框：scrollIntoView 会连整页一起滚，鼠标下的行跟着变
    const box = logBox.current!, r = best.getBoundingClientRect(), bx = box.getBoundingClientRect()
    box.scrollTop += r.top - bx.top - (box.clientHeight - r.height) / 2
  }
  // 点报警 → 曲线标出报警起止时间，日志滚动到最近的一条；再点一次取消
  const pickAlarm = (a: Alarm) => {
    if (alarm?.id === a.id) { setAlarm(null); return }
    setAlarm(a)
    pickLog(toMin(a.ts_on))
  }
  const inSel = (ts: string) => !!sel?.end_ts && ts >= sel.start_ts && ts <= sel.end_ts

  const zoomTo = (s: Segment) => {
    setSelId(s.id); selKey.current = `${s.kind}:${s.code}`; setBrush(null); setEditing(false); setMsg(''); setWhole(false); setCursor(null); setAlarm(null)
  }

  // 从总览跳转：?todo=1 只看待标注；?min=g:组名 / c:约束编号 定位到该量在投料过程中的最低点
  useEffect(() => { if (sp.get('todo')) setOnlyTodo(true) }, []) // eslint-disable-line react-hooks/exhaustive-deps
  const minUsed = useRef(false)
  useEffect(() => {
    const q = sp.get('min')
    const run = segs.filter((s) => s.code !== 'PREP' && s.end_ts)
    if (!q || minUsed.current || !trend || !t0 || !run.length) return
    minUsed.current = true
    const key = q.slice(2)
    const g = trend.groups.find((x) => (q[0] === 'g' ? x.name === key : x.series.some((s) => s.constraint === key)))
    const lines = g?.series.filter((s) => (q[0] === 'g' ? !s.dashed : s.constraint === key)) ?? []
    const from = Math.min(...run.map((s) => toMin(s.start_ts))), to = Math.max(...run.map((s) => toMin(s.end_ts!)))
    let best: { m: number; v: number; name: string } | null = null
    for (const s of lines) s.data.forEach((v, i) => {
      const m = i * trend.step_s / 60
      if (v != null && m >= from && m <= to && (!best || v < best.v)) best = { m, v, name: s.name }
    })
    const hit = best as { m: number; v: number; name: string } | null
    if (!g || !hit) return
    const at = run.filter((s) => toMin(s.start_ts) <= hit.m && toMin(s.end_ts!) >= hit.m)
      .sort((a, b) => (toMin(a.end_ts!) - toMin(a.start_ts)) - (toMin(b.end_ts!) - toMin(b.start_ts)))[0]
    if (at) zoomTo(at)
    setCursor(fmt(new Date(t0.getTime() + hit.m * 60000)))
    setMsg(`${g.name}最低点：${hit.name} ${hit.v.toFixed(1)}（${g.unit}），${clock(hit.m)}`)
  }, [trend, info]) // eslint-disable-line react-hooks/exhaustive-deps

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
  const rows = (logs?.logs ?? []).filter((r) => (!sel || !onlyRel || r.relevant) && (!onlyTodo || (r.symbol && !r.label)))

  const logRow = (r: LogRow) => { const now = r.label ?? r.suggest, name = LOG_LABELS.find((x) => x[0] === now)?.[1]
    return <tr key={r.id} data-ts={r.ts} className={`${sel ? (r.relevant ? 'rel' : 'irr') : ''} ${inSel(r.ts) ? 'in' : ''} ${cursor === r.ts ? 'cur' : ''}`} onMouseEnter={() => setCursor(r.ts)}>
      <td>{fmtTime(r.ts)}</td>
      <td title={r.loop ?? ''}>{r.tag}{r.note && <div className="muted">{r.note}</div>}</td>
      <td title={`来源：${r.source}`}>{r.symbol ? SYMBOL_TEXT[r.symbol] ?? r.symbol : r.action}{r.source !== 'DCS' && <span className="muted"> {r.source}</span>}</td>
      <td className="num">{r.old ?? ''}{(r.old ?? r.new) != null && ' → '}{r.new ?? ''}</td>
      <td className={`label-btns ${pickId === r.id ? "picking" : ""}`}>{pickId === r.id ? <>{LOG_LABELS.map(([v, t]) => (
        <button key={v} className={`chip small ${r.label === v ? 'on' : !r.label && r.suggest === v ? 'sug' : ''}`}
          title={r.label === v ? '再点一次取消标注' : undefined} onClick={() => { setPickId(null); label({ op_log_id: r.id }, r.label, v) }}>{t}</button>))}<button className="link" aria-label="收起标注" onClick={() => setPickId(null)}>✕</button></>
        : <button className={`chip small ${r.label ? 'on' : r.suggest ? 'sug' : 'none'}`} title={r.label ? '已确认，点一下修改' : r.suggest ? '系统建议，点一下确认或修改' : '点一下标注'} onClick={() => setPickId(r.id)}>{name ?? '标注'}</button>}</td>
    </tr> }

  return (
    <div className="page">
      <div className="toolbar">
        <Link to="/batches" className="muted">← 历史批次</Link>
        <h2>{b.id}</h2>
        <span className={`res res-${b.result}`}>{RESULT_LABEL[b.result] ?? b.result}</span>
        {b.trip_cause && <span className="error">{b.trip_cause}</span>}
        <span className="muted" title={`本体 ${segs[0]?.onto_version ?? '—'}`}>{b.start_ts.slice(0, 16)} · 热值{b.hv_level} · {STRATEGY_TEXT[b.strategy_label] ?? '做法未识别'}</span>
        <span className="spacer" />
        <button className="btn" title="把本批次的系统建议一次确认下来；人工标过的不会被覆盖。剧本里标明调过头的轮同时标为“调整过量”"
          onClick={async () => { const r = await offline.preset(id); setMsg(`已采纳系统建议 ${r.labeled} 条，人工标注未改动`); reload(); loadLogs() }}>
          采纳全部建议</button>
      </div>

      <ReviewPanel b={b} onSaved={(m) => { setMsg(m); reload() }} />

      <div className="seg-strip panel">
        {steps.map((s) => (
          <div key={s.id} className="seg-col" style={{ '--c': STAGE_COLOR[stageOf(s.code)?.color ?? 'gray'] } as React.CSSProperties}>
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
          {sel.kind === 'round' && <button className="btn primary" title="把这一轮的操作整理成规则和一句总结" onClick={() => setDistilling(true)}>提取成经验</button>}
          <button className="btn" onClick={() => setWhole(!whole)}>{whole ? '定位到选中段' : '看全程'}</button>
          <button className="btn" onClick={() => { setSelId(null); selKey.current = null; setEditing(false); setBrush(null); setAlarm(null) }}>取消选中</button>
          {!editing && <button className="btn" onClick={() => { setEditing(true); setBrush(null) }}>调整边界</button>}
          {editing && <>
            <span className="muted">在趋势图上拖出新的时间范围</span>
            <button className="btn primary" disabled={!brush} onClick={saveBoundary}>保存为人工边界</button>
            <button className="btn" onClick={() => { setEditing(false); setBrush(null) }}>取消</button>
          </>}
          {sel.auto_or_manual === 'manual' && <button className="btn" onClick={async () => { await offline.revertSegment(sel.id); reload() }}>恢复自动结果</button>}
        </div>
      )}
      {!sel && <div className="sel-bar panel muted">点一个步序或轮次，只看这一段的曲线和日志</div>}
      {msg && <p className="ok">{msg}</p>}
      {distilling && sel?.kind === 'round' && <DistillDialog key={sel.id} seg={sel} batch={b.id} review={b.review} prescreen={b.prescreen}
        onReviewed={(m) => { setMsg(m); reload() }} onClose={() => setDistilling(false)} />}

      <div className="detail-main">
        <div className="panel trend-box">
          {trend ? <>
            <TrendLegend trend={trend} />
            <BatchTrend trend={trend} segs={segs} sel={sel} toMin={toMin} clock={clock} zoom={zoom} cursor={cursor} alarm={alarm} editing={editing}
              onSelect={zoomTo} onPick={pickLog} onBrush={setBrush} height={boxH - 34} />
          </> : <p className="muted">加载趋势…</p>}
        </div>

        <div className="logs-side" style={{ height: boxH + 10 }}>
          <div className="panel log-list">
            <div className="toolbar small">
              <b>操作日志</b>
              {sel ? <>
                <span className="muted">段前 <input type="number" value={pre} min={0} onChange={(e) => setPre(+e.target.value)} /> min，
                  段后 <input type="number" value={post} min={0} onChange={(e) => setPost(+e.target.value)} /> min</span>
                <label><input type="checkbox" checked={onlyRel} onChange={(e) => setOnlyRel(e.target.checked)} /> 只看相关</label><Help>相关回路由本体推出：{logs?.related.loops.join('、') || '—'}。有底色的是这一段之内的操作。</Help>
              </> : <span className="muted">整个批次</span>}
              <label title="只列出已识别、还没有确认标注的操作"><input type="checkbox" checked={onlyTodo} onChange={(e) => setOnlyTodo(e.target.checked)} /> 只看待标注</label>
              <span className="spacer" />
              <span className="muted label-key"><i className="chip small sug">系统建议</i><i className="chip small on">已确认</i></span>
            </div>
            <div className="log-scroll" ref={logBox}>
              <table className="grid logs">
                <thead><tr><th>时间</th><th>位号</th><th>动作</th><th className="num">旧值 → 新值</th><th>标注</th></tr></thead>
                <tbody>
                  {fold(rows).map((r) => { if (!('list' in r)) return logRow(r)
                    const a = r.list[0], on = opened.includes(r.id)
                    return <Fragment key={`f${r.id}`}><tr data-ts={a.ts} className={`fold ${sel ? (a.relevant ? 'rel' : 'irr') : ''} ${inSel(a.ts) ? 'in' : ''}`}>
                      <td>{fmtTime(a.ts)}</td><td colSpan={4}><button className="link" aria-expanded={on} onClick={() => setOpened(on ? opened.filter((x) => x !== r.id) : [...opened, r.id])}>{on ? '▾' : '▸'} {FOLD[a.action]} {r.list.length} 项</button></td></tr>{on && r.list.map(logRow)}</Fragment> })}
                </tbody>
              </table>
              {logs && !rows.length && <p className="muted">{onlyTodo ? '没有待标注的日志' : '时间窗内没有日志'}</p>}
            </div>
          </div>
          <div className="panel alarm-list">
            <b>报警</b>{!!logs?.alarms.length && <> <Help>点一条，在曲线上标出起止时间。</Help></>}
            {logs?.alarms.length ? (
              <table className="grid alarms">
                <thead><tr><th>出现</th><th>消失</th><th>位号</th><th>类型</th><th className="num">限值</th><th className="num">值</th></tr></thead>
                <tbody>{logs.alarms.map((a) => (
                  <tr key={a.id} className={alarm?.id === a.id ? 'on' : ''} aria-selected={alarm?.id === a.id} tabIndex={0}
                    onMouseEnter={() => setCursor(a.ts_on)} onClick={() => pickAlarm(a)}
                    onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); pickAlarm(a) } }}><td>{fmtTime(a.ts_on)}</td><td>{a.ts_off ? fmtTime(a.ts_off) : '—'}</td>
                    <td>{a.tag}</td><td>{a.type}</td><td className="num">{a.limit_value}</td><td className="num">{a.value?.toFixed(2)}</td></tr>))}</tbody>
              </table>) : <span className="muted">　{sel ? '时间窗内' : '本批次'}无报警</span>}
          </div>
        </div>
      </div>
    </div>
  )
}

/** 批次用途（概要设计 v0.3 §3.2.3）：系统初筛意见 → 专家确定（参考 / 异常 / 排除 / 待确定），记录确定人、时间、理由。 */
function ReviewPanel({ b, onSaved }: { b: any; onSaved: (m: string) => void }) {
  const [open, setOpen] = useState(!b.review)
  const c = b.conditions ?? {}
  return (
    <div className="panel">
      <div className="toolbar small">
        <b>批次用途</b> <UsageTag r={{ review: b.review, prescreen: b.prescreen }} />
        {b.review && <span className="muted">{b.review.reviewer} · {b.review.ts.slice(0, 16).replace('T', ' ')}{b.review.reason && ` · ${b.review.reason}`}</span>}
        <span className="muted">工况：{[c.feed_type, c.charge_type, c.other_furnace && `另一台炉${c.other_furnace}`, c.hv_level && `热值${c.hv_level}`].filter(Boolean).join(' · ')}</span>
        <span className="spacer" />
        <button className="btn small" onClick={() => setOpen(!open)}>{open ? '收起' : b.review ? '修改用途' : '确定用途'}</button>
      </div>
      {open && <ReviewForm id={b.id} review={b.review} prescreen={b.prescreen} onSaved={(m) => { setOpen(false); onSaved(m) }} />}
    </div>
  )
}
