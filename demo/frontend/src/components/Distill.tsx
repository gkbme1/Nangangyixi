import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { distill, type DistillResult, type DistillRule, type DistillSummary, type ExpItem, type Segment } from '../api'
import { roundLabel } from '../lib/steps'
import { SYMBOL_TEXT } from '../lib/useNav'
import { PARAM } from '../pages/Experiences'
import { useConn } from '../lib/conn'
import { AiDialog } from './AiSettings'
import { Modal } from './Review'
import { SituationEditor } from './Situation'

const num = (v: number | null | undefined) => (v == null ? '—' : String(+v.toFixed(2)))

/** 单轮提炼：总结（可改）→ 结构化规则（可改）→ 经验草稿。总结与规则不一致时不能保存。 */
export function DistillDialog({ seg, batch, onClose }: { seg: Segment; batch: string; onClose: () => void }) {
  const [sum, setSum] = useState<DistillSummary | null>(null)
  const [text, setText] = useState('')
  const [edited, setEdited] = useState(false)
  const [res, setRes] = useState<DistillResult | null>(null)
  const [stale, setStale] = useState<'' | 'text' | 'rule'>('')      // 哪一边改了还没同步到另一边
  const [busy, setBusy] = useState('')
  const [err, setErr] = useState('')
  const admin = useConn().me?.can_admin
  const [aiOpen, setAiOpen] = useState(false)
  const [saved, setSaved] = useState<ExpItem | null>(null)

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
  const f = sum?.facts
  const risk = f?.kind === 'risk'
  const val = (v: string) => (v === '' ? null : +v)
  const by = (x?: string) => (x === 'ai' ? `AI（${sum?.ai.model}）` : '内置规则')

  return (
    <Modal wide title={`提炼成经验：${batch} ${roundLabel(seg.code)}`} onClose={onClose}>
      {f && <p className="muted">
        {risk ? <span className="tag">风险经验</span> : <span className="tag">操作经验</span>}　本轮 {f.n_ops} 条操作，采用 {f.n_used} 条（标为“不相关 / 不确定”的不采用）
        {f.n_unlabeled > 0 && <b className="warn-text">；其中 {f.n_unlabeled} 条还没有确认标注，建议先在右侧日志里确认</b>}</p>}
      {f?.blocked && <p className="error">现在只能预览，不能保存：{f.blocked}</p>}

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
          <SituationEditor value={rule.situation} onChange={(s) => change({ situation: s })} block={seg.parent!} seg={seg.id} risk={risk}
            plus={risk && rule.feed_limit != null ? { q: 'p_feed_step', op: 'gt', value: rule.feed_limit } : undefined} />
          <div className="toolbar small">
            {!risk && <span><b>怎么做</b>　动作 {(rule.skeleton ?? []).map((s) => SYMBOL_TEXT[s] ?? s).join(' → ') || '—'}</span>}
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
      {saved ? <p className="ok">已存为草稿 {saved.id}。<Link to={`/experiences?id=${encodeURIComponent(saved.id)}`}>去经验库确认、回放验证并发布</Link></p> :
        <div className="toolbar small">
          <button className="btn primary" disabled={!!busy || !rule || !!stale || !!f?.blocked || res!.errors.length > 0}
            onClick={() => run('正在保存…', async () => setSaved(await distill.save(seg.id, text, rule!)))}>存为经验草稿</button>
          <span className="muted">草稿不会用于在线建议，要在经验库确认并通过回放验证后才发布</span>
        </div>}
    </Modal>
  )
}
