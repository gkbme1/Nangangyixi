import { useEffect, useState } from 'react'
import { exp, type EffectStandards, type Standard } from '../api'
import { stepName, stepNo } from '../lib/steps'

/** 效果评价的标准和权重：由专家填，保存后立即生效，不用重新提取。 */
type Row = Record<keyof Standard, string>
const EMPTY: Row = { good: '', bad: '', weight: '' }
const F = [['good', '满分标准'], ['bad', '0 分标准'], ['weight', '权重']] as const
type Form = Record<string, Record<string, Row>>
const toForm = (d: EffectStandards): Form => Object.fromEntries(d.blocks.map((b) => [b, Object.fromEntries(d.metrics.map((m) => {
  const s = d.value[b]?.[m.id]
  return [m.id, s ? { good: String(s.good), bad: String(s.bad), weight: String(s.weight) } : EMPTY]
}))]))
const num = (s: string) => (s.trim() === '' ? null : +s)

export function EffectStandard({ block, onDirty }: { block?: string; onDirty: (x: boolean) => void }) {
  const [d, setD] = useState<EffectStandards | null>(null)
  const [v, setV] = useState<Form>({})
  const [at, setAt] = useState('')
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState('')
  const [err, setErr] = useState('')
  const show = (x: EffectStandards) => { setD(x); setV(toForm(x)) }
  const fail = (e: unknown) => setErr(e instanceof Error ? e.message : String(e))
  useEffect(() => { exp.standards().then((x) => { show(x); setAt(block && x.blocks.includes(block) ? block : x.blocks[0]) }).catch(fail) }, [block])
  const dirty = !!d && JSON.stringify(v) !== JSON.stringify(toForm(d))
  useEffect(() => { onDirty(dirty) }, [dirty]) // eslint-disable-line react-hooks/exhaustive-deps
  if (!d || !v[at]) return err ? <p className="error">{err}</p> : <p className="muted">正在统计历史范围…</p>

  const set = (m: string, k: keyof Standard, x: string) => { setMsg(''); setErr(''); setV({ ...v, [at]: { ...v[at], [m]: { ...v[at][m], [k]: x } } }) }
  const total = d.metrics.reduce((s, m) => s + (num(v[at][m.id].weight) || 0), 0)
  const save = async () => {
    setBusy(true); setErr('')
    const value = Object.fromEntries(Object.entries(v).map(([b, ms]) => [b, Object.fromEntries(Object.entries(ms).map(([m, r]) => [m, { good: num(r.good), bad: num(r.bad), weight: num(r.weight) }]))]))
    try { show(await exp.saveStandards(value)); setMsg('已保存，立即生效') } catch (e) { fail(e) } finally { setBusy(false) }
  }
  return <>
    <p><b>什么样算效果好，由工艺专家定。</b>填好后，在经验库选中步序，点“本阶段综合分析 → 效果对比”看结果。</p>
    <div className="tabs">{d.blocks.map((b) => <button key={b} data-std={b} className={`chip ${at === b ? 'on' : ''}`} aria-pressed={at === b} onClick={() => setAt(b)}>{stepNo(b)} {stepName(b)}{d.value[b] && <small className="muted"> 已填</small>}</button>)}</div>
    <table className="grid setup-grid"><thead><tr><th>指标</th><th>历史范围</th>{F.map(([k, l]) => <th key={k} className="tick">{l}</th>)}<th className="num">占比</th></tr></thead>
      <tbody>{d.metrics.map((m) => { const r = d.ranges[at]?.[m.id], w = num(v[at][m.id].weight)
        return <tr key={m.id}><td>{m.label}<br /><small className="muted">{m.what}</small></td><td className="nowrap">{r ? `${r[0]}～${r[1]} ${m.unit}` : '没有数据'}</td>
          {F.map(([k, l]) => <td key={k} className="tick"><input type="number" min={0} step="any" className="setup-min" aria-label={`${m.label} ${l}`} value={v[at][m.id][k]} onChange={(e) => set(m.id, k, e.target.value)} /></td>)}
          <td className="num">{w && total > 0 ? `${Math.round(w / total * 100)}%` : '—'}</td></tr> })}</tbody></table>
    <ul className="setup-notes">
      <li>都是越小越好：不超过满分标准得 100 分，达到 0 分标准得 0 分，中间按比例。不评的一项，三格都留空。</li>
      <li>历史范围是参考批次的实际数值，只供参考，不是标准。</li>
      <li>用时和回稳有重叠，两项权重都给高，等于把“快”算了两遍。</li>
      <li>COT 低于规程下限、停车或返工的做法不参与打分，这几条底线不能用分数抵消。</li>
    </ul>
    {err && <p className="error">{err}</p>}
    <div className="toolbar small setup-acts">
      <button className="btn primary" disabled={busy || !dirty} onClick={save}>保存标准</button>
      <button className="btn" disabled={busy} onClick={() => { setMsg(''); setV({ ...v, [at]: Object.fromEntries(d.metrics.map((m) => [m.id, EMPTY])) }) }}>清空本阶段</button>
      <span className="muted">{dirty ? '有未保存的修改' : msg || (d.at ? `${d.by ?? ''} 改于 ${d.at.replace('T', ' ')}` : '还没有填标准')}。不用重新提取，也不改变经验的推荐级别。</span>
    </div>
  </>
}
