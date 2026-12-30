import { useState } from 'react'
import { Link } from 'react-router-dom'
import { exp, type Diff, type DiffRead, type ExpItem, type Stat } from '../api'
import { Help } from './Help'
import { human } from '../lib/steps'

/** 做法差异：同一阶段、同样热值下各批次做法不同，差在哪种工况。只给建议，由专家决定。 */
const VERDICT: Record<Diff['verdict'], [string, string]> = { stable: ['找到稳定差异', 'ok'], maybe: ['可能有关', 'mid'], none: ['工况看不出原因', ''], few: ['批次太少', ''] }
const COLS: [string, string][] = [['feed_step', '每轮提量 t/h'], ['fuel_delta', 'QIC 调整 %'], ['fuel_ratio', '跟燃料 %/(t/h)'], ['fuel_delay_s', '延时 s'], ['wait_min', '等待 min']]
const tip = (s?: Stat) => (s ? `批次间中位数，常见 ${s.p25}～${s.p75}` : '')

export function Differ({ item, diffs, ai, onChanged, onOpen, setErr }: { item: ExpItem; diffs: Diff[]; ai?: { enabled: boolean; share_stats?: boolean }; onChanged: () => void; onOpen: (id: string) => void; setErr: (s: string) => void }) {
  const [busy, setBusy] = useState('')
  const [read, setRead] = useState<Record<string, DiffRead>>({})
  const [made, setMade] = useState<string[]>([])
  const act = async (label: string, f: () => Promise<unknown>) => { setBusy(label); setErr(''); try { await f() } catch (e) { setErr(e instanceof Error ? e.message : String(e)) } finally { setBusy('') } }
  const editable = item.status === 'draft' || item.status === 'confirmed'
  const mine = (i: number, d: Diff) => { const v = d.groups.map((g) => g.params[d.param]?.median ?? 0); return item.attrs.chosen ? (v[i] === Math.max(...v)) === (item.attrs.chosen.side === 'high') : i === 0 }
  return <div className="section differ">
    <div className="section-title">各批次做法差异 <Help>同一阶段、同样热值，比较操作开始之前的工况。</Help></div>
    {diffs.map((d) => { const cols = COLS.filter(([k]) => d.groups.some((g) => g.params[k])), r = read[d.kind]
      return <div key={d.kind} className="diff" data-kind={d.kind}>
        <p><b>{d.title}</b> <span className={`tag v-${VERDICT[d.verdict][1]}`}>{VERDICT[d.verdict][0]}</span></p>
        <table className="grid"><thead><tr><th>做法</th><th>批次</th>{cols.map(([k, l]) => <th key={k} className="num">{l}</th>)}{d.kind === 'amount' && <th />}</tr></thead>
          <tbody>{d.groups.map((g, i) => <tr key={g.name}><td>{g.name}</td>
            <td><details><summary>{g.batches.length} 个</summary>{g.batches.map((b) => <div key={b.id}><Link to={`/batches/${b.id}?seg=${encodeURIComponent(`${item.attrs.bind_to}#1`)}`}>{b.id}</Link> {b.value ?? '—'}</div>)}</details></td>
            {cols.map(([k]) => <td key={k} className="num" title={tip(g.params[k])}>{g.params[k]?.median ?? '—'}</td>)}
            {d.kind === 'amount' && <td>{mine(i, d) ? <><span className="src">{item.attrs.chosen ? '专家选用' : '系统初值'}</span>{!item.attrs.chosen && editable && <button className="btn small" disabled={!!busy} onClick={() => act('正在保存…', async () => { await exp.choose(item.id, i); onChanged() })}>选用</button>}</>
              : editable && <button className="btn small" disabled={!!busy} onClick={() => act('正在保存…', async () => { await exp.choose(item.id, i); onChanged() })}>选用</button>}</td>}</tr>)}</tbody></table>
        <p className={d.verdict === 'stable' ? '' : 'muted'}>{d.text}</p>
        {d.compare.length > 0 && <details><summary>比较了哪些工况（共 {d.n_vars} 项，列出最接近的 {d.compare.length} 项）</summary>
          <table className="grid"><thead><tr><th>工况</th>{d.groups.map((g) => <th key={g.name}>{g.name}</th>)}<th className="num">区分度</th><th className="num">碰巧的可能</th></tr></thead>
            <tbody>{d.compare.map((x) => <tr key={x.var}><td>{x.label}{x.unit && ` ${x.unit}`}</td><td>{x.a}</td><td>{x.b}</td><td className="num">{x.strength}</td><td className="num">{x.chance < 0.01 ? '<1' : Math.round(x.chance * 100)}%</td></tr>)}</tbody></table>
          <p className="muted"><Help label="区分度、碰巧的可能">区分度 1 为完全分开，0.5 为看不出。“碰巧的可能”指把这些批次随便分成两组，也有变量能分得这么开的机会；批次越少，这个机会越大。</Help></p></details>}
        <div className="toolbar small">
          {d.suggest && editable && <button className="btn primary" disabled={!!busy} onClick={() => act('正在生成…', async () => { const x = await exp.split(item.id, d.kind); setMade(x.created); onChanged() })}>按此条件分成两条</button>}
          {ai?.enabled && ai.share_stats && d.verdict !== 'few' && <button className="btn" disabled={!!busy} title="只发送上面的统计结果，不含批次号、位号、曲线和日志" onClick={() => act('AI 正在解读…', async () => { const x = await exp.explain(item.id, d.kind); setRead((o) => ({ ...o, [d.kind]: x })) })}>AI 解读</button>}
        </div>
        {r && <div className="ai-read"><b>AI 解读</b> <small className="muted">{r.model} 生成，仅供参考，不会写进经验</small>
          {r.reading && <p>{human(r.reading)}</p>}
          {r.reasons.length > 0 && <><b className="distill-sub">可能的原因（待核实）</b><ul>{r.reasons.map((x) => <li key={x}>{human(x)}</li>)}</ul></>}
          {r.questions.length > 0 && <><b className="distill-sub">建议问专家</b><ul>{r.questions.map((x) => <li key={x}>{human(x)}</li>)}</ul></>}
          {r.unknown.length > 0 && <p className="warn-text">△ 其中的数值 {r.unknown.join('、')} 不在统计结果里，请不要采用。</p>}</div>}
      </div> })}
    {made.length > 0 && <p className="ok">已生成，待确认：{made.map((i) => <button key={i} className="link" onClick={() => onOpen(i)}>{i}</button>)}。原来这条没有改动，不再需要时请驳回。</p>}
    {busy && <p className="muted">{busy}</p>}
  </div>
}
