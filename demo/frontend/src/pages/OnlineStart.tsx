import { Help } from '../components/Help'
import { useEffect, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { online } from '../api'
import type { OnlineConfig } from '../api'
import { useCanOperate } from '../lib/conn'
import { NAV_RESULT } from '../lib/viz'

/** 在线首页：选场景、倍速、是否自动演示，启动导航；历史会话。 */
export default function OnlineStartPage() {
  const [cfg, setCfg] = useState<OnlineConfig | null>(null)
  const [sessions, setSessions] = useState<any[]>([])
  const [sc, setSc] = useState('S2')
  const [fur, setFur] = useState('')
  const [prof, setProf] = useState('')
  const [speed, setSpeed] = useState(10)
  const [auto, setAuto] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const nav = useNavigate()
  const can = useCanOperate()
  useEffect(() => {
    online.config().then((c) => { setCfg(c); setFur(c.furnaces[0]?.id ?? ''); setProf(c.profiles.find((p) => p.default)?.name ?? '') })
    online.sessions().then(setSessions)
  }, [])
  const [all, setAll] = useState(false)
  const desc = (s: OnlineConfig['scenarios'][number]) =>
    [`热值 ${s.hv.toFixed(2)}`, s.header_base ? `原料总管基准 ${s.header_base} MPa` : '', s.disturbance ? `负荷 ${s.disturbance.at_load_pct}% 时热值 → ${s.disturbance.hv}` : '']
      .filter(Boolean).join(' · ')
  const start = async () => {
    setErr(null)
    try {
      const r = await online.create({ scenario: sc, speed, autopilot: auto, furnace: fur || undefined, profile: prof || undefined })
      nav(`/online/${r.id}`)
    } catch (e: any) { setErr(String(e.message)) }
  }
  const live = sessions.find((x) => x.live)
  return (
    <div className="page">
      <div className="toolbar"><h2>在线导航</h2><span className="muted">只给建议，不执行操作</span><Help>模拟器从热备状态开始。操作在单独的“模拟 DCS 面板”中完成。一次导航从开始到结束都用同一个本体版本。</Help></div>
      {live && <p className="panel">导航 #{live.id} 正在运行 <Link to={`/online/${live.id}`}>进入导航</Link> · <a href={`#/dcs/${live.id}`} target={`dcs-${live.id}`}>模拟 DCS 面板</a></p>}
      <div className="panel">
        <div className="section-title">场景</div>
        <div className="sc-cards">
          {cfg?.scenarios.map((s) => (
            <label key={s.id} className={`exp-card ${sc === s.id ? 'on' : ''}`}>
              <input type="radio" checked={sc === s.id} onChange={() => setSc(s.id)} /> <b>{s.id} {s.name}</b>
              <div className="muted">{desc(s)}</div>
            </label>
          ))}
        </div>
        <div className="toolbar">
          <label>炉号 <select value={fur} onChange={(e) => setFur(e.target.value)}>
            {cfg?.furnaces.map((f) => <option key={f.id} value={f.id}>{f.id}</option>)}</select></label>
          <label>参数组 <select value={prof} onChange={(e) => setProf(e.target.value)}>
            {cfg?.profiles.map((p) => <option key={p.name} value={p.name}>{p.name}</option>)}</select></label>
          <Help>{cfg?.profiles.find((p) => p.name === prof)?.text}</Help>
          <label>倍速 <select value={speed} onChange={(e) => setSpeed(Number(e.target.value))}>
            {cfg?.speeds.map((s) => <option key={s} value={s}>{s}×</option>)}</select></label>
          <label><input type="checkbox" checked={auto} onChange={(e) => setAuto(e.target.checked)} /> 自动演示</label><Help>由模拟操作员按建议执行，可在 DCS 面板随时开关。</Help>
          <button className="btn primary" onClick={start} disabled={!cfg || !can} title={can ? undefined : '取得操作权后才能启动'}>开始导航</button>
          {err && <span className="error">{err}</span>}
        </div>
      </div>
      <div className="panel">
        <div className="section-title">导航记录</div>
        <table className="grid">
          <thead><tr><th>#</th><th>炉号</th><th>参数组</th><th>场景</th><th>开始</th><th>结束</th><th>结果</th><th>本体版本</th><th /></tr></thead>
          <tbody>{(all ? sessions : sessions.slice(0, 8)).map((s) => (
            <tr key={s.id}><td>{s.id}</td><td>{s.furnace ?? 'F-001'}</td><td>{s.profile ?? '标准'}</td><td>{s.scenario}</td><td>{s.start_ts.replace('T', ' ')}</td><td>{s.end_ts?.replace('T', ' ') ?? ''}</td><td>{NAV_RESULT[s.result] ?? s.result ?? (s.live ? '进行中' : '未正常结束')}</td><td>{s.onto_version}</td>
              <td><Link to={`/online/${s.id}`}>{s.live ? '进入导航' : '查看记录'}</Link>{s.live && <> · <a href={`#/dcs/${s.id}`} target={`dcs-${s.id}`}>DCS 面板</a></>}</td></tr>))}</tbody>
        </table>
        {!all && sessions.length > 8 && <button className="link" onClick={() => setAll(true)}>全部 {sessions.length} 条</button>}
      </div>
    </div>
  )
}
