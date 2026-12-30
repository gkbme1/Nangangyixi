import { useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { exp, type StageDrafts, type BriefBatch, type Diagnosis } from '../api'
import { human, stepName, stepNo } from '../lib/steps'
import { EffectCompare } from './EffectCompare'
import { KIND } from './Evidence'
import { Modal } from './Review'

/** 本阶段综合分析：程序算四份底稿，AI（可选）看底稿给建议，专家在经验详情里处理。这里没有任何直接改经验的按钮。 */
const TABS = [['overlap', '经验重叠与冲突'], ['batch', '全批次对照'], ['effect', '效果对比'], ['factor', '变量检验'], ['gap', '证据缺口'], ['ai', 'AI 综合诊断']] as const
const REL: Record<string, [string, string]> = { order: ['顺序相反', 'mid'], amount: ['幅度不一致', 'mid'], same: ['实质重复', 'mid'], merge: ['可考虑合并', 'mid'], repeat: ['重复提示', 'mid'], risk: ['碰到风险界限', 'bad'] }
const FLAG: Record<string, [string, string]> = { stable: ['稳定差异', 'ok'], maybe: ['可能有关', 'mid'], chance: ['很可能碰巧', ''], weak: ['分不开', ''], few: ['批次太少', ''] }
const VERDICT: Record<string, [string, string]> = { stable: ['找到稳定差异', 'ok'], maybe: ['可能有关', 'mid'], none: ['工况看不出原因', ''], few: ['批次太少', ''] }
const STATUS: Record<string, string> = { draft: '草稿', confirmed: '已确认', published: '已发布' }
const BASIC = ['hv_value', 'feed_type', 'charge_type', 'other_furnace', 'feed_p', 'fg_p', 'cot_swing']
const pct = (x: number) => (x < 0.01 ? '<1%' : `${Math.round(x * 100)}%`)
const result = (r: BriefBatch) => [r.trip && '停车', r.rework && `返工 ${r.rework} 轮`, r.over && `过量 ${r.over} 轮`, r.under && `不足 ${r.under} 轮`].filter(Boolean).join('，') || '正常'
const curves = (block: string, ids: string[]) => `/compare?block=${block}&batches=${ids.slice(0, 8).join(',')}`

export function StageBrief({ block, start, onOpen, onClose, onStandard }: { block: string; start: 'overlap' | 'ai' | 'effect'; onStandard?: () => void; onOpen: (id: string) => void; onClose: () => void }) {
  const [d, setD] = useState<StageDrafts | null>(null)
  const [ai, setAi] = useState<Diagnosis | null>(null)
  const [tab, setTab] = useState<(typeof TABS)[number][0]>(start)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState('')
  useEffect(() => { exp.brief(block).then((x) => { setD(x); setAi(x.diagnosis) }).catch((e) => setErr(e instanceof Error ? e.message : String(e))) }, [block])
  const ask = async () => { setBusy(true); setErr(''); try { setAi(await exp.diagnose(block)) } catch (e) { setErr(e instanceof Error ? e.message : String(e)) } finally { setBusy(false) } }
  // 从“AI 综合诊断”按钮进来：已开启且还没有结果时直接开始；有结果就先看结果，不重复发送
  const auto = useRef(start === 'ai')
  useEffect(() => { if (d && auto.current) { auto.current = false; if (d.ai.enabled && d.ai.share_stage && !d.diagnosis) ask() } }, [d]) // eslint-disable-line react-hooks/exhaustive-deps
  const n: Record<string, number | null> = d ? { overlap: d.overlaps.rows.length, batch: d.batches.length, effect: null, factor: d.factors.length, gap: null, ai: null } : {}

  return <Modal wide title={`本阶段综合分析：步序 ${stepNo(block)} ${stepName(block)}`} onClose={onClose}>
    <div className="stage-brief">
      <p className="muted">前五页由程序统计，不依赖 AI。结论只供参考，不会改动经验；点经验编号，到它的详情里确认、驳回、拆分或定级。</p>
      <div className="tabs">{TABS.map(([k, l]) => <button key={k} data-tab={k} className={`chip ${tab === k ? 'on' : ''}`} aria-pressed={tab === k} onClick={() => setTab(k)}>{l}{n[k] != null && <small className="muted"> {n[k]}</small>}</button>)}</div>
      {err && <p className="error">{err}</p>}
      {!d && !err && <p className="muted">正在统计本阶段的全部批次和经验…</p>}
      {d && tab === 'overlap' && <Overlap d={d} onOpen={onOpen} />}
      {d && tab === 'batch' && <Batches d={d} onOpen={onOpen} />}
      {d && tab === 'effect' && <EffectCompare block={block} onOpen={onOpen} onStandard={onStandard} />}
      {d && tab === 'factor' && <Factors d={d} />}
      {d && tab === 'gap' && <Gaps d={d} onOpen={onOpen} />}
      {d && tab === 'ai' && <Ai d={d} r={ai} busy={busy} ask={ask} onOpen={onOpen} />}
    </div>
  </Modal>
}

const Id = ({ id, onOpen }: { id: string; onOpen: (id: string) => void }) => <button className="link" onClick={() => onOpen(id)}>{id}</button>
const Ids = ({ ids, onOpen }: { ids: string[]; onOpen: (id: string) => void }) => <>{ids.map((i, k) => <span key={i}>{k > 0 && '、'}<Id id={i} onOpen={onOpen} /></span>)}</>

function Overlap({ d, onOpen }: { d: StageDrafts; onOpen: (id: string) => void }) {
  const { rows, apart, compared } = d.overlaps
  return <>
    {!rows.length ? <p>本阶段的经验之间没有重叠或矛盾。</p> :
      <table className="grid wrap"><thead><tr><th>两条经验</th><th>问题</th><th>说明</th></tr></thead>
        <tbody>{rows.map((o) => <tr key={o.items.join() + o.kind}><td className="nowrap"><Id id={o.items[0]} onOpen={onOpen} /><br /><Id id={o.items[1]} onOpen={onOpen} /></td>
          <td className="nowrap"><span className={`tag v-${REL[o.kind][1]}`}>{REL[o.kind][0]}</span></td><td>{human(o.text)}</td></tr>)}</tbody></table>}
    <p className="muted">比较了 {compared} 条单轮做法，以及风险、动态判断和操作时机。{apart.length > 0 && `另有 ${apart.length} 对做法的条件不会同时成立，不算重叠。`}“同时满足”按参考批次的历史轮逐轮试算。</p>
  </>
}

function Batches({ d, onOpen }: { d: StageDrafts; onOpen: (id: string) => void }) {
  const [all, setAll] = useState(false)
  const [sel, setSel] = useState(() => { const bad = d.batches.filter((r) => r.problem).slice(0, 4); return [...bad, ...d.batches.filter((r) => !r.problem).slice(0, 6 - bad.length)].map((r) => r.id) })
  const vars = d.vars.filter((v) => all || BASIC.includes(v.id))
  const m = d.amount
  return <>
    <div className="toolbar small">
      <label className="check"><input type="checkbox" checked={all} onChange={(e) => setAll(e.target.checked)} /> 显示全部初始工况</label><span className="spacer" />
      {sel.length > 0 && <Link className="btn small" to={curves(d.block, sel)}>对比所选 {sel.length} 个批次的曲线</Link>}
    </div>
    <div className="scroll-x"><table className="grid"><thead><tr><th /><th>批次</th><th>本阶段结果</th><th>做法顺序</th><th className="num" title={`批次内各轮的中位数，单位 ${m.unit}`}>{m.name}</th><th className="num">单轮最大</th><th className="num">COT 跌幅 ℃</th><th className="num">回稳 min</th><th className="num">轮数</th>
      {vars.map((v) => <th key={v.id} className="sep">{v.label}{v.unit && ` ${v.unit}`}</th>)}<th>用到它的经验</th></tr></thead>
      <tbody>{d.batches.map((r) => <tr key={r.id} className={r.problem ? 'bad' : ''}>
        <td><input type="checkbox" aria-label={`选择 ${r.id}`} checked={sel.includes(r.id)} disabled={!sel.includes(r.id) && sel.length >= 8} onChange={() => setSel(sel.includes(r.id) ? sel.filter((x) => x !== r.id) : [...sel, r.id])} /></td>
        <td><Link to={`/batches/${r.id}?seg=${encodeURIComponent(`${d.block}#1`)}`}>{r.id}</Link>{r.usage === 'abnormal' && <span className="tag v-bad">异常批次</span>}</td>
        <td>{result(r)}</td><td>{r.order || '—'}{r.mixed && <span className="muted" title="各轮顺序不完全相同，这里是最多的一种">（不一）</span>}</td>
        <td className="num">{r.amount ?? '—'}</td><td className="num">{r.amount_max}</td><td className="num">{r.cot_drop_max ?? '—'}</td><td className="num">{r.settle_min ?? '—'}</td><td className="num">{r.rounds}</td>
        {vars.map((v) => <td key={v.id} className="sep">{r.state[v.id] ?? '未记录'}</td>)}
        <td>{r.items.length ? <Ids ids={r.items} onOpen={onOpen} /> : '—'}</td></tr>)}</tbody></table></div>
    <p className="muted">初始工况取本阶段第一轮操作开始之前；COT 跌幅取各轮最大，回稳取中位数。结果只看本阶段：别的阶段出问题的批次，这里仍可能是“正常”。</p>
  </>
}

function Factors({ d }: { d: StageDrafts }) {
  if (!d.factors.length) return <p>各批次做法一致，也没有出过问题的批次，没有可比较的差别。</p>
  return <>
    {d.factors.map((f) => { const main = f.rows.filter((r) => r.flag !== 'weak'), rest = f.rows.filter((r) => r.flag === 'weak')
      const line = (r: StageDrafts['factors'][0]['rows'][0]) => <tr key={r.var}><td>{r.label}{r.unit && ` ${r.unit}`}{r.used && <span className="tag">已是条件</span>}</td><td>{r.a}</td><td>{r.b}</td><td className="num">{r.strength}</td><td className="num">{pct(r.chance)}</td><td><span className={`tag v-${FLAG[r.flag][1]}`}>{FLAG[r.flag][0]}</span></td></tr>
      const head = <thead><tr><th>工况</th>{f.groups.map((g) => <th key={g.name}>{g.name}</th>)}<th className="num">区分度</th><th className="num">碰巧的可能</th><th>判断</th></tr></thead>
      return <div key={f.kind} className="diff" data-kind={f.kind}>
        <div className="toolbar small"><b>{f.title}</b> <span className={`tag v-${VERDICT[f.verdict][1]}`}>{VERDICT[f.verdict][0]}</span>
          <span className="muted">{f.groups.map((g) => `${g.name} ${g.batches.length} 个批次`).join('；')}</span><span className="spacer" />
          <Link className="btn small" to={curves(d.block, f.groups.flatMap((g) => g.batches.slice(0, 4)))}>对比曲线</Link></div>
        <p>{f.text}</p>
        {main.length > 0 && <table className="grid wrap">{head}<tbody>{main.map(line)}</tbody></table>}
        {rest.length > 0 && <details><summary>分不开两组的工况（{rest.length} 项）</summary><table className="grid wrap">{head}<tbody>{rest.map(line)}</tbody></table></details>}
      </div> })}
    <p className="muted">区分度 1 为完全分开，0.5 为看不出。“碰巧的可能”指把批次随便分成两组，也有变量能分得这么开的机会。相关不等于因果。</p>
  </>
}

function Gaps({ d, onOpen }: { d: StageDrafts; onOpen: (id: string) => void }) {
  const g = d.gaps
  return <>
    <table className="grid wrap"><thead><tr><th>工况</th><th>参考批次里的样本</th></tr></thead><tbody>
      {g.dims.map((x) => <tr key={x.label}><td>{x.label}</td><td>{x.values.map((v) => <span key={v.value} className={`tag ${v.short ? 'v-mid' : ''}`} title={v.short ? `少于 ${g.min_batches} 个批次，不足以归纳` : ''}>{v.value}：{v.batches ? `${v.batches} 个批次` : '没有样本'}</span>)}</td></tr>)}
      {g.same.length > 0 && <tr><td>各批次都一样</td><td>{g.same.join('、')}。看不出它们有没有影响。</td></tr>}
      {g.lost.length > 0 && <tr><td>部分批次没有数据</td><td>{g.lost.join('、')}</td></tr>}
      <tr><td>系统没有记录</td><td>{g.unrecorded.join('、')}。历史数据里查不到，只能现场核实。</td></tr>
    </tbody></table>
    {g.ranges.length > 0 && <details><summary>历史只覆盖到的数值范围（{g.ranges.length} 项）</summary><table className="grid"><tbody>{g.ranges.map((r) => <tr key={r.label}><td>{r.label}</td><td>{r.min}～{r.max} {r.unit}</td></tr>)}</tbody></table></details>}
    {g.questions.length > 0 && <details><summary>各条经验还没答复的问题（{g.questions.length} 个）</summary><ul>{g.questions.map((q) => <li key={q.text}>{human(q.text)} <small><Ids ids={q.items} onOpen={onOpen} /></small></li>)}</ul></details>}
  </>
}

function Ai({ d, r, busy, ask, onOpen }: { d: StageDrafts; r: Diagnosis | null; busy: boolean; ask: () => void; onOpen: (id: string) => void }) {
  const on = d.ai.enabled && d.ai.share_stage
  const st = (id: string) => { const i = d.items.find((x) => x.id === id); return i && `${STATUS[i.status] ?? i.status}${i.type === 'Experience' ? ` · 现为${i.level}${i.level_set ? '' : '（系统初值）'}` : ` · ${KIND[i.type]}`}` }
  return <>
    {!on ? <p className="muted">AI 综合诊断没有开启。在右上角“AI 设置”里接入 AI，并勾选“允许 AI 做阶段综合诊断”后可用。前四页不受影响。</p>
      : <div className="toolbar small"><button className="btn primary" disabled={busy} onClick={ask}>{r ? '重新诊断' : '开始诊断'}</button>
        <span className="muted">{busy ? 'AI 正在通看四份底稿，可能要几分钟。关掉窗口也会继续，回来能看到结果。' : `只把四份底稿发给 ${d.ai.host}，批次和经验用代号；不发位号、曲线、日志和手工填写的文字。`}</span></div>}
    {r && <div className="ai-read diagnosis">
      <p><b>阶段结论（待专家审阅）</b> <small className="muted">{r.model} 生成于 {r.ts.replace('T', ' ')}，仅供参考</small></p>
      {r.stale && <p className="warn-text">△ 诊断之后经验或批次有变化，请重新诊断后再参考。</p>}
      {r.overall && <p>{human(r.overall)}</p>}
      {r.overlaps.length > 0 && <><b className="distill-sub">重叠与冗余</b><ul>{r.overlaps.map((o, i) => <li key={i}><Ids ids={o.items} onOpen={onOpen} />：<b>建议{o.name}</b>{o.keep && <>，留 <Id id={o.keep} onOpen={onOpen} /></>}。{human(o.reason)}{o.warn && <div className="warn-text">△ {o.warn}</div>}</li>)}</ul></>}
      {r.causes.length > 0 && <><b className="distill-sub">可能的根因</b><ul>{r.causes.map((c, i) => <li key={i}><b>{c.name}</b>：{human(c.text)}
        {c.tests.length > 0 && <div className="muted">程序检验：{c.tests.map((t) => `${t.var}${FLAG[t.flag][0]}（区分度 ${t.strength}，碰巧的可能 ${pct(t.chance)}）`).join('；')}</div>}{c.warn && <div className="warn-text">△ {c.warn}</div>}</li>)}</ul></>}
      {r.levels.length > 0 && <><b className="distill-sub">整理建议</b><table className="grid wrap"><thead><tr><th>经验</th><th>现状</th><th>建议</th><th>理由</th><th /></tr></thead>
        <tbody>{r.levels.map((l) => <tr key={l.item}><td className="nowrap">{l.item}</td><td>{st(l.item)}</td><td className="nowrap"><b>{l.level}</b></td><td>{human(l.reason)}</td><td><button className="btn small" onClick={() => onOpen(l.item)}>去处理</button></td></tr>)}</tbody></table></>}
      {r.checks.length > 0 && <><b className="distill-sub">待核实</b><ul>{r.checks.map((x) => <li key={x}>{human(x)}</li>)}</ul></>}
      {r.unknown.length > 0 && <p className="warn-text">△ 其中的数值 {r.unknown.join('、')} 不在底稿里，请不要采用。</p>}
      {r.dropped > 0 && <p className="muted">有 {r.dropped} 条内容指向不存在的经验或格式不对，已去掉。</p>}
    </div>}
  </>
}
