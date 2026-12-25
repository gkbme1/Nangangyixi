import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { distill, exp, offline, USAGE_TEXT, type Prescreen, type Review, type DistillResult, type DistillRule, type DistillSummary, type CaseSupport, type ExpItem, type Segment } from '../api'
import { roundLabel } from '../lib/steps'
import { SYMBOL_TEXT } from '../lib/useNav'
import { PARAM } from '../pages/Experiences'
import { useConn } from '../lib/conn'
import { AiDialog } from './AiSettings'
import { Modal } from './Review'
import { SituationEditor } from './Situation'

const num = (v: number | null | undefined) => (v == null ? '—' : String(+v.toFixed(2)))

/** 单轮提炼：总结（可改）→ 结构化规则（可改）→ 历史案例（问题轮为风险经验草稿）。总结与规则不一致时不能保存。 */
export function DistillDialog({ seg, batch, review, prescreen, onReviewed, onClose }: {
  seg: Segment; batch: string; review: Review | null; prescreen: Prescreen | null; onReviewed: (msg: string) => void; onClose: () => void
}) {
  const [sum, setSum] = useState<DistillSummary | null>(null)
  const [text, setText] = useState('')
  const [edited, setEdited] = useState(false)
  const [res, setRes] = useState<DistillResult | null>(null)
  const [stale, setStale] = useState<'' | 'text' | 'rule'>('')      // 哪一边改了还没同步到另一边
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
  const toRule = async (t: string) => { setRes(await distill.rule(seg.id, t)); setStale('') }
  const generate = () => run('正在总结本轮操作…', async () => {
    const s = await distill.summary(seg.id)
    setSum(s); setText(s.text); setEdited(false); setRes(null)
    setBusy('正在生成规则…')
    await toRule(s.text)
  })
  useEffect(() => { generate() }, []) // eslint-disable-line react-hooks/exhaustive-deps

  const rule = res?.rule
  const change = (r: Partial<DistillRule>) => { setRes({ ...res!, rule: { ...rule!, ...r } }); setStale('rule') }
  const toText = () => run('正在改写总结…', async () => {
    const r = await distill.check(seg.id, rule!)
    setRes(r)
    if (r.text) { setText(r.text); setEdited(true); setStale('') }
  })
  // 确定用途只解除保存限制：已经改过的总结和规则都保留，只刷新事实、对照数据与校验结果
  const [reason, setReason] = useState('')
  const [refNo, setRefNo] = useState(0)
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
  const by = (x?: string) => (x === 'ai' ? `AI（${sum?.ai.model}）` : '内置规则')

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

      <div className="section-title">1 操作总结 {sum && <span className="muted">来源：{by(sum.by)}{edited && '，已修改'}</span>}</div>
      <textarea className="distill-text" rows={3} value={text} disabled={!sum || !!saved} onChange={(e) => { setText(e.target.value); setEdited(true); setStale('text') }} />
      {sum?.warnings.map((w) => <p key={w} className="warn-text">△ {w}</p>)}
      <div className="toolbar small">
        <button className={`btn ${stale === 'text' ? 'primary' : ''}`} disabled={!!busy || !text.trim() || !!saved} onClick={() => run('正在生成规则…', () => toRule(text))}>按总结重新生成规则</button>
        <button className="btn" disabled={!!busy || !!saved} onClick={generate}>恢复自动总结</button>
        {sum && <span className="muted">{sum.ai.enabled ? `AI 已开启：本轮操作与统计值会发送到 ${sum.ai.host}` : `未接入 AI，使用内置规则${admin ? '' : '（可在本机客户端开启）'}`}</span>}
        {sum && admin && !saved && <button className="btn small" disabled={!!busy} onClick={() => setAiOpen(true)}>AI 设置</button>}
        {busy && <span className="muted">{busy}</span>}
      </div>

      {rule && f && <>
        <div className="section-title">2 结构化规则 <span className="muted">来源：{by(res?.by)}</span></div>
        <fieldset className="distill-rule" disabled={!!busy || !!saved || stale === 'text'}>
          <b className="distill-sub">什么情况下适用</b>
          <SituationEditor key={refNo} value={rule.situation} onChange={(s) => change({ situation: s })} block={seg.parent!} seg={seg.id} risk={risk}
            plus={risk && rule.feed_limit != null ? { q: 'p_feed_step', op: 'gt', value: rule.feed_limit } : undefined} />
          <div className="toolbar small">
            {!risk && <span><b>怎么做</b>　动作 {(rule.skeleton ?? []).map((s) => SYMBOL_TEXT[s] ?? s).join(' → ') || '—'}{!!f?.others?.length && <span className="muted">（本轮还有{f.others.map((s) => SYMBOL_TEXT[s] ?? s).join('、')}：不是每轮都做，单独分析，不写进单轮做法）</span>}</span>}
          </div>
          <table className="grid">
            <thead><tr><th>参数</th><th>规则取值</th><th>单位</th><th className="num">本轮实测</th><th className="num">{risk ? '参考批次最大提量' : `同类参考轮中位数（${f.peers.batches} 批 ${f.peers.rounds} 轮）`}</th></tr></thead>
            <tbody>
              {risk ? <tr><td>单轮提量上限</td><td><input aria-label="单轮提量上限" type="number" step="0.1" value={rule.feed_limit ?? ''} onChange={(e) => change({ feed_limit: val(e.target.value) })} /></td>
                <td className="muted">{f.units.feed_limit}</td><td className="num">{num(f.feed_up)}</td><td className="num">{num(f.feed_limit)}</td></tr>
                : Object.entries(rule.params ?? {}).map(([k, v]) => { const p = f.peers.params[k]; return (
                  <tr key={k}><td>{PARAM[k] ?? k}</td>
                    <td><input aria-label={PARAM[k] ?? k} type="number" step="0.1" value={v ?? ''} onChange={(e) => change({ params: { ...rule.params, [k]: val(e.target.value) } })} /></td>
                    <td className="muted">{f.units[k]}</td><td className="num">{num(f.measured[k])}</td>
                    <td className="num">{p ? `${num(p.median)}（${num(p.p25)}～${num(p.p75)}）` : '—'}</td></tr>) })}
            </tbody>
          </table>
        </fieldset>
        {stale === 'text' && <p className="warn-text">△ 总结改过了，请点“按总结重新生成规则”</p>}
        {stale === 'rule' && <p className="warn-text">△ 规则改过了，与总结不一致。<button className="btn small" disabled={!!busy} onClick={toText}>按规则改写总结</button></p>}
        {res!.errors.map((x) => <p key={x} className="error">✕ {x}</p>)}
        {stale !== 'text' && res!.warnings.map((x) => <p key={x} className="warn-text">△ {x}</p>)}
      </>}
      {aiOpen && <AiDialog onClose={() => setAiOpen(false)} onSaved={(x) => {
        setSum((s) => s && { ...s, ai: x })
        if (!edited && !stale) generate()                 // 没手工改过就直接按新设置重新总结
      }} />}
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
          <button className="btn primary" disabled={!!busy || !rule || !!stale || !!f?.blocked || res!.errors.length > 0}
            onClick={() => run('正在保存…', async () => setSaved(await distill.save(seg.id, text, rule!)))}>{risk ? '存为风险经验草稿' : '存为历史案例'}</button>
          <span className="muted">{risk ? '草稿不会用于在线提示，要在经验库确认并通过回放验证后才发布' : '单轮只说明这样做过一次，不直接作为经验；至少两个批次有相似做法才能归纳'}</span>
        </div>}
    </Modal>
  )
}
