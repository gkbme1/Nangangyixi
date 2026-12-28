import type { Topology } from '../../api'
import { Chip, type Pick } from './common'

type Group = Topology['furnaces'][number]['loops']

/** 装置拓扑：公用系统 → 裂解炉 → 炉膛 → 炉管组、燃烧器、阀门、回路。near 是与当前选中对象直接相关的对象。 */
export function TopologyView({ t, sel, near, pick }: { t: Topology; sel: string; near: Set<string>; pick: Pick }) {
  const chip = (id: string, label?: string, title?: string) => <Chip key={id} id={id} label={label} title={title} pick={pick} sel={sel} near={near.has(id)} />
  const box = (id: string) => sel === id ? 'on' : near.has(id) ? 'near' : ''
  const loops = (gs: Group) => gs.map((g) => <div key={g.kind} className="topo-row"><span>{g.name}</span><div>{g.items.map((l) => chip(l))}</div></div>)
  return <div className="topo">
    <div className="topo-sys">{t.systems.map((s) => (
      <div key={s.id} className={`topo-box ${box(s.id)}`}>
        <button className="topo-name" data-obj={s.id} onClick={() => pick(s.id)}>{s.label}</button> <span className="muted">公用系统</span>
        <div className="topo-row"><span>测点</span><div>{s.signals.map((x) => chip(x.id, x.label))}</div></div>
        <div className="topo-row"><span>供给</span><div>{s.supplies.map((f) => <span key={f} className="topo-sup">↓ {f}</span>)}</div></div>
      </div>))}</div>
    <div className="topo-fur">{t.furnaces.map((f) => (
      <div key={f.id} className={`topo-box ${box(f.id)}`}>
        <div><button className="topo-name" data-obj={f.id} onClick={() => pick(f.id)}>{f.label}</button>
          {f.main && <span className="tag">本 Demo 投料的炉</span>} <span className="muted">{f.design_feed != null && `设计进料 ${f.design_feed} t/h · `}{f.n_signals} 个信号 · {f.interlocks.length} 个联锁</span></div>
        <div className="topo-hearths">{f.hearths.map((h) => (
          <div key={h.id} className={`topo-box ${box(h.id)}`}>
            <div><button className="topo-name" data-obj={h.id} onClick={() => pick(h.id)}>{h.short}</button> <span className="muted">{h.n_signals} 个信号</span></div>
            <div className="topo-row"><span>炉管组</span><div>{h.coils.map((c) => chip(c.id, c.label))}</div></div>
            <div className="topo-row"><span>阀门</span><div>{h.valves.map((v) => chip(v.id, v.label))}</div></div>
            <div className="topo-row"><span>燃烧器</span><div><details><summary>二级喷枪 {h.burners.length} 支</summary>{h.burners.map((b) => chip(b, b.split('/').pop()?.replace(/^BN/, '')))}</details></div></div>
            <h5>控制回路</h5>{loops(h.loops)}
          </div>))}</div>
        {f.loops.length > 0 && <><h5>全炉回路</h5>{loops(f.loops)}</>}
      </div>))}</div>
  </div>
}
