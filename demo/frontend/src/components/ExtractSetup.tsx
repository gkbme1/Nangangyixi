import { useEffect, useState } from 'react'
import { exp, type SetupRow, type SetupValue, type SetupView } from '../api'
import { EffectStandard } from './EffectStandard'
import { Help } from './Help'
import { ScopePanel } from './OpScope'
import { Pane, PaneTabs } from './Panes'
import { Modal } from './Review'

/** 提取设置：提取前先确定看哪些变量、看什么变化、统计哪些操作。只影响下一次提取。 */
const KEYS = ['layer', 'differ', 'event', 'ops_off'] as const
const same = (a: SetupValue, b: SetupValue) => a.swing_s === b.swing_s && KEYS.every((k) => [...a[k]].sort().join() === [...b[k]].sort().join())

export function ExtractSetup({ start = 'apply', block, version, onOpen, onClose, onSaved }: { start?: string; block?: string; version: number; onOpen: (id: string) => void; onClose: () => void; onSaved: (extract: boolean) => void }) {
  const [d, setD] = useState<SetupView | null>(null)
  const [v, setV] = useState<SetupValue | null>(null)
  const [min, setMin] = useState('')
  const [tab, setTab] = useState(start)
  const [note, setNote] = useState('')
  const [std, setStd] = useState(false)                  // 效果标准有没有未保存的修改
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState('')
  const show = (x: SetupValue) => { setV(x); setMin(String(x.swing_s / 60)) }
  useEffect(() => { exp.setup().then((x) => { setD(x); show(x.value) }).catch((e) => setErr(e instanceof Error ? e.message : String(e))) }, [])
  if (!d || !v) return <Modal wide title="提取设置" onClose={onClose}>{err ? <p className="error">{err}</p> : <p className="muted">载入中…</p>}</Modal>

  const flip = (k: typeof KEYS[number], id: string) => setV({ ...v, [k]: v[k].includes(id) ? v[k].filter((x) => x !== id) : [...v[k], id] })
  const tick = (k: 'layer' | 'differ' | 'event', id: string | undefined, label: string) => !id ? <span className="muted">—</span>
    : <input type="checkbox" aria-label={label} checked={v[k].includes(id)} onChange={() => flip(k, id)} />
  const cur: SetupValue = { ...v, swing_s: min.trim() === '' ? NaN : Math.round(+min * 60) }
  const dirty = !same(cur, d.value), isDefault = same(cur, d.defaults)
  const [lo, hi] = d.swing_range.map((x) => x / 60)
  const badMin = !(cur.swing_s >= d.swing_range[0] && cur.swing_s <= d.swing_range[1])
  const stop = std ? '“效果评价”有未保存的标准，请先保存' : badMin ? `“变化场景”里的波动时长应在 ${lo}～${hi} 分钟之间` : !v.event.length ? '“事件触发”至少选一个变量' : !v.differ.length ? '“适用工况”的“对比差异”至少选一个变量' : ''
  const save = async (extract: boolean) => {
    setBusy(true); setErr('')
    try { if (dirty) { if (isDefault) await exp.resetSetup(); else await exp.saveSetup(cur) } onSaved(extract); onClose() } catch (e) { setErr(e instanceof Error ? e.message : String(e)); setBusy(false) }
  }
  const matrix = (k: 'differ' | 'event', rows: SetupRow[]) => rows.map((r) => <tr key={r.id}><td>{r.label}{r.unit && <small className="muted"> {r.unit}</small>}</td>
    {k === 'differ' && <td className="tick"><span className="muted">—</span></td>}
    {d.forms.map((f) => <td key={f.id} className="tick">{tick(k, r.cells[f.id], `${r.label} ${f.name}`)}</td>)}</tr>)
  const inUse = (f: string) => d.watch.filter((r) => r.cells[f] && v.event.includes(r.cells[f])).map((r) => r.label)

  return <Modal wide title="提取设置" onClose={onClose}>
    <div className="setup">
    <PaneTabs tab={tab} onTab={setTab} tabs={[{ id: 'apply', label: '适用工况' }, { id: 'change', label: '变化场景' }, { id: 'ops', label: '操作变量' }, { id: 'event', label: '事件触发' }, { id: 'scope', label: '作用范围' }, { id: 'effect', label: '效果评价' }]} />
    <Pane on={tab === 'apply'}>
      <p>用哪些变量说明经验在什么工况下适用。<Help><b>分开统计</b>：不同取值各出一条经验。热值以外的，每个取值至少 {d.layer_min_batches} 个批次才分。<br /><b>对比差异</b>：同一阶段做法不同时，比较操作开始前的这些变量，看差在哪里。<br />压力、氧含量这类连续变化的量，事先不知道以多少为界，不能直接分开统计。{d.acted.join('、')}是操作的结果，不当作工况。</Help></p>
      <table className="grid setup-grid"><thead><tr><th rowSpan={2}>变量</th><th rowSpan={2} className="tick">分开统计</th><th colSpan={d.forms.length}>对比差异</th></tr>
        <tr>{d.forms.map((f) => <th key={f.id}>{f.id === 'level' ? '数值' : f.name}</th>)}</tr></thead>
        <tbody>{d.cats.map((r) => <tr key={r.id}><td>{r.label}</td><td className="tick">{tick('layer', r.layer, `${r.label} 分开统计`)}</td>
          {d.forms.map((f) => <td key={f.id} className="tick">{tick('differ', r.cells[f.id], `${r.label} 对比`)}</td>)}</tr>)}
          {matrix('differ', d.signals)}</tbody></table>
      {!v.layer.includes('hv_level') && <p className="warn-text">△ 不按热值分开后，高、低热值的燃料跟进比例会混在一起统计。</p>}
    </Pane>
    <Pane on={tab === 'change'}>
      <p>一个变量怎么变才算数。<Help>每个变量看哪几种，在“事件触发”和“适用工况”里勾选。界限不用先填：系统比较“做了”和“没做”时的数值，从历史中找。联锁和规程限值在本体里，不在这里改。已保存的条件仍按原来的时长。</Help></p>
      <table className="grid"><thead><tr><th>场景</th><th>怎么算</th><th>事件触发里正在看</th></tr></thead><tbody>
        {d.forms.map((f) => <tr key={f.id}><th>{f.name}</th><td>{f.id === 'swing' ? <>最近 <input type="number" className="setup-min" aria-label="波动统计时长（分钟）" min={lo} max={hi} step="any" value={min} onChange={(e) => setMin(e.target.value)} /> 分钟内最高减最低</> : f.how}</td>
          <td>{inUse(f.id).join('、') || <span className="muted">没有勾选</span>}</td></tr>)}
        <tr><th>持续</th><td>条件成立后保持多久</td><td className="muted">提取后在经验的触发条件里填</td></tr></tbody></table>
      {badMin && <p className="error">波动时长应在 {lo}～{hi} 分钟之间</p>}
    </Pane>
    <Pane on={tab === 'ops'}>
      <p>统计哪些操作。去掉后，它的待确认经验也会删掉。</p>
      <table className="grid setup-grid"><thead><tr><th className="tick">统计</th><th>操作</th><th>对象</th><th className="num">历史记录</th><th className="num">批次</th></tr></thead>
        <tbody>{d.ops.map((o) => <tr key={o.id}><td className="tick"><input type="checkbox" aria-label={`统计 ${o.label}`} disabled={o.locked} checked={!v.ops_off.includes(o.id)} onChange={() => flip('ops_off', o.id)} /></td>
          <td>{o.label}{o.locked && <small className="muted"> 每轮的主导动作，必须统计</small>}</td><td>{o.loop}</td><td className="num">{o.times} 条</td><td className="num">{o.batches}</td></tr>)}</tbody></table>
      {d.other.times > 0 && <p className="muted">另有 {d.other.times} 条记录不统计。<Help>位号 {d.other.names.join('、')}{d.other.kinds > d.other.names.length ? '等' : ''}没有归到上面的操作。要纳入，需要先在本体里定义这种操作。</Help></p>}
    </Pane>
    <Pane on={tab === 'event'}>
      <p>判断“为什么在这一轮做”时看哪些变量。<Help>只用于事件级操作，例如风门微调。系统在同一批次内比较“做了”和“没做”之前的状态。{d.position.join('、')}只说明操作发生在哪里，不当作原因。{d.guard.join('、')}和联锁只作安全边界。{d.unrecorded.join('、')}没有位号，只能由专家补充。</Help></p>
      <table className="grid setup-grid"><thead><tr><th>变量</th>{d.forms.map((f) => <th key={f.id} className="tick" title={f.how}>{f.name}</th>)}</tr></thead><tbody>{matrix('event', d.watch)}</tbody></table>
      <p className="muted">已选 {v.event.length} 项。勾得越多越容易碰巧对上，只勾工艺上说得通的。</p>
    </Pane>
    <Pane on={tab === 'scope'}>{note && <p className="ok">{note}</p>}<ScopePanel version={version} onOpen={onOpen} onChanged={setNote} /></Pane>
    <Pane on={tab === 'effect'}><EffectStandard block={block} onDirty={setStd} /></Pane>
    {tab !== 'effect' && err && <p className="error">{err}</p>}
    {tab !== 'effect' && <div className="toolbar small setup-acts">
      <button className="btn primary" disabled={busy || !!stop} title={stop} onClick={() => save(true)}>{dirty ? '保存并重新提取' : '重新提取'}</button>
      <button className="btn" disabled={busy || !!stop || !dirty} title={stop} onClick={() => save(false)}>只保存</button>
      <button className="btn" disabled={busy || isDefault} onClick={() => show(d.defaults)}>恢复默认</button>
      <span className="muted">{stop ? <span className="warn-text">△ {stop}</span> : dirty ? '有未保存的修改' : d.changed ? `${d.by ?? ''} 改于 ${(d.at ?? '').replace('T', ' ')}` : '当前是默认设置'}</span>
    </div>}</div>
  </Modal>
}
