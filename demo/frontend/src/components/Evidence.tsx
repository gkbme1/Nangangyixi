import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { exp, type Assess, type CaseRecord, type ExpItem, type OpResult, type Response } from '../api'
import { human, roundLabel } from '../lib/steps'
import { Pane, PaneTabs } from './Panes'

/** 经验的证据：可信程度、动态响应、操作结果、待专家确认的问题；历史案例详情。 */
export const KIND: Record<string, string> = { Experience: '单轮做法', StateJudgement: '动态判断', RiskPattern: '风险经验', OpExperience: '操作时机', Case: '历史案例' }
const CLS: Record<string, string> = { 高: 'hi', 中: 'mid', 低: 'lo' }

export const CredTag = ({ v, title }: { v?: string | null; title?: string }) => v ? <span className={`tag cred-${CLS[v] ?? 'lo'}`} title={title}>可信程度 {v}</span> : null
export const Credibility = ({ a }: { a: Assess }) => <>
  <CredTag v={a.credibility} title={a.why.join('；')} />
  {a.conflicts.length > 0 && <span className="tag warn-tag" title={a.conflicts.map((c) => c.text).join('；')}>做法冲突</span>}
</>

const rd = (v: number) => +v.toFixed(Math.abs(v) < 1 ? 3 : 2)

export function ResponseTable({ r, single }: { r: Response; single?: boolean }) {
  const rows = Object.entries(r.stats)
  if (!rows.length) return <p className="muted">证据轮没有可用的响应数据。</p>
  const dir = Object.entries(r.cot_dir).map(([k, n]) => single ? k : `${k} ${n} 轮`).join('，')
  return <table className="grid">
    <thead><tr><th>响应</th>{single ? <th className="num">单批次实测</th> : <><th className="num">历史中位数</th><th className="num">P25～P75</th><th className="num">最小～最大</th></>}<th>单位</th></tr></thead>
    <tbody>
      {dir && <tr><td>COT 先向哪个方向变化</td><td colSpan={single ? 1 : 3} className="num">{dir}</td><td /></tr>}
      {rows.map(([k, s]) => <tr key={k}><td>{s.label ?? k}</td><td className="num">{s.median}</td>
        {!single && <><td className="num">{rd(s.p25)}～{rd(s.p75)}</td><td className="num">{s.min}～{s.max}</td></>}<td>{s.unit}</td></tr>)}
    </tbody></table>
}

export const OpResultView = ({ r }: { r: OpResult }) => <p>
  共 {r.rounds} 轮：回稳 {r.steady} 轮，随后进入下一轮 {r.next_round} 轮，COT 曾低于规程下限 {r.cot_low} 轮，标为异常 {r.abnormal} 轮。
  <span className="muted">当时的预期没有记录，不判断“是否达到预期”。</span></p>

/** 待答复的问题：没答复的在前，最多先列 3 个；点“答复”才出现输入框。 */
export function Questions({ id, qs, onSaved, setErr }: { id: string; qs: Assess['questions']; onSaved: () => void; setErr: (s: string) => void }) {
  const [edit, setEdit] = useState<Record<string, string>>({})
  const drop = (k: string) => setEdit(({ [k]: _, ...rest }) => rest)
  const save = async (k: string) => {
    try { setErr(''); await exp.answer(id, k, edit[k] ?? ''); drop(k); onSaved() } catch (e) { setErr(e instanceof Error ? e.message : String(e)) }
  }
  const row = (q: Assess['questions'][0]) => { const v = edit[q.key]
    return <li key={q.key} className={q.answer ? 'done' : ''}>
      <div>{human(q.text)}{!q.answer && v === undefined && <button className="link" onClick={() => setEdit({ ...edit, [q.key]: '' })}>答复</button>}</div>
      {q.answer && v === undefined && <div className="answer">专家意见：{q.answer.text} <span className="muted">{q.answer.by} {q.answer.ts?.slice(0, 16).replace('T', ' ')}</span> <button className="link" onClick={() => setEdit({ ...edit, [q.key]: q.answer!.text })}>修改</button></div>}
      {v !== undefined && <div className="toolbar small"><input autoFocus aria-label="专家意见" placeholder="填写专家意见" value={v} onChange={(e) => setEdit({ ...edit, [q.key]: e.target.value })} />
        <button className="btn" disabled={!v.trim()} onClick={() => save(q.key)}>保存意见</button><button className="btn" onClick={() => drop(q.key)}>取消</button></div>}
    </li> }
  if (!qs.length) return null
  const open = qs.filter((q) => !q.answer), done = qs.filter((q) => q.answer)
  return <div className="section">
    <div className="section-title">待答复的问题 {open.length}</div>
    {open.length > 0 ? <ul className="questions">{open.slice(0, 3).map(row)}</ul> : <p className="muted">都已答复。</p>}
    {open.length > 3 && <details><summary>还有 {open.length - 3} 个</summary><ul className="questions">{open.slice(3).map(row)}</ul></details>}
    {done.length > 0 && <details open={open.length < 1 || undefined}><summary>已答复 {done.length} 个</summary><ul className="questions">{done.map(row)}</ul></details>}
  </div>
}

const INIT: [string, string, string][] = [['load_start', '负荷', '%'], ['hv_level', '热值', ''], ['feed_type', '原料', ''], ['charge_type', '投料类型', ''], ['other_furnace', '另一台炉', ''],
  ['cot_start', 'COT', '℃'], ['cot_swing_pre', '轮前 5 分钟 COT 波动', '℃'], ['feed_p_start', '原料压力', 'MPa'], ['fg_p_start', '底部燃料气压力', 'kPa']]
const MEAS: [string, string, string][] = [['feed_step', '每轮提量', 't/h/炉膛'], ['fuel_ratio', '燃料跟进', '%/(t/h)'], ['fuel_delay_s', '燃料与提量间隔', 's'], ['fuel_delta', 'QIC 总变化', '%'], ['wait_min', '稳定后等待', 'min']]

export function CaseDetail({ item, onChanged, onOpen, setErr }: { item: ExpItem; onChanged: () => void; onOpen: (id: string) => void; setErr: (s: string) => void }) {
  const [d, setD] = useState<CaseRecord | null>(null)
  const [why, setWhy] = useState('')
  const [busy, setBusy] = useState(false)
  const [tab, setTab] = useState('sum')
  const ev = item.attrs.evidence[0]
  useEffect(() => { exp.caseOf(item.id).then(setD).catch((e) => setWhy(e instanceof Error ? e.message : String(e))) }, [item.id])
  const act = async (f: () => Promise<unknown>) => { setBusy(true); setErr(''); try { await f() } catch (e) { setErr(e instanceof Error ? e.message : String(e)) } finally { setBusy(false) } }
  const s = d?.support
  return <div className="case-detail">
    <h3>{human(item.name)} <span className="tag">历史案例</span></h3>
    <p className="muted">来源：<Link to={`/batches/${ev.batch}?seg=${encodeURIComponent(`${item.attrs.bind_to}#${ev.rounds[0]}`)}`}>{ev.batch} {roundLabel(`${item.attrs.bind_to}#${ev.rounds[0]}`)}</Link>。下面全部是这一轮的实测值，只说明这样做过一次，不能当作普遍规律。</p>
    {item.attrs.text && <div className="section"><div className="section-title">总结</div><p>{human(item.attrs.text)}</p></div>}
    {why ? <p className="warn-text">△ {why}</p> : !d ? <p className="muted">读取这一轮的记录…</p> : <>
      <PaneTabs tabs={[{ id: 'sum', label: '概要' }, { id: 'log', label: '这一轮的记录' }]} tab={tab} onTab={setTab} />
      <Pane on={tab === 'sum'}>
      <div className="section"><div className="section-title">操作结果</div>
        <p>{d.result.steady ? '已回稳' : '没有回稳'}；{d.result.next_round ? '随后进入下一轮' : '之后没有同阶段的下一轮'}；{d.result.cot_low ? `COT 最低 ${d.cot_min} ℃，曾低于规程下限` : `COT 最低 ${d.cot_min ?? '—'} ℃`}{d.result.abnormal ? '；标为异常' : ''}。</p></div>
      <div className="section"><div className="section-title">归纳为候选经验</div>
        {d.induced.length > 0 && <p>已归纳：{d.induced.map((i) => <button key={i} className="link" onClick={() => onOpen(i)}>{i}</button>)}</p>}
        {s && <><p>同样条件、同样动作顺序的做法：{s.batches} 个参考批次、{s.list.length} 轮（至少需要 {s.need} 个批次）。</p>
          <details><summary>查看相似轮</summary><div className="kvs">{s.list.map((x) => <Link key={x.batch + x.no} to={`/batches/${x.batch}?seg=${encodeURIComponent(`${item.attrs.bind_to}#${x.no}`)}`}>{x.batch} 第 {x.no} 轮（提量 {x.feed_step}）{x.own && ' 本案例'}</Link>)}</div></details></>}
      </div>
      </Pane>
      <Pane on={tab === 'log'}>
      <div className="section"><div className="section-title">初始条件</div>
        <div className="kvs">{INIT.filter(([k]) => d.initial[k] != null).map(([k, l, u]) => <span key={k}><small className="muted">{l}</small> {d.initial[k]} {u}</span>)}</div></div>
      <div className="section"><div className="section-title">操作动作</div>
        <table className="grid"><thead><tr><th className="num">开始后 s</th><th>动作</th><th>位号</th><th className="num">原值</th><th className="num">新值</th></tr></thead>
          <tbody>{d.ops.map((o, i) => <tr key={i}><td className="num">{o.at_s}</td><td>{o.action}</td><td>{o.tag}</td><td className="num">{o.old}</td><td className="num">{o.new}</td></tr>)}</tbody></table>
        <div className="kvs">{MEAS.filter(([k]) => d.measured[k] != null).map(([k, l, u]) => <span key={k}><small className="muted">{l}</small> {d.measured[k]} {u}</span>)}<span className="src">单批次实测</span></div></div>
      <div className="section"><div className="section-title">动态响应</div><ResponseTable r={d.response} single /></div>
      </Pane>
    </>}
    <div className="toolbar">
      {item.status !== 'rejected' ? <>
        {d && !d.induced.length && <button className="btn primary" disabled={busy || !s?.ok} title={s?.ok ? '' : '相似做法的参考批次还不够'} onClick={() => act(async () => { const r = await exp.induce(item.id); await onChanged(); onOpen(r.id) })}>归纳为候选经验</button>}
        <button className="btn" disabled={busy} onClick={() => act(async () => { await exp.status(item.id, 'rejected'); onChanged() })}>作废</button></>
        : <button className="btn" disabled={busy} onClick={() => act(async () => { await exp.status(item.id, 'case'); onChanged() })}>恢复</button>}
    </div>
  </div>
}
