import type { ReactNode } from 'react'
import type { Assess, ExpItem } from '../api'
import { human } from '../lib/steps'
import { CredTag } from './Evidence'

/** 经验详情的分页：默认只看“概要”，条件、证据、待确认的问题各在一页。切换时不卸载，没保存的修改不会丢。 */
export type PaneDef = { id: string; label: string; n?: number }
export const PaneTabs = ({ tabs, tab, onTab }: { tabs: PaneDef[]; tab: string; onTab: (t: string) => void }) => <div className="tabs pane-tabs">
  {tabs.map((t) => <button key={t.id} data-pane={t.id} className={`chip ${tab === t.id ? 'on' : ''}`} aria-pressed={tab === t.id} onClick={() => onTab(t.id)}>{t.label}{!!t.n && <small> {t.n}</small>}</button>)}</div>
export const Pane = ({ on, children }: { on: boolean; children: ReactNode }) => <div className="pane" hidden={!on}>{children}</div>

/** 概要：几行话说清楚这条经验 */
export const Brief = ({ rows }: { rows: [string, ReactNode][] }) => <table className="exp-brief"><tbody>
  {rows.map(([k, v]) => <tr key={k}><th>{k}</th><td>{v}</td></tr>)}</tbody></table>

/** 依据多少批次、历史结果如何 */
export const Basis = ({ item, rate, onTab }: { item: ExpItem; rate?: Assess; onTab: (t: string) => void }) => <>
  {rate ? <>{rate.batches} 个批次 {rate.rounds} {item.type === 'OpExperience' ? '次操作' : '轮'} <CredTag v={rate.credibility} title={rate.why.join('；')} /></> : `${item.attrs.evidence.length} 个批次`}
  <button className="link" onClick={() => onTab('proof')}>看证据</button></>

/** 需要专家留意的事，各带一个去处理的入口 */
export function Heed({ rate, extra, onTab }: { rate?: Assess; extra?: ReactNode[]; onTab: (t: string) => void }) {
  const list = [...(rate?.conflicts ?? []).map((c) => <>{human(c.text)}。</>), ...(extra ?? []),
    ...(rate?.open ? [<>还有 {rate.open} 个问题待专家确认。<button className="link" onClick={() => onTab('ask')}>去答复</button></>] : [])].filter(Boolean)
  return list.length ? <div className="heed"><b>需要留意</b><ul>{list.map((x, i) => <li key={i}>{x}</li>)}</ul></div> : null
}
