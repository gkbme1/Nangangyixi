import { useEffect, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { online } from '../api'
import type { OnlineConfig } from '../api'
import { useCanOperate } from '../lib/conn'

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
  return (
    <div className="page">
      <h2>在线导航</h2>
      <p className="muted">模拟器从热备状态开始；导航锁定当前发布的本体版本。操作在单独的“模拟 DCS 面板”中完成，导航页只给建议、不执行。</p>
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
          <span className="muted">另一台炉作为受影响对象（跨炉原料压力约束）</span>
          <label>参数组 <select value={prof} onChange={(e) => setProf(e.target.value)}>
            {cfg?.profiles.map((p) => <option key={p.name} value={p.name}>{p.name}</option>)}</select></label>
          <span className="muted">{cfg?.profiles.find((p) => p.name === prof)?.text}</span>
          <label>倍速 <select value={speed} onChange={(e) => setSpeed(Number(e.target.value))}>
            {cfg?.speeds.map((s) => <option key={s} value={s}>{s}×</option>)}</select></label>
          <label><input type="checkbox" checked={auto} onChange={(e) => setAuto(e.target.checked)} /> 自动演示（模拟操作员按建议执行，可在 DCS 面板随时开关）</label>
          <button className="btn primary" onClick={start} disabled={!cfg || !can} title={can ? undefined : '取得操作权后才能启动'}>开始导航</button>
          {err && <span className="error">{err}</span>}
        </div>
      </div>
      <div className="panel">
        <div className="section-title">导航记录</div>
        <table className="grid">
          <thead><tr><th>#</th><th>炉号</th><th>参数组</th><th>场景</th><th>开始</th><th>结束</th><th>结果</th><th>本体版本</th><th /></tr></thead>
          <tbody>{sessions.map((s) => (
            <tr key={s.id}><td>{s.id}</td><td>{s.furnace ?? 'F-001'}</td><td>{s.profile ?? '标准'}</td><td>{s.scenario}</td><td>{s.start_ts}</td><td>{s.end_ts ?? ''}</td><td>{s.result ?? (s.live ? '进行中' : '')}</td><td>{s.onto_version}</td>
              <td><Link to={`/online/${s.id}`}>{s.live ? '进入导航' : '查看记录'}</Link>{s.live && <> · <a href={`#/dcs/${s.id}`} target={`dcs-${s.id}`}>DCS 面板</a></>}</td></tr>))}</tbody>
        </table>
      </div>
    </div>
  )
}
