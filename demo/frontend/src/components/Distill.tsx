import { useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { distill, exp, offline, USAGE_TEXT, type Prescreen, type Review, type DistillResult, type DistillReview, type DistillRule, type DistillSummary, type CaseSupport, type ExpItem, type Segment } from '../api'
import { roundLabel } from '../lib/steps'
import { SYMBOL_TEXT } from '../lib/useNav'
import { PARAM } from '../pages/Experiences'
import { useConn } from '../lib/conn'
import { AiDialog } from './AiSettings'
import { Modal } from './Review'
import { SituationEditor } from './Situation'

const num = (v: number | null | undefined) => (v == null ? '—' : String(+v.toFixed(2)))

/**
 * 单轮提炼：系统同时给出规则和由规则写出的总结 → 历史案例（问题轮为风险经验草稿）。
 * 规则是唯一来源：改表单后文字自动刷新；改文字要由 AI 解析，列出差异，用户确认后才采用。没接 AI 时文字只读。
 */
export function DistillDialog({ seg, batch, review, prescreen, onReviewed, onClose }: {
  seg: Segment; batch: string; review: Review | null; prescreen: Prescreen | null; onReviewed: (msg: string) => void; onClose: () => void
}) {
  const [sum, setSum] = useState<DistillSummary | null>(null)
  const [text, setText] = useState('')
  const [res, setRes] = useState<DistillResult | null>(null)
  const [changed, setChanged] = useState(false)                      // 规则和系统生成的不同了
  const [pending, setPending] = useState(false)                      // 表单改了，正在刷新文字
  const [prop, setProp] = useState<DistillReview | null>(null)       // AI 解析出的规则，等用户确认
  const [busy, setBusy] = useState('')
  const [err, setErr] = useState('')
  const admin = useConn().me?.can_admin
  const [aiOpen, setAiOpen] = useState(false)
  const [saved, setSaved] = useState<(ExpItem & { support: CaseSupport | null }) | null>(null)
  const [induced, setInduced] = useState<ExpItem | null>(null)

  const run = async (label: string, f: () => Promise<void>) => {
    setBusy(label); setErr('')
    try { await f() } catch (e) { setErr(String(e)) } finally { setBusy('') }
  }
  const show = (r: DistillResult) => { setRes(r); if (r.text !== null) setText(r.text); setProp(null) }
  const generate = () => run('正在整理本轮操作…', async () => { const s = await distill.summary(seg.id); clearTimeout(timer.current); seq.current++; setPending(false); setSum(s); show(s); setChanged(false) })
  useEffect(() => { generate() }, []) // eslint-disable-line react-hooks/exhaustive-deps

  const rule = res?.rule
  const typed = !!res && res.text !== null && text !== res.text        // 文字改了，还没变成规则
  const aiOn = !!sum?.ai.enabled
  // 表单改动 → 稍等一下 → 重新校验并由规则重写文字；只认最后一次改动的结果
  const timer = useRef<ReturnType<typeof setTimeout>>(undefined)
  const seq = useRef(0)
  useEffect(() => () => clearTimeout(timer.current), [])
  const change = (r: Partial<DistillRule>) => {
    const next = { ...rule!, ...r }, me = ++seq.current
    setRes({ ...res!, rule: next }); setChanged(true); setPending(true); setErr('')
    clearTimeout(timer.current)
    timer.current = setTimeout(() => distill.check(seg.id, next)
      .then((x) => { if (seq.current === me) { setRes({ ...x, rule: next }); if (x.text !== null) setText(x.text); setPending(false) } })
      .catch((e) => { if (seq.current === me) setErr(String(e)) }), 350)
  }
  // 提量、燃料的先后与延时的正负是一回事，改一个另一个跟着变
  const fuelFirst = rule?.skeleton?.[0] === 'FUEL_UP'
  const setOrder = (fuel: boolean) => { const d = rule!.params?.fuel_delay_s
    change({ skeleton: [...(fuel ? ['FUEL_UP', 'FEED_UP'] : ['FEED_UP', 'FUEL_UP']), ...rule!.skeleton!.filter((s) => s !== 'FEED_UP' && s !== 'FUEL_UP')],
      params: { ...rule!.params, ...(d != null ? { fuel_delay_s: Math.abs(d) * (fuel ? -1 : 1) } : {}) } }) }
  const setExtra = (s: string, on: boolean) => change({ skeleton: on ? [...rule!.skeleton!, s] : rule!.skeleton!.filter((x) => x !== s) })
  // 确定用途只解除保存限制：已经改过的总结和规则都保留，只刷新事实、对照数据与校验结果
  const [reason, setReason] = useState('')
  const [refNo, setRefNo] = useState(0)
  const [ruleNo, setRuleNo] = useState(0)
  const setReference = () => run('正在确定批次用途…', async () => {
    await offline.review(batch, 'reference', reason.trim())
    onReviewed(`${batch} 已确定为${USAGE_TEXT.reference}`)
    const facts = await distill.facts(seg.id)
    setSum((s) => s && { ...s, facts }); setRefNo((n) => n + 1)
    if (rule) { const r = await distill.check(seg.id, rule); setRes((x) => x && { ...x, errors: r.errors, warnings: r.warnings }) }
  })
  const f = sum?.facts
  const risk = f?.kind === 'risk'
  const val = (v: string) => (v === '' ? null : +v)

  return (
    <Modal wide title={`提炼成经验：${batch} ${roundLabel(seg.code)}`} onClose={onClose}>
      {f && <p className="muted">
        {risk ? <span className="tag">风险经验</span> : <span className="tag">历史案例</span>}　本轮 {f.n_ops} 条操作，采用 {f.n_used} 条（标为“不相关 / 不确定”的不采用）
        {f.n_unlabeled > 0 && <b className="warn-text">；其中 {f.n_unlabeled} 条还没有确认标注，建议先在右侧日志里确认</b>}</p>}
      {f?.blocked && <p className="error">现在只能预览，不能保存：{f.blocked}</p>}
      {f?.need_reference && <div className="distill-usage">
        {review && review.usage !== 'pending' && <p>这个批次目前已确定为<b>{USAGE_TEXT[review.usage]}</b>{review.reason && `（${review.reason}）`}，点下面的按钮会改掉它。</p>}
        {prescreen && <p className={prescreen.suggest === 'reference' ? '' : 'warn-text'}>
          {prescreen.suggest === 'reference' ? '系统初筛：参考批次。用时、COT、停车和操作过程均无明显问题。'
            : `△ 系统初筛：${USAGE_TEXT[prescreen.suggest]}。${[prescreen.reason, ...prescreen.outcome, ...prescreen.process].filter(Boolean).join('；')}`}</p>}
        <div className="toolbar small">
          <input aria-label="确定理由" placeholder="理由（选填）" value={reason} onChange={(e) => setReason(e.target.value)} />
          <button className={`btn ${prescreen?.suggest === 'reference' ? 'primary' : ''}`} disabled={!!busy} onClick={setReference}>确定为参考批次</button>
          <span className="muted">整个批次都会作为参考，用于提取经验；如属异常或要排除，请关闭弹窗后在“批次用途”里确定</span>
        </div>
      </div>}
      {refNo > 0 && !saved && <p className="ok">✓ {batch} 已确定为参考批次{!f?.blocked && '，可以保存了'}</p>}

      <div className="section-title">1 操作总结 {sum && <span className="muted">由下面的规则自动写出{pending && '，正在更新…'}</span>}</div>
      <textarea className="distill-text" aria-label="操作总结" rows={3} value={text} readOnly={!aiOn || pending || !!prop || res?.text === null} disabled={!sum || !!saved || !!busy} onChange={(e) => setText(e.target.value)} />
      <div className="toolbar small">
        {aiOn && !prop && <button className={`btn ${typed ? 'primary' : ''}`} disabled={!!busy || !typed || !text.trim() || !!saved} onClick={() => run('AI 正在解析文字…', async () => setProp(await distill.review(seg.id, text, rule!)))}>让 AI 更新规则</button>}
        {typed && !prop && <button className="btn" disabled={!!busy} onClick={() => setText(res!.text!)}>撤销文字修改</button>}
        {changed && !typed && !saved && <button className="btn" disabled={!!busy} onClick={generate}>恢复系统生成</button>}
        {sum && <span className="muted">{aiOn ? `可以直接改文字，再让 AI 更新规则（只把这段文字发送到 ${sum.ai.host}）；也可以改下面的规则，文字自动更新`
          : `要修改请直接改下面的规则，文字会自动更新。接入 AI 后也可以改文字${admin ? '' : '（在本机客户端设置）'}`}</span>}
        {sum && admin && !saved && <button className="btn small" disabled={!!busy} onClick={() => setAiOpen(true)}>AI 设置</button>}
        {busy && <span className="muted">{busy}</span>}
      </div>
      {typed && !prop && !busy && <p className="warn-text">△ 文字改过了，规则还没有变。{aiOn ? '请点“让 AI 更新规则”，核对差异后采用。' : '现在没有接入 AI，请撤销文字修改，直接改下面的规则。'}</p>}

      {prop && <div className="distill-review" role="region" aria-label="核对 AI 的修改">
        <b>核对 AI 的理解{sum?.ai.model && `（${sum.ai.model}）`}</b>
        {prop.changes.length ? <table className="grid"><thead><tr><th>项目</th><th>现在的规则</th><th>按文字改成</th></tr></thead>
          <tbody>{prop.changes.map((c, i) => <tr key={i}><td>{c.label}</td><td>{c.old ?? '—'}</td><td><b>{c.new ?? (c.label === '条件' ? '去掉' : '文字里没有写')}</b></td></tr>)}</tbody></table>
          : <p>规则没有变化。</p>}
        {prop.missing.map((x) => <p key={x} className="warn-text">△ 规则表达不了，采用后不会保留：“{x}”</p>)}
        {prop.warnings.map((x) => <p key={x} className="warn-text">△ {x}</p>)}
        {prop.errors.map((x) => <p key={x} className="error">✕ {x}（采用后要在下面补上才能保存）</p>)}
        {prop.text !== null && <p className="muted">采用后总结写成：{prop.text}</p>}
        <div className="toolbar small">
          <button className="btn primary" onClick={() => { if (prop.changes.length) setChanged(true); show(prop); setRuleNo((n) => n + 1) }}>{prop.changes.length ? '采用这些修改' : '知道了，恢复文字'}</button>
          {prop.changes.length > 0 && <button className="btn" onClick={() => setProp(null)}>不采用，继续改文字</button>}
        </div>
      </div>}

      {rule && f && <>
        <div className="section-title">2 结构化规则 <span className="muted">{changed ? '系统生成，已修改' : '系统按本轮实测生成'}</span></div>
        <fieldset className="distill-rule" disabled={!!busy || !!saved || typed || !!prop}>
          <b className="distill-sub">什么情况下适用</b>
          <SituationEditor key={`${refNo}-${ruleNo}`} value={rule.situation} onChange={(s) => change({ situation: s })} block={seg.parent!} seg={seg.id} risk={risk}
            plus={risk && rule.feed_limit != null ? { q: 'p_feed_step', op: 'gt', value: rule.feed_limit } : undefined} />
          <div className="toolbar small">
            {!risk && <><b>怎么做</b>
              {f.feed ? <label>先后 <select aria-label="先后顺序" value={fuelFirst ? 'fuel' : 'feed'} onChange={(e) => setOrder(e.target.value === 'fuel')}><option value="feed">先提量，再跟燃料</option><option value="fuel">先加燃料，再提量</option></select></label> : <span>升 COT</span>}
              {['DAMPER', 'DS_ADJ'].filter((s) => !f.others?.includes(s) || rule.skeleton?.includes(s)).map((s) => <label key={s}><input type="checkbox" checked={!!rule.skeleton?.includes(s)} onChange={(e) => setExtra(s, e.target.checked)} /> 每轮都{SYMBOL_TEXT[s]}</label>)}
              {!!f.others?.length && <span className="muted">本轮还有{f.others.map((s) => SYMBOL_TEXT[s] ?? s).join('、')}：不是每轮都做，单独分析，不写进单轮做法</span>}</>}
          </div>
          <table className="grid">
            <thead><tr><th>参数</th><th>规则取值</th><th>单位</th><th className="num">本轮实测</th><th className="num">{risk ? '参考批次最大提量' : `同类参考轮中位数（${f.peers.batches} 批 ${f.peers.rounds} 轮）`}</th></tr></thead>
            <tbody>
              {risk ? <tr><td>单轮提量上限</td><td><input aria-label="单轮提量上限" type="number" step="0.1" value={rule.feed_limit ?? ''} onChange={(e) => change({ feed_limit: val(e.target.value) })} /></td>
                <td className="muted">{f.units.feed_limit}</td><td className="num">{num(f.feed_up)}</td><td className="num">{num(f.feed_limit)}</td></tr>
                : Object.entries(rule.params ?? {}).map(([k, v]) => { const p = f.peers.params[k]; return (
                  <tr key={k}><td>{PARAM[k] ?? k}</td>
                    <td><input aria-label={PARAM[k] ?? k} type="number" step="0.1" value={v ?? ''} onChange={(e) => { const x = val(e.target.value)
                      change({ params: { ...rule.params, [k]: k === 'fuel_delay_s' && x != null ? Math.abs(x) * (fuelFirst ? -1 : 1) : x } }) }} />{k === 'fuel_delay_s' && fuelFirst && <span className="muted"> 负数：先加燃料</span>}</td>
                    <td className="muted">{f.units[k]}</td><td className="num">{num(f.measured[k])}</td>
                    <td className="num">{p ? `${num(p.median)}（${num(p.p25)}～${num(p.p75)}）` : '—'}</td></tr>) })}
            </tbody>
          </table>
        </fieldset>
        {!typed && !prop && res!.errors.map((x) => <p key={x} className="error">✕ {x}</p>)}
        {!typed && !prop && res!.warnings.map((x) => <p key={x} className="warn-text">△ {x}</p>)}
      </>}
      {aiOpen && <AiDialog onClose={() => setAiOpen(false)} onSaved={(x) => setSum((s) => s && { ...s, ai: x })} />}
      {err && <p className="error">{err}</p>}
      {saved ? (risk ? <p className="ok">已存为风险经验草稿 {saved.id}。<Link to={`/experiences?id=${encodeURIComponent(saved.id)}`}>去经验库确认、回放验证并发布</Link></p> : <>
        <p className="ok">已存为历史案例 {saved.id}。<Link to={`/experiences?id=${encodeURIComponent(saved.id)}`}>到经验库查看</Link></p>
        {saved.support && !induced && (saved.support.ok ? <div className="toolbar small">
          <span>同样条件、同样动作顺序的做法还出现在另外 <b>{saved.support.others}</b> 个参考批次，共 {saved.support.list.length} 轮，可以归纳为候选经验：参数用这些轮的统计值，不用本轮的数值。</span>
          <button className="btn primary" disabled={!!busy} onClick={() => run('正在归纳…', async () => setInduced(await exp.induce(saved.id)))}>归纳为候选经验</button></div>
          : <p className="warn-text">△ 目前只有 {saved.support.batches} 个参考批次有这种做法，至少要 {saved.support.need} 个才能归纳为候选经验。案例会保留，以后有新批次可在经验库再归纳。</p>)}
        {induced && <p className="ok">已归纳为候选经验 {induced.id}（草稿）。<Link to={`/experiences?id=${encodeURIComponent(induced.id)}`}>去经验库核对、确认</Link></p>}
      </>) :
        <div className="toolbar small">
          <button className="btn primary" disabled={!!busy || !rule || pending || typed || !!prop || !!f?.blocked || res!.errors.length > 0}
            onClick={() => run('正在保存…', async () => setSaved(await distill.save(seg.id, rule!)))}>{risk ? '存为风险经验草稿' : '存为历史案例'}</button>
          <span className="muted">{risk ? '草稿不会用于在线提示，要在经验库确认并通过回放验证后才发布' : '单轮只说明这样做过一次，不直接作为经验；至少两个批次有相似做法才能归纳'}</span>
        </div>}
    </Modal>
  )
}
