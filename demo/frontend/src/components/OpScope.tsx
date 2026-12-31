import { Loading } from './Loading'
import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { exp, type Assess, type CardRow, type ExpItem, type OpScopes } from '../api'
import { human, roundLabel, stepLabel } from '../lib/steps'
import { Questions, ResponseTable } from './Evidence'
import { Help } from './Help'
import { headline } from '../lib/exp'
import { Basis, Brief, Heed, Pane, PaneTabs } from './Panes'
import { SituationEditor } from './Situation'

/** 操作的作用范围（阶段级 / 单轮级 / 事件级）、变量清单、11 项输出、阶段级与事件级操作的详情。 */
export const SCOPES = ['阶段级', '单轮级', '事件级']
const CLS: Record<string, string> = { 阶段级: 'stage', 单轮级: 'round', 事件级: 'event' }
export const ScopeTag = ({ v }: { v?: string }) => v ? <span className={`tag scope-${CLS[v]}`}>{v}</span> : null

export const Card11 = ({ rows }: { rows?: CardRow[] }) => rows?.length ? <table className="grid card11"><tbody>
  {rows.map((r) => <tr key={r.label}><th>{r.label}</th><td>{human(r.text)}</td></tr>)}</tbody></table> : null

export function ScopePanel({ version, onOpen, onChanged }: { version: number; onOpen: (id: string) => void; onChanged: (m: string) => void }) {
  const [d, setD] = useState<OpScopes | null>(null)
  const [err, setErr] = useState('')
  const load = () => exp.ops().then(setD).catch((e) => setErr(e instanceof Error ? e.message : String(e)))
  useEffect(() => { load() }, [version]) // eslint-disable-line react-hooks/exhaustive-deps
  const set = async (key: string, name: string, v: string | null) => {
    try { setErr(''); await exp.setScope(key, v); await load(); onChanged(`“${name}”的作用范围已改，重新提取后生效。`) } catch (e) { setErr(e instanceof Error ? e.message : String(e)) }
  }
  if (err && !d) return <p className="error">{err}</p>
  if (!d) return <Loading>正在统计每种操作…</Loading>
  if (!d.rows.length) return <p className="muted">没有参考批次的操作记录。请先到“历史批次”确定参考批次。</p>
  return <>
    <p>每种操作按哪种范围总结。系统已初判，专家可以改。<Help>系统按出现比例、次数和位置初判。日志里的先后顺序只说明操作发生在哪里，不能证明为什么操作。</Help></p>
    <table className="grid scope-table"><thead><tr><th>操作</th><th>发生阶段</th><th>作用范围</th><th>依据</th><th className="num">每批次次数</th><th className="num">批次</th><th>触发条件</th><th>对应条目</th></tr></thead>
      <tbody>{d.rows.map((r) => <tr key={r.key + r.leading}>
        <td><b>{r.name}</b></td><td>{r.stages.map(stepLabel).join('、')}</td>
        <td>{r.leading ? <ScopeTag v={r.scope} /> : <select aria-label={`${r.name} 作用范围`} value={r.scope} onChange={(e) => set(r.key, r.name, e.target.value === r.suggest ? null : e.target.value)}>
          {d.scopes.filter((s) => s !== '单轮级' || r.key.endsWith(':loop')).map((s) => <option key={s}>{s}</option>)}</select>}
          {r.scope_by && <div className="muted">{r.scope_by} 改，初判 {r.suggest}</div>}</td>
        <td>{r.why}{r.near && <div className="warn-text">△ 接近分界，请专家复核</div>}</td>
        <td className="num">{r.per_batch.min === r.per_batch.max ? r.per_batch.min : `${r.per_batch.min}～${r.per_batch.max}`}</td><td className="num">{r.batches}/{r.of_batches}</td>
        <td>{r.scope === '事件级' ? (r.state === '待分析' ? <span className="warn-text">待分析</span> : '各批次都对得上') : '—'}</td>
        <td>{r.item ? <button className="link" onClick={() => onOpen(r.item!)}>{r.item}</button> : <span className="muted">写在单轮做法里</span>}</td></tr>)}</tbody></table>
    {err && <p className="error">{err}</p>}
    <details><summary>变量清单：看哪些变量、各作什么用</summary>
      <table className="grid"><thead><tr><th>分组</th><th>变量</th><th>用途</th></tr></thead>
        <tbody>{d.groups.map((g) => <tr key={g.id}><th>{g.name}</th><td>{g.variables.map((v) => v.label).join('、')}{g.id === 'guard' && '、联锁与规程限值'}</td><td>{g.note}</td></tr>)}
          <tr><th>没有位号</th><td>{d.unrecorded.join('、')}</td><td>历史数据里找不到，只能由专家补充</td></tr></tbody></table>
</details>
  </>
}

const NAMES = { 触发条件: '什么时候做', 操作动作: '怎么做', 执行频次: '做几次' }
const at = (batch: string, code: string) => `/batches/${batch}?seg=${encodeURIComponent(code)}`

export function OpDetail({ tab, onTab, item, rate, onChanged, setErr }: { tab: string; onTab: (t: string) => void; item: ExpItem; rate?: Assess; onChanged: () => void; setErr: (s: string) => void }) {
  const a = item.attrs, op = rate?.op, w = a.where!
  const event = a.op_scope === '事件级', fact = item.status === 'fact'
  const editable = ['draft', 'confirmed', 'fact'].includes(item.status)
  const [sit, setSit] = useState(item.situation ?? null)
  const [text, setText] = useState(a.text ?? '')
  const sitDirty = JSON.stringify(sit) !== JSON.stringify(item.situation ?? null)
  const dirty = sitDirty || text !== (a.text ?? '')
  const act = async (f: () => Promise<unknown>) => { try { setErr(''); await f(); onChanged() } catch (e) { setErr(e instanceof Error ? e.message : String(e)) } }
  const save = () => act(() => exp.edit(item.id, { ...(sitDirty ? { situation: sit } : {}), ...(text !== (a.text ?? '') ? { text } : {}) }))
  const rng = (s?: { min: number; max: number } | null, u = '') => !s ? '—' : s.min === s.max ? `${s.min}${u}` : `${s.min}～${s.max}${u}`
  const at0 = tab === 'proof' ? tab : 'how'
  const row = (l: string) => { const t = rate?.card?.find((r) => r.label === l)?.text; return t ? human(t) : l === '触发条件' ? item.situation_text : '统计中…' }
  return <div>
    <div className="exp-head"><h3>{headline(item)}</h3><span className={`st st-${item.status}`}>{fact ? '历史操作事实' : { draft: '待确认', confirmed: '已确认', published: '已发布', rejected: '已驳回' }[item.status] ?? item.status}</span><ScopeTag v={a.op_scope} /><small className="exp-id">{item.id}</small></div>
    {fact && <p className="warn-text">△ 没有找到稳定的触发条件，只作记录，不会发布。专家补充条件后才能当作经验。</p>}
    {op?.stale && <p className="warn-text">△ 作用范围或参考批次已经改变，请重新提取。</p>}
    <PaneTabs tabs={[{ id: 'how', label: '做法' }, { id: 'proof', label: '依据' }]} tab={at0} onTab={onTab} />
    <Pane on={at0 === 'how'}>
      <Brief rows={[...(['触发条件', '操作动作', '执行频次'] as const).map((l): [string, React.ReactNode] => [NAMES[l], row(l)]), ['适用阶段', (a.stages ?? [a.bind_to]).map(stepLabel).join('、')], ['依据', <Basis item={item} rate={rate} onTab={onTab} />]]} />
      <Heed rate={rate} extra={[op?.fit && op.fit.not_hit > 0 && <>没做这项操作的 {op.fit.not} 轮里，有 {op.fit.not_hit} 轮条件也成立，在线可能多提示。</>]} />
      {rate && <Questions id={item.id} qs={rate.questions} onSaved={onChanged} setErr={setErr} />}
    <details className="exp-edit"><summary>{editable ? '修改触发条件和文字' : '查看触发条件和文字'}</summary>
    <div className="section"><div className="section-title">触发条件 {a.trigger_state === '稳定条件' ? <span className="src">历史统计</span> : a.trigger_state === '专家给定' ? <span className="src expert">专家给定</span> : <span className="tag warn-tag">待分析</span>}</div>
      {!event && <p className="muted">阶段级操作进入本步后提示，可以不填条件；填了就要条件成立才提示。</p>}
      <SituationEditor value={sit} onChange={setSit} disabled={!editable} block={a.bind_to} aux />
    </div>
    <div className="section"><div className="section-title">文字 <Help>改触发条件后会自动重写。</Help></div><textarea rows={3} value={text} disabled={!editable} onChange={(e) => setText(e.target.value)} /></div>
    </details>
    </Pane>
    <Pane on={at0 === 'proof'}>
      {rate && <p className="muted">{rate.why.join('；')}{a.confirmed_by && ` · 确认人 ${a.confirmed_by}`}</p>}
    <div className="section"><div className="section-title">证据批次</div>
      {a.evidence.map((e) => <div key={e.batch} className="rel-row"><b>{e.batch}</b> {[...new Set((e.at ?? []).map((x) => x.code))].map((c) => <Link key={c} className="chip small" to={at(e.batch, c)}>{roundLabel(c)}</Link>)}</div>)}</div>
    <div className="section"><div className="section-title">历史上在哪里做 <Help>只说明在哪里做过，不说明为什么。</Help></div>
      <div className="kvs">
        <span><small className="muted">次数分布</small> {Object.entries(w.stages).map(([s, n]) => `${stepLabel(s)} ${n} 次`).join('，')}</span>
        {w.between !== null && <span><small className="muted">轮内 / 两轮之间</small> {w.in_round} / {w.between} 次</span>}
        {w.round_no && <span><small className="muted">出现在第几轮</small> {rng(w.round_no)}</span>}
        <span><small className="muted">负荷</small> {rng(w.load, '%')}</span>
        {w.after_main_s ? <span><small className="muted">距上一次提量或燃料动作</small> {rng(w.after_main_s, ' s')}</span> : <span><small className="muted">进入本步后</small> {rng(w.into_s, ' s')}</span>}
      </div></div>
    {op && !sitDirty && (op.fit || op.compare.length > 0) && <div className="section"><div className="section-title">触发条件的检验</div>
      {op?.fit && !sitDirty && <><p>放回历史：{op.fit.did_ok}/{op.fit.did} 次操作前条件成立；没做的 {op.fit.not} 轮里，有 {op.fit.not_hit} 轮条件也成立。</p>
        <details><summary>按批次看</summary><table className="grid"><thead><tr><th>批次</th><th className="num">做了，条件成立</th><th className="num">没做，条件也成立</th></tr></thead>
          <tbody>{Object.entries(op.fit.by_batch).map(([b, x]) => <tr key={b}><td>{b}</td><td className="num">{x[0]}/{x[1]}</td><td className="num">{x[2]}/{x[3]}</td></tr>)}</tbody></table></details></>}
      {!!op?.compare.length && <><b className="distill-sub">各变量的对比 <Help>同一批次内比较“做了”和“没做”。区分度 1 为完全分开，0.5 看不出差别。</Help></b>
        <table className="grid"><thead><tr><th>变量</th><th className="num">做了（中位数）</th><th className="num">没做（中位数）</th><th className="num">区分度</th><th className="num">对得上的批次</th><th>结论</th></tr></thead>
          <tbody>{op.compare.map((c) => <tr key={c.var} className={c.ok ? 'best' : ''}><td>{c.label}</td><td className="num">{c.did.median} {c.unit}</td><td className="num">{c.not.median} {c.unit}</td><td className="num">{c.auc.toFixed(2)}</td><td className="num">{c.batches_ok}/{c.batches}</td>
            <td>{c.ok ? '稳定' : c.use === 'progress' ? <span className="muted">只说明位置，不当作原因</span> : <span className="muted">不稳定</span>}</td></tr>)}</tbody></table></>}
    </div>}
    {rate && Object.keys(rate.response.stats).length > 0 && <div className="section"><div className="section-title">操作后约 1 分钟的变化 <Help>同一时间还有提量、燃料在起作用，变化不能全部归到这项操作。</Help></div><ResponseTable r={rate.response} /></div>}
    {rate?.card && <details className="section"><summary>全部 11 项汇总</summary><Card11 rows={rate.card} /></details>}
    </Pane>
    <div className="toolbar exp-acts">
      {dirty && editable && <button className="btn" onClick={save}>保存修改</button>}
      {item.status === 'draft' && <button className="btn primary" disabled={dirty} onClick={() => act(() => exp.status(item.id, 'confirmed'))}>确认</button>}
      {item.status === 'confirmed' && <button className="btn" onClick={() => act(() => exp.status(item.id, 'draft'))}>退回待确认</button>}
      {!fact && item.status !== 'rejected' && <button className="btn" onClick={() => act(() => exp.status(item.id, 'rejected'))}>{item.status === 'published' ? '撤回（下次发布生效）' : '驳回'}</button>}
      {item.status === 'rejected' && <button className="btn" onClick={() => act(() => exp.status(item.id, 'draft'))}>恢复</button>}
      {dirty && <span className="muted">有未保存的修改</span>}
    </div>
  </div>
}
