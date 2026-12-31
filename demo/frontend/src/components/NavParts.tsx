import { Loading } from './Loading'
import { notify, useCanOperate } from '../lib/conn'
import { human, roundLabel, stageOf, stepLabel, stepName, stepNo } from '../lib/steps'
import { useEffect, useMemo, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { Help } from './Help'
import { EChart } from './EChart'
import { online } from '../api'
import type { ConstraintRow, FeedGroup, NavAction, NavEvent, Prediction, RefCase, SfcItem, Snapshot, Suggestion } from '../api'
import { GRID, HEARTH_COLOR, NAV_RESULT, STAGE_COLOR, TEXT2, alpha } from '../lib/viz'
import { LEVEL, SYMBOL_TEXT, fmtSim } from '../lib/useNav'

const sym = (s: string) => SYMBOL_TEXT[s] ?? s
const num = (v: number | null | undefined, d = 2) => (v === null || v === undefined || Number.isNaN(v) ? '—' : v.toFixed(d))
const signed = (v: number, d = 2) => `${v >= 0 ? '+' : '−'}${Math.abs(v).toFixed(d)}`

// ------------------------------------------------------------------ SFC
export function SfcPanel({ snap }: { snap: Snapshot }) {
  const box = useRef<HTMLDivElement>(null)
  // 换步序时把当前步滚到可见处（只滚本栏，不动整页）
  useEffect(() => {
    const el = box.current, cur = el?.querySelector<HTMLElement>('.st-active')
    if (el && cur) el.scrollTop = Math.max(0, cur.offsetTop - el.clientHeight / 3)
  }, [snap.stage])
  return (
    <div className="panel nav-sfc" ref={box}>
      <div className="section-title">步序</div>
      {snap.sfc.map((s: SfcItem) => {
        const loop = s.type === 'LoopBlock'
        return (
          <div key={s.code} className={`sfc-node st-${s.status} ${loop ? 'loop' : ''}`}>
            <div className="sfc-node-head">
              <span className="sfc-icon">{s.status === 'done' ? '✓' : s.status === 'active' ? '▶' : s.status === 'aborted' ? '✕' : s.status === 'fallback' ? '↩' : '○'}</span>
              <b>{stepNo(s.code)}</b>
              <span className="sfc-name" title={s.name}>{stepName(s.code)}</span>
            </div>
            {s.start !== null && (
              <div className="muted">
                {fmtSim(s.start)}{s.end !== null ? ` – ${fmtSim(s.end)}（${((s.end - s.start) / 60).toFixed(1)} min）` : ' 起'}
              </div>
            )}
            {s.note && <div className="sfc-note">{human(s.note)}</div>}
            {loop && s.rounds.length > 0 && (
              <div className="round-row">
                {s.rounds.map((r) => (
                  <span key={r.code} className={`chip small ${r.end === null && s.status === 'active' ? 'on' : ''}`}
                        title={`${fmtSim(r.start)}${r.end !== null ? ' – ' + fmtSim(r.end) : ''}`}>
                    {r.code.split('#')[1]}
                  </span>
                ))}
              </div>
            )}
          </div>
        )
      })}
    </div>
  )
}

// --------------------------------------------------------------- permit
export function PermitPanel({ snap }: { snap: Snapshot }) {
  const can = useCanOperate()
  const p = snap.permit!
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const [local, setLocal] = useState<Record<string, boolean>>({})     // 勾选后先本地显示，服务端推送到来后以服务端为准
  const isOn = (m: { id: string; ok: boolean }) => (local[m.id] !== undefined && local[m.id] !== m.ok ? local[m.id] : m.ok)
  const allOk = p.auto.every((a) => a.ok) && p.manual.every(isOn)
  return (
    <div className="panel">
      <h3 className="card-title">许可核对 <Help>自动项由信号判断：在模拟 DCS 面板切“运行”、开进料切断阀。人工项由班长逐项勾选。</Help></h3>
      <div className="permit-grid">
        <div>
          <div className="section-title">自动项</div>
          {p.auto.map((a) => (
            <div key={a.id} className={`permit-row ${a.ok ? 'ok' : 'no'}`}><span className="pi">{a.ok ? '✓' : '✕'}</span>{a.text}</div>
          ))}
        </div>
        <div>
          <div className="section-title">人工项</div>
          {p.manual.map((m) => (
            <label key={m.id} className="permit-row">
              <input type="checkbox" checked={isOn(m)} disabled={!can}
                     onChange={(e) => { setLocal({ ...local, [m.id]: e.target.checked }); online.permit(snap.id, m.id, e.target.checked).catch(notify) }} />
              {m.text}
            </label>
          ))}
        </div>
      </div>
      <div className="toolbar">
        <button className="btn primary" disabled={!allOk || busy || !can}
                onClick={async () => {
                  setBusy(true); setErr(null)
                  try { await online.enterMain(snap.id) } catch (e: any) { setErr(String(e.message)) } finally { setBusy(false) }
                }}>进入主流程</button>
        {!allOk && <span className="muted">还有 {p.auto.filter((a) => !a.ok).length + p.manual.filter((m) => !isOn(m)).length} 项未满足</span>}
        {err && <span className="error">{err}</span>}
      </div>
    </div>
  )
}

// ----------------------------------------------------------- prediction
const PRED_SERIES: { key: 'cot' | 'fg_p' | 'feed_p'; input: string; title: string; digits: number }[] = [
  { key: 'cot', input: 'h.cot_avg', title: 'COT', digits: 1 },
  { key: 'fg_p', input: 'h.fg_p', title: '燃料气压力', digits: 1 },
  { key: 'feed_p', input: 'h.feed_p', title: '原料压力', digits: 3 },
]

/** 5 分钟预测：COT / 燃料气压力 / 原料压力 三个小图（各自一根纵轴）；限值线取约束行。 */
export function PredChart({ pred, rows, violations }: { pred: Prediction; rows: ConstraintRow[]; violations: Suggestion['violations'] }) {
  const option = useMemo(() => {
    const hs = Object.keys(pred.hearths).sort()
    // 预测越界的量排在最前面
    const bad = (p: { input: string }) => violations.some((v) => rows.find((r) => r.id === v.id)?.input === p.input)
    const list = [...PRED_SERIES.filter(bad), ...PRED_SERIES.filter((p) => !bad(p))]
    const n = list.length
    const top = 44, gap = 28, h = 60
    const grids = list.map((_, i) => ({ left: 58, right: 74, top: top + i * (h + gap), height: h }))
    const series: any[] = []
    list.forEach((p, i) => {
      const row = rows.find((r) => r.input === p.input && r.level !== 'inactive')
      const lines: any[] = []
      if (row) {
        const lims = Array.isArray(row.limit) ? row.limit : [row.limit]
        lims.forEach((l) => lines.push({ yAxis: l, label: { formatter: `${row.kind === 'interlock' ? '联锁' : '规程'} ${l}`, color: '#c62828', fontSize: 11 }, lineStyle: { color: '#c62828', type: 'dashed', width: 1 } }))
        if (row.red && !Array.isArray(row.limit)) {
          const y = row.op === 'le' ? row.limit + row.red : row.limit - row.red
          lines.push({ yAxis: +y.toFixed(4), label: { formatter: `红区 ${+y.toFixed(3)}`, color: '#b26a00', fontSize: 11 }, lineStyle: { color: '#b26a00', type: 'dotted', width: 1 } })
        }
      }
      hs.forEach((hk) => {
        const b = pred.band?.hearths?.[hk]?.[p.key]
        if (!b) return
        b.forEach((ys, bi) => series.push({          // 置信区间：增益上下浮动的包络（细虚线）
          name: `置信区间`, type: 'line', xAxisIndex: i, yAxisIndex: i, showSymbol: false, silent: true,
          lineStyle: { width: 1, type: 'dashed', opacity: 0.55 }, color: HEARTH_COLOR[hk], z: 1,
          data: pred.t.map((t, k) => [t, ys[k]]), tooltip: { show: false }, legendHoverLink: false, id: `band-${p.key}-${hk}-${bi}`,
        }))
      })
      hs.forEach((hk, j) => {
        const v = violations.filter((x) => x.group.endsWith(hk) && rows.find((r) => r.id === x.id)?.input === p.input)
        series.push({
          name: `炉膛 ${hk}`, type: 'line', xAxisIndex: i, yAxisIndex: i, showSymbol: false, lineStyle: { width: 2 },
          color: HEARTH_COLOR[hk], data: pred.t.map((t, k) => [t, pred.hearths[hk][p.key][k]]),
          markLine: j === 0 && lines.length ? { symbol: 'none', silent: true, data: lines } : undefined,
          markPoint: v.length ? { symbol: 'circle', symbolSize: 10, itemStyle: { color: '#c62828', borderColor: '#fff', borderWidth: 2 },
            label: { show: false }, data: v.map((x) => ({ coord: [x.t_s, x.value] })) } : undefined,
        })
      })
    })
    return {
      animation: false,
      legend: { top: 0, right: 0, itemWidth: 14, textStyle: { color: TEXT2 }, data: Object.keys(pred.hearths).sort().map((hk) => `炉膛 ${hk}`).concat(pred.band ? ['置信区间'] : []) },
      tooltip: { trigger: 'axis', axisPointer: { type: 'line' }, valueFormatter: (v: number) => (typeof v === 'number' ? v.toFixed(3) : v) },
      axisPointer: { link: [{ xAxisIndex: 'all' }] },
      grid: grids,
      title: list.map((p, i) => ({ text: p.title, left: grids[i].left + 4, top: grids[i].top - 20, textStyle: { fontSize: 12, fontWeight: 500, color: TEXT2 } })),
      xAxis: list.map((_, i) => ({ type: 'value', gridIndex: i, min: 0, max: pred.t[pred.t.length - 1], axisLabel: { show: i === n - 1, formatter: '{value} s', color: TEXT2 }, splitLine: { show: false }, axisLine: { lineStyle: { color: GRID } } })),
      yAxis: list.map((_, i) => ({ type: 'value', gridIndex: i, scale: true, splitNumber: 2, axisLabel: { color: TEXT2 }, splitLine: { lineStyle: { color: GRID } } })),
      series,
    }
  }, [pred, rows, violations])
  return <EChart option={option} style={{ height: 44 + 3 * 60 + 2 * 28 + 24 }} />
}

// ---------------------------------------------------------- actions table
function ActionsTable({ actions }: { actions: NavAction[] }) {
  return (
    <table className="grid actions">
      <thead><tr><th>时刻</th><th>炉膛</th><th>动作</th><th className="num">当前</th><th className="num">目标</th><th className="num">调整量</th></tr></thead>
      <tbody>
        {actions.map((a, i) => (
          <tr key={i} title={a.note}>
            <td className="num">+{a.t_s.toFixed(0)} s</td>
            <td><span className="swatch" style={{ background: HEARTH_COLOR[a.hearth] }} />{a.hearth}</td>
            <td>{sym(a.symbol)}<code>{a.tags.join(', ')}</code></td>
            <td className="num">{num(a.from)}</td>
            <td className="num act-to"><b>{num(a.to)}</b></td>
            <td className="num">{signed(a.delta)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  )
}

// ------------------------------------------------------------ trace
function TracePanel({ sessionId, sug }: { sessionId: number; sug: Suggestion }) {
  const [tr, setTr] = useState<any>(null)
  const [open, setOpen] = useState<Record<string, boolean>>({ basis: true })
  useEffect(() => { online.trace(sessionId, sug.id).then(setTr).catch(() => setTr({ error: true })) }, [sessionId, sug.id])
  if (!tr) return <Loading>加载依据链…</Loading>
  if (tr.error) return <div className="error">依据链不可用（会话已结束）</div>
  const T = (k: string, title: string, n: number) => (
    <div className="trace-head" onClick={() => setOpen({ ...open, [k]: !open[k] })}>{open[k] ? '▾' : '▸'} {title} <span className="muted">（{n}）</span></div>
  )
  const Src = ({ s }: { s: any[] }) => (s?.length ? <div className="trace-src">来源：{s.map((x) => <span key={x.id} className="tag" title={x.note ?? ''}>{x.kind ? `${x.kind}·` : ''}{x.name}</span>)}</div> : null)
  const b = tr.basis
  return (
    <div className="trace">
      {T('cons', '约束', tr.constraints.length)}
      {open.cons && tr.constraints.map((c: any) => (
        <div key={c.id} className="trace-item">
          <b>{c.id}</b> {c.name} <span className="muted">{c.op} {JSON.stringify(c.limit)} · 输入 {c.inputs.join(', ')}</span>
          {c.interlock.map((i: any) => <div key={i.id} className="trace-sub">→ 联锁 <b>{i.id}</b> {i.name}{i.action ? `：${i.action}` : ''}<Src s={i.sources} /></div>)}
          <Src s={c.sources} />
        </div>
      ))}
      {T('basis', b?.type === 'Experience' ? '经验' : '规则', b ? 1 : 0)}
      {open.basis && b && (
        <div className="trace-item">
          <b>{b.id}</b>（{b.type === 'Experience' ? `已发布 ${b.version}` : `默认规则 · ${b.version}`}）{b.name !== b.id ? human(b.name) : ''}
          {sug.selection && <div className="trace-sub trace-pick">择优：{sug.selection.text}</div>}
          {b.text && <div className="trace-text">{human(b.text)}</div>}
          {b.evidence?.length > 0 && (
            <div className="trace-sub">证据批次：
              {b.evidence.map((e: any) => (
                <span key={e.batch}>{e.batch}{' '}
                  {(Array.isArray(e.rounds) ? e.rounds : [e.rounds]).map((n: number) => (
                    <Link key={n} className="chip small" to={`/batches/${e.batch}?seg=${sug.step}%23${n}`} target="_blank">第 {n} 轮</Link>
                  ))}
                </span>
              ))}
            </div>
          )}
          <div className="trace-sub muted">作用回路：{b.acts_on.join('、')}</div>
          <Src s={b.sources} />
        </div>
      )}
      {T('risk', '历史风险提示', tr.risks.length)}
      {open.risk && (tr.risks.length ? tr.risks.map((r: any) => (
        <div key={r.id} className="trace-item risk"><b>{r.id}</b> {human(r.message)}
          {r.evidence?.length > 0 && <div className="trace-sub">证据：{r.evidence.map((e: any) => (
            <Link key={e.batch} className="chip small" target="_blank" to={`/batches/${e.batch}?seg=${sug.step}%23${(e.rounds ?? [])[0]}`}>{e.batch} 第 {(e.rounds ?? []).join(',')} 轮</Link>))}</div>}
          <Src s={r.sources} />
        </div>
      )) : <div className="trace-item muted">本轮建议未命中风险经验</div>)}
    </div>
  )
}

// -------------------------------------------------------- suggestion card
const SUG_STATUS: Record<string, string> = { shown: '待执行', acked: '已阅', executing: '执行中', done: '已执行', rejected: '未采纳', expired: '已过期' }

export function SuggestionCard({ snap, reasons }: { snap: Snapshot; reasons: string[] }) {
  const can = useCanOperate()
  const sug = snap.suggestion!
  const [view, setView] = useState<'orig' | 'alt'>('orig')
  const [showTrace, setShowTrace] = useState(false)
  const [rejecting, setRejecting] = useState(false)
  const [reason, setReason] = useState('')
  const [extra, setExtra] = useState('')
  const g = sug.generated_by
  if (sug.kind === 'step') {
    return (
      <div className="panel sug-card">
        <div className="sug-head"><h3 className="card-title">步序 {stepNo(sug.step)} 操作要点</h3></div>
        <div className="sug-text">{sug.text}</div>
        {sug.hint && <div className="muted">提示：{sug.hint}</div>}
        {snap.confirm_pending && (
          <div className="confirm-box">
            <div><b>{snap.confirm_pending.text}</b></div>
            <button className="btn primary" disabled={!can} onClick={() => online.confirmField(snap.id).catch(notify)}>外操确认</button>
            <Help>外操完成后点，这是确认，不是执行。没有点时，如果喷枪阀已开、压力已建立，并且检测到下一段的提量动作，系统会推断已完成，并标注“未人工确认”。</Help>
          </div>
        )}
      </div>
    )
  }
  if (sug.coverage && sug.coverage.status !== 'ok') return <NoAdviceCard snap={snap} sug={sug} />
  // 样本少的特化经验排在通用经验前面时，要让操作员看得到
  const few = sug.selection?.note?.match(/只有 \d+ 批支撑/)?.[0]
  const hasAlt = !!sug.alternative && sug.violations.length > 0
  const cur = view === 'alt' && hasAlt ? sug.alternative! : sug
  const active = ['shown', 'acked'].includes(sug.status)
  return (
    <div className="panel sug-card">
      <div className="sug-head">
        <h3 className="card-title">步序 {stepLabel(sug.step)} · 第 {sug.round_no} 轮建议</h3>
        <span className={`st st-sug-${sug.status}`}>{SUG_STATUS[sug.status] ?? sug.status}</span>
        {g && <span className="sug-why">{g.type === 'Experience' ? `依据${g.batches ? ` ${g.batches} 个` : ''}历史批次的常用做法` : '没有适用的已发布经验，按默认规则'}{few && <span className="warn-text">（{few}）</span>}
        <button className="link" onClick={() => setShowTrace(!showTrace)}>{showTrace ? '收起依据' : '看依据'}</button></span>}
        <span className="spacer" />
        <span className="muted">{sug.ts.slice(11)} 给出</span>
      </div>
      {sug.confidence?.level === 'low' && (
        <div className="lowconf-box"><b>{sug.confidence.text}</b>：{sug.confidence.reasons?.join('；')}。本轮不显示预测。</div>
      )}
      {sug.violations.length > 0 && (
        <div className="viol-box">
          <div className="viol-title">✕ 该建议预测越界</div>
          {sug.violations.map((v, i) => (
            <div key={i}>{v.name} · {v.group}：预测 <b>{num(v.value, v.value > 50 ? 1 : 3)}</b>，边界 {v.bound}，约 {v.t_s} s 后{v.interlock ? `（联锁 ${v.interlock}）` : ''}</div>
          ))}
          {sug.alternative && (
            <div className="alt-note">备选：{sug.alternative.note}
              {sug.alternative.violations.length ? <span className="error">（备选仍预测越界 {sug.alternative.violations.length} 项）</span> : <span className="ok-inline">（备选预测不越界）</span>}
            </div>
          )}
        </div>
      )}
      {hasAlt && (
        <div className="tabs">
          <button className={`chip ${view === 'orig' ? 'on' : ''}`} onClick={() => setView('orig')}>原建议</button>
          <button className={`chip ${view === 'alt' ? 'on' : ''}`} onClick={() => setView('alt')}>备选建议</button>
        </div>
      )}
      <div className="sug-body"><div>
      <ActionsTable actions={cur.actions} />
      <div className="sug-wait">
        {[sug.wait_min && `稳定 ${sug.wait_min} min 后下一轮`, sug.confidence?.level === 'low' ? '' : cur.settle_s != null ? `预计 ${cur.settle_s.toFixed(0)} s 回稳` : '5 分钟内未回稳'].filter(Boolean).join(' · ')}
      </div>
      </div>
      {cur.prediction && <PredChart pred={cur.prediction} rows={snap.constraints} violations={cur.violations} />}
      </div>
      {sug.risk_hits.length > 0 && (
        <div className="risk-box">! 历史风险提示：{sug.risk_hits.map((r) => <div key={r.id}><b>{r.id}</b> {human(r.message)}</div>)}</div>
      )}
      <div className="toolbar sug-acts">
        <button className="btn" disabled={sug.status !== 'shown' || !can} onClick={() => online.ack(snap.id, sug.id).catch(notify)}>已阅</button>
        <button className="btn" disabled={!active || !can} onClick={() => setRejecting(!rejecting)}>不采纳</button>
      </div>
      {rejecting && active && (
        <div className="reject-box">
          <select value={reason} onChange={(e) => setReason(e.target.value)}>
            <option value="">选择原因…</option>
            {reasons.map((r) => <option key={r}>{r}</option>)}
          </select>
          <input placeholder="补充说明（可选）" value={extra} onChange={(e) => setExtra(e.target.value)} />
          <button className="btn primary" disabled={!reason || !can}
                  onClick={async () => { try { await online.reject(snap.id, sug.id, extra ? `${reason}：${extra}` : reason); setRejecting(false) } catch (e) { notify(e) } }}>确定不采纳</button>
        </div>
      )}
      {sug.status === 'rejected' && <div className="muted">未采纳原因：{sug.reject_reason}</div>}
      {showTrace && <TracePanel sessionId={snap.id} sug={sug} />}
      <details className="sug-more"><summary>更多参考</summary>
        {sug.practice?.kept && <div className="muted">本次投料保持同一做法（{sym(sug.practice.symbol ?? '')}在先）</div>}
        {sug.selection?.note && <div className="muted pick-note">{sug.selection.note}</div>}
        {sug.option && <div className="option-line" title={human(sug.option.full_text)}>可选做法 <b>{sug.option.id}</b>（{sug.option.level}{sug.option.batches ? `，${sug.option.batches} 个批次` : ''}）：{sug.option.text}</div>}
        {(cur as any).feed_groups?.length > 0 && <FeedGroups groups={(cur as any).feed_groups} />}
        {sug.cases && <CasesPanel cases={sug.cases} />}
      </details>
    </div>
  )
}

/** 进料按 8 组分配（v0.3 表 3-4）：各炉膛目标按当前各组流量比例分到 4 组炉管。 */
function FeedGroups({ groups }: { groups: FeedGroup[] }) {
  const [open, setOpen] = useState(false)
  const hs = [...new Set(groups.map((g) => g.hearth))].sort()
  return (
    <div className="feed-groups">
      <button className="link-btn" onClick={() => setOpen(!open)}>{open ? '▾' : '▸'} 进料按 {groups.length} 组分配</button>
      {open && (
        <table className="grid compact">
          <thead><tr><th>炉膛</th><th>组</th><th>位号</th><th className="num">当前 t/h</th><th className="num">份额</th><th className="num">目标 t/h</th><th className="num">调整</th></tr></thead>
          <tbody>{hs.flatMap((h) => groups.filter((g) => g.hearth === h).map((g) => (
            <tr key={g.tag}><td>{h}</td><td>{g.coil}</td><td className="mono">{g.tag}</td><td className="num">{num(g.now ?? NaN, 2)}</td>
              <td className="num">{(g.share * 100).toFixed(1)}%</td><td className="num"><b>{num(g.target, 2)}</b></td><td className="num">{signed(g.delta)}</td></tr>)))}</tbody>
        </table>
      )}
    </div>
  )
}

/** 小走势线：投料后 5 分钟 COT 相对轮开始的变化。 */
function Spark({ ys }: { ys: number[] }) {
  if (ys.length < 2) return null
  const w = 90, h = 28, lo = Math.min(...ys, -1), hi = Math.max(...ys, 1)
  const pts = ys.map((y, i) => `${(i / (ys.length - 1)) * w},${h - ((y - lo) / (hi - lo)) * h}`).join(' ')
  const z = h - ((0 - lo) / (hi - lo)) * h
  return (
    <svg width={w} height={h} className="spark" aria-label="之后 5 分钟 COT 变化">
      <line x1={0} x2={w} y1={z} y2={z} stroke="#c9ced6" strokeDasharray="2 2" />
      <polyline points={pts} fill="none" stroke="#4a5260" strokeWidth={2} />
    </svg>
  )
}

/** 参照案例（v0.3 §3.3.5）：相似的历史片段——当时状态、内操做了什么、之后几分钟的响应。 */
export function CasesPanel({ cases, fallback }: { cases: RefCase[]; fallback?: boolean }) {
  const [open, setOpen] = useState(!!fallback)
  return (
    <div className="cases">
      <button className="link-btn" onClick={() => setOpen(!open)}>{open ? '▾' : '▸'} 参照案例（{cases.length}）{fallback ? ' · 仅供参考' : ''}</button>
      {open && (cases.length === 0 ? <div className="muted">没有足够相似的历史片段</div> : (
        <table className="grid compact cases-table">
          <thead><tr><th>批次 · 轮</th><th className="num">相似度</th><th>当时状态</th><th>内操做了什么</th><th>之后响应</th><th>COT 5 min</th></tr></thead>
          <tbody>{cases.map((c) => (
            <tr key={c.batch + c.round}>
              <td><Link to={`/batches/${c.batch}?seg=${encodeURIComponent(c.round)}`} target="_blank">{c.batch} {roundLabel(c.round)}</Link></td>
              <td className="num">{Math.round(c.similarity * 100)}%</td>
              <td>负荷 {num(c.state.load, 0)}% · 热值 {c.state.hv}（{c.state.hv_level}）· COT {c.state.cot}</td>
              <td>{c.did.skeleton}{c.did.feed_step ? ` · 提量 ${c.did.feed_step} t/h` : ''}{c.did.fuel_delta ? ` · QIC ${signed(c.did.fuel_delta)}%` : ''}</td>
              <td>COT 最大跌幅 {c.response.cot_drop_max ?? '—'} ℃ · {c.response.settle_min ?? '—'} min 回稳</td>
              <td><Spark ys={c.response.post_cot} /></td>
            </tr>))}</tbody>
        </table>
      ))}
    </div>
  )
}

/** 兜底 / 规则冲突：不给数值建议。 */
function NoAdviceCard({ snap, sug }: { snap: Snapshot; sug: Suggestion }) {
  const cov = sug.coverage!
  const conflict = cov.status === 'conflict'
  return (
    <div className="panel sug-card">
      <div className="sug-head">
        <h3 className="card-title">步序 {stepLabel(sug.step)} · 第 {sug.round_no} 轮</h3>
        <span className="st st-sug-rejected">{conflict ? '规则冲突' : '无规则覆盖'}</span>
        <span className="spacer" /><span className="muted">{sug.ts.slice(11)}</span>
      </div>
      <div className={conflict ? 'viol-box' : 'lowconf-box'}>
        <b>{conflict ? '不给建议，请人工判断' : (sug.cases?.length ? '无数值建议 · 参照案例仅供参考' : '无规则与案例覆盖，请人工判断')}</b>
        <div>{human(cov.text)}</div>
      </div>
      <CasesPanel cases={sug.cases ?? []} fallback />
      <div className="muted">系统每 1 分钟重新判断一次。</div>
      {snap.id > 0 && null}
    </div>
  )
}

/** 数据坏值 / 断数（v0.3 表 3-6）：受影响的判定降级为“需人工确认”，相关建议暂停。 */
export function DataQualityPanel({ snap }: { snap: Snapshot }) {
  const can = useCanOperate()
  const q = snap.data_quality
  if (!q || (!q.bad.length && !q.degraded.length)) return null
  const cur = q.degraded.filter((d) => d.current)
  return (
    <div className="panel dq-panel">
      <h3 className="card-title">数据异常 {q.paused.length ? <span className="st st-sug-rejected">建议暂停</span> : <span className="muted">（有冗余测点，判定照常）</span>}</h3>
      {q.bad.map((b) => <div key={b.tag}><b className="mono">{b.tag}</b> {b.name} · <b>{b.kind}</b></div>)}
      {cur.length > 0 && (
        <div className="dq-confirm">
          <div className="muted">当前位置受影响的判定（不再自动判断，需人工确认）：</div>
          {cur.map((d) => (
            <div key={d.id} className="toolbar">
              <span>{human(d.text)}（{d.tags.join(', ')}）</span>
              {d.manual ? <span className="ok-inline">已人工确认</span>
                : <button className="btn" disabled={!can} onClick={() => online.degradedConfirm(snap.id, d.id).catch(notify)}>人工确认：{human(d.text)}成立</button>}
            </div>))}
        </div>
      )}
      {q.degraded.length > cur.length && <div className="muted">其他位置受影响的判定：{q.degraded.filter((d) => !d.current).map((d) => human(d.text)).join('、')}</div>}
    </div>
  )
}

export function LastDone({ snap }: { snap: Snapshot }) {
  const d = snap.last_done
  if (!d) return null
  const dv = d.deviation
  return (
    <details className="panel">
      <summary className="sug-head"><b>上一轮执行对比 · {roundLabel(d.round)}</b>
        <span className={`st ${dv.order_ok && !dv.missing.length ? 'st-confirmed' : 'st-rejected'}`}>{dv.order_ok ? '顺序一致' : '顺序不同'}{dv.missing.length ? ` · 遗漏 ${dv.missing.length}` : ''}{dv.extra.length ? ` · 多余 ${dv.extra.length}` : ''}</span></summary>
      <table className="grid">
        <thead><tr><th>动作</th><th>炉膛</th><th className="num">建议</th><th className="num">实际</th><th className="num">差</th></tr></thead>
        <tbody>{dv.rows.map((r, i) => (
          <tr key={i}><td>{sym(r.symbol)}</td><td>{r.hearth}</td><td className="num">{num(r.suggested)}</td><td className="num">{num(r.actual)}</td>
            <td className="num">{r.status === 'missing' ? '遗漏' : r.status === 'extra' ? '多余' : signed(r.diff ?? 0)}</td></tr>))}</tbody>
      </table>
      <div className="muted">建议顺序 {dv.order_suggested.map(sym).join(' → ')}；实际 {dv.order_actual.map(sym).join(' → ') || '—'}</div>
    </details>
  )
}

// ---------------------------------------------------------- constraints
function MarginBar({ r }: { r: ConstraintRow }) {
  const lv = LEVEL[r.level] ?? LEVEL.unknown
  const w = r.margin === null ? 0 : Math.max(0, Math.min(1, r.margin / (r.bar_scale || 1)))
  return (
    <div className="mbar" title={r.yellow ? `黄区 < ${r.yellow}，红区 < ${r.red}` : ''}>
      <i style={{ width: `${w * 100}%`, background: lv.color }} />
      {r.yellow && <b style={{ left: `${Math.min(1, r.yellow / r.bar_scale) * 100}%` }} />}
    </div>
  )
}

/** 报警、越限、没有数据、正在计时的项，任何时候都要显示 */
const urgent = (r: ConstraintRow) => ['yellow', 'red', 'violated', 'unknown'].includes(r.level) || r.delay_elapsed != null || !!r.all_bad || !!r.degraded
const N_TIGHT = 4

/** 平时只显示最紧张的几项，有报警时报警项全部显示；点“全部”看其余的。 */
export function ConstraintPanel({ rows: whole }: { rows: ConstraintRow[] }) {
  const [all, setAll] = useState(false)
  const key = (r: ConstraintRow) => r.id + r.scope
  const calm = whole.filter((r) => !urgent(r) && r.level !== 'inactive' && r.margin !== null).sort((a, b) => (a.eta_s ?? Infinity) - (b.eta_s ?? Infinity) || a.margin! / (a.bar_scale || 1) - b.margin! / (b.bar_scale || 1))
  const nUrgent = whole.filter(urgent).length
  const keep = new Set([...whole.filter(urgent), ...calm.slice(0, Math.max(0, N_TIGHT - nUrgent))].map(key))
  const rows = all ? whole : whole.filter((r) => keep.has(key(r)))
  const groups = [
    { title: '联锁', rows: rows.filter((r) => r.kind === 'interlock') },
    { title: '规程限值', rows: rows.filter((r) => r.kind !== 'interlock') },
  ]
  const fmt = (r: ConstraintRow) => {
    const d = Math.abs(typeof r.limit === 'number' ? r.limit : r.limit[0]) < 5 ? 3 : 1
    return { v: num(r.value, d), m: num(r.margin, d), lim: Array.isArray(r.limit) ? `${r.limit[0]}–${r.limit[1]}` : `${r.op === 'le' ? '≤' : r.op === 'ge' ? '≥' : '≤'} ${r.limit}` }
  }
  return (
    <div className="panel nav-cons">
      <div className="section-title">安全余量 <button className="link" aria-expanded={all} onClick={() => setAll(!all)}>{all ? '只看最紧张的' : `全部 ${whole.length} 项`}</button></div>
      {groups.filter((g) => g.rows.length > 0).map((g) => (
        <div key={g.title}>
          <div className="cons-group">{g.title}</div>
          {g.rows.map((r) => {
            const lv = LEVEL[r.level] ?? LEVEL.unknown
            const f = fmt(r)
            return (
              <div key={r.id + r.scope} className={`cons-row lv-${r.level}`}>
                <div className="cons-top">
                  <span className="lv" style={{ color: lv.color }}>{lv.icon} {lv.text}</span>
                  <b>{human(r.name)}</b><span className="muted">{r.group}</span>
                </div>
                <div className="cons-mid">
                  <span className="cons-val">{f.v} <small>{r.unit}</small></span>
                  <MarginBar r={r} />
                  <span className="muted">余量 {f.m}</span>
                </div>
                <div className="cons-bot muted">
                  {r.kind === 'interlock' ? `联锁值 ${f.lim}` : `限值 ${f.lim}`}
                  {r.eta_s != null && <span className="eta"> · 预计 {fmtSim(r.eta_s)} 后触发</span>}
                  {(all || urgent(r)) && <>
                  {r.n_inputs > 1 && ` · 越限测点 ${r.n_beyond}/${r.n_inputs}`}
                  {!!r.delay_s && (r.delay_elapsed != null
                    ? <span className="eta"> · 延时计时 {r.delay_elapsed}/{r.delay_s} s</span> : ` · 延时 ${r.delay_s} s`)}
                  {r.degraded && <span className="eta"> · 坏值 {r.n_bad} 路，按 {r.n_inputs - (r.n_bad ?? 0)} 路表决</span>}
                  {r.all_bad && <span className="eta"> · 测点全部坏值，需人工确认</span>}
                  {r.limit_note && <span> · {r.limit_note}</span>}
                  {r.consequence && <span> · 后果：<b className={r.consequence.includes('全炉') ? 'conseq-full' : ''}>{r.consequence}</b></span>}
                  {r.level === 'inactive' && ` · 适用于 ${r.applies_to.join('/')}`}</>}
                </div>
              </div>
            )
          })}
        </div>
      ))}
    </div>
  )
}

// ------------------------------------------------------------- trends
const TREND_PANELS = [
  { key: 'cot_avg', title: 'COT ℃' },
  { key: 'feed_pv', title: '进料量 t/h' },
  { key: 'feed_p_vote', title: '原料压力 MPa（表决）' },
]

export function TrendPanel({ snap }: { snap: Snapshot }) {
  const n = snap.trend.length
  const last = snap.trend[n - 1]?.t ?? 0
  const option = useMemo(() => {
    const hs = Object.keys(snap.lit).sort()
    const w = 100 / TREND_PANELS.length
    const grids = TREND_PANELS.map((_, i) => ({ left: `${(i * w + 4.2).toFixed(2)}%`, width: `${(w - 5.4).toFixed(2)}%`, top: 46, bottom: 26 }))
    const bands = snap.sfc.filter((s) => s.start !== null).map((s, i) => [
      { xAxis: s.start! / 60, name: ((s.end ?? last) - s.start!) / Math.max(last, 1) > 0.05 ? stepNo(s.code) : '', itemStyle: { color: alpha(STAGE_COLOR[stageOf(s.code)?.color ?? 'gray'], i % 2 ? 0.08 : 0.14) } },
      { xAxis: (s.end ?? last) / 60 },
    ])
    const series: any[] = []
    TREND_PANELS.forEach((p, i) => hs.forEach((hk, j) => series.push({
      name: `炉膛 ${hk}`, type: 'line', xAxisIndex: i, yAxisIndex: i, showSymbol: false, lineStyle: { width: 2 }, color: HEARTH_COLOR[hk],
      data: snap.trend.map((pt) => [pt.t! / 60, pt[`${p.key}.${hk}`]]),
      markArea: j === 0 ? { silent: true, label: { position: 'insideTop', color: TEXT2, fontSize: 11 }, data: bands } : undefined,
    })))
    return {
      animation: false,
      legend: { top: 0, right: 0, itemWidth: 14, textStyle: { color: TEXT2 } },
      tooltip: { trigger: 'axis', valueFormatter: (v: number) => (typeof v === 'number' ? v.toFixed(3) : v) },
      axisPointer: { link: [{ xAxisIndex: 'all' }] },
      grid: grids,
      title: TREND_PANELS.map((p, i) => ({ text: p.title, left: grids[i].left, top: 22, padding: 0, textStyle: { fontSize: 12, fontWeight: 500, color: TEXT2 } })),
      xAxis: TREND_PANELS.map((_, i) => ({ type: 'value', gridIndex: i, min: 0, max: Math.max(5, Math.ceil(last / 60)), axisLabel: { formatter: '{value} min', color: TEXT2, hideOverlap: true }, splitLine: { show: false } })),
      yAxis: TREND_PANELS.map(() => ({ type: 'value', scale: true, splitNumber: 2, axisLabel: { color: TEXT2 }, splitLine: { lineStyle: { color: GRID } } })).map((y, i) => ({ ...y, gridIndex: i })),
      series,
    }
    // 每 10 个点重绘一次即可
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [Math.floor(n / 5), snap.sfc.length, snap.stage, snap.round])
  return <EChart option={option} style={{ height: '100%', minHeight: 180 }} />
}

// ------------------------------------------------------------- events
const EV_ICON: Record<string, string> = {
  stage_change: '▶', suggestion: '◆', predicted_violation: '✕', executed: '✓', unsteady_op: '!', stay: '⏱', inferred: '?',
  field_confirm: '✓', permit_ok: '✓', alarm: '!', trip: '✕', abort: '✕', disturbance: '~', round_start: '·', round_end: '·',
  suggestion_reject: '✕', suggestion_ack: '·', autopilot: '⚙', dynamic_hint: '△', op_hint: '△', finished: '■', session_start: '■',
}
const EV_CLASS: Record<string, string> = { predicted_violation: 'bad', trip: 'bad', abort: 'bad', unsteady_op: 'warn', stay: 'warn', alarm: 'warn', inferred: 'warn', disturbance: 'warn', dynamic_hint: 'warn' }

export const evText = (e: NavEvent): string => human(rawEvText(e))

function rawEvText(e: NavEvent): string {
  switch (e.kind) {
    case 'stage_change': return `进入步序 ${stepLabel(e.stage)}`
    case 'suggestion': return `${e.round_no == null ? '操作要点' : `第 ${e.round_no} 轮建议`}（${stepLabel(e.step)}）${e.generated_by ? ' · ' + e.generated_by : ''}${e.violations ? ` · 预测越界 ${e.violations} 项` : ''}${e.risk_hits?.length ? ' · 命中风险 ' + e.risk_hits.join(',') : ''}`
    case 'predicted_violation': return `建议 #${e.suggestion} 预测越界：${e.items.map((i: any) => `${i.group} ${i.name} ${(+i.value).toFixed(i.value > 50 ? 1 : 3)}`).join('；')}${e.alternative ? ` → 备选：${e.alternative}` : ''}`
    case 'round_start': return `${e.round} 开始${e.suggestion !== null && e.suggestion !== undefined ? `（对应建议 #${e.suggestion}）` : e.text ? `（${e.text}）` : ''}`
    case 'round_end': return `${e.round} 结束（稳态）`
    case 'executed': return `${e.round} 执行识别：${e.deviation.order_ok ? '顺序一致' : '顺序不同'}${e.deviation.missing.length ? `，遗漏 ${e.deviation.missing.join(',')}` : ''}；提量偏差 ${e.deviation.rows.filter((r: any) => r.symbol === 'FEED_UP' && r.diff !== null).map((r: any) => `${r.hearth} ${signed(r.diff)}`).join(' ') || '—'}`
    case 'unsteady_op': return `未稳态操作：${e.tag}（${sym(e.symbol)}），稳态重新计时`
    case 'stay': case 'dynamic_hint': case 'op_hint': return e.text
    case 'inferred': return `步序 ${stepLabel(e.stage)} 系统推断完成，未人工确认`
    case 'field_confirm': return `外操确认：${e.text}（${e.by}）`
    case 'permit_ok': return `许可核对完成，进入主流程`
    case 'alarm': return `报警 ${e.tag} ${e.type}：${e.value}（限 ${e.limit}）`
    case 'trip': return `联锁动作 ${e.interlock} ${e.name}（${e.scope === 'full' ? '全炉' : e.scope === 'partial' ? '部分' : e.scope}）`
    case 'abort': return e.text
    case 'disturbance': return e.text
    case 'suggestion_ack': return `建议 #${e.suggestion} 已阅`
    case 'suggestion_reject': return `建议 #${e.suggestion} 不采纳：${e.reason}`
    case 'autopilot': return `自动演示${e.on ? `开启（延时 ${e.delay_s} s，幅度 ×${e.scale}）` : '关闭'}`
    case 'finished': return `导航结束：${NAV_RESULT[e.result] ?? e.result}`
    case 'data_bad': return `数据异常：${e.tag} ${e.quality}`
    case 'data_ok': return `${e.tag} 数据恢复`
    case 'no_advice': return e.text + (e.cases?.length ? `（参照 ${e.cases.join('、')}）` : '')
    case 'session_start': return `开始导航：${e.furnace ?? ''} ${e.scenario} ${e.scenario_name}，锁定本体 ${e.onto_version}${e.other ? `；${e.other} 作为受影响对象` : ''}`
    case 'conditions': return `工况识别：${e.items.map((i: any) => `${i.name} ${i.value}`).join('，')}`
    case 'post_start': return e.text
    case 'post_check': return `投后核对：${e.text} ${e.checked ? '✓' : '✕'}${e.auto ? '（信号）' : ''}`
    case 'post_end': return e.text
    default: return e.text ?? e.kind
  }
}

export function EventFeed({ events, filter }: { events: NavEvent[]; filter?: (e: NavEvent) => boolean }) {
  const list = events.filter(filter ?? ((e) => !['round_start', 'suggestion_ack'].includes(e.kind))).slice(-200).reverse()
  return (
    <div className="panel events">
      <div className="section-title">事件流</div>
      {list.map((e, i) => (
        <div key={i} className={`ev ${EV_CLASS[e.kind] ?? ''}`}>
          <span className="ev-t">{e.ts.slice(11, 19)}</span>
          <span className="ev-i">{EV_ICON[e.kind] ?? '·'}</span>
          <span>{evText(e)}</span>
        </div>
      ))}
    </div>
  )
}

// ------------------------------------------------------------- dynamic hints
/** 动态判断型经验的在线提示：只提示观察、等待、暂停，没有执行按钮。 */
export function HintPanel({ snap }: { snap: Snapshot }) {
  return <>{!!snap.op_hints?.length && <div className="panel hint-box op-hints" role="status">
    <div className="section-title">操作提示（仅供参考）</div>
    {snap.op_hints.map((h) => <div key={h.id} className="hint-row"><span className={`tag scope-${h.scope === '事件级' ? 'event' : 'stage'}`}>{h.scope}</span>
      <div><b>{h.condition ? `${h.condition}：` : '本步通常要做：'}</b>历史做法 {h.action}
        <Help>{h.now && `当前 ${h.now}。`}{h.of_batches ? `${h.batches}/${h.of_batches} 个批次做过，每批次 ${h.usual}。` : ''}依据：{h.source}。{h.scope === '事件级' ? '不固定在第几轮。' : `本次已做 ${h.done} 次。`}{h.id}</Help></div></div>)}
  </div>}{!!snap.hints?.length && (
    <div className="panel hint-box" role="status">
      <div className="section-title">动态判断（仅供参考）</div>
      {snap.hints.map((h) => (
        <div key={h.id} className="hint-row"><b className="advice">{h.advice}</b>
          <div>{human(h.text)}<div className="muted">当前 {h.value} {h.unit}，界限 {h.bound} {h.unit} <Help>{h.source}，{h.batches} 个批次，{h.id}。不替代规程和联锁。</Help></div></div></div>))}
    </div>
  )}</>
}

// ------------------------------------------------------------- summary
export function SummaryPanel({ s }: { s: any }) {
  if (!s) return null

  return (
    <div className="panel summary">
      <h3 className="card-title">复盘摘要 · {NAV_RESULT[s.result] ?? s.result}</h3>
      <div className="kpis">
        <div><b>{s.total_min}</b><span>总用时 min</span></div>
        <div><b>{s.adoption_rate === null ? '—' : `${Math.round(s.adoption_rate * 100)}%`}</b><span>建议采纳率（{s.adopted}/{s.suggestions}）</span></div>
        <div><b>{s.feed_step_dev_mean ?? '—'}</b><span>提量平均偏差 t/h</span></div>
        <div><b>{s.predicted_violations}</b><span>预测越界建议</span></div>
        <div><b>{s.unsteady_ops}</b><span>未稳态操作</span></div>
      </div>
      <div className="summary-grid">
        <table className="grid">
          <thead><tr><th>步</th><th className="num">用时 min</th><th className="num">轮数</th></tr></thead>
          <tbody>{s.steps.map((x: any) => <tr key={x.code}><td>{stepLabel(x.code)}</td><td className="num">{x.min}</td><td className="num">{x.rounds || ''}</td></tr>)}</tbody>
        </table>
        <div>
          <div className="section-title">最紧余量</div>
          {s.tightest_margins.map((m: any, i: number) => (
            <div key={i} className="muted">{human(m.name)} · {m.group}：{m.margin < 0 ? '越限 ' : '余量 '}{num(Math.abs(m.margin), Math.abs(m.margin) < 5 ? 3 : 1)}（{fmtSim(m.t)}）</div>
          ))}
          {s.inferred_steps.length > 0 && <div className="muted">系统推断推进：步 {s.inferred_steps.map(stepLabel).join('、')}</div>}
          {s.rejected > 0 && <div className="muted">未采纳建议 {s.rejected} 条</div>}
          <div className="muted">本体版本 {s.onto_version}{s.furnace ? ` · ${s.furnace}` : ''}{s.profile ? ` · 参数组 ${s.profile}` : ''}</div>
        </div>
      </div>
      {(s.cot || s.nox) && <div className="summary-grid2">
        <div>
          <div className="section-title">COT 情况（{s.cot && Object.values(s.cot)[0] ? `${(Object.values(s.cot)[0] as any).stages.map(stepName).join('、')}，规程 ${(Object.values(s.cot)[0] as any).range.join('～')} ℃` : ''}）</div>
          <table className="grid"><thead><tr><th>炉膛</th><th className="num">最低</th><th className="num">最高</th><th className="num">低于下限 min</th><th className="num">高于上限 min</th></tr></thead>
            <tbody>{Object.entries(s.cot ?? {}).map(([hk, c]: [string, any]) => (
              <tr key={hk}><td>{hk}</td><td className="num">{c.min}</td><td className="num">{c.max}</td><td className="num">{c.below_min || ''}</td><td className="num">{c.above_min || ''}</td></tr>))}</tbody></table>
        </div>
        <div>
          <div className="section-title">NOx 与预测</div>
          {s.nox && <div className="muted">NOx 最高 {s.nox.max}、平均 {s.nox.mean} mg/Nm³（限 {s.nox.limit}），超限 {s.nox.over_min} min</div>}
          {s.prediction_err && s.prediction_err.rounds > 0 && <div className="muted">预测误差（按实际动作回算 COT）：平均 {s.prediction_err.mean} ℃、最大 {s.prediction_err.max} ℃（{s.prediction_err.rounds} 轮）</div>}
          {s.low_confidence > 0 && <div className="muted">预测置信度低、仅给规则建议的轮次 {s.low_confidence}</div>}
          {s.post && <div className="muted">投后核对：{s.post.all_ok ? '全部完成' : '未完成'}</div>}
        </div>
      </div>}
    </div>
  )
}

/** 工况识别（v0.3 §3.3.1）：启动时识别并显示。 */
export function ConditionsPanel({ snap, compact }: { snap: Snapshot; compact?: boolean }) {
  if (!snap.conditions?.length) return null
  if (compact) return (
    <div className="cond-line muted">工况：{snap.conditions.filter((c) => c.key).map((c) => `${c.name} ${c.value}`).join(' · ')}</div>
  )
  return (
    <div className="panel">
      <h3 className="card-title">工况识别 · {snap.furnace} <Help>原料、投料类型、热值等标签用来匹配经验。{snap.other_furnace && `${snap.other_furnace} 共用原料总管，会受影响。`}</Help></h3>
      <table className="attrs"><tbody>{snap.conditions.map((c) => (
        <tr key={c.name} title={c.source}><td>{c.name}</td><td><b>{typeof c.value === 'number' ? num(c.value, Math.abs(c.value) < 5 ? 3 : 1) : String(c.value ?? '—')}</b>
          {c.tag && c.tag !== c.value && <span className="muted"> （{c.tag}）</span>}</td></tr>))}</tbody></table>
    </div>
  )
}

/** 投后核对（v0.3 §3.4）：自动项由信号判断，人工项由内操勾选；完成后才结束会话。 */
export function PostPanel({ snap }: { snap: Snapshot }) {
  const can = useCanOperate()
  const p = snap.post
  if (!p) return null
  return (
    <div className="panel">
      <h3 className="card-title">投后核对 {p.all_ok ? <span className="ok-inline">✓ 全部完成</span> : <span className="muted">（投料完成后 {fmtSim(p.elapsed_s)}）</span>}
        {snap.profile && snap.profile.time_scale !== 1 && <span className="muted">（{snap.profile.name}参数组：等待时间按 ×{snap.profile.time_scale} 压缩）</span>}</h3>
      <div className="permit-grid">
        <div>
          <div className="section-title">自动项（信号判断）</div>
          {p.auto.map((a) => <div key={a.id} className={`permit-row ${a.ok ? 'ok' : 'no'}`}><span className="pi">{a.ok ? '✓' : '✕'}</span>{a.text}</div>)}
        </div>
        <div>
          <div className="section-title">人工项</div>
          {p.manual.map((m) => (
            <label key={m.id} className="permit-row">
              <input type="checkbox" checked={m.ok} disabled={!can || !p.active || (!m.ready && !m.ok)}
                     onChange={(e) => online.postCheck(snap.id, m.id, e.target.checked).catch(notify)} />
              {m.text}{!m.ready && <span className="muted">（还需 {fmtSim(m.wait_s ?? 0)}）</span>}
            </label>))}
        </div>
      </div>
      {!p.auto.find((a) => a.id === 'Q-AUTO')?.ok && p.active && <p className="muted">请在模拟 DCS 面板把 QIC 投自动。</p>}
    </div>
  )
}
