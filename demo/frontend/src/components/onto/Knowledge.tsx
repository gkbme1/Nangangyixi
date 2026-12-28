import { Link } from 'react-router-dom'
import type { Obj, ObjectDetail } from '../../api'
import { human, stepName, stepNo } from '../../lib/steps'
import { KIND } from '../Evidence'
import { Chip, Criterion, Limits, Params, type Pick } from './common'

/** 工艺与经验：一个步序挂载的全部知识，以及由它们自动推出的回路和信号。 */
export function Knowledge({ d, sel, pick }: { d: ObjectDetail; sel: string; pick: Pick }) {
  const s = d.sfc!, a = d.object.attrs
  const kinds: [string, Obj[]][] = [['Experience', s.experiences], ['OpExperience', s.ops], ['StateJudgement', s.judgements], ['RiskPattern', s.risks]]
  const total = kinds.reduce((n, [, x]) => n + x.length, 0)
  const on = (id: string) => sel === id ? 'on' : ''
  return <div className="onto-know">
    <div className="onto-head"><h3>{stepNo(a.code)} {stepName(a.code)}</h3>
      <span className="muted">{d.object.type === 'LoopBlock' ? '循环步，逐轮进行' : '普通步'}{a.actor === 'field' ? ' · 外操' : ''}</span></div>
    <div className="onto-two">
      <div className="card"><h4>流转判据</h4>
        {s.criteria.map((c) => <div key={c.id} className={`onto-item ${on(c.id)}`}><Chip id={c.id} label={c.label} pick={pick} sel={sel} /><Criterion zh={c.zh} expr={c.expr} /></div>)}
        {!s.criteria.length && <p className="muted">没有单独的判据</p>}</div>
      <div className="card"><h4>默认规则 <span className="muted">没有适用经验时用它</span></h4>
        {s.rules.map((r) => <div key={r.id} className={`onto-item ${on(r.id)}`}><Chip id={r.id} label={r.view.summary ?? r.view.label} pick={pick} sel={sel} title="看完整规则" />
          <Params v={r.view.params} />
          {r.view.facts.filter((f) => ['适用条件', '风门调整', '补充'].includes(f.label)).map((f) => <div key={f.label} className="muted">{f.label}：{f.value}</div>)}</div>)}
        {!s.rules.length && <p className="muted">这一步没有默认规则</p>}</div>
    </div>
    <div className="card"><h4>已发布经验 <span className="muted">{total ? `${total} 条` : ''}</span></h4>
      {!total && <p className="muted">当前版本（{d.version}）这一步还没有已发布的经验。<Link to="/experiences">去经验库</Link>提取、确认并发布。</p>}
      {kinds.filter(([, x]) => x.length).map(([k, xs]) => <div key={k} className="onto-kind"><span className="tag">{KIND[k]} {xs.length}</span>
        <div>{xs.map((e) => <button key={e.id} data-obj={e.id} title={e.id} className={`onto-exp ${on(e.id)}`} onClick={() => pick(e.id)}>
          {e.attrs.level && <span className="badge">{e.attrs.level}</span>} {human(e.view.summary) || human(e.name)}</button>)}</div></div>)}</div>
    <Inference d={d} sel={sel} pick={pick} />
    <div className="card"><h4>约束与联锁</h4>
      {s.constraints.length > 0 && <><p className="muted">只在指定步序检查：</p><Limits rows={s.constraints.map((c) => c.row)} pick={pick} sel={sel} /></>}
      <details><summary>全程监视 <b>{s.always.length}</b> 条，这一步同样有效 <span className="muted">{s.always.slice(0, 3).map((c) => c.name).join('、')} 等</span></summary>
        <Limits rows={s.always} pick={pick} sel={sel} /></details></div>
  </div>
}

/** 自动推理链：口径与后端 Ontology.related 相同，不是人工登记的。 */
function Inference({ d, sel, pick }: { d: ObjectDetail; sel: string; pick: Pick }) {
  const c = d.sfc!.chain
  const count = (t: string[]) => c.knowledge.filter((k) => t.includes(k.type)).length
  const know: [string, string[]][] = [['判据', ['Criterion']], ['默认规则', ['Rule']], ['已发布经验', Object.keys(KIND)], ['专用约束', ['Constraint']]]
  const fs = [...new Set(c.loops.flatMap((g) => g.items.map((l) => l.furnace ?? '公用')))]
  return <div className="card onto-chain"><h4>自动推理链 <span className="muted">回路和信号没有人工登记到步序上，由本体关系自动推出</span></h4>
    <div className="onto-flow">
      <div><h5>步序</h5><b>{stepName(d.object.attrs.code)}</b></div>
      <div><h5>规则 / 经验 <b>{c.knowledge.length}</b></h5>{know.filter(([, t]) => count(t)).map(([n, t]) => <div key={n}>{n} {count(t)}</div>)}</div>
      <div><h5>作用回路 <b>{c.n_loops}</b></h5>{c.loops.map((g) => <div key={g.kind}>{g.name} {g.items.length}</div>)}{!c.n_loops && <div className="muted">不涉及</div>}</div>
      <div><h5>关联信号 <b>{c.n_signals}</b></h5>{c.signals.slice(0, 4).map((g) => <div key={g.role}>{g.name} {g.items.length}</div>)}{c.signals.length > 4 && <div className="muted">等 {c.signals.length} 类</div>}</div>
    </div>
    <details className="onto-loops"><summary>回路明细 <b>{c.n_loops}</b> 个</summary><table className="grid"><thead><tr><th>回路</th>{fs.map((f) => <th key={f}>{f}</th>)}<th>为什么相关</th></tr></thead><tbody>{c.loops.map((g) => (
      <tr key={g.kind}><td>{g.name}</td>{fs.map((f) => <td key={f}>{g.items.filter((l) => (l.furnace ?? '公用') === f).map((l) => <Chip key={l.id} id={l.id} pick={pick} sel={sel} />)}</td>)}
        <td>{[g.via.length > 0 && `${g.via.length} 条规则或经验作用于它`, g.items.some((l) => l.read) && '判据或约束用到它的信号'].filter(Boolean).join('；')}</td></tr>))}</tbody></table></details>
    <details className="onto-signals"><summary>信号明细 <b>{c.n_signals}</b> 个</summary><table className="grid"><tbody>{c.signals.map((g) => (
      <tr key={g.role}><td>{g.name}{g.unit && <span className="muted"> {g.unit}</span>}</td><td>{g.items.map((x) => <Chip key={x} id={x} pick={pick} sel={sel} />)}</td></tr>))}</tbody></table></details>
  </div>
}
