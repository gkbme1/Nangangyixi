import { useCallback, useEffect, useMemo, useState, type MouseEvent, type ReactNode } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { offline, STRATEGY_TEXT, USAGE_TEXT, type BatchRow, type OverviewLinks } from '../api'
import { Modal, ReviewForm, UsageTag } from '../components/Review'
import { RESULT_LABEL, STAGE_COLOR, textW } from '../lib/viz'
import { getStages, human, stepLabel, stepNo, stepName, type Stage } from '../lib/steps'
import { SYMBOL_TEXT } from '../lib/useNav'
import { useStored } from '../lib/stored'

const COND_TEXT = (c: Record<string, string>) => [c.feed_type, c.charge_type, c.other_furnace && `另一台炉${c.other_furnace}`].filter(Boolean).join(' · ')
const onto = (id: string) => `/ontology?obj=${encodeURIComponent(id)}`
const WIDE = '(min-width: 1500px)'

type Bar = { stage: Stage; s: number; e: number; parts: BatchRow['segments']; rounds: number; seg: string }
type Tip = { x: number; y: number; id: string; bar: Bar }

/** 每条色条 = 规程步序中的一段（单次步并入所属的负荷段），停车批次只画到停车为止。 */
const barsOf = (r: BatchRow): Bar[] => getStages().flatMap((g) => {
  const parts = r.segments.filter((s) => s.kind !== 'round' && g.codes.includes(s.code))
  if (!parts.length) return []
  return [{ stage: g, parts, s: Math.min(...parts.map((s) => s.s)), e: Math.max(...parts.map((s) => s.e)),
    rounds: r.segments.filter((s) => s.kind === 'round' && g.codes.includes(s.code.split('#')[0])).length,
    seg: (parts.find((s) => s.kind === 'loop') ?? parts[0]).code }]
})

function Bars({ r, max, width, onTip }: { r: BatchRow; max: number; width: number; onTip: (t: Tip | null) => void }) {
  return (
    <div className="g-track" style={{ '--step': `${3000 / max}%` } as React.CSSProperties}>
      {barsOf(r).map((b) => {
        const g = b.stage, w = (b.e - b.s) / max * width - 2, full = `${g.no} ${g.name}`   // 放得下写“编号 名称”，再窄只写名称、只写编号
        const move = (e: MouseEvent) => onTip({ x: e.clientX, y: e.clientY, id: r.id, bar: b })
        return <Link key={b.seg} to={`/batches/${r.id}?seg=${encodeURIComponent(b.seg)}`} aria-label={`${r.id} ${full}`} className="g-bar"
          style={{ left: `${b.s / max * 100}%`, width: `max(1px, calc(${(b.e - b.s) / max * 100}% - 2px))`, background: STAGE_COLOR[g.color] }}
          onMouseMove={move} onMouseLeave={() => onTip(null)}>
          {w > textW(full) + 6 ? full : w > textW(g.name) + 6 ? g.name : w > textW(g.no) + 4 ? g.no : ''}</Link>
      })}
    </div>
  )
}

/** 时间刻度，并量出色条区宽度（决定色条上写多少字） */
function Axis({ max, onWidth }: { max: number; onWidth: (w: number) => void }) {
  const ref = useCallback((el: HTMLDivElement | null) => {
    if (!el) return
    const ob = new ResizeObserver(() => onWidth(el.clientWidth))
    ob.observe(el)
    return () => ob.disconnect()
  }, [onWidth])
  return <div className="g-axis" ref={ref}>
    {Array.from({ length: Math.floor(max / 30) + 1 }, (_, i) => i * 30).map((m) => <span key={m} style={{ left: `${m / max * 100}%` }}>{m}</span>)}
  </div>
}

/** 批次总览（§8.2、概要设计 v0.3 §3.2.4）：用途与标注进度、筛选、步骤甘特、表格；勾选批次进入对比。
 * 宽屏：每个批次一行，左侧信息、右侧步序色条；窄屏：色条在上、表格在下，悬停联动。 */
export default function BatchesPage() {
  const [rows, setRows] = useState<BatchRow[]>([])
  const [err, setErr] = useState('')
  const [fRes, setFRes] = useStored('batches.result', '')
  const [fStrat, setFStrat] = useStored('batches.strategy', '')
  const [fHv, setFHv] = useStored('batches.hv', '')
  const [fUse, setFUse] = useStored('batches.usage', '')
  const [msg, setMsg] = useState('')
  const [sel, setSel] = useStored<string[]>('batches.picked', [])
  const [links, setLinks] = useState<OverviewLinks | null>(null)
  const [hov, setHov] = useState<string | null>(null)
  const [tip, setTip] = useState<Tip | null>(null)
  const [width, setWidth] = useState(0)
  const [dlg, setDlg] = useState<{ kind: 'usage' | 'strategy'; id: string } | null>(null)
  // 布局：手动选过就一直用选的（关掉程序也记得），没选过按窗口宽度
  const [layout, setLayout] = useStored<'' | 'side' | 'stack'>('batches.layout', '', true)
  const [auto, setAuto] = useState(() => matchMedia(WIDE).matches)
  const wide = layout ? layout === 'side' : auto
  useEffect(() => {
    const m = matchMedia(WIDE), f = () => setAuto(m.matches)
    m.addEventListener('change', f)
    return () => m.removeEventListener('change', f)
  }, [])
  const nav = useNavigate()

  const load = () => offline.batches().then(setRows).catch((e) => setErr(String(e)))
  useEffect(() => { load(); offline.overviewLinks().then(setLinks).catch((e) => setErr(String(e))) }, [])
  const usage = (r: BatchRow) => r.review?.usage ?? 'unreviewed'
  const shown = useMemo(() => rows.filter((r) =>
    (!fRes || r.result === fRes) && (!fStrat || r.strategy === fStrat) && (!fHv || r.hv_level === fHv) && (!fUse || usage(r) === fUse)),
  [rows, fRes, fStrat, fHv, fUse])
  const nUse = (u: string) => rows.filter((r) => usage(r) === u).length
  const nUnreviewed = nUse('unreviewed')
  const accept = async () => {
    try {
      const r = await offline.acceptPrescreen()
      setMsg(`已按初筛意见确定：${Object.entries(r).map(([k, n]) => `${USAGE_TEXT[k]} ${n} 个`).join('，') || '无'}；初筛为“待确定”的请逐个判断`)
      load()
    } catch (e) { setErr(String(e)) }
  }

  // 横轴上限：最长批次向上取整到 10 min；筛选后不变，便于前后比较
  const max = useMemo(() => Math.max(30, Math.ceil(Math.max(0, ...rows.flatMap((r) => r.segments.map((s) => s.e))) / 10) * 10), [rows])
  const on = (id: string) => ({ onMouseEnter: () => setHov(id), onMouseLeave: () => setHov(null) })
  const cls = (id: string) => `${hov === id ? 'hov' : ''} ${sel.includes(id) ? 'picked' : ''}`
  const at = (r: BatchRow, key: string) => {
    const m = links?.minimum[key]
    return m && `/batches/${r.id}?min=${encodeURIComponent(m.group ? `g:${m.group}` : `c:${m.constraint}`)}`
  }
  const cur = dlg && rows.find((r) => r.id === dlg.id)

  const toggle = (id: string) => setSel((s) => (s.includes(id) ? s.filter((x) => x !== id) : [...s, id]))
  const uniq = (k: keyof BatchRow) => [...new Set(rows.map((r) => r[k]).filter(Boolean))] as string[]

  return (
    <div className="page">
      <div className="toolbar">
        <h2>批次总览</h2>
        <label>结果 <select value={fRes} onChange={(e) => setFRes(e.target.value)}><option value="">全部</option>
          {uniq('result').map((v) => <option key={v} value={v}>{RESULT_LABEL[v] ?? v}</option>)}</select></label>
        <label>策略 <select value={fStrat} onChange={(e) => setFStrat(e.target.value)}><option value="">全部</option>
          {uniq('strategy').map((v) => <option key={v} value={v}>{STRATEGY_TEXT[v] ?? v}</option>)}</select></label>
        <label>热值 <select value={fHv} onChange={(e) => setFHv(e.target.value)}><option value="">全部</option>
          {uniq('hv_level').map((v) => <option key={v} value={v}>{v}</option>)}</select></label>
        <label>用途 <select value={fUse} onChange={(e) => setFUse(e.target.value)}><option value="">全部</option>
          {[...Object.keys(USAGE_TEXT), 'unreviewed'].map((v) => <option key={v} value={v}>{USAGE_TEXT[v] ?? '未确定'}</option>)}</select></label>
        <span className="spacer" />
        <span className="seg-btns"><button className={wide ? 'on' : ''} onClick={() => setLayout('side')}>左右</button><button className={wide ? '' : 'on'} onClick={() => setLayout('stack')}>上下</button></span>
        <span className="muted">已选 {sel.length} 个批次</span>
        <button className="btn primary" disabled={sel.length < 1}
          onClick={() => nav(`/compare?batches=${sel.join(',')}`)}>跨批次对比</button>
      </div>
      {err && <p className="error">{err}</p>}
      <div className="panel usage-bar">
        <b>批次用途</b>
        {Object.entries(USAGE_TEXT).map(([k, t]) => <span key={k}><span className={`usage usage-${k}`}>{t}</span> {nUse(k)}</span>)}
        <span>未确定 {nUnreviewed}</span>
        <span className="muted">经验只从参考批次提取；风险经验只从原因已核实的异常批次归纳。虚线框是系统初筛意见，点一下由工艺专家确定或修改。</span>
        <span className="spacer" />
        <button className="btn" disabled={!nUnreviewed} onClick={accept}>按初筛意见批量确定</button>
      </div>
      {msg && <p className="ok">{msg}</p>}
      <div className="legend-row muted">
        <span>规程步序：</span>
        {getStages().map((g) => {
          const id = links?.steps[g.codes.find((c) => links.refs[c]?.length && rows.some((r) => r.strategies.some((x) => x.code === c))) ?? g.codes[0]]
          return <span key={g.no + g.name} title={g.note}><i className="swatch" style={{ background: STAGE_COLOR[g.color] }} />
            <To to={id && onto(id)} title={`${g.note}。点击查看本体中的定义`}>{g.no} {g.name}</To></span>
        })}
        <span>色条：悬停看用时，点击进入该段；横轴为自批次窗口起点的分钟数</span>
      </div>
      {!wide && <div className="panel g-panel">
        {shown.map((r) => <div key={r.id} className={`g-row ${cls(r.id)}`} data-batch={r.id} {...on(r.id)}>
          <Link to={`/batches/${r.id}`}>{r.id}</Link><Bars r={r} max={max} width={width} onTip={setTip} /></div>)}
        <div className="g-row"><span /><Axis max={max} onWidth={setWidth} /></div>
      </div>}
      <div className="panel overview-box">
        <table className={`grid overview ${wide ? 'wide' : ''}`}>
          <thead><tr><th /><th>批次</th><th>开始</th><th>用途</th><th>结果</th><th>工况</th><th>识别策略</th><th>热值</th><th className="num">总时长<br />min</th>
            <th className="num">轮数</th><th className="num">COT 最低<br />℃</th><th className="num">原料压力<br />余量 MPa</th><th>标注进度</th>
            {wide && <th className="g-cell">各步序用时 min<Axis max={max} onWidth={setWidth} /></th>}</tr></thead>
          <tbody>
            {shown.map((r) => {
              const issue = r.prescreen?.issue_round
              const cause = r.trip_cause && links?.interlocks[r.trip_cause]
              return (
                <tr key={r.id} data-batch={r.id} className={cls(r.id)} {...on(r.id)}>
                  <td><input type="checkbox" aria-label={`选择 ${r.id}`} checked={sel.includes(r.id)} onChange={() => toggle(r.id)} /></td>
                  <td><Link to={`/batches/${r.id}`}><b>{r.id}</b></Link></td>
                  <td>{r.start_ts.slice(0, 16)}</td>
                  <td><button className="tag-btn" title="确定或修改批次用途" onClick={() => setDlg({ kind: 'usage', id: r.id })}><UsageTag r={r} /></button></td>
                  <td><To to={issue && `/batches/${r.id}?seg=${encodeURIComponent(issue)}`} title={issue ? `定位到${human(issue)}` : ''}>
                    <span className={`res res-${r.result}`}>{RESULT_LABEL[r.result] ?? r.result}</span></To>
                    {r.trip_cause && <> <To to={cause && onto(cause)} title="查看本体中的联锁">{r.trip_cause}</To></>}</td>
                  <td className="muted cond">{COND_TEXT(r.conditions ?? {})}</td>
                  <td>{r.strategy ? <button className="link" title="各阶段识别结果与本体依据" onClick={() => setDlg({ kind: 'strategy', id: r.id })}>{STRATEGY_TEXT[r.strategy] ?? r.strategy}</button> : '—'}</td>
                  <td><To to={links?.hv_level && onto(links.hv_level)} title="查看本体中的热值分级">{r.hv_level}</To> <span className="muted">{r.hv.toFixed(2)}</span></td>
                  <td className="num">{r.total_min?.toFixed(0) ?? '—'}</td>
                  <td className="num"><To to={r.rounds ? `/compare?batches=${r.id}` : null} title="查看各轮对比">{r.rounds ?? '—'}</To></td>
                  <td className="num"><To to={r.cot_min != null && at(r, 'cot_min')} title="定位到最低点">{r.cot_min?.toFixed(1) ?? '—'}</To></td>
                  <td className="num"><To to={r.feed_p_margin_min != null && at(r, 'feed_p_margin_min')} title="定位到最低点">{r.feed_p_margin_min?.toFixed(3) ?? '—'}</To></td>
                  <td><To to={`/batches/${r.id}?todo=1`} title="查看待标注的日志"><Progress done={r.annotated} total={r.annotatable} /></To></td>
                  {wide && <td className="g-cell"><Bars r={r} max={max} width={width} onTip={setTip} /></td>}
                </tr>
              )
            })}
          </tbody>
        </table>
        {!shown.length && rows.length > 0 && <p className="muted">没有符合筛选条件的批次</p>}
      </div>
      {tip && <TipBox t={tip} />}
      {cur && dlg.kind === 'usage' && <Modal title={`${cur.id} 批次用途`} onClose={() => setDlg(null)}>
        <ReviewForm id={cur.id} review={cur.review} prescreen={cur.prescreen} onSaved={(m) => { setDlg(null); setMsg(m); load() }} /></Modal>}
      {cur && dlg.kind === 'strategy' && <Modal title={`${cur.id} 各阶段识别的策略`} onClose={() => setDlg(null)}><Strategy r={cur} links={links} /></Modal>}
    </div>
  )
}

/** 有目标才是链接 */
function To({ to, title, children }: { to: string | null | undefined | false | ''; title?: string; children: ReactNode }) {
  return to ? <Link to={to} title={title}>{children}</Link> : <>{children}</>
}

function TipBox({ t }: { t: Tip }) {
  const { bar: b } = t, f = (v: number) => v.toFixed(1)
  return <div className="g-tip" style={{ left: Math.min(t.x + 14, window.innerWidth - 300), top: Math.min(t.y + 14, window.innerHeight - 130) }}>
    <b>{t.id} · 步序 {b.stage.no} {b.stage.name}</b>
    <div>{f(b.s)}–{f(b.e)} min（共 {f(b.e - b.s)} min{b.rounds > 0 && `，${b.rounds} 轮`}）</div>
    {b.parts.length > 1 && b.parts.map((s) => <div key={s.code}>　{stepLabel(s.code)}：{f(s.e - s.s)} min</div>)}
  </div>
}

/** 每个循环阶段：各轮先动什么（识别依据）→ 本体中的阶段定义、默认规则、已发布经验 */
function Strategy({ r, links }: { r: BatchRow; links: OverviewLinks | null }) {
  return <>
    <table className="grid">
      <thead><tr><th>步序</th><th>识别结果</th><th>本体：阶段定义</th><th>本体：默认规则 / 已发布经验</th></tr></thead>
      <tbody>{r.strategies.map(({ code, firsts }) => {
        const xs = Object.entries(firsts).sort((a, b) => b[1] - a[1]), id = links?.steps[code]
        return <tr key={code}>
          <td><b>{stepNo(code)}</b> {stepName(code)}</td>
          <td>{xs.length ? xs.map(([s, n]) => `先${SYMBOL_TEXT[s] ?? s} ${n} 轮`).join('，') : '未完成一轮'}</td>
          <td><To to={id && onto(id)}>{stepLabel(code)}</To></td>
          <td>{(links?.refs[code] ?? []).map((x) => <div key={x.id}><To to={onto(x.id)}>{x.type === 'Rule' ? '默认规则' : human(x.name)}</To>
            {x.type === 'Rule' && <span className="muted">　{x.skeleton.map((s) => SYMBOL_TEXT[s] ?? s).join(' → ')}</span>}
            {xs.length > 0 && x.skeleton[0] === xs[0][0] && <span className="same">　✓ 与本批做法一致</span>}</div>)}</td>
        </tr>
      })}</tbody>
    </table>
    <p className="muted">识别方法：看每一轮第一个主导动作是提量还是跟燃料（升 COT 阶段只有一种）；“与本批做法一致”指第一个动作相同，适用热值见经验名称。列表中的“{STRATEGY_TEXT[r.strategy ?? ''] ?? '—'}”取三个提负荷阶段中的多数。</p>
  </>
}

function Progress({ done, total }: { done: number; total: number }) {
  const p = total ? Math.min(1, done / total) : 0
  return <span className="progress"><i style={{ width: `${p * 100}%` }} /><small className="muted">{done}/{total}</small></span>
}
