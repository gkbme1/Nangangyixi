import { useState } from 'react'
import { Link } from 'react-router-dom'
import type { Edge, ObjectDetail } from '../../api'
import { human } from '../../lib/steps'
import { CAT_COLOR, Chip, Criterion, Limits, Params, Section, STATUS, typeName, type Pick } from './common'

const LIBRARY = ['Experience', 'RiskPattern', 'OpExperience', 'StateJudgement']

export function Detail({ d, pick }: { d: ObjectDetail; pick: Pick }) {
  const v = d.view, s = d.sfc
  // 信号角色表里已列出的测点，不在关系里重复
  const listed = new Set(v.roles.flatMap((r) => r.signals))
  const groups = (['out', 'in'] as const).flatMap((dir) => {
    const g: Record<string, Edge[]> = {}
    d[dir].filter((e) => !(e.rel === 'measures' && listed.has(e.id))).forEach((e) => (g[e.phrase] ??= []).push(e))
    return Object.entries(g)
  })
  return <div>
    <div className="det-type"><span className="swatch" style={{ background: CAT_COLOR[d.category] }} />{typeName(d.object.type, d.type_label)}
      {d.object.status && <span className="badge">{STATUS[d.object.status] ?? d.object.status}</span>}</div>
    <h3 className="det-name">{human(v.label)}</h3>
    {v.summary && <p>{human(v.summary)}</p>}
    {v.criterion && <Criterion zh={v.criterion} />}
    {d.object.type === 'Criterion' && !v.criterion && <Criterion zh={null} />}
    <Params v={v.params} />
    {v.facts.length > 0 && <table className="attrs"><tbody>{v.facts.map((f) => <tr key={f.label}><td>{f.label}</td><td>{human(f.value)}</td></tr>)}</tbody></table>}
    {LIBRARY.includes(d.object.type) && <p><Link to={`/experiences?id=${encodeURIComponent(d.object.id)}`}>在经验库查看证据</Link></p>}

    {s && <Section title="自动推出的相关对象"><p>作用回路 <b>{s.chain.n_loops}</b> 个，关联信号 <b>{s.chain.n_signals}</b> 个。</p></Section>}
    {v.roles.length > 0 && <Section title="测点信号"><table className="attrs"><tbody>{v.roles.map((r) => (
      <tr key={r.label}><td>{r.label}</td><td>{r.signals.map((x) => <Chip key={x} id={x} pick={pick} />)}</td></tr>))}</tbody></table></Section>}
    {d.constraints && <Section title={`关联约束与联锁（${d.constraints.length}）`}>
      {['ControlLoop', 'Valve'].includes(d.object.type) && d.constraints.length > 0 && <p className="muted">监视的是它所控制的设备</p>}
      {d.constraints.length ? <Limits rows={d.constraints} pick={pick} /> : <p className="muted">没有约束直接监视它的测点</p>}</Section>}
    {d.used_by && <Section title={`用到它的判据、规则与经验（${d.used_by.length}）`}><Chips items={d.used_by} pick={pick} empty="没有判据、约束或规则用到它" /></Section>}
    {groups.map(([phrase, es]) => <Section key={phrase} title={`${phrase}（${es.length}）`}><Chips items={es} pick={pick} /></Section>)}
    {d.signals && d.signals.length > 0 && <Section title={`涉及的信号（${d.signals.length}）`}><Chips items={d.signals.map((id) => ({ id }))} pick={pick} /></Section>}

    <details className="onto-raw section"><summary>编号{v.raw.length ? '与表达式原文' : ''}</summary>
      <p>编号 <code>{d.object.id}</code></p>
      {v.raw.map((r) => <div key={r.label}><span className="muted">{r.label}</span><code>{r.text}</code></div>)}
      {v.other.map((r) => <div key={r.label}><span className="muted">{r.label}</span> {r.value}</div>)}</details>
  </div>
}

function Chips({ items, pick, empty }: { items: { id: string; label?: string }[]; pick: Pick; empty?: string }) {
  const [all, setAll] = useState(false)
  if (!items.length) return <p className="muted">{empty}</p>
  return <div className="rel-row">{(all ? items : items.slice(0, 12)).map((e) => <Chip key={e.id} id={e.id} label={e.label} pick={pick} />)}
    {!all && items.length > 12 && <button className="linklike" onClick={() => setAll(true)}>展开全部 {items.length} 个</button>}</div>
}
