import { human, stepLabel } from '../lib/steps'
import { useEffect, useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { online } from '../api'
import type { OnlineConfig, Snapshot } from '../api'
import { notify, useCanOperate } from '../lib/conn'
import { SYMBOL_TEXT, fmtSim, useNav } from '../lib/useNav'
import {
  ConditionsPanel, ConstraintPanel, DataQualityPanel, EventFeed, HintPanel, LastDone, PermitPanel, PostPanel, SfcPanel, SuggestionCard, SummaryPanel, TrendPanel,
} from '../components/NavParts'

/** 在线导航（§10）：左 SFC；中 状态 + 建议卡 + 预测；右 约束面板；下 趋势与事件流。无执行按钮。 */
export default function NavigatePage() {
  const id = Number(useParams().id)
  const { snap, error, connected } = useNav(id)
  const [cfg, setCfg] = useState<OnlineConfig | null>(null)
  const can = useCanOperate()
  useEffect(() => { online.config().then((c) => { Object.assign(SYMBOL_TEXT, c.symbol_text); setCfg(c) }) }, [])
  if (error) return <RecordView id={id} note={error} />
  if (!snap) return <div className="page muted">连接导航会话 #{id}…</div>
  return (
    <div className="nav-page">
      <TopBar snap={snap} cfg={cfg} connected={connected} />
      <div className="nav-main">
        <SfcPanel snap={snap} />
        <div className="nav-center">
          <StatusLine snap={snap} />
          <HintPanel snap={snap} />
          {snap.first_out && <div className="panel viol-box"><b>联锁停车 · 首出：{snap.first_out.name}</b>
            <div>{snap.first_out.constraint} → {snap.first_out.interlock_name ?? '—'}（首出代码 {snap.first_out.code}）。导航停止给建议，转入异常状态。</div></div>}
          <DataQualityPanel snap={snap} />
          {snap.post && <PostPanel snap={snap} />}
          {snap.finished && <SummaryPanel s={snap.summary} />}
          {snap.permit && !snap.permit.entered && <ConditionsPanel snap={snap} />}
          {snap.permit && !snap.permit.entered && <PermitPanel snap={snap} />}
          {!(snap.permit && !snap.permit.entered) && !snap.finished && <ConditionsPanel snap={snap} compact />}
          {snap.suggestion && <SuggestionCard key={snap.suggestion.id} snap={snap} reasons={cfg?.reject_reasons ?? []} />}
          {!snap.suggestion && snap.confirm_pending && (
            <div className="panel confirm-box">
              <b>{snap.confirm_pending.text}</b>
              <button className="btn primary" disabled={!can} onClick={() => online.confirmField(snap.id).catch(notify)}>外操确认</button>
            </div>
          )}
          <LastDone snap={snap} />
        </div>
        <ConstraintPanel rows={snap.constraints} />
      </div>
      <div className="nav-bottom">
        <div className="panel"><TrendPanel snap={snap} /></div>
        <EventFeed events={snap.events} />
      </div>
    </div>
  )
}

function TopBar({ snap, cfg, connected }: { snap: Snapshot; cfg: OnlineConfig | null; connected: boolean }) {
  const can = useCanOperate()
  const ctl = (a: string, v?: number) => { online.control(snap.id, a, v).catch(notify) }
  return (
    <div className="nav-top">
      <b>导航 #{snap.id}</b>
      <span className="tag">{snap.furnace}</span>
      <span className="tag">{snap.scenario} {snap.scenario_name}</span>
      {snap.profile && snap.profile.time_scale !== 1 && <span className="tag fast" title={snap.profile.text}>参数组 {snap.profile.name}（时间 ×{snap.profile.time_scale}）</span>}
      <span className="tag">本体 {snap.onto_version}（会话锁定）</span>
      <span className="clock">{snap.ts.slice(11)} · 已运行 {fmtSim(snap.t)}</span>
      <span className="spacer" />
      {snap.autopilot.on && <span className="st st-published">自动演示中</span>}
      {(!snap.finished || snap.post_active) && <>
        <label className="muted">倍速
          <select value={snap.speed} disabled={!can} onChange={(e) => ctl('speed', Number(e.target.value))}>
            {(cfg?.speeds ?? [1, 5, 10, 30, 60]).map((s) => <option key={s} value={s}>{s}×</option>)}
          </select>
        </label>
        <button className="btn" disabled={!can} onClick={() => ctl(snap.paused ? 'resume' : 'pause')}>{snap.paused ? '继续' : '暂停'}</button>
        <button className="btn" disabled={!can} onClick={() => confirm(snap.finished ? '结束投后阶段？' : '结束本次导航？') && ctl('stop')}>{snap.finished ? '结束投后' : '结束导航'}</button>
      </>}
      <button className="btn primary" onClick={() => window.open(`#/dcs/${snap.id}`, `dcs-${snap.id}`, 'width=1280,height=900')}>模拟 DCS 面板 ↗</button>
      <span className={`dot ${connected ? 'on' : ''}`} title={connected ? '已连接' : '连接中断，正在重连'} />
    </div>
  )
}

function StatusLine({ snap }: { snap: Snapshot }) {
  const st = snap.status
  const p = snap.steady.required ? Math.min(1, snap.steady.elapsed / snap.steady.required) : 0
  return (
    <div className={`panel status-line s-${st.kind}`}>
      <span className="status-text">{human(st.text)}</span>
      {st.kind === 'wait_steady' && <span className="steady-bar"><i style={{ width: `${p * 100}%` }} /></span>}
      {snap.stage && <span className="muted">当前：步序 {stepLabel(snap.stage)}{snap.round ? ` · 第 ${snap.round.split('#')[1]} 轮` : ''}</span>}
    </div>
  )
}

/** 已结束且不在内存中的会话：读数据库记录。 */
function RecordView({ id, note }: { id: number; note: string }) {
  const [rec, setRec] = useState<any>(null)
  useEffect(() => { online.record(id).then(setRec).catch((e) => setRec({ error: String(e.message) })) }, [id])
  if (!rec) return <div className="page muted">{note}，读取记录…</div>
  if (rec.error) return <div className="page error">{rec.error}</div>
  const fin = rec.events.find((e: any) => e.kind === 'finished')
  return (
    <div className="page">
      <div className="toolbar"><h2>导航记录 #{id}</h2><span className="tag">{rec.session.scenario}</span><span className="tag">本体 {rec.session.onto_version}</span>
        <span className="muted">{rec.session.start_ts} – {rec.session.end_ts ?? '未结束'} · {rec.session.result ?? ''}</span><span className="spacer" /><Link to="/online">返回</Link></div>
      {fin && <SummaryPanel s={fin.payload.summary} />}
      <div className="panel">
        <div className="section-title">建议（{rec.suggestions.length}）</div>
        <table className="grid"><thead><tr><th>#</th><th>时间</th><th>步</th><th>轮</th><th>依据</th><th>状态</th><th>预测越界</th></tr></thead>
          <tbody>{rec.suggestions.map((s: any) => (
            <tr key={s.id}><td>{s.id}</td><td>{s.ts.slice(11)}</td><td>{stepLabel(s.step_code)}</td><td>{s.round_no ?? ''}</td><td>{s.generated_by?.id ?? ''}</td><td>{s.status}</td><td>{s.violation_json?.length || ''}</td></tr>))}</tbody></table>
      </div>
      <EventFeed events={rec.events.map((e: any) => ({ ...e.payload, ts: e.ts, kind: e.kind, t: 0 }))} />
    </div>
  )
}
