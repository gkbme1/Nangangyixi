import { Loading } from './Loading'
import { useEffect, useMemo, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { situation as api, type SitGroup, type SitHit, type SitLeaf, type SitQuantity, type Situation, type SitTrial, type SitValues } from '../api'

type Node = SitGroup | SitLeaf
type Catalog = { quantities: SitQuantity[]; max_depth: number; window_range: [number, number] }
const isGroup = (n: Node): n is SitGroup => 'items' in n
const leavesOf = (n: Node | null): SitLeaf[] => (!n ? [] : isGroup(n) ? n.items.flatMap(leavesOf) : [n])
const OPS: [SitLeaf['op'], string][] = [['ge', '不低于 ≥'], ['gt', '大于 >'], ['le', '不高于 ≤'], ['lt', '小于 <'], ['between', '介于']]
const JOIN = { and: '同时满足（与）', or: '满足任一（或）' }
const done = (l: SitLeaf) => l.value !== null && l.window_s !== null && !(Array.isArray(l.value) && l.value.some((x) => x === null))
const val = (s: string) => (s === '' ? null : +s)
const show = (vs: (number | string | null)[], unit?: string | null) =>
  vs.length > 1 ? vs.map((v, i) => `${'AB'[i]} ${v ?? '—'}`).join(' / ') + (unit ? ` ${unit}` : '') : `${vs[0] ?? '—'}${unit ? ` ${unit}` : ''}`

let cat: Promise<Catalog> | null = null
const loadCatalog = () => (cat ??= api.catalog().catch((e) => { cat = null; throw e }))

/** 参考轮范围两端各留一点余量，取整到合适的位数 */
function padded([lo, hi]: [number, number]): [number, number] {
  const span = hi - lo || Math.abs(hi) * 0.05 || 1
  const d = Math.max(0, 1 - Math.floor(Math.log10(span)))
  const k = 10 ** d
  return [Math.floor((lo - span * 0.05) * k) / k, Math.ceil((hi + span * 0.05) * k) / k]
}

/** “当前情况”编辑：条件组 + 参考范围 + 历史轮试算。plus 是只参与试算的附加条件（风险经验的提量上限）。 */
export function SituationEditor({ value, onChange, disabled, block, seg, risk, plus, links, aux }: {
  value: Situation | null; onChange: (s: Situation | null) => void; disabled?: boolean; block: string; seg?: number
  risk?: boolean; plus?: SitLeaf; links?: boolean; aux?: boolean      // aux：辅助条件，不决定是否适用，不试算
}) {
  const [c, setC] = useState<Catalog | null>(null)
  const [vals, setVals] = useState<SitValues | null>(null)
  const [trial, setTrial] = useState<SitTrial | null>(null)
  const [err, setErr] = useState('')
  const [busy, setBusy] = useState(false)
  useEffect(() => { loadCatalog().then(setC).catch((e) => setErr(String(e))) }, [])
  useEffect(() => { api.values(block, seg).then(setVals).catch(() => setVals({})) }, [block, seg])

  const tree = useMemo<Situation | null>(() => (plus ? { join: 'and', items: [...(value ? [value] : []), plus] } : value), [value, plus?.value]) // eslint-disable-line react-hooks/exhaustive-deps
  const ready = leavesOf(tree).every(done)
  const key = JSON.stringify(tree)
  const last = useRef('')
  useEffect(() => {                                          // 改完自动试算
    last.current = key
    if (!ready || !tree || aux) { setTrial(null); setErr(''); setBusy(false); return }
    setBusy(true)
    const t = setTimeout(() => {
      api.trial({ block, situation: tree, segment_id: seg, risk })
        .then((r) => { if (last.current === key) { setTrial(r); setErr('') } })
        .catch((e) => { if (last.current === key) { setTrial(null); setErr(e instanceof Error ? e.message : String(e)) } })
        .finally(() => { if (last.current === key) setBusy(false) })
    }, 500)
    return () => clearTimeout(t)
  }, [key, block, seg, risk]) // eslint-disable-line react-hooks/exhaustive-deps

  if (!c) return <p className="muted">{err || '载入中…'}</p>
  const root: SitGroup = value ?? { join: 'and', items: [] }
  const order = leavesOf(root)
  return (
    <div className="sit">
      <Group g={root} depth={1} c={c} vals={vals ?? {}} risk={risk} disabled={disabled} block={block} seg={seg}
        result={(l) => (busy ? undefined : trial?.self?.leaves[order.indexOf(l)])}
        onChange={(g) => onChange(g && g.items.length ? g : null)} />
      {!order.length && !aux && <p className="warn-text">△ 没有条件，任何情况都{risk ? '会触发' : '适用'}</p>}
      {!vals && !disabled && <Loading>正在统计参考轮的范围…</Loading>}
      {!ready && !aux && <p className="muted">条件填完后自动试算</p>}
      {busy && <p className="muted">试算中…</p>}
      {err && <p className="error">{err}</p>}
      {trial && !busy && <TrialView t={trial} risk={risk} links={links} block={block} />}
    </div>
  )
}

type Ctx = { c: Catalog; vals: SitValues; risk?: boolean; disabled?: boolean; block: string; seg?: number
  result: (l: SitLeaf) => { ok: boolean; values: (number | string | null)[] } | undefined }

function Group({ g, depth, onChange, ...x }: Ctx & { g: SitGroup; depth: number; onChange: (g: SitGroup | null) => void }) {
  const set = (i: number, n: Node | null) => onChange({ ...g, items: n ? g.items.map((y, j) => (j === i ? n : y)) : g.items.filter((_, j) => j !== i) })
  const blank = (): SitLeaf => ({ q: 'cot', op: 'ge', value: null, scope: 'both' })
  return (
    <div className={`sit-group sit-${g.join}`}>
      <div className="sit-head">
        {x.disabled ? <b>{JOIN[g.join]}</b> :
          <select aria-label="组合方式" value={g.join} onChange={(e) => onChange({ ...g, join: e.target.value as SitGroup['join'] })}>
            {Object.entries(JOIN).map(([k, t]) => <option key={k} value={k}>{t}</option>)}</select>}
        {!x.disabled && <>
          <button type="button" className="btn small" onClick={() => onChange({ ...g, items: [...g.items, blank()] })}>+ 条件</button>
          {depth < x.c.max_depth && <button type="button" className="btn small" onClick={() => onChange({ ...g, items: [...g.items, { join: g.join === 'and' ? 'or' : 'and', items: [blank(), blank()] }] })}>+ 条件组</button>}
          {depth > 1 && <button type="button" className="btn small" onClick={() => onChange(null)}>删除组</button>}</>}
      </div>
      {g.items.map((n, i) => (isGroup(n) ? <Group key={i} g={n} depth={depth + 1} onChange={(v) => set(i, v)} {...x} />
        : <Leaf key={i} l={n} onChange={(v) => set(i, v)} {...x} />))}
    </div>
  )
}

function Leaf({ l, onChange, c, vals, risk, disabled, block, seg, result }: Ctx & { l: SitLeaf; onChange: (l: SitLeaf | null) => void }) {
  const q = c.quantities.find((x) => x.id === l.q)!
  const groups = [...new Set(c.quantities.filter((x) => risk || !x.risk).map((x) => x.group))]
  const r = result(l)
  // 统计时长不是默认值时，本轮值和参考范围要按该时长另算
  const w = q.window_s && l.window_s && l.window_s !== q.window_s && l.window_s >= c.window_range[0] && l.window_s <= c.window_range[1] ? l.window_s : null
  const [own, setOwn] = useState<{ w: number; v: SitValues } | null>(null)
  useEffect(() => {
    if (!w) return
    let on = true
    const t = setTimeout(() => api.values(block, seg, w).then((x) => { if (on) setOwn({ w, v: x }) }).catch(() => {}), 500)
    return () => { on = false; clearTimeout(t) }
  }, [w, block, seg])
  const v = q.window_s && l.window_s !== q.window_s ? (own && own.w === w ? own.v[l.q] : undefined) : vals[l.q]
  const lim = l.value !== null && typeof l.value === 'object' && !Array.isArray(l.value) ? l.value : null
  const pick = (id: string) => {
    const n = c.quantities.find((x) => x.id === id)!
    const now = vals[id]?.values?.[0]
    onChange({ q: id, op: n.values ? 'eq' : 'ge', value: n.values ? (typeof now === 'string' ? now : n.values[0]) : null,
      ...(n.per ? { scope: l.scope ?? 'both' } : {}), ...(n.window_s ? { window_s: n.window_s } : {}), ...(n.hold && l.hold_s ? { hold_s: l.hold_s } : {}) })
  }
  const op = (o: SitLeaf['op']) => onChange({ ...l, op: o, value: o === 'between' ? (Array.isArray(l.value) ? l.value : [typeof l.value === 'number' ? l.value : null, null])
    : Array.isArray(l.value) ? l.value[0] : l.value })
  const n = (x: number | null, f: (x: number | null) => void, label: string) =>
    <input type="number" step="any" aria-label={label} value={x ?? ''} onChange={(e) => f(val(e.target.value))} />
  return (
    <div className={`sit-leaf ${r ? (r.ok ? 'yes' : 'no') : ''}`}>
      <fieldset disabled={disabled}>
        {q.per && <select aria-label="炉膛" value={l.scope} onChange={(e) => onChange({ ...l, scope: e.target.value as 'both' | 'any' })}>
          <option value="both">两炉膛</option><option value="any">任一炉膛</option></select>}
        {q.window_s && <label className="sit-hold">前 <input type="number" aria-label="统计时长（分钟）" step="any" min={c.window_range[0] / 60} max={c.window_range[1] / 60}
          value={l.window_s == null ? '' : +(l.window_s / 60).toFixed(3)} onChange={(e) => { const m = val(e.target.value); onChange({ ...l, window_s: m === null ? null : Math.round(m * 60) }) }} /> 分钟内</label>}
        <select aria-label="判定量" value={l.q} onChange={(e) => pick(e.target.value)}>
          {groups.map((g) => <optgroup key={g} label={g}>{c.quantities.filter((x) => x.group === g && (risk || !x.risk)).map((x) => <option key={x.id} value={x.id}>{x.label}</option>)}</optgroup>)}
        </select>
        {q.values ? <>
          <select aria-label="比较" value={l.op} onChange={(e) => onChange({ ...l, op: e.target.value as 'eq' | 'ne' })}><option value="eq">是</option><option value="ne">不是</option></select>
          <select aria-label="取值" value={String(l.value ?? '')} onChange={(e) => onChange({ ...l, value: e.target.value })}>{q.values.map((x) => <option key={x}>{x}</option>)}</select>
        </> : <>
          <select aria-label="比较" value={l.op} onChange={(e) => op(e.target.value as SitLeaf['op'])}>{OPS.map(([k, t]) => <option key={k} value={k}>{t}</option>)}</select>
          {l.op !== 'between' && Object.keys(q.limits).length > 0 &&
            <select aria-label="取值方式" value={lim?.limit ?? ''} onChange={(e) => onChange({ ...l, value: e.target.value ? { limit: e.target.value, offset: 0 } : null })}>
              <option value="">数值</option>{Object.entries(q.limits).map(([k, x]) => <option key={k} value={k}>{k}（{x}）</option>)}</select>}
          {Array.isArray(l.value) ? <>{n(l.value[0], (x) => onChange({ ...l, value: [x, (l.value as any)[1]] }), '下限')}～{n(l.value[1], (x) => onChange({ ...l, value: [(l.value as any)[0], x] }), '上限')}</>
            : lim ? <>＋{n(lim.offset, (x) => onChange({ ...l, value: { ...lim, offset: x ?? 0 } }), '加减')}</>
              : n(l.value as number | null, (x) => onChange({ ...l, value: x }), '数值')}
          {q.unit && <span className="muted">{q.unit}</span>}
        </>}
        {q.hold && <label className="sit-hold">持续 <input type="number" min={0} aria-label="持续秒数" placeholder="不要求" value={l.hold_s ?? ''}
          onChange={(e) => { const { hold_s: _, ...rest } = l; const s = val(e.target.value); onChange(s ? { ...rest, hold_s: s } : rest) }} /> 秒</label>}
        {!disabled && <button type="button" className="btn small sit-del" title="删除条件" onClick={() => onChange(null)}>删除</button>}
      </fieldset>
      <div className="sit-info">
        {q.window_s && <span>动作开始前这段时间内最高减最低；时长超过两轮间隔时，上一轮提量引起的波动也会算进去</span>}
        {q.note && <span>{q.label}：{q.note}</span>}
        {r && <b>{r.ok ? '✓' : '✕'} 本轮开始时 {show(r.values, q.unit)}</b>}
        {!r && v?.values && <span>本轮开始时 {show(v.values, q.unit)}</span>}
        {v?.ref && <span>参考轮 {v.ref[0]}～{v.ref[1]}{q.unit ? ` ${q.unit}` : ''}{' '}
          {!disabled && <button type="button" className="link" onClick={() => onChange({ ...l, op: 'between', value: padded(v.ref!) })}>填入</button>}</span>}
      </div>
    </div>
  )
}

function TrialView({ t, risk, links, block }: { t: SitTrial; risk?: boolean; links?: boolean; block: string }) {
  const hit = (x: SitHit[]) => x.filter((h) => h.hit).length
  const rows = (name: string, x: SitHit[]) => {
    const by = new Map<string, SitHit[]>()
    x.forEach((h) => by.set(h.batch, [...(by.get(h.batch) ?? []), h]))
    return [...by].map(([b, hs]) => (
      <div key={name + b} className="sit-row"><span className="muted">{name}</span> <b>{b}</b>{' '}
        {hs.map((h) => { const k = `chip small ${h.hit ? 'on' : ''}`; const s = `${h.hit ? '✓' : '✕'} 第 ${h.no} 轮`
          return links ? <Link key={h.no} className={k} to={`/batches/${b}?seg=${block}%23${h.no}`}>{s}</Link> : <span key={h.no} className={k}>{s}</span> })}</div>))
  }
  const short = [...t.reference, ...t.problem].filter((h) => h.short).length
  const [r, p] = [hit(t.reference), hit(t.problem)]
  return (
    <div className="sit-trial">
      {t.self && <p className={t.self.hit ? 'ok' : 'warn-text'}>{t.self.hit ? '✓ 本轮符合这些条件' : `△ 本轮开始时并不符合这些条件${risk ? '，这一轮不会触发提示' : '，这条经验不适用于它自己的来源'}`}</p>}
      <p><b>试算</b>　{risk
        ? <>问题轮命中 <b>{p}/{t.problem.length}</b>，参考轮误报 <b className={r ? 'warn-text' : ''}>{r}/{t.reference.length}</b></>
        : <>本阶段参考轮 <b>{r}/{t.reference.length}</b> 符合{t.problem.length > 0 && <>，问题轮 {p}/{t.problem.length} 符合</>}</>}
        <span className="muted">（按每轮开始前的历史数据判定）</span></p>
      {short > 0 && <p className="warn-text">△ 其中 {short} 轮在统计时长内的数据不够长或有坏点，波动算不出，这个条件按不符合处理</p>}
      {!t.reference.length && <p className="muted">还没有参考批次，确定批次用途后才能看出范围合不合适</p>}
      {t.reference.length + t.problem.length > 0 && <details><summary>看是哪些轮</summary>{rows('问题轮', t.problem)}{rows('参考轮', t.reference)}</details>}
    </div>
  )
}
