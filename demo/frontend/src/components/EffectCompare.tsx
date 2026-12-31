import { Loading } from './Loading'
import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { exp, type EffectPractice, type EffectView } from '../api'
import { human } from '../lib/steps'
import { Help } from './Help'

/** 效果对比：同样热值下几种做法并排。先看底线，再打分；没有标准就只列数值。只作建议。 */
const why = (p: EffectPractice, need: number): [string, string] | null => p.mark === 'best' ? ['效果更优', 'ok'] : p.mark === 'near' ? ['两者接近', 'mid']
  : p.state === 'broke' ? ['碰到底线', 'bad'] : p.state === 'few' ? [`不足 ${need} 批，不比较`, ''] : p.state === 'lack' ? ['缺数据', ''] : null

export function EffectCompare({ block, onOpen, onStandard }: { block: string; onOpen: (id: string) => void; onStandard?: () => void }) {
  const [d, setD] = useState<EffectView | null>(null)
  const [err, setErr] = useState('')
  useEffect(() => { exp.effect(block).then(setD).catch((e) => setErr(e instanceof Error ? e.message : String(e))) }, [block])
  if (!d) return err ? <p className="error">{err}</p> : <Loading>正在统计各种做法的效果…</Loading>
  const has = Object.keys(d.standard).length > 0
  const sum = Object.values(d.standard).reduce((s, x) => s + x.weight, 0)
  return <div className="effect">
    <p>{has ? <>标准和权重：{d.metrics.filter((m) => d.standard[m.id]).map((m) => { const s = d.standard[m.id]; return `${m.label} ${s.good}～${s.bad} ${m.unit}（${Math.round(s.weight / sum * 100)}%）` }).join('，')}。</> : '还没有填标准，只列数值，不下结论。'}
      {onStandard && <button className="link" onClick={onStandard}>{has ? '修改标准' : '去填标准'}</button>}</p>
    {!d.groups.length && <p>本阶段还没有参考批次。</p>}
    {d.groups.map((g) => <section key={g.hv}>
      <h4>热值{g.hv}</h4>
      {has && <p className={g.verdict === 'best' ? 'effect-say' : ''}>{human(g.text)}</p>}
      <div className="scroll-x"><table className="grid"><thead><tr><th>做法</th><th>批次</th>{d.metrics.map((m) => <th key={m.id} className="num" title={m.what}>{m.label}<br /><small className="muted">{m.unit}</small></th>)}{has && <th className="num">总分</th>}<th>对应的经验</th></tr></thead>
        <tbody>{g.practices.map((p) => { const t = why(p, d.min_batches)
          return <tr key={p.name + p.batches.join()} className={p.state === 'broke' ? 'bad' : ''}>
            <td>{human(p.name)}{p.amount && <><br /><small className="muted">每轮 {p.amount}</small></>}{t && <><br /><span className={`tag ${t[1] && `v-${t[1]}`}`} style={{ marginLeft: 0 }}>{t[0]}</span></>}
              {p.broke.map((b) => <small key={b.batch} className="effect-why">{b.batch}：{b.why.join('；')}</small>)}</td>
            <td>{p.batches.map((b) => <Link key={b} className="effect-batch" to={`/batches/${b}?seg=${encodeURIComponent(`${d.block}#1`)}`}>{b}</Link>)}</td>
            {d.metrics.map((m) => { const s = p.spread[m.id]
              return <td key={m.id} className="num">{p.values[m.id] ?? '—'}{s && s[0] !== s[1] && <><br /><small className="muted">{s[0]}～{s[1]}</small></>}{p.scores[m.id] != null && <><br /><small>{p.scores[m.id]} 分</small></>}</td> })}
            {has && <td className="num"><b>{p.total ?? '—'}</b></td>}
            <td>{p.items.length ? p.items.map((i) => <button key={i} className="link effect-batch" onClick={() => onOpen(i)}>{i}</button>) : '—'}</td></tr> })}</tbody></table></div>
    </section>)}
    <p className="muted">历史上效果好，也可能是当时工况好，不一定是做法的功劳。<Help label="怎么算的">大数字是各批次的中位数，下面是最小到最大。{d.metrics.map((m) => `${m.label}：${m.what}`).join('；')}。底线：{d.floor ? `COT 低于 ${d.floor.value} ℃（本体规程限值）、停车、返工` : '停车、返工（本阶段的本体里没有 COT 规程下限）'}。结果不改变推荐级别和在线排序。</Help></p>
  </div>
}
