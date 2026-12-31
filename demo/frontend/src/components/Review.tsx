import { useEffect, useRef, useState, type ReactNode } from 'react'
import { offline, USAGE_TEXT, type Prescreen, type Review } from '../api'

/** 用途：已确定的实心；未确定的显示系统初筛意见（虚线框）。 */
export function UsageTag({ r }: { r: { review: Review | null; prescreen: Prescreen | null } }) {
  if (r.review) return <span className={`usage usage-${r.review.usage}`} title={`${r.review.reviewer} ${r.review.ts.slice(0, 16).replace('T', ' ')}${r.review.reason ? `：${r.review.reason}` : ''}`}>{USAGE_TEXT[r.review.usage]}</span>
  if (!r.prescreen) return <span className="muted">—</span>
  const p = r.prescreen
  return <span className={`usage usage-${p.suggest} usage-suggest`} title={[p.reason, ...p.outcome, ...p.process].filter(Boolean).join('；') || '结果与过程无明显问题'}>
    初筛：{USAGE_TEXT[p.suggest]}</span>
}

/** 初筛依据 + 专家确定用途：总览弹窗与批次详情共用。 */
export function ReviewForm({ id, review, prescreen: p, onSaved }: {
  id: string; review: Review | null; prescreen: Prescreen | null; onSaved: (msg: string) => void
}) {
  const [reason, setReason] = useState(review?.reason ?? '')
  const [err, setErr] = useState('')
  const save = async (usage: string) => {
    const r = reason.trim() || (usage === p?.suggest ? p?.reason ?? '' : '')
    if (!r && (usage === 'abnormal' || usage === 'excluded')) { setErr(`标为“${USAGE_TEXT[usage]}”要先写明经核实的原因`); return }
    try {
      await offline.review(id, usage, r)
      onSaved(`${id} 已确定为${USAGE_TEXT[usage]}`)
    } catch (e) { setErr(String(e)) }
  }
  return (
    <div className="review-box">
      {p && <div>
        <div className="section-title">系统初筛意见：{USAGE_TEXT[p.suggest]}{p.reason && `（${p.reason}）`}</div>
        <div className="muted">结果：{p.outcome.length ? '' : '用时、COT、停车均无明显问题'}</div>
        {p.outcome.length > 0 && <ul>{p.outcome.map((x) => <li key={x}>{x}</li>)}</ul>}
        <div className="muted">过程：{p.process.length ? '' : '无返工、调整频次与响应正常'}</div>
        {p.process.length > 0 && <ul>{p.process.map((x) => <li key={x}>{x}</li>)}</ul>}
        <div className="muted">同工况组：{Object.values(p.group).join(' · ')}{p.group_median_min != null && `，正常批次用时中位 ${p.group_median_min.toFixed(0)} min`}</div>
      </div>}
      <div>
        <div className="section-title">专家确定</div>
        <textarea rows={2} placeholder="理由（异常 / 排除必须写明经核实的原因；留空时采用初筛理由）" value={reason} onChange={(e) => { setReason(e.target.value); setErr('') }} />
        <div className="toolbar small">
          {Object.entries(USAGE_TEXT).map(([k, t]) => (
            <button key={k} className={`btn ${k === (review?.usage ?? p?.suggest) ? 'primary' : ''}`} onClick={() => save(k)}>{t}</button>))}
        </div>
        {err && <p className="error">{err}</p>}
        <p className="muted">参考批次用于提取经验；异常批次（原因已核实）用于归纳风险经验；排除的批次两者都不用。</p>
      </div>
    </div>
  )
}

/** 弹窗：Esc、点空白处或“关闭”退出。 */
export function Modal({ title, onClose, children, wide }: { title: ReactNode; onClose: () => void; children: ReactNode; wide?: boolean }) {
  const ref = useRef<HTMLDialogElement>(null)
  useEffect(() => { ref.current?.showModal() }, [])
  return (
    <dialog ref={ref} className={`modal ${wide ? 'wide' : ''}`} onClose={onClose} onClick={(e) => { if (e.target === ref.current) onClose() }}>
      <div className="modal-body">
        <div className="toolbar small"><b>{title}</b><span className="spacer" /><button className="btn small" onClick={onClose}>关闭</button></div>
        {children}
      </div>
    </dialog>
  )
}
