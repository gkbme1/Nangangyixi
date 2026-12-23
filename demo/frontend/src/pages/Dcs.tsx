import { stepLabel } from '../lib/steps'
import { useEffect, useMemo, useState } from 'react'
import { useParams } from 'react-router-dom'
import { online } from '../api'
import type { DcsTag, Snapshot } from '../api'
import { notify, useCanOperate } from '../lib/conn'
import { HEARTH_COLOR } from '../lib/viz'
import { SYMBOL_TEXT, fmtSim, useNav } from '../lib/useNav'

/** 模拟 DCS 面板（§9.7）：独立页面，扮演 DCS。所有写入都在这里（或由自动演示的模拟操作员完成）。
 *  可写位号与分组来自 /api/dcs/{id}/tags（模拟器指令表 + 本体关系），页面不写位号。 */
export default function DcsPage() {
  const id = Number(useParams().id)
  const { snap, error } = useNav(id)
  const [tags, setTags] = useState<DcsTag[]>([])
  const [msg, setMsg] = useState<string | null>(null)
  const can = useCanOperate()
  useEffect(() => { online.dcsTags(id).then(setTags).catch((e) => setMsg(String(e.message))) }, [id])
  useEffect(() => { online.config().then((c) => Object.assign(SYMBOL_TEXT, c.symbol_text)) }, [])
  const groups = useMemo(() => {
    const furnace = tags.filter((t) => !t.hearth)
    const hs = [...new Set(tags.map((t) => t.hearth).filter(Boolean))].sort() as string[]
    return { furnace, hearths: hs.map((h) => ({ h, main: tags.filter((t) => t.hearth === h && t.coil === null), coils: tags.filter((t) => t.hearth === h && t.coil !== null) })) }
  }, [tags])
  if (error) return <div className="dcs"><div className="dcs-head"><b>模拟 DCS</b></div><p className="error">{error}</p></div>
  if (!snap) return <div className="dcs muted">连接中…</div>
  const write = async (tag: string, v: number) => {
    setMsg(null)
    try { await online.dcsWrite(id, tag, v) } catch (e: any) { setMsg(String(e.message)) }
  }
  return (
    <div className="dcs">
      <div className="dcs-head">
        <b>模拟 DCS · {snap.furnace}</b>
        <span>会话 #{snap.id} · {snap.scenario} {snap.scenario_name}</span>
        <span className="clock">{snap.ts.slice(11)} · {fmtSim(snap.t)} · {snap.speed}×{snap.paused ? ' · 暂停' : ''}</span>
        <span className="dcs-stage">导航：{snap.stage ? stepLabel(snap.stage) : '结束'}{snap.round ? ` · 第 ${snap.round.split('#')[1]} 轮` : ''}</span>
        <span className="spacer" />
        {msg && <span className="dcs-msg">{msg}</span>}
      </div>
      <Readings snap={snap} />
      <fieldset className="dcs-body" disabled={!can}>
        <div className="dcs-col">
          <section className="dcs-box">
            <h4>全炉</h4>
            {groups.furnace.map((t) => <Control key={t.tag} t={t} snap={snap} write={write} />)}
          </section>
          <FieldBox snap={snap} id={id} setMsg={setMsg} />
          <AutoBox snap={snap} />
          <InjectBox snap={snap} setMsg={setMsg} />
        </div>
        {groups.hearths.map(({ h, main, coils }) => (
          <div key={h} className="dcs-col">
            <section className="dcs-box" style={{ borderTopColor: HEARTH_COLOR[h] }}>
              <h4>炉膛 {h}</h4>
              {main.map((t) => <Control key={t.tag} t={t} snap={snap} write={write} />)}
            </section>
            <section className="dcs-box">
              <h4>炉膛 {h} 稀释蒸汽（各组）</h4>
              {coils.map((t) => <Control key={t.tag} t={t} snap={snap} write={write} />)}
            </section>
          </div>
        ))}
        <OpsBox snap={snap} />
      </fieldset>
    </div>
  )
}

function Readings({ snap }: { snap: Snapshot }) {
  const last = snap.trend[snap.trend.length - 1] ?? {}
  const hs = Object.keys(snap.lit).sort()
  const items: [string, string, number][] = [['cot_avg', 'COT ℃', 1], ['feed_pv', '进料 t/h', 2], ['qic_op', 'QIC %', 1], ['fg_p_vote', '燃料气压力 kPa', 1], ['feed_p_vote', '原料压力 MPa', 3]]
  return (
    <div className="dcs-read">
      {items.map(([k, label, d]) => (
        <div key={k} className="rd"><span>{label}</span>
          {hs.map((h) => <b key={h} style={{ color: HEARTH_COLOR[h] }}>{h} {last[`${k}.${h}`] == null ? '—' : (last[`${k}.${h}`] as number).toFixed(d)}</b>)}
        </div>
      ))}
      <div className="rd"><span>负荷</span><b>{last.load_pct == null ? '—' : `${(last.load_pct as number).toFixed(1)} %`}</b></div>
    </div>
  )
}

function Control({ t, snap, write }: { t: DcsTag; snap: Snapshot; write: (tag: string, v: number) => void }) {
  const cur = snap.values[t.tag]
  const pv = t.pv ? snap.values[t.pv] : undefined
  const [edit, setEdit] = useState<string | null>(null)
  if (t.options) {
    return (
      <div className="ctl">
        <span className="ctl-name" title={t.tag}>{t.name}</span>
        <span className="seg">
          {t.options.map(([v, label]) => (
            <button key={v} className={`segbtn ${cur === v ? 'on' : ''} ${label === '停车' ? 'danger' : ''}`}
                    onClick={() => (label !== '停车' || confirm('全炉停车？')) && write(t.tag, v)}>{label}</button>
          ))}
        </span>
        {pv != null && <span className="pv">PV {pv.toFixed(1)}</span>}
      </div>
    )
  }
  const d = t.step < 1 ? 2 : 0
  const commit = () => { if (edit !== null && edit !== '' && !Number.isNaN(Number(edit))) write(t.tag, Number(edit)); setEdit(null) }
  return (
    <div className="ctl">
      <span className="ctl-name" title={t.tag}>{t.name}<small>{t.tag}</small></span>
      <button className="stepbtn" onClick={() => write(t.tag, +(cur - t.step).toFixed(3))}>−</button>
      <input value={edit ?? (cur === undefined ? '' : cur.toFixed(d))} onFocus={() => setEdit(cur.toFixed(d))}
             onChange={(e) => setEdit(e.target.value)} onBlur={commit} onKeyDown={(e) => e.key === 'Enter' && (e.target as HTMLInputElement).blur()} />
      <button className="stepbtn" onClick={() => write(t.tag, +(cur + t.step).toFixed(3))}>+</button>
      <span className="unit">{t.unit}</span>
      {pv != null && <span className="pv">PV {pv.toFixed(d || 1)}</span>}
    </div>
  )
}

function FieldBox({ snap, id, setMsg }: { snap: Snapshot; id: number; setMsg: (s: string | null) => void }) {
  return (
    <section className="dcs-box field">
      <h4>外操区（模拟现场）</h4>
      {Object.keys(snap.lit).sort().map((h) => (
        <div key={h} className="ctl">
          <span className="ctl-name">炉膛 {h} 二级喷枪</span>
          <span className="lit"><i style={{ width: `${(snap.lit[h] / snap.burners) * 100}%`, background: HEARTH_COLOR[h] }} /></span>
          <span className="pv">{snap.lit[h]}/{snap.burners}</span>
          <button className="btn" disabled={snap.lit[h] >= snap.burners}
                  onClick={async () => { const r = await online.dcsLight(id, h).catch(notify); if (r) setMsg(r.ok ? null : `炉膛 ${h} 无法点火：喷枪阀未开或压力未建立`) }}>点燃一支</button>
        </div>
      ))}
      <p className="muted">现场操作不进入操作日志的实时订阅；外操完成后在导航页点“外操确认”，或由系统推断。</p>
    </section>
  )
}

function AutoBox({ snap }: { snap: Snapshot }) {
  const a = snap.autopilot
  const [delay, setDelay] = useState(a.delay_s)
  const [scale, setScale] = useState(a.scale)
  const [cf, setCf] = useState(a.confirm_field)
  const apply = (on: boolean) => online.autopilot(snap.id, { on, delay_s: delay, scale, confirm_field: cf }).catch(notify)
  return (
    <section className={`dcs-box auto ${a.on ? 'on' : ''}`}>
      <h4>自动演示 {a.on ? '· 运行中' : ''}</h4>
      <p className="muted">由模拟操作员按导航建议执行（同样通过本面板写入），用于无人值守演示。</p>
      <div className="ctl"><span className="ctl-name">执行延时</span><input value={delay} onChange={(e) => setDelay(Number(e.target.value))} /><span className="unit">s</span></div>
      <div className="ctl"><span className="ctl-name">幅度倍数</span><input value={scale} onChange={(e) => setScale(Number(e.target.value))} /><span className="unit">× 建议</span></div>
      <label className="ctl"><input type="checkbox" checked={cf} onChange={(e) => setCf(e.target.checked)} /> 步 18 自动点“外操确认”（不勾则演示系统推断）</label>
      <div className="toolbar">
        <button className="btn primary" onClick={() => apply(true)}>{a.on ? '更新设置' : '开启'}</button>
        {a.on && <button className="btn" onClick={() => apply(false)}>关闭</button>}
      </div>
    </section>
  )
}

/** 演示：数据异常注入（坏值 / 断数），验证导航的异常处理（v0.3 表 3-6）。 */
function InjectBox({ snap, setMsg }: { snap: Snapshot; setMsg: (s: string | null) => void }) {
  const [list, setList] = useState<{ tag: string; name: string; redundant: boolean }[]>([])
  const [tag, setTag] = useState('')
  useEffect(() => { online.measurements(snap.id).then((l) => { setList(l); setTag(l[0]?.tag ?? '') }) }, [snap.id])
  const inj = snap.data_quality?.injected ?? {}
  const go = async (kind: string | null, t = tag) => {
    setMsg(null)
    try { await online.inject(snap.id, t, kind) } catch (e: any) { setMsg(String(e.message)) }
  }
  return (
    <section className="dcs-box inject">
      <h4>数据异常注入（演示）</h4>
      <p className="muted">坏值：DCS 显示 NaN；断数：数值冻结不再刷新。三取二测点坏一路时只降级表决。</p>
      <div className="ctl">
        <select value={tag} onChange={(e) => setTag(e.target.value)}>
          {list.map((m) => <option key={m.tag} value={m.tag}>{m.tag} {m.name}{m.redundant ? '（冗余）' : ''}</option>)}
        </select>
      </div>
      <div className="toolbar">
        <button className="btn" onClick={() => go('bad')}>坏值</button>
        <button className="btn" onClick={() => go('frozen')}>断数</button>
        <button className="btn" onClick={() => go(null)}>恢复</button>
      </div>
      {Object.entries(inj).map(([t, k]) => (
        <div key={t} className="ctl"><span className="mono">{t}</span> {k === 'bad' ? '坏值' : '断数'}
          <button className="btn small" onClick={() => go(null, t)}>恢复</button></div>))}
    </section>
  )
}

function OpsBox({ snap }: { snap: Snapshot }) {
  return (
    <section className="dcs-box ops">
      <h4>操作记录（导航识别）</h4>
      <table className="grid">
        <thead><tr><th>时间</th><th>位号</th><th className="num">原值</th><th className="num">新值</th><th>识别</th></tr></thead>
        <tbody>{[...snap.recent_ops].reverse().map((o, i) => (
          <tr key={i} title={o.note}><td>{o.ts.slice(11, 19)}</td><td><code>{o.tag}</code></td><td className="num">{fmtN(o.old)}</td><td className="num">{fmtN(o.new)}</td>
            <td>{o.symbol ? `${SYMBOL_TEXT[o.symbol] ?? o.symbol}` : ''}{o.round ? ` · ${o.round}` : ''}{o.role === 'pre_steady' ? ' · 未稳态' : ''}</td></tr>))}</tbody>
      </table>
    </section>
  )
}

const fmtN = (v: any) => (typeof v === 'number' ? (Math.abs(v) >= 100 ? v.toFixed(0) : v.toFixed(2)) : v)
