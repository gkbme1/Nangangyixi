import { Loading } from '../components/Loading'
import { Help } from '../components/Help'
import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { exp, type Assess, type ExpItem, type Scene, type Scenes } from '../api'
import { CredTag, KIND } from '../components/Evidence'
import { Card11 } from '../components/OpScope'
import { human } from '../lib/steps'
import { STATUS } from './Experiences'

/** 工况场景：场景定义 → 历史样本 → 对应经验；示例、提取过程、可信程度机制与待确认事项。 */
const STATE: Record<string, string> = { 有样本: 'ok', 样本少: 'few', 数据不足: 'none', 定不出判据: 'none' }
const ORDER: Record<string, number> = { published: 0, confirmed: 1, draft: 2, case: 3 }
const link = (id: string) => `/experiences?id=${encodeURIComponent(id)}`

export default function ScenesPage() {
  const [d, setD] = useState<Scenes | null>(null)
  const [items, setItems] = useState<ExpItem[]>([])
  const [rate, setRate] = useState<Record<string, Assess>>({})
  const [err, setErr] = useState('')
  const [cat, setCat] = useState('')
  const [selId, setSelId] = useState('')
  useEffect(() => {
    const bad = (e: unknown) => setErr(e instanceof Error ? e.message : String(e))
    exp.scenes().then((x) => { setD(x); setSelId((v) => v || x.scenes[0]?.id) }).catch(bad)
    exp.list().then((x) => setItems(x.items)).catch(bad)
    exp.assess().then(setRate).catch(bad)
  }, [])
  if (err) return <div className="page bad">{err}</div>
  if (!d) return <Loading page>正在统计历史样本…</Loading>
  const sel = d.scenes.find((s) => s.id === selId)
  const live = items.filter((i) => i.status !== 'rejected' && i.status !== 'withdrawn')
  const best = (t: ExpItem['type']) => live.filter((i) => i.type === t).sort((a, b) => (ORDER[a.status] ?? 9) - (ORDER[b.status] ?? 9) || a.attrs.bind_to.localeCompare(b.attrs.bind_to) || (rate[b.id]?.batches ?? 0) - (rate[a.id]?.batches ?? 0))[0]
  return (
    <div className="page scenes">
      <div className="toolbar"><Link to="/experiences" className="muted">← 经验库</Link><h2>工况场景</h2>{d.note && <Help>{d.note}</Help>}</div>
      <div className="toolbar pills">
        <button className={`chip ${cat === '' ? 'on' : ''}`} onClick={() => setCat('')}>全部场景 <small className="muted">{d.scenes.length}</small></button>
        {d.categories.map((c) => <button key={c.id} className={`chip ${cat === c.id ? 'on' : ''}`} onClick={() => setCat(c.id)}>{c.name}</button>)}
      </div>
      <div className="scene-main">
        <div className="panel scene-list">
          <table className="grid"><thead><tr><th>场景</th><th>样本</th><th className="num">参考批次</th><th className="num">参考轮</th><th className="num">问题轮</th><th className="num">经验</th></tr></thead>
            {d.categories.filter((c) => !cat || c.id === cat).map((c) => <tbody key={c.id}>
              <tr className="cat"><td colSpan={6}><b>{c.name}</b> <span className="muted">{c.note}</span></td></tr>
              {d.scenes.filter((s) => s.cat === c.id).map((s) => <tr key={s.id} className={`pick ${s.id === selId ? 'sel' : ''}`} onClick={() => setSelId(s.id)}>
                <td><button className="link" aria-pressed={s.id === selId}>{s.name}</button></td><td><span className={`tag state-${STATE[s.state]}`}>{s.state}</span></td>
                <td className="num">{s.batches}</td><td className="num">{s.rounds}</td><td className="num">{s.problem_rounds}</td><td className="num">{s.items.filter((i) => i.type !== 'Case').length}</td></tr>)}
            </tbody>)}
          </table>
        </div>
        <div className="panel scene-detail">{sel ? <SceneDetail s={sel} min={d.min_batches} /> : <p className="muted">选中一个场景查看定义和对应经验。</p>}</div>
      </div>

      <details className="scene-more"><summary>工况覆盖范围、待现场确认的事项、经验的来历和分级</summary>
      <div className="scene-grid">
        <div className="panel"><h3 className="card-title">历史中实际出现过的工况组合</h3>
          <p className="muted">只列出现过的，没列出的组合没有数据，不推测。</p>
          <table className="grid"><thead><tr>{d.dims.map((x) => <th key={x}>{x}</th>)}<th className="num">批次</th><th className="num">轮</th></tr></thead>
            <tbody>{d.combos.map((c) => <tr key={c.values.join()}>{c.values.map((v, i) => <td key={i}>{v}</td>)}<td className="num">{c.batches}{c.batches < d.min_batches && ' △'}</td><td className="num">{c.rounds}</td></tr>)}</tbody></table>
          <p className="muted">△ 只有一个批次，不能单独得出规律。</p>
          <table className="grid"><thead><tr><th>开始时的参数</th><th className="num">最小～最大</th><th className="num">中位数</th><th>单位</th></tr></thead>
            <tbody>{Object.entries(d.ranges).map(([k, s]) => <tr key={k}><td>{s.label}</td><td className="num">{s.min}～{s.max}</td><td className="num">{s.median}</td><td>{s.unit}</td></tr>)}</tbody></table>
          <p className="muted">这是历史覆盖到的范围，不是工艺限值；范围以外没有证据。</p></div>
        <div className="panel"><h3 className="card-title">从历史案例到经验</h3>
          <ol className="flow">
            <li><b>历史案例</b> 一轮实际怎么做、结果如何，全部是单批次实测值。</li>
            <li><b>候选经验</b> 同样条件、同样动作顺序至少出现在 {d.min_batches} 个参考批次；批量提取还要求至少 {d.min_rounds} 轮。参数用历史中位数和统计范围。</li>
            <li><b>专家确认</b> 核对必要条件和数值，答复冲突与未知条件。改过或勾选的数值标为专家确认值。</li>
            <li><b>回放验证</b> 用全部历史批次重放，通过后才能发布。</li>
            <li><b>在线参考</b> 只显示已发布的经验，由操作员决定是否采用；不替代规程和联锁。</li>
          </ol>
          <h3 className="card-title">可信程度</h3>
          <table className="grid"><thead><tr><th>程度</th><th className="num">批次至少</th><th className="num">轮数至少</th></tr></thead>
            <tbody>{Object.entries(d.credibility).map(([k, v]) => <tr key={k}><td><CredTag v={k} /></td><td className="num">{v.batches}</td><td className="num">{v.rounds}</td></tr>)}
              <tr><td><CredTag v="低" /></td><td colSpan={2}>达不到以上要求</td></tr></tbody></table>
          <p className="muted">参数分散或有未答复的做法冲突时会降级。分级门槛是假设值，在 config/offline.yaml 修改。</p></div>
        <div className="panel"><h3 className="card-title">经验的结构（统一 11 项）</h3>
          <table className="grid"><tbody>{d.fields.map((f) => <tr key={f.group}><th>{f.group}</th><td>{f.items}</td></tr>)}</tbody></table>
          <h3 className="card-title">数值来源</h3>
          <table className="grid"><tbody>{d.sources.map((f) => <tr key={f.name}><th><span className="src">{f.name}</span></th><td>{f.note}</td></tr>)}</tbody></table></div>
        <div className="panel"><h3 className="card-title">示例</h3>
          <Example i={best('Experience')} a={rate} t="Experience" /><Example i={best('StateJudgement')} a={rate} t="StateJudgement" /><Example i={live.find((i) => i.type === 'OpExperience' && i.op_scope === '事件级' && i.status !== 'fact')} a={rate} t="OpExperience" /></div>
        <div className="panel wide"><h3 className="card-title">数据无法支持、待现场确认的事项</h3>
          <ul className="questions">
            {d.scenes.flatMap((s) => s.pending.map((p) => <li key={s.id + p}><button className="link" onClick={() => { setSelId(s.id); setCat(''); document.querySelector('.scene-main')?.scrollIntoView() }}>{s.name}</button>：{p}</li>))}
            {d.pending.map((p) => <li key={p}>{p}</li>)}
          </ul>
          {d.questions.length > 0 && <details><summary>各条经验里还没有答复的问题（{d.questions.length}）</summary>
            <ul className="questions">{d.questions.map((q) => <li key={q.text}>{human(q.text)} {q.items.slice(0, 4).map((i) => <Link key={i} className="exp-link" to={link(i)}>{i}</Link>)}{q.items.length > 4 && <span className="muted">等 {q.items.length} 条</span>}</li>)}</ul></details>}</div>
      </div>
      </details>
    </div>
  )
}

function SceneDetail({ s, min }: { s: Scene; min: number }) {
  const bs = Object.entries(s.by_batch)
  return <>
    <h3>{s.name} <span className={`tag state-${STATE[s.state]}`}>{s.state}</span></h3>
    <p>{s.definition}。</p>
    <p className="muted">边界依据：{s.basis}{s.when && <> · 判定 <code>{s.when}</code></>}</p>
    {bs.length > 0 ? <p>参考批次：{bs.map(([b, n]) => <Link key={b} className="exp-link" to={`/batches/${b}`}>{b}<small className="muted"> {n} 轮</small></Link>)}</p>
      : <p className="warn-text">△ {s.state === '定不出判据' ? '目前没有判定依据，不能从历史数据归纳。' : '历史批次没有出现过这种工况，不能给出经验。'}</p>}
    {bs.length > 0 && bs.length < min && <p className="warn-text">△ 只有 {bs.length} 个批次，只能作为案例参考。</p>}
    {s.pending.length > 0 && <><div className="section-title">待现场确认</div><ul className="questions">{s.pending.map((p) => <li key={p}>{p}</li>)}</ul></>}
    <div className="section-title">对应经验（{s.items.length}）</div>
    {s.items.length ? <table className="grid"><thead><tr><th>编号</th><th>类型</th><th>状态</th><th>可信程度</th><th className="num">本场景证据轮</th></tr></thead>
      <tbody>{s.items.map((i) => <tr key={i.id}><td><Link to={link(i.id)}>{i.id}</Link></td><td>{KIND[i.type]}</td><td>{STATUS[i.status] ?? i.status}</td><td><CredTag v={i.credibility} /></td><td className="num">{i.n}/{i.of}</td></tr>)}</tbody></table>
      : <p className="muted">没有。</p>}
  </>
}

function Example({ i, a, t }: { i?: ExpItem; a: Record<string, Assess>; t: string }) {
  if (!i) return <p className="muted">{KIND[t]}：还没有，先在经验库提取。</p>
  const r = a[i.id]
  if (i.type === 'OpExperience') return <><b className="distill-sub">{KIND[t]}：<Link to={link(i.id)}>{i.name}</Link></b><Card11 rows={r?.card} /></>
  const row = (k: string, v: React.ReactNode) => <tr><th>{k}</th><td>{v}</td></tr>
  return <><b className="distill-sub">{KIND[t]}：<Link to={link(i.id)}>{human(i.name)}</Link></b>
    <table className="grid"><tbody>
      {i.type === 'StateJudgement' ? <>{row('看什么状态', i.situation_text)}{row('提示', i.attrs.advice)}{i.attrs.bound && row('界限', <>{i.attrs.bound.value} {i.attrs.bound.unit} <span className="src">{i.attrs.bound.source}</span></>)}</>
        : <>{row('必要条件', i.situation_text)}{r && row('历史覆盖的工况', r.auxiliary.map((x) => `${x.label} ${Object.keys(x.seen).join('/')}`).join('；'))}</>}
      {row('内容', human(i.attrs.text))}
      {r && row('证据', <>{r.batches} 个批次 {r.rounds} 轮 <CredTag v={r.credibility} /></>)}
      {r && row('待确认', r.open ? <ul className="questions">{r.questions.filter((q) => !q.answer).map((q) => <li key={q.key}>{human(q.text)}</li>)}</ul> : '无')}
    </tbody></table></>
}
