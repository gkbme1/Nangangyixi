import type { ReactNode } from 'react'
import type { LimitRow, OntoView } from '../../api'
import { human } from '../../lib/steps'
import { KIND } from '../Evidence'

// 类别色：默认调色板前三个槽位（已校验）。类型另用形状或文字区分，不只靠颜色。
export const CAT_COLOR: Record<string, string> = { equipment: '#257de0', knowledge: '#f47230', runtime: '#00b894' }
export const CAT_LABEL: Record<string, string> = { equipment: '设备', knowledge: '知识', runtime: '运行' }
/** 类型名：经验类与经验库用同一套叫法 */
export const typeName = (t: string, label?: string) => KIND[t] ?? label ?? t
export type Pick = (id: string) => void
export const STATUS: Record<string, string> = { published: '已发布', confirmed: '已确认', draft: '待确认', defined: '已定义' }

export const Chip = ({ id, label, pick, sel, near, title }: { id: string; label?: string; pick: Pick; sel?: string; near?: boolean; title?: string }) => (
  <button className={`chip small ${sel === id ? 'on' : near ? 'near' : ''}`} data-obj={id} title={title ?? id} onClick={() => pick(id)}>{label ? human(label) : id}</button>)

export const Section = ({ title, children }: { title: string; children: ReactNode }) => <div className="section"><div className="section-title">{title}</div>{children}</div>

export const Params = ({ v }: { v: OntoView['params'] }) => v.length ? <dl className="onto-params">{v.map((p) => (
  <div key={p.key}><dt>{p.label}</dt><dd><b>{p.value}</b>{p.range && <span className="muted"> 常见 {p.range}</span>}{p.note && <span className="muted"> {p.note}</span>}</dd></div>))}</dl> : null

export const Limits = ({ rows, pick, sel }: { rows: LimitRow[]; pick: Pick; sel?: string }) => (
  <table className="grid onto-limits"><thead><tr><th>约束</th><th>限值</th><th>越过后</th><th>来源</th></tr></thead><tbody>{rows.map((r) => (
    <tr key={r.id} className={sel === r.id ? 'on' : ''}>
      <td><Chip id={r.id} label={r.name} pick={pick} sel={sel} /></td>
      <td><b>{r.limit_text}</b>{Object.entries(r.limit_by_furnace ?? {}).map(([f, v]) => <span key={f} className="muted"> · {f} 为 {v}</span>)}{!!r.delay_s && <span className="muted"> · 持续 {r.delay_s} 秒</span>}</td>
      <td>{r.action}</td>
      <td>{r.sources.map((s) => <button key={s.id} className="linklike" title={s.quote ?? s.label} onClick={() => pick(s.id)}>{s.label}</button>)}</td>
    </tr>))}</tbody></table>)

/** 判据：中文在前，原文收起 */
export const Criterion = ({ zh, expr }: { zh: { head: string; items: string[] } | null; expr?: string }) => <>
  {zh ? <>{zh.head && <div>{zh.head}：</div>}{zh.items.length > 1 ? <ul>{zh.items.map((x) => <li key={x}>{x}</li>)}</ul> : <div>{zh.items[0]}</div>}</>
    : <div className="muted">这个判据的写法无法自动译成中文，请看原文。</div>}
  {expr && <details className="onto-raw"><summary>原文</summary><code>{expr}</code></details>}
</>
